"""Notes of a channel in a pattern."""

import struct

from fl_mcp.flp import events as ev
from fl_mcp.flp.events import FlpError, number
from fl_mcp.flp.project import FlpProject

MAX_PATTERN = 999
SIZE = 24
SLIDE = 8
# position, flags, channel, length, key, group, pitch, unknown, release, color, pan, velocity,
# cutoff, resonance
NOTE = struct.Struct("<IHHIHHBBBBBBBB")
FIELDS = {
    "midi",
    "time",
    "duration",
    "velocity",
    "pan",
    "release",
    "cutoff",
    "resonance",
    "pitch_cents",
    "color",
    "slide",
    "group",
    "byte_17",
}
ROW = ("midi", "time", "duration", "velocity")
DEFAULT_VELOCITY = round(0.8 * 128)  # as stored
DEFAULTS = {
    "pan": 0.5,
    "release": 0.5,
    "cutoff": 0.502,
    "resonance": 0.502,
    "pitch_cents": 0,
    "color": 0,
    "slide": False,
    "group": 0,
    "byte_17": 0,
}


def short(value: float, digits: int = 4) -> int | float:
    """Rounded for an answer, whole numbers without ".0". 4 digits keep the tick up to PPQ 960."""
    value = round(value, digits)
    return int(value) if value == int(value) else value


def as_note(note: dict | list, needed: int = 3) -> dict:
    """A note given as a row [midi, time, duration, velocity] or as a dict, as a dict.

    With `needed` 2 only midi and time count, so that a row that was read can name a note.
    """
    if isinstance(note, dict):
        return note
    used = note[:needed] if needed < 3 and isinstance(note, list | tuple) else note
    if not (
        isinstance(used, list | tuple)
        and needed <= len(used) <= len(ROW)
        and all(isinstance(value, int | float) and not isinstance(value, bool) for value in used)
    ):
        shape = "[midi, time]" if needed < 3 else "[midi, time, duration, velocity (optional)]"
        raise FlpError(f"A note row is {shape} in numbers, got {note!r}")
    return dict(zip(ROW, used, strict=False))


def _knob(note: dict, field: str, default: float, full: int) -> int:
    value = float(note.get(field, default))
    if not 0 <= value <= 1:
        raise FlpError(f"Note {field} must be 0 to 1, got {value}")
    return round(value * full)


def _whole(note: dict, field: str, default: int | None, low: int, high: int) -> int:
    value = note.get(field, default)
    if not isinstance(value, int) or not low <= value <= high:
        raise FlpError(f"Note {field} must be a whole number from {low} to {high}, got {value!r}")
    return value


def _check(project: FlpProject, pattern: int, channel: int) -> None:
    if not 1 <= pattern <= MAX_PATTERN:
        raise FlpError(f"Pattern must be from 1 to {MAX_PATTERN}, got {pattern}")
    if project.channel_type(channel) in (ev.TYPE_AUDIO, ev.TYPE_AUTOMATION):
        raise FlpError(f"Channel {channel} is an audio or automation clip and plays no notes")


def _find(project: FlpProject, pattern: int) -> int | None:
    """Event index of a pattern's notes."""
    current = None
    for k, (event_id, payload) in enumerate(project.events):
        if event_id == ev.PATTERN_NEW:
            current = number(payload)
        elif event_id == ev.NOTES and current == pattern:
            return k
    return None


def _records(project: FlpProject, pattern: int) -> list[bytearray]:
    k = _find(project, pattern)
    return [] if k is None else ev.split(project.events[k][1], SIZE)


def _place(project: FlpProject, pattern: int) -> int:
    """Where a pattern without notes gets them: in order of number, before the channels."""
    events = project.events
    channels = project.find(ev.CHANNEL_NEW) or 0
    for k in range(channels):
        event_id, payload = events[k]
        if event_id in (ev.REMOTE_LINK, ev.AUTOMATION_LINK):
            break
        if event_id == ev.PATTERN_NEW and number(payload) >= pattern:
            if number(payload) == pattern:
                return k + 1 + (events[k + 1][0] == ev.PATTERN_CONTROLS)
            break
    else:
        k = channels
    events.insert(k, (ev.PATTERN_NEW, struct.pack("<H", pattern)))
    return k + 1


def _store(project: FlpProject, pattern: int, records: list[bytes]) -> None:
    k = _find(project, pattern)
    if k is not None:
        del project.events[k]
    if records:
        k = _place(project, pattern) if k is None else k
        ordered = sorted(records, key=lambda record: number(record[:4]))
        project.events.insert(k, (ev.NOTES, b"".join(ordered)))


def read(project: FlpProject, pattern: int, channel: int) -> list[dict]:
    """Notes in beats. A duration of 0 is a step sequencer step."""
    _check(project, pattern, channel)
    out = []
    for record in _records(project, pattern):
        (
            position,
            flags,
            owner,
            length,
            key,
            group,
            pitch,
            unknown,
            release,
            color,
            pan,
            velocity,
            cutoff,
            resonance,
        ) = NOTE.unpack(record)
        if owner == channel:
            out.append(
                {
                    "midi": key,
                    "time": position / project.ppq,
                    "duration": length / project.ppq,
                    "velocity": round(velocity / 128, 4),
                    "pan": round(pan / 128, 4),
                    "release": round(release / 128, 4),
                    "cutoff": round(cutoff / 255, 4),
                    "resonance": round(resonance / 255, 4),
                    "pitch_cents": (pitch - 120) * 10,
                    "color": color,
                    "slide": bool(flags & SLIDE),
                    "group": group,
                    "byte_17": unknown,  # some notes of FL's demos have one, so it is kept
                }
            )
    return out


def _pack(project: FlpProject, note: dict, channel: int) -> bytes:
    if unknown := set(note) - FIELDS:
        raise FlpError(f"Unknown note field {sorted(unknown)}; there are {sorted(FIELDS)}")
    return NOTE.pack(
        project.ticks(float(note.get("time", 0)), "Note time"),
        0x4000 | (SLIDE if note.get("slide") else 0),
        channel,
        project.ticks(float(note["duration"]), "Note duration"),
        _whole(note, "midi", None, 0, 131),
        _whole(note, "group", 0, 0, 0xFFFF),
        round(_whole(note, "pitch_cents", 0, -1200, 1200) / 10) + 120,
        _whole(note, "byte_17", 0, 0, 255),
        _knob(note, "release", 0.5, 128),
        _whole(note, "color", 0, 0, 255),  # 0-15, the bits above are FL's own marks
        _knob(note, "pan", 0.5, 128),
        _knob(note, "velocity", 0.8, 128),
        _knob(note, "cutoff", 0.5, 255),
        _knob(note, "resonance", 0.5, 255),
    )


def write(
    project: FlpProject,
    pattern: int,
    channel: int,
    notes: list[dict | list],
    replace: bool = False,
    shared: dict | None = None,
) -> None:
    """Add notes to a channel in a pattern, or replace the ones it has there."""
    _check(project, pattern, channel)
    made = [_pack(project, {**(shared or {}), **as_note(note)}, channel) for note in notes]
    kept = _records(project, pattern)
    if replace:
        kept = [record for record in kept if number(record[6:8]) != channel]
    _store(project, pattern, kept + made)


def delete(project: FlpProject, pattern: int, channel: int, notes: list[dict | list]) -> int:
    """Delete the notes matching midi and time. Returns how many there were."""
    _check(project, pattern, channel)
    doomed = {
        (project.ticks(float(note["time"]), "Note time"), note["midi"])
        for note in (as_note(note, 2) for note in notes)
    }
    records = _records(project, pattern)
    kept = [
        record
        for record in records
        if number(record[6:8]) != channel
        or (number(record[:4]), number(record[12:14])) not in doomed
    ]
    if len(kept) != len(records):
        _store(project, pattern, kept)
    return len(records) - len(kept)


def pattern_beats(project: FlpProject, pattern: int) -> float:
    """Length FL gives a new clip: the set pattern length, else up to the last note or step."""
    for found, event_id, payload in project.pattern_events():
        if found == pattern and event_id == ev.PATTERN_LENGTH and number(payload):
            return number(payload) / project.ppq
    step = project.ppq // 4
    ends = (number(r[:4]) + max(number(r[8:12]), step) for r in _records(project, pattern))
    return project.whole_bars(max(ends, default=0) / project.ppq)


def _velocity(value: float) -> int | float:
    """The fewest decimals that are stored as the same 0-128."""
    two = short(value, 2)
    return two if round(two * 128) == round(value * 128) else short(value, 3)


def rows(notes: list[dict]) -> tuple[list, dict]:
    """The notes of read() as short as they can be written back, and what all of them share.

    A note is a row [midi, time, duration, velocity], without the velocity at its default, or a
    dict when it has a property that is neither at its default nor shared.
    """
    # Without the properties that are at their default
    notes = [{k: v for k, v in note.items() if DEFAULTS.get(k) != v} for note in notes]
    shared = {
        key: value
        for key, value in (notes[0].items() if notes else ())
        if key not in ROW and all(key in note and note[key] == value for note in notes)
    }
    out = []
    for note in notes:
        own = {key: value for key, value in note.items() if key not in shared}
        own |= {"time": short(own["time"]), "duration": short(own["duration"])}
        velocity = own["velocity"]
        own["velocity"] = _velocity(velocity)
        if set(own) != set(ROW):
            out.append(own)
        else:
            out.append([own[key] for key in ROW])
            if round(velocity * 128) == DEFAULT_VELOCITY:
                out[-1].pop()
    return out, shared
