"""Mixer tracks, effect slots, routing and peaks."""

from __future__ import annotations

import math
import time
from typing import NotRequired, TypedDict

from fl_mcp.core import brief, check_range, strict, tool
from fl_mcp.flp import mixer as flp_mixer
from fl_mcp.live import app
from fl_mcp.live.link import command, wait_for
from fl_mcp.live.project import edit_open_project


@strict
class Band(TypedDict):
    band: int
    gain_db: NotRequired[float]
    frequency: NotRequired[float]
    bandwidth: NotRequired[float]


# How far a read back value may be from the one set. FL keeps separation in 1/64 steps.
_TOLERANCE = {"volume": 0.005, "pan": 0.02, "stereo_separation": 0.02}


def _volume_from_db(db: float) -> float:
    """FL's fader curve, gain = (11^(volume / 0.8) - 1) / 10: 0.8 is 0 dB, 1.0 is +5.6 dB."""
    return min(1.0, 0.8 * math.log1p(10 ** (db / 20 + 1)) / math.log(11))


def _unconfirmed(info: dict, asked: dict) -> list[str]:
    """The names of the asked changes FL does not report yet."""
    wrong = []
    for key, value in asked.items():
        if key == "eq":
            bands = {band["band"]: band for band in info["eq"]}
            done = all(
                abs(bands[band["band"]][k] - v) <= (0.1 if k == "gain_db" else 0.02)
                for band in value
                for k, v in band.items()
                if k != "band"
            )
        elif key == "color":
            done = info[key] == value.lower()
        elif key == "name" and not value:
            done = True  # FL puts its default name back
        elif key in _TOLERANCE:
            done = abs(info[key] - value) <= _TOLERANCE[key]
        else:
            done = info["selected" if key == "select" else key] == value
        if not done:
            wrong.append(key)
    return wrong


def listed(track: dict) -> dict:
    """A track as lists show it: the volume in dB only, nothing at its default."""
    item = brief(
        track,
        {"volume_db": 0, "pan": 0, "mute": False, "solo": False, "effects": [], "channels": []},
    )
    item.pop("volume", None)
    if "effects" in item:
        item["effects"] = {str(effect["slot"]): effect["name"] for effect in item["effects"]}
    return item


def _read(track: int) -> dict:
    """mixer.track, with the floats the controller leaves long rounded."""
    info = command("mixer.track", track=track)
    info["stereo_separation"] = round(info["stereo_separation"], 4)
    for route in (*info["sends_to"], *info["receives_from"]):
        route["level"] = round(route["level"], 4)
    return info


@tool(reads=True)
def fl_get_mixer(track: int | None = None) -> dict:
    """Get one mixer track in full, or an overview of every track in use.

    Args:
        track: Mixer track, 0 = master. Omit for the overview.
    """
    if track is None:
        return {"tracks": [listed(used) for used in command("mixer.tracks")]}
    return _read(track)


@tool
def fl_set_mixer_track(
    track: int,
    name: str | None = None,
    color: str | None = None,
    volume: float | None = None,
    volume_db: float | None = None,
    pan: float | None = None,
    mute: bool | None = None,
    solo: bool | None = None,
    armed: bool | None = None,
    stereo_separation: float | None = None,
    eq: list[Band] | None = None,
    reverse_polarity: bool | None = None,
    swap_channels: bool | None = None,
    slots_enabled: bool | None = None,
    select: bool | None = None,
) -> dict:
    """Change a mixer track. Omitted fields stay. Returns what was set.

    Args:
        track: Mixer track, 0 = master.
        name: New name, "" for the default name.
        color: "#RRGGBB".
        volume: Fader position 0 to 1. 0.8 is 0 dB (default), 1.0 is +5.6 dB.
        volume_db: In dB instead of volume, at most 5.6.
        pan: -1 (left) to 1 (right).
        mute: Mute it.
        solo: Solo it, together with the tracks it receives from and sends to.
        armed: Arm to record.
        stereo_separation: -1 (widest) to 1 (mono), 0 is unchanged.
        eq: Bands of the track's EQ to change. band: 0 low, 1 mid, 2 high. gain_db: -18 to 18.
            frequency and bandwidth: knob positions 0 to 1 (replies show Hz).
        reverse_polarity: Invert the phase.
        swap_channels: Swap left and right.
        slots_enabled: False bypasses all effect slots.
        select: True selects only this track, False deselects it.
    """
    if volume is not None and volume_db is not None:
        raise ValueError("Give volume or volume_db, not both")
    check_range("volume", volume, 0, 1)
    check_range("volume_db", volume_db, -math.inf, 5.6)
    check_range("pan", pan, -1, 1)
    check_range("stereo_separation", stereo_separation, -1, 1)
    for band in eq or []:
        if band["band"] not in (0, 1, 2):
            raise ValueError(f"Bad EQ band {band}")
        check_range("gain_db", band.get("gain_db"), -18, 18)
        check_range("frequency", band.get("frequency"), 0, 1)
        check_range("bandwidth", band.get("bandwidth"), 0, 1)
    if volume_db is not None:
        volume = _volume_from_db(volume_db)

    fields = {
        "name": name,
        "color": color,
        "volume": volume,
        "pan": pan,
        "mute": mute,
        "solo": solo,
        "armed": armed,
        "stereo_separation": stereo_separation,
        "eq": eq or None,
        "reverse_polarity": reverse_polarity,
        "swap_channels": swap_channels,
        "slots_enabled": slots_enabled,
        "select": select,
    }
    asked = {key: value for key, value in fields.items() if value is not None}
    if not asked:
        raise ValueError("Nothing to set")
    command("mixer.set", track=track, **asked)
    info = wait_for(lambda: _read(track), lambda i: not _unconfirmed(i, asked))
    if wrong := _unconfirmed(info, asked):
        now = {key: info.get(key) for key in wrong}
        raise RuntimeError(f"FL Studio did not apply {', '.join(wrong)} on track {track}: {now}")
    result = {"track": track, "name": info["name"]}
    for key in asked:
        if key == "eq":
            bands = {band["band"] for band in asked["eq"]}
            result["eq"] = [band for band in info["eq"] if band["band"] in bands]
        elif key == "volume" and volume_db is not None:
            result["volume_db"] = info["volume_db"]
        else:
            field = "selected" if key == "select" else key
            result[field] = info[field]
    return result


@tool(reads=True)
def fl_get_peaks(track: int | None = None, seconds: float = 1.0) -> dict:
    """Measure the peak level of mixer tracks while FL is playing.

    Args:
        track: Mixer track, 0 = master. Omit for every track with signal.
        seconds: How long to hold the peaks, 0.05 to 30. 1.0 in peak means 0 dBFS.
    """
    check_range("seconds", seconds, 0.05, 30)
    deadline = time.monotonic() + seconds
    held: dict[int, list] = {}
    while True:
        sample = command("mixer.peaks", track=track)
        if not sample["playing"]:
            if not held:
                raise RuntimeError("FL Studio is not playing, so all meters are silent")
            break
        for number, name, peak in sample["peaks"]:
            held[number] = [name, max(peak, held.get(number, ["", 0])[1])]
        if time.monotonic() >= deadline:
            break
        time.sleep(0.02)
    return {
        "tracks": [
            {
                "track": number,
                "name": name,
                "peak": round(peak, 4),
                "db": round(20 * math.log10(peak), 2) if peak > 0 else None,
                **({"clipping": True} if peak > 1 else {}),
            }
            # A track enters when it first has signal, not in the mixer's order
            for number, (name, peak) in sorted(held.items())
        ]
    }


@tool
def fl_add_mixer_tracks(count: int = 1) -> dict:
    """Add empty mixer tracks behind the last one, routed to the master. Reloads the project.

    Args:
        count: How many. A project holds at most 500 beside the master.
    """
    check_range("count", count, 1, flp_mixer.MAX_INSERTS)
    return {"tracks": edit_open_project(lambda p: flp_mixer.add_tracks(p, count))}


def _set_sidechain(track: int, slot: int, source: int) -> None:
    app.require_stopped()  # before the route, which would stay if the edit then failed
    if source:
        effects = command("mixer.effects", track=track)
        if not any(e["slot"] == slot and e["name"] == "Fruity Limiter" for e in effects):
            raise ValueError(f"No Fruity Limiter in slot {slot} of mixer track {track}")
        sends = command("mixer.sends", track=source)["sends_to"]
        if track not in [send["track"] for send in sends]:
            fl_route_track(source, track, level=0)
    edit_open_project(lambda p: flp_mixer.set_sidechain(p, track, slot, source))


@tool
def fl_set_effect(
    track: int,
    slot: int,
    mix: float | None = None,
    enabled: bool | None = None,
    show_editor: bool | None = None,
    sidechain: int | None = None,
) -> dict:
    """Change an effect slot: its Mix knob, on/off switch, sidechain or plugin window.

    Args:
        track: Mixer track, 0 = master.
        slot: Effect slot 0 to 9.
        mix: The slot's dry/wet knob, 0 to 1. It scales the whole effect.
        enabled: False bypasses the effect.
        show_editor: Show or hide the plugin window.
        sidechain: Mixer track whose signal drives this effect, as to duck a bass under a kick.
            0 removes it, a route stays. Fruity Limiter only, which compresses by it only as its
            Comp settings (threshold, ratio) say. A track not routed here yet is first routed at
            level 0, so it is not heard here. Reloads the project.
    """
    check_range("slot", slot, 0, 9)
    check_range("mix", mix, 0, 1)
    check_range("sidechain", sidechain, 0, flp_mixer.MAX_INSERTS)
    if mix is None and enabled is None and show_editor is None and sidechain is None:
        raise ValueError("Nothing to set")
    if sidechain is not None:  # first, as the reload would close the plugin window
        _set_sidechain(track, slot, sidechain)
    command(
        "mixer.set_slot", track=track, slot=slot, mix=mix, enabled=enabled, show_editor=show_editor
    )

    def read() -> dict:
        effects = command("mixer.effects", track=track)
        return next(effect for effect in effects if effect["slot"] == slot)

    def done(effect: dict) -> bool:
        return (mix is None or abs(effect["mix"] - mix) < 0.01) and (
            enabled is None or effect["enabled"] == enabled
        )

    effect = wait_for(read, done)
    if not done(effect):
        raise RuntimeError(f"FL Studio did not apply the change, the slot is now {effect}")
    result = {"track": track, "slot": slot, "name": effect["name"]}
    if sidechain is not None:
        result["sidechain"] = sidechain
    if mix is not None:
        result |= {"mix": effect["mix"], "mix_display": effect["mix_display"]}
    if enabled is not None:
        result["enabled"] = effect["enabled"]
    if show_editor is not None:
        if not show_editor:
            command("mixer.editor", track=track, slot=slot, close=True)
        result["editor_focused"] = command("mixer.editor", track=track, slot=slot)["focused"]
    return result


@tool
def fl_route_track(
    source: int, target: int, enabled: bool = True, level: float | None = None, only: bool = False
) -> dict:
    """Send one mixer track to another, or remove that route.

    Args:
        source: Mixer track the audio comes from.
        target: Mixer track it goes to, 0 = master.
        enabled: False removes the route.
        level: Send level 0 to 1 on the fader curve: 0.8 is 0 dB, 0.6 is -6 dB, 1.0 is +5.6 dB.
            Omit to keep it.
        only: Remove every other output of source, as for a bus instead of the master.
    """
    check_range("level", level, 0, 1)
    if source == target:
        raise ValueError("A mixer track cannot be routed to itself")
    if not enabled and (only or level is not None):
        raise ValueError("only and level need enabled=True")
    command("mixer.route", source=source, target=target, enabled=enabled, level=level, only=only)

    def done(info: dict) -> bool:
        sends = {send["track"]: send["level"] for send in info["sends_to"]}
        return (
            (target in sends) == enabled
            and (level is None or abs(sends[target] - level) < 0.005)
            and (not only or set(sends) == {target})
        )

    info = wait_for(lambda: command("mixer.sends", track=source), done)
    if not done(info):
        raise RuntimeError(f"FL Studio did not apply the route, sends are now {info['sends_to']}")
    for send in info["sends_to"]:
        send["level"] = round(send["level"], 4)
    return {"source": source, **info}
