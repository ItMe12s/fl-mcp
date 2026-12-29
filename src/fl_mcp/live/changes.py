"""What is different in the project since the last look.

A snapshot has what FL tells live and what only the project file holds. The file is read as it
is, never saved, so with unsaved changes it is older than what the composer sees.
"""

from __future__ import annotations

import struct
from collections import Counter
from collections.abc import Callable
from difflib import SequenceMatcher
from pathlib import Path

from fl_mcp.flp import FlpProject, automation, markers, playlist
from fl_mcp.flp import events as ev
from fl_mcp.flp import notes as flp_notes
from fl_mcp.live import app, project
from fl_mcp.live.link import command

NOTES_SHOWN = 16
CLIPS_SHOWN = 32
SNAPSHOT_TIMEOUT = 10.0  # FL reads every channel and track for it
# What the overview leaves out when a channel has it, so that missing means this
CHANNEL_DEFAULTS = {"mute": False, "solo": False, "pitch_cents": 0}

_last: dict | None = None


def since_last_look() -> dict:
    """Compare the project with the snapshot of the last call, and remember this one."""
    global _last
    live = command("overview.snapshot", timeout=SNAPSHOT_TIMEOUT)
    name = project.title_name()
    path, file, state = _read_file(name)
    last = _last
    other = (
        last is None
        or last["project"] != name
        or (path is not None and last["path"] is not None and path != last["path"])
    )
    if other:
        _last = {"project": name, "path": path, "live": live, "file": file}
        return {"first_look": True, "project": name, "notes_and_clips": state}
    found = diff_live(last["live"], live)
    if file and last["file"]:
        found |= diff_files(last["file"], file)
    elif file:
        state = "not compared: first read of the file"
    # An older file part stays until a new one can be read, so nothing gets lost in between
    _last = {
        "project": name,
        "path": path or last["path"],
        "live": live,
        "file": file or last["file"],
    }
    return {"project": name, "changed": bool(found), **found, "notes_and_clips": state}


def _read_file(name: str | None) -> tuple[Path | None, dict | None, str]:
    """The project's file, its part of a snapshot, and how that relates to what FL holds."""
    if name is None:
        return None, None, "left out: the project was never saved"
    try:
        paths = project.candidates(name)
    except RuntimeError:
        return None, None, "left out: the project's file was not found"
    if len(paths) > 1:  # only saving would tell them apart
        return None, None, "left out: several files have this name"
    state = "as last saved" if app.has_unsaved_changes() else "current"
    if not (name.lower().endswith(".flp") or project.is_confirmed(paths[0])):
        state += f", if {paths[0]} is the open file"  # another version can have its title
    try:
        part = file_part(FlpProject.load(paths[0]))
    except (OSError, ValueError, struct.error):
        return paths[0], None, "left out: the file cannot be read"
    return paths[0], part, state


def file_part(flp: FlpProject) -> dict:
    """Notes per pattern and channel, clips of all arrangements and automation points.

    All exact, to compare; answers are shortened only when they are made.
    """
    known = flp.channels()
    used = sorted(
        {
            (pattern, int.from_bytes(record[6:8], "little"))
            for pattern, event_id, payload in flp.pattern_events()
            if event_id == ev.NOTES
            for record in ev.split(payload, flp_notes.SIZE)
        }
    )
    silent = (ev.TYPE_AUDIO, ev.TYPE_AUTOMATION)
    clips = {}
    for arrangement in flp.arrangement_blocks():
        for clip in playlist.read(flp, arrangement):
            if not clip["mute"]:
                del clip["mute"]
            if arrangement:
                clip["arrangement"] = arrangement
            clips[arrangement, clip["clip"]] = clip
    return {
        "channels": [{"index": index, **found} for index, found in known.items()],
        "patterns": flp.patterns(),
        "markers": markers.read(flp),
        "notes": {
            (pattern, channel): flp_notes.read(flp, pattern, channel)
            for pattern, channel in used
            if channel in known and known[channel]["type"] not in silent
        },
        "clips": clips,
        "automation": {
            index: automation.points(flp, index)
            for index, found in known.items()
            if found["type"] == ev.TYPE_AUTOMATION
        },
    }


def _align(before: list, after: list, key: Callable) -> tuple[list, list, list]:
    """(pairs, removed, added). Items match by position, also across deleted and inserted
    ones, which shift everything behind them."""
    matcher = SequenceMatcher(
        None, [key(i) for i in before], [key(i) for i in after], autojunk=False
    )
    pairs, removed, added = [], [], []
    for operation, a, b, c, d in matcher.get_opcodes():
        # "replace" of as many items is a rename
        count = min(b - a, d - c) if operation in ("equal", "replace") else 0
        pairs += zip(before[a : a + count], after[c : c + count], strict=True)
        removed += before[a + count : b]
        added += after[c + count : d]
    return pairs, removed, added


def _fields(old: dict, new: dict, skip: tuple = ()) -> dict:
    return {
        key: [old[key], new[key]]
        for key in new
        if key in old and key not in skip and old[key] != new[key]
    }


def _area(**lists: list) -> dict:
    return {name: items for name, items in lists.items() if items}


def _numbered(before: list[dict], after: list[dict], key: str) -> dict:
    """Items that keep their number."""
    old = {item[key]: item for item in before}
    new = {item[key]: item for item in after}
    return _area(
        added=[_edited(item) for n, item in new.items() if n not in old],
        removed=[_edited(item) for n, item in old.items() if n not in new],
        changed=[
            {key: n, "name": item["name"], **fields}
            for n, item in new.items()
            if n in old and (fields := _fields(old[n], item, (key, "current")))
        ],
    )


def _edited(item: dict) -> dict:
    """An item without what is no edit."""
    return {key: value for key, value in item.items() if key not in ("current", "selected")}


def _tracks(
    before: list[dict], after: list[dict], old_default: Callable, new_default: Callable
) -> dict:
    """Tracks of which only the touched ones are listed: the others are as `default` says."""
    old = {item["track"]: item for item in before}
    new = {item["track"]: item for item in after}
    changed = []
    for track in sorted(old.keys() | new.keys()):
        was = old.get(track) or old_default(track)
        now = new.get(track) or new_default(track)
        # volume_db says the same as volume, channels the same as the channels' mixer_track
        if fields := _fields(was, now, ("track", "volume_db", "channels")):
            changed.append({"track": track, "name": now["name"], **fields})
    return _area(changed=changed)


def _mixer_default(track: int) -> dict:
    return {
        "name": f"Insert {track}",
        "volume": 0.8,
        "pan": 0.0,
        "mute": False,
        "solo": False,
        "effects": [],
    }


def _playlist_default(area: dict) -> Callable:
    return lambda track: {
        "name": f"Track {track}",
        "color": area["color"],
        "mute": area["unlisted_muted"],
        "solo": False,
    }


def _channels(before: list[dict], after: list[dict]) -> dict:
    pairs, removed, added = _align(before, after, lambda c: (c["name"], c["plugin"]))
    changed, moved = [], []
    for old, new in pairs:
        if old["index"] != new["index"]:
            moved.append({"name": new["name"], "index": [old["index"], new["index"]]})
        fields = _fields(CHANNEL_DEFAULTS | old, CHANNEL_DEFAULTS | new, ("index", "selected"))
        if fields:
            changed.append({"index": new["index"], "name": new["name"], **fields})
    return _area(
        added=[_edited(c) for c in added],
        removed=[_edited(c) for c in removed],
        changed=changed,
        moved=moved,
    )


def _markers(before: list[dict], after: list[dict]) -> dict:
    pairs, removed, added = _align(before, after, lambda m: m["name"])
    changed = [
        {"index": new["index"], "name": [old["name"], new["name"]]}
        for old, new in pairs
        if old["name"] != new["name"]
    ]
    return _area(added=added, removed=removed, changed=changed)


def _marker_places(before: list[dict], after: list[dict]) -> dict:
    """The markers again, with their positions and time signatures, which FL does not tell."""
    pairs, removed, added = _align(before, after, lambda m: m["name"])
    changed = [
        {"marker": new["marker"], "name": new["name"], **fields}
        for old, new in pairs
        if (fields := _fields(old, new, ("marker",)))
    ]
    return _area(added=added, removed=removed, changed=changed)


def diff_live(before: dict, after: dict) -> dict:
    """The areas of FL's overview that differ."""
    old_tracks, new_tracks = before["playlist"], after["playlist"]
    tempo = {
        key: [before["transport"][key], after["transport"][key]]
        for key in ("tempo", "beats_per_bar")
        if before["transport"][key] != after["transport"][key]
    }
    return _area(
        transport=tempo,
        channels=_channels(before["channels"], after["channels"]),
        patterns=_numbered(before["patterns"], after["patterns"], "index"),
        playlist=_tracks(
            old_tracks["tracks"],
            new_tracks["tracks"],
            _playlist_default(old_tracks),
            _playlist_default(new_tracks),
        ),
        markers=_markers(before["markers"], after["markers"]),
        mixer=_tracks(before["mixer"], after["mixer"], _mixer_default, _mixer_default),
    )


def diff_files(before: dict, after: dict) -> dict:
    """The differences of notes, clips and automation points."""
    pairs, gone, _ = _align(
        before["channels"], after["channels"], lambda c: (c["name"], c["type"], c["sample"])
    )
    # Old channel numbers as they are now. A deleted channel gets one that nothing else has
    now = {old["index"]: new["index"] for old, new in pairs}
    now |= {old["index"]: -1 - old["index"] for old in gone}
    names = {c["index"]: c["name"] for c in after["channels"]}
    names |= {-1 - c["index"]: c["name"] for c in gone}

    def channel(number: int) -> dict:
        return {"channel": number if number >= 0 else -1 - number, "name": names[number]}

    return _area(
        markers=_marker_places(before["markers"], after["markers"]),
        notes=_notes(before, after, now, channel),
        clips=_clips(before["clips"], after["clips"], now),
        automation=_automation(before["automation"], after["automation"], now, channel),
    )


def _notes(before: dict, after: dict, now: dict, channel: Callable) -> list[dict]:
    old = {(pattern, now[c]): notes for (pattern, c), notes in before["notes"].items()}
    new = after["notes"]
    out = []
    for pattern, number in sorted(old.keys() | new.keys()):
        had = Counter(tuple(n.items()) for n in old.get((pattern, number), []))
        has = Counter(tuple(n.items()) for n in new.get((pattern, number), []))
        added = [dict(n) for n in (has - had).elements()]
        removed = [dict(n) for n in (had - has).elements()]
        if not added and not removed:
            continue
        entry = {
            "pattern": pattern,
            **channel(number),
            "added": len(added),
            "removed": len(removed),
        }
        shown, shared = flp_notes.rows(added[:NOTES_SHOWN] + removed[:NOTES_SHOWN])
        cut = len(added[:NOTES_SHOWN])
        entry |= _area(all=shared, added_notes=shown[:cut], removed_notes=shown[cut:])
        out.append(entry)
    return out


def _clips(before: dict, after: dict, now: dict) -> dict:
    """A clip is known by its place, so a moved one is removed and added."""
    old = {
        key: clip | ({"channel": now[clip["channel"]]} if "channel" in clip else {})
        for key, clip in before.items()
    }
    added = [clip for key, clip in after.items() if key not in old]
    removed = [clip for key, clip in before.items() if key not in after]
    changed = []
    for key, clip in after.items():
        if key not in old:
            continue
        was = {"mute": False, "offset_beats": 0} | old[key]
        new = {"mute": False, "offset_beats": 0} | clip
        if fields := _fields(was, new, ("clip", "name")):  # a rename is the pattern's or channel's
            for key in ("length_beats", "offset_beats"):
                if key in fields:
                    fields[key] = [flp_notes.short(value) for value in fields[key]]
            changed.append({"clip": clip["clip"], "name": clip["name"], **fields})
    out = _area(
        added=playlist.grouped(added[:CLIPS_SHOWN]),
        removed=playlist.grouped(removed[:CLIPS_SHOWN]),
        changed=changed[:CLIPS_SHOWN],
    )
    for name, items in (("added", added), ("removed", removed), ("changed", changed)):
        if len(items) > CLIPS_SHOWN:
            out[f"more_{name}"] = len(items) - CLIPS_SHOWN
    return out


def _automation(before: dict, after: dict, now: dict, channel: Callable) -> dict:
    old = {now[number]: points for number, points in before.items()}

    def shown(points: list[dict]) -> list[list]:
        return playlist.point_rows(points[:NOTES_SHOWN])

    return _area(
        added=[{**channel(n), "points": shown(p)} for n, p in after.items() if n not in old],
        removed=[channel(n) for n in old if n not in after],
        changed=[
            {**channel(n), "points": [shown(old[n]), shown(p)]}
            for n, p in after.items()
            if n in old and old[n] != p
        ],
    )
