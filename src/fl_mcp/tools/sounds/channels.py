"""Channel rack and step sequencer."""

from __future__ import annotations

import math
import time

from fl_mcp.core import brief, check_range, tool
from fl_mcp.live.link import command, wait_for


def listed(channel: dict) -> dict:
    """A channel as lists show it: no color, nothing at its default, a plugin named once."""
    item = brief(channel, {"plugin": None, "pan": 0})
    item.pop("color", None)
    if "plugin" in item and item["plugin"] == item.get("name"):
        del item["plugin"]
    return item


@tool(reads=True)
def fl_get_channels(channel: int | None = None) -> list | dict:
    """Channel rack channels. volume 0-1, pan -1 to 1. An unlisted plugin is named like its channel.

    Args:
        channel: One channel in full. Default: all.
    """
    if channel is None:
        return [listed(found) for found in command("channels.list", channel=None)]
    return command("channels.list", channel=channel)


@tool
def fl_set_channel(
    channel: int,
    name: str | None = None,
    color: str | None = None,
    volume: float | None = None,
    pan: float | None = None,
    mute: bool | None = None,
    solo: bool | None = None,
    mixer_track: int | None = None,
    pitch_cents: int | None = None,
    pitch_range: int | None = None,
    select: bool | None = None,
    show_editor: bool | None = None,
) -> dict:
    """Change a channel. Returns what was set.

    Args:
        channel: Channel index.
        name: "" restores the default name.
        color: "#RRGGBB".
        volume: 0 to 1.
        pan: -1 (left) to 1 (right).
        mute: Mute it.
        solo: Solo it.
        mixer_track: Mixer track it plays into.
        pitch_cents: Pitch knob, within pitch_range semitones.
        pitch_range: Pitch knob range in semitones, 1 to 48.
        select: Add it to or remove it from the selection.
        show_editor: Open or close its plugin window.
    """
    changes = {
        "name": name,
        "color": color,
        "volume": volume,
        "pan": pan,
        "mute": mute,
        "solo": solo,
        "mixer_track": mixer_track,
        "pitch_cents": pitch_cents,
        "pitch_range": pitch_range,
        "select": select,
        "show_editor": show_editor,
    }
    if all(value is None for value in changes.values()):
        raise ValueError("Nothing to set")
    check_range("volume", volume, 0, 1)
    check_range("pan", pan, -1, 1)
    check_range("pitch_range", pitch_range, 1, 48)
    command("channels.set", channel=channel, **changes)

    expected = {
        **changes,
        "name": name or None,  # FL chooses the default name
        "color": None,  # FL brightens dark parts: #ff8800 becomes #ff8814
        "select": None,
        "selected": select,
        "show_editor": None,
    }

    def done(info: dict) -> bool:
        return all(
            math.isclose(info[key], value, abs_tol=0.005)
            if isinstance(value, float)
            else info[key] == value
            for key, value in expected.items()
            if value is not None
        )

    info = wait_for(lambda: command("channels.list", channel=channel), done)
    fields = ["selected" if key == "select" else key for key, value in changes.items()
              if value is not None and key != "show_editor"]  # FL does not tell that one
    return {"index": channel, "name": info["name"], **{key: info[key] for key in fields}}


@tool
def fl_play_note(channel: int, midi: int, velocity: float = 0.8, seconds: float = 0.5) -> dict:
    """Play a note on a channel now. It is only recorded while FL records and plays.

    Args:
        channel: Channel index.
        midi: Note number 0-127, 60 is middle C.
        velocity: Above 0, up to 1.
        seconds: How long it is held, up to 10.
    """
    check_range("midi", midi, 0, 127)
    if not 0 < velocity <= 1:
        raise ValueError("velocity must be above 0, up to 1")
    if not 0 < seconds <= 10:
        raise ValueError("seconds must be above 0, up to 10")
    command("channels.note", channel=channel, note=midi, velocity=max(1, round(velocity * 127)))
    try:
        time.sleep(seconds)
    finally:  # or the note sounds forever
        command("channels.note", channel=channel, note=midi, velocity=0)
    return {"channel": channel, "midi": midi, "seconds": seconds}


@tool(reads=True)
def fl_get_steps(channel: int) -> dict:
    """The current pattern's step sequencer row of a channel. A step is its index, or an object
    with the values that are not the default.

    Args:
        channel: Channel index.
    """
    return command("channels.steps", channel=channel)


@tool
def fl_set_steps(
    channel: int,
    steps: list[int | dict] | None = None,
    every: int | None = None,
    offset: int = 0,
    swing: float | None = None,
) -> dict:
    """Write a channel's step row in the current pattern, replacing it.

    Args:
        channel: Channel index.
        steps: All steps that are on: an index from 0, or {"step": n, ...} with any of
            velocity, release, cutoff, resonance (0-1), pan (-1 to 1), pitch (MIDI note 0-131,
            default 60), fine_pitch (cents, -1200 to 1200), shift (ticks, below a quarter of
            the PPQ: 0-23 at 96), repeat (0-255, 0 is off). [] clears the row.
        every: Instead of steps: one every N steps through the pattern (4 is every beat).
        offset: First step for every.
        swing: The swing knob of all channels, 0 to 1.
    """
    if steps is not None and every is not None:
        raise ValueError("Give steps or every, not both")
    if steps is None and every is None and swing is None:
        raise ValueError("Nothing to set")
    if every is not None and (every < 1 or offset < 0):
        raise ValueError("every must be 1 or more and offset 0 or more")
    check_range("swing", swing, 0, 1)
    written = command(
        "channels.set_steps",
        channel=channel,
        steps=steps,
        every=every,
        offset=offset,
        swing=swing,
    )

    def done(row: dict) -> bool:
        on = [step["step"] if isinstance(step, dict) else step for step in row["steps"]]
        if written is not None and on != written:
            return False
        return swing is None or math.isclose(row["swing"], swing, abs_tol=0.01)

    return wait_for(
        lambda: command("channels.steps", channel=channel, swing=swing is not None), done
    )


@tool
def fl_quantize(channel: int) -> dict:
    """Snap a channel's notes in the current pattern to the grid.

    Args:
        channel: Channel index.
    """
    return command("channels.quantize", channel=channel)
