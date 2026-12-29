"""Transport and the project overview."""

from __future__ import annotations

import re
from typing import Literal

from fl_mcp.core import brief, check_range, tool
from fl_mcp.live import app
from fl_mcp.live.link import command, wait_for
from fl_mcp.tools.mix import mixer
from fl_mcp.tools.song import playlist
from fl_mcp.tools.sounds import channels


def _state() -> dict:
    return command("transport.state")


def _signature(text: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d+)/(\d+)", text)
    numerator, denominator = map(int, match.groups()) if match else (0, 0)
    if not 1 <= numerator <= 16 or denominator not in (2, 4, 8, 16):
        raise ValueError("time_signature must be like 3/4: 1-16 over 2, 4, 8 or 16")
    return numerator, denominator


@tool
def fl_transport(
    action: Literal["play", "pause", "stop", "record"] | None = None,
    mode: Literal["song", "pattern"] | None = None,
    position_beats: float | None = None,
    speed: float | None = None,
    tempo: float | None = None,
    time_signature: str | None = None,
    metronome: bool | None = None,
) -> dict:
    """Read and control playback. Returns the state now; with no arguments only that.

    Args:
        action: "record" toggles recording. FL may then ask what to record: "dialog" is its
            title, see it with fl_look and choose with fl_click. While recording and playing,
            fl_play_note is recorded.
        mode: Play the whole song or the current pattern.
        position_beats: Move the playhead, in beats from the start.
        speed: Playback speed factor, 0.25 to 4. Not reported back.
        tempo: BPM, 10 to 522.
        time_signature: Like "3/4". Only the beats per bar can be read back.
        metronome: Metronome click on or off.
    """
    if position_beats is not None and position_beats < 0:
        raise ValueError("position_beats must be 0 or more")
    check_range("speed", speed, 0.25, 4)
    check_range("tempo", tempo, 10, 522)
    numerator, denominator = (None, None) if time_signature is None else _signature(time_signature)

    state = None
    if any(value is not None for value in (mode, speed, tempo, numerator, metronome)):
        command(
            "transport.set",
            mode=mode,
            speed=speed,
            tempo=tempo,
            numerator=numerator,
            denominator=denominator,
            metronome=metronome,
        )
        state = wait_for(
            _state,
            lambda s: (
                (mode is None or s["mode"] == mode)
                and (tempo is None or abs(s["tempo"] - tempo) < 0.002)
                and (numerator is None or s["beats_per_bar"] == numerator)
                and (metronome is None or s["metronome"] == metronome)
            ),
        )
    # After the above: a position counts in the mode that is on by then
    if action is not None or position_beats is not None:
        recorded = action == "record" and _state()["recording"]
        command("transport.set", control=action, position_beats=position_beats)

        def done(s: dict) -> bool:
            if action == "record" and s["recording"] == recorded:
                return False
            if action not in (None, "record") and s["playing"] != (action == "play"):
                return False
            # A running playhead has moved on
            return (
                position_beats is None
                or s["playing"]
                or abs(s["position_beats"] - position_beats) < 0.05
            )

        state = wait_for(_state, done)
        if action == "record":
            state["dialog"] = app.open_dialog()
    return state or _state()


@tool(reads=True)
def fl_overview() -> dict:
    """The whole project: transport, patterns, channels, changed playlist tracks, markers and
    used mixer tracks."""
    found = command("overview.all", timeout=10)  # FL reads every channel and track for it
    state = found["transport"]
    orient = (
        "tempo",
        "beats_per_bar",
        "mode",
        "position_beats",
        "song_length_beats",
        "playing",
        "recording",
    )
    found["transport"] = {
        key: round(state[key], 4) if isinstance(state[key], float) else state[key] for key in orient
    }
    found["patterns"] = [brief(pattern, {"current": False}) for pattern in found["patterns"]]
    found["channels"] = [channels.listed(channel) for channel in found["channels"]]
    found["mixer"] = [mixer.listed(track) for track in found["mixer"]]
    tracks = found["playlist"]["tracks"]
    found["playlist"]["tracks"] = [playlist.listed(track) for track in tracks]
    return found
