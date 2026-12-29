"""Playlist tracks, time markers and the time selection."""

from __future__ import annotations

from typing import NotRequired, TypedDict

from fl_mcp.core import brief, strict, tool
from fl_mcp.flp import FlpProject, markers, playlist
from fl_mcp.flp import channels as flp_channels
from fl_mcp.live.link import command, wait_for
from fl_mcp.live.project import edit_open_project


@strict
class MarkerEdit(TypedDict):
    marker: int
    name: NotRequired[str]
    beat: NotRequired[float]
    numerator: NotRequired[int]
    denominator: NotRequired[int]
    delete: NotRequired[bool]


@strict
class TimeSignature(TypedDict):
    beat: float
    numerator: int
    denominator: int


def listed(track: dict) -> dict:
    return brief(track, {"mute": False, "solo": False})


@tool(reads=True)
def fl_get_playlist() -> dict:
    """Time markers in order (FL does not tell their positions), the track count, and the tracks
    that were named, colored, muted or soloed. If unlisted_muted is true, the others are muted.
    The clips, and the markers' positions, are in fl_get_clips."""
    found = command("playlist.all")
    return {**found, "tracks": [listed(track) for track in found["tracks"]]}


@tool
def fl_set_playlist_track(
    track: int,
    name: str | None = None,
    color: str | None = None,
    mute: bool | None = None,
    solo: bool | None = None,
) -> dict:
    """Change a playlist track. Returns what was set.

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
    info = wait_for(
        lambda: command("playlist.tracks", track=track),
        lambda info: all(info[k] == v for k, v in expected.items() if v is not None),
    )
    asked = {key: info[key] for key, value in changes.items() if value is not None}
    return {"track": track, "name": info["name"], **asked}


@tool(destroys=True)
def fl_edit_markers(
    edits: list[MarkerEdit] | None = None,
    time_signatures: list[TimeSignature] | None = None,
    arrangement: int | None = None,
) -> dict:
    """Rename, move or delete time markers, and add or change time signatures. Reloads the
    project.

    Args:
        edits: Each has marker (number from fl_get_clips) and any of name, beat, delete, and
            for a time signature change numerator and denominator.
        time_signatures: New changes, each {"beat", "numerator" 1-16, "denominator" 2, 4, 8 or
            16}. Put them on a bar line.
        arrangement: Arrangement index (default: the current one).
    """
    if not (edits or time_signatures):
        raise ValueError("Nothing to change")

    def change(project: FlpProject) -> dict:
        markers.edit(project, edits or [], time_signatures or [], arrangement)
        found = markers.read(project, arrangement)
        # Moving, deleting and adding can renumber the markers: then all of them
        if not time_signatures and not any("beat" in e or e.get("delete") for e in edits):
            changed = {edit["marker"] for edit in edits}
            found = [marker for marker in found if marker["marker"] in changed]
        return {"markers": found}

    return edit_open_project(change)


@tool
def fl_set_group(
    name: str | None = None,
    channels: list[int] | None = None,
    new_name: str | None = None,
    delete: bool = False,
    tracks: list[int] | None = None,
    grouped: bool = True,
    arrangement: int | None = None,
) -> dict:
    """Group channels in the channel rack, or group playlist tracks. Reloads the project.

    For the rack give name and one of channels, new_name or delete. For the playlist give
    tracks.

    Args:
        name: Channel group. It is made if channels are put into a new one.
        channels: Channel indexes to move into the group.
        new_name: Rename the group.
        delete: Remove the group; its channels go to "Unsorted".
        tracks: Playlist tracks (2-500), each grouped with the track right above it: [3, 4, 5]
            puts three tracks under track 2.
        grouped: False takes the tracks out of their group.
        arrangement: Arrangement of the tracks (default: the current one).
    """
    actions = sum((bool(channels), new_name is not None, delete))
    if tracks:
        if name is not None or actions:
            raise ValueError("Give either tracks or a channel group, not both")
    elif not name or actions != 1:
        raise ValueError("Give name and one of channels, new_name or delete, or tracks")

    def change(project: FlpProject) -> dict:
        if tracks:
            playlist.group_tracks(project, tracks, grouped, arrangement)
            return {"grouped_tracks": playlist.grouped_tracks(project, arrangement)}
        if channels:
            flp_channels.move_to_group(project, channels, name)
            group = name
        elif delete:
            flp_channels.delete_group(project, name)
            group = "Unsorted"  # where its channels went
        else:
            flp_channels.rename_group(project, name, new_name)
            group = new_name
        found = flp_channels.groups(project)
        return {"channel_groups": {group: found.get(group, [])}}

    return edit_open_project(change)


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

    after = _marker_names()
    for done, cue in enumerate(cues):
        before = after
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
    return {"added": cues, "markers": after}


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
