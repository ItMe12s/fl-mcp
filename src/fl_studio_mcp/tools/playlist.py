"""Playlist tracks, time markers and the time selection."""

from __future__ import annotations

from ..core import tool
from ..link import command, wait_for


@tool
def fl_get_playlist() -> dict:
    """Time markers in order (FL does not tell their positions), the track count, and the tracks
    that were named, colored, muted or soloed. If unlisted_muted is true, the others are muted.
    The clips are in fl_get_clips."""
    return {**command("playlist.tracks"), "markers": command("playlist.markers")}


@tool
def fl_set_playlist_track(
    track: int,
    name: str | None = None,
    color: str | None = None,
    mute: bool | None = None,
    solo: bool | None = None,
) -> dict:
    """Change a playlist track. Returns its state now.

    Args:
        track: Track number from 1.
        name: "" restores the default name.
        color: "#RRGGBB".
        mute: Mute it.
        solo: Solo it.
    """
    changes = {"name": name, "color": color, "mute": mute, "solo": solo}
    if all(value is None for value in changes.values()):
        raise ValueError("Nothing to set")
    command("playlist.set", track=track, **changes)
    expected = {**changes, "name": name or None, "color": color and color.lower()}
    return wait_for(
        lambda: command("playlist.tracks", track=track),
        lambda info: all(info[k] == v for k, v in expected.items() if v is not None),
    )


def _marker_names() -> list[str]:
    return [marker["name"] for marker in command("playlist.markers")]


@tool
def fl_add_markers(markers: list[dict]) -> dict:
    """Add time markers, for song sections or video cues.

    Args:
        markers: {"name": text, "beat": n} or {"name": text, "seconds": s} each, from the song
            start. seconds are turned into beats at the project's current tempo.
    """
    tempo = command("transport.state")["tempo"]
    cues = []
    for marker in markers:
        name = str(marker["name"])
        if not name or ("beat" in marker) == ("seconds" in marker):
            raise ValueError("Each marker needs a name and either beat or seconds")
        beat = marker["beat"] if "beat" in marker else marker["seconds"] * tempo / 60
        if beat < 0:
            raise ValueError("A marker cannot be before the song start")
        cues.append({"name": name, "beat": beat, "seconds": round(beat * 60 / tempo, 3)})
    if not cues:
        raise ValueError("No markers given")
    if len({round(cue["beat"], 2) for cue in cues}) < len(cues):
        raise ValueError("Two markers are at the same position")

    for done, cue in enumerate(cues):
        before = _marker_names()
        command("playlist.add_marker", name=cue["name"], beat=cue["beat"])
        after = wait_for(_marker_names, lambda names, old=before: names != old)
        if len(after) < len(before):
            # FL removed the marker that was already there: put it back
            kept = next((b for b, a in zip(before, after, strict=False) if a != b), before[-1])
            command("playlist.add_marker", name=kept, beat=cue["beat"])
            raise ValueError(
                f"Beat {cue['beat']:g} already has the marker '{kept}', which was kept. "
                f"Added {done} of {len(cues)} markers before it"
            )
        if after == before:
            raise RuntimeError(f"FL did not add the marker '{cue['name']}'. Added {done} before it")
    return {"added": cues, "markers": _marker_names()}


def _move(**params) -> dict:
    command("transport.set", **params)
    beat, control = params.get("position_beats"), params.get("control")
    return wait_for(
        lambda: command("transport.state"),
        lambda s: (
            (control is None or s["playing"] == (control == "play"))
            and (beat is None or s["playing"] or abs(s["position_beats"] - beat) < 0.05)
        ),
    )


@tool
def fl_go_to_marker(name_or_index: int | str) -> dict:
    """Move the playhead to a time marker, in song mode.

    Args:
        name_or_index: Marker name, or its index in fl_get_playlist.
    """
    names = _marker_names()
    if isinstance(name_or_index, int):
        index = name_or_index if 0 <= name_or_index < len(names) else None
    else:
        wanted = name_or_index.casefold()
        matches = [i for i, name in enumerate(names) if name == name_or_index]
        matches += [i for i, name in enumerate(names) if name.casefold() == wanted]
        index = next(iter(matches), None)
    if index is None:
        raise ValueError(f"No marker {name_or_index!r}. Markers: {names}")

    playing = command("transport.state")["playing"]
    command("transport.set", mode="song")
    wait_for(lambda: command("transport.state"), lambda s: s["mode"] == "song")
    # FL only jumps to the next marker and tells no positions: walk them all from the start
    state = _move(control="pause" if playing else None, position_beats=0)
    seen = []
    for _ in names:
        here = state["position_beats"]
        command("playlist.next_marker")
        state = wait_for(
            lambda: command("transport.state"),
            lambda s, here=here: s["position_beats"] != here,
            timeout=0.3,
        )
        seen.append(state["position_beats"])
    positions = sorted(set(seen))
    if len(positions) < len(names):  # a marker at the start is not jumped to from the start
        positions = sorted({0, *positions})
    if len(positions) != len(names):
        raise RuntimeError(f"Found {len(positions)} positions for {len(names)} markers")
    state = _move(control="play" if playing else None, position_beats=positions[index])
    return {
        "marker": names[index],
        "index": index,
        "position_beats": state["position_beats"],
        "position_seconds": state["position_seconds"],
    }


@tool
def fl_select_time(start_beat: float | None = None, end_beat: float | None = None) -> dict:
    """Select a time range in the playlist, which song mode loops. No arguments clears it.
    Focuses the playlist.

    Args:
        start_beat: First beat of the range.
        end_beat: End of the range, after start_beat.
    """
    if (start_beat is None) != (end_beat is None):
        raise ValueError("Give start_beat and end_beat, or neither")
    if start_beat is not None and not 0 <= start_beat < end_beat:
        raise ValueError("start_beat must be 0 or more and end_beat after it")
    command("session.show_window", window="playlist")
    command("playlist.select", start_beat=start_beat, end_beat=end_beat)

    def done(selected: dict) -> bool:
        got = selected["start_beat"], selected["end_beat"]
        if start_beat is None:
            return got == (None, None)
        return got[0] is not None and abs(got[0] - start_beat) + abs(got[1] - end_beat) < 0.05

    return wait_for(lambda: command("playlist.selection"), done)
