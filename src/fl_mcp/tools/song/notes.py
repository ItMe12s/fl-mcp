"""Notes of any channel in any pattern."""

from bisect import bisect_left, bisect_right
from collections.abc import Callable
from typing import Literal

from fl_mcp.core import tool
from fl_mcp.flp import FlpProject
from fl_mcp.flp import events as ev
from fl_mcp.flp import notes as flp_notes
from fl_mcp.live.project import edit_open_project, read_open_project
from fl_mcp.music import harmony, midi_file

MOST_NOTES = 500  # in one answer


def _change(channel: int, pattern: int | None, change: Callable[[FlpProject, int], object]) -> dict:
    def run(project: FlpProject) -> dict:
        number = project.current_pattern if pattern is None else pattern
        change(project, number)
        return {
            "channel": channel,
            "pattern": number,
            "notes_now": len(flp_notes.read(project, number, channel)),
            "pattern_beats": flp_notes.pattern_beats(project, number),
        }

    return edit_open_project(run)


def _write(
    channel: int, pattern: int | None, notes: list, replace: bool, shared: dict | None = None
) -> dict:
    return _change(
        channel, pattern, lambda p, n: flp_notes.write(p, n, channel, notes, replace, shared)
    )


@tool(reads=True)
def fl_get_notes(
    channel: int,
    pattern: int | None = None,
    from_beat: float | None = None,
    to_beat: float | None = None,
) -> dict:
    """Read a channel's notes in a pattern. Fails while there are unsaved changes.

    Rows: [midi, beat, duration, velocity=0.8]. "all" is for every note. Duration 0: a step.

    Args:
        channel: Channel index.
        pattern: Pattern number (default: the current one).
        from_beat: Only notes from this beat on.
        to_beat: Only notes before this beat.
    """
    project = read_open_project()
    pattern = project.current_pattern if pattern is None else pattern
    notes = sorted(flp_notes.read(project, pattern, channel), key=lambda note: note["time"])
    ticks = [project.ticks(note["time"]) for note in notes]
    first = 0 if from_beat is None else bisect_left(ticks, project.ticks(from_beat, "from_beat"))
    end = len(notes) if to_beat is None else bisect_left(ticks, project.ticks(to_beat, "to_beat"))
    cut = end
    if end - first > MOST_NOTES:
        # Cut between two beats, so that reading on from there repeats and skips nothing
        cut = bisect_left(ticks, ticks[first + MOST_NOTES])
        if cut == first:  # more notes than that start together
            cut = bisect_right(ticks, ticks[first])
    shown, shared = flp_notes.rows(notes[first:cut])
    out = {
        "channel": channel,
        "pattern": pattern,
        "pattern_beats": flp_notes.pattern_beats(project, pattern),
        "notes": shown,
    }
    if shared:
        out["all"] = shared
    if len(shown) < len(notes):
        out["notes_total"] = len(notes)
    if cut < end:
        out["continue_from_beat"] = flp_notes.short(notes[cut]["time"])
    return out


@tool
def fl_write_notes(
    channel: int,
    notes: list[list | dict],
    pattern: int | None = None,
    replace: bool = False,
    all: dict | None = None,
) -> dict:
    """Write notes into a channel. Send all of a channel's notes at once. Reloads the project.

    Args:
        channel: Channel index.
        notes: Each [midi 0-131 (60 is middle C, FL's C5), beat, beats long, velocity 0-1
            (default 0.8)] or {"midi", "time", "duration"} plus any of "velocity", "pan",
            "release", "cutoff", "resonance" (0-1, default 0.5), "pitch_cents" (-1200 to 1200),
            "slide" (bends sounding notes to it), "color" (0-15).
        pattern: Pattern number, also a new one (default: the current one).
        replace: Remove the channel's notes and steps in this pattern first.
        all: Properties for every note.
    """
    if not notes and not replace:
        raise ValueError("No notes given")
    return _write(channel, pattern, notes, replace, all)


@tool(destroys=True)
def fl_delete_notes(channel: int, notes: list[list | dict], pattern: int | None = None) -> dict:
    """Delete single notes. Reloads the project.

    Args:
        channel: Channel index.
        notes: Each [midi, beat] or a note from fl_get_notes.
        pattern: Pattern number (default: the current one).
    """

    def change(project: FlpProject, number: int) -> None:
        if flp_notes.delete(project, number, channel, notes) == 0:
            raise ValueError("None of these notes exist")

    return _change(channel, pattern, change)


@tool
def fl_write_chords(
    channel: int,
    key: str,
    chords: list[int | str],
    scale: Literal[
        "major", "minor", "harmonic_minor", "dorian", "phrygian", "lydian", "mixolydian", "locrian"
    ] = "minor",
    octave: int = 4,
    beats: float = 4.0,
    start_beat: float = 0.0,
    velocity: float = 0.8,
    pattern: int | None = None,
    replace: bool = False,
) -> dict:
    """Write a chord progression into a channel. Reloads the project.

    Args:
        channel: Channel index.
        key: Root like "C", "F#" or "Bb".
        chords: Degrees of the scale: 1-7 or numerals like "i", "VI", "ii7", "V9".
        scale: It decides which chords are major or minor.
        octave: Octave of the key's root, 4 starts at middle C.
        beats: Length of each chord.
        start_beat: Where the first one starts.
        velocity: 0 to 1.
        pattern: Pattern number (default: the current one).
        replace: Remove the channel's notes in this pattern first.
    """
    notes = harmony.progression(key, scale, chords, octave, beats, start_beat, velocity)
    return _write(channel, pattern, notes, replace)


@tool
def fl_humanize(
    channel: int,
    velocity: float = 0.06,
    timing: float = 0.02,
    swing: float = 0.0,
    grid: float = 0.25,
    seed: int | None = None,
    pattern: int | None = None,
) -> dict:
    """Vary velocity and timing of a channel's notes, or add swing. Reloads the project.

    Args:
        channel: Channel index.
        velocity: Largest random velocity change, 0 to 1.
        timing: Largest random shift in beats.
        swing: 0 to 1: how late every second grid step comes, half a step at 1.
        grid: Swing grid in beats, 0.25 for sixteenths.
        seed: Repeat the same result.
        pattern: Pattern number (default: the current one).
    """

    def change(project: FlpProject, number: int) -> None:
        old = flp_notes.read(project, number, channel)
        if not old:
            raise ValueError(f"Channel {channel} has no notes in pattern {number}")
        new = harmony.humanize(old, velocity, timing, swing, grid, seed)
        flp_notes.write(project, number, channel, new, replace=True)

    return _change(channel, pattern, change)


@tool
def fl_import_midi(
    path: str,
    channels: dict[str, int] | None = None,
    pattern: int | None = None,
    replace: bool = False,
) -> dict:
    """Look into a MIDI file, or write its tracks into channels. Reloads the project.

    Args:
        path: The .mid file.
        channels: Track number in the file to channel index, as {"0": 3, "2": 5}. Omit to only
            list the tracks. Several tracks may go to one channel.
        pattern: Pattern number (default: the current one).
        replace: Remove the notes these channels have in the pattern first.
    """
    song = midi_file.read_midi(path)
    tracks = song["tracks"]
    if not channels:
        return {
            **song,
            "tracks": [
                {
                    "track": n,
                    "notes": len(t["notes"]),
                    **{k: v for k, v in t.items() if k != "notes"},
                }
                for n, t in enumerate(tracks)
            ],
        }
    joined: dict[int, list[dict]] = {}
    for number, channel in channels.items():
        if not 0 <= int(number) < len(tracks):
            raise ValueError(f"No track {number}, the file has {len(tracks)}")
        joined.setdefault(channel, []).extend(tracks[int(number)]["notes"])

    def run(project: FlpProject) -> dict:
        number = project.current_pattern if pattern is None else pattern
        for channel, notes in joined.items():
            flp_notes.write(project, number, channel, notes, replace)
        return {
            "pattern": number,
            "pattern_beats": flp_notes.pattern_beats(project, number),
            "notes_written": {channel: len(notes) for channel, notes in joined.items()},
            "tempo_in_file": song["tempo"],
        }

    return edit_open_project(run)


@tool(destroys=True)
def fl_export_midi(
    path: str,
    pattern: int | None = None,
    channels: list[int] | None = None,
    overwrite: bool = False,
) -> dict:
    """Write a pattern's notes to a MIDI file, one track per channel. For the whole song use
    fl_render with the format "mid". Fails while there are unsaved changes.

    Args:
        path: The .mid file.
        pattern: Pattern number (default: the current one).
        channels: Only these channels (default: all with notes).
        overwrite: Replace an existing file.
    """
    project = read_open_project()
    pattern = project.current_pattern if pattern is None else pattern
    tracks = []
    for index, channel in project.channels().items():
        playable = channel["type"] not in (ev.TYPE_AUDIO, ev.TYPE_AUTOMATION)
        if playable and (channels is None or index in channels):
            # A step has no length of its own
            notes = [
                {**n, "duration": n["duration"] or 0.25, "midi": min(n["midi"], 127)}
                for n in flp_notes.read(project, pattern, index)
            ]
            if notes:
                tracks.append({"name": channel["name"], "notes": notes})
    if not tracks:
        raise ValueError(f"Pattern {pattern} has no notes in these channels")
    signature = (project.value(ev.TIMESIG_NUM, 4), project.value(ev.TIMESIG_DEN, 4))
    file = midi_file.write_midi(path, tracks, project.tempo, signature, overwrite=overwrite)
    return {"path": str(file), "pattern": pattern, "tracks": [t["name"] for t in tracks]}
