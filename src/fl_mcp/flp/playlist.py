"""Clips on the playlist, and whole arrangements."""

import math
import struct
from collections import defaultdict
from collections.abc import Callable
from functools import cache, partial

from fl_mcp.flp import automation, channels, notes
from fl_mcp.flp import events as ev
from fl_mcp.flp.events import FlpError, number
from fl_mcp.flp.project import FlpProject

MAX_TRACK = 500
MUTED = 0x2000
FLAGS = 0x40
COLOR = 0x80806440
UNTRIMMED = 0xFFFFFFFF
# position, marker, item, length, reversed track, group, 120, flags, color, start, end
CLIP = struct.Struct("<IHHIHHHHIII")
KINDS = {ev.TYPE_AUDIO: "audio", ev.TYPE_AUTOMATION: "automation"}


def _known_size(version: ev.Version) -> int | None:
    """Clip record size the given FL version is known to write."""
    if (10,) <= version < (20, 99):
        return 32
    if (20, 99) <= version < (24, 2):
        return 60
    if (24, 2, 99) <= version < (26,):
        return 80
    return 88 if version[:1] == (26,) else None


def record_size(project: FlpProject) -> int:
    """The version's size, confirmed against existing clips; else what the clips prove."""
    lists = [data for event_id, data in project.events if event_id == ev.PLAYLIST and data]

    def fits(size: int) -> bool:
        return all(
            not len(data) % size
            and all(data[at + 4 : at + 6] == b"\x00\x50" for at in range(0, len(data), size))
            for data in lists
        )

    known = _known_size(project.version)
    if known and fits(known):
        return known
    # A later FL may lengthen the record; the smallest size that fits every clip is it
    for size in range(60, 257, 4) if lists else ():
        if fits(size):
            return size
    raise FlpError(f"Clips of FL Studio {project.version} are not known")


def _editable_size(project: FlpProject) -> int:
    size = record_size(project)
    if size < 60:
        raise FlpError("Editing clips needs a project saved by FL Studio 21 or later")
    return size


def _build(size: int, item: int, position: int, length: int, track: int, muted: bool) -> bytearray:
    is_pattern = item > ev.PATTERN_ITEM
    # FL writes "untrimmed" as all ones for pattern clips and as -1.0 for channel clips
    untrimmed = UNTRIMMED if is_pattern else number(struct.pack("<f", -1.0))
    clip = bytearray(
        CLIP.pack(
            position,
            ev.PATTERN_ITEM,
            item,
            length,
            MAX_TRACK - track,
            0,
            120,
            FLAGS | (MUTED if muted else 0),
            COLOR,
            untrimmed,
            untrimmed,
        )
    )
    clip += struct.pack("<I16xfI", 0, 0.0 if is_pattern else 1.0, 0)
    if size >= 80:
        clip += struct.pack("<4xd8x", 1.0)
    if size >= 88:
        struct.pack_into("<I", clip, 76, UNTRIMMED)
        clip += bytes(8)
    return clip


def _index(project: FlpProject, arrangement: int) -> int:
    """Event index of an arrangement's clips, creating an empty list if FL wrote none."""
    start, end = project.arrangement_blocks()[arrangement]
    k = project.find(ev.PLAYLIST, start, end)
    if k is None:
        k = project.find(ev.PLAYLIST_TRACK, start, end)
        k = end if k is None else k
        project.events.insert(k, (ev.PLAYLIST, b""))
    return k


def _read(project: FlpProject, arrangement: int) -> list[bytearray]:
    data = project.events[_index(project, arrangement)][1]
    return ev.split(data, record_size(project)) if data else []


def _store(project: FlpProject, arrangement: int, clips: list[bytearray]) -> None:
    ordered = sorted(clips, key=lambda clip: number(clip[:4]))
    project.events[_index(project, arrangement)] = (ev.PLAYLIST, b"".join(ordered))


def _name(taken: dict, track: int, start: float) -> str:
    """FL renumbers its own clip ids on every save, so clips are called "track@beat"."""
    base = name = f"{track}@{round(start, 4):.12g}"
    copy = 2
    while name in taken:
        name = f"{base}#{copy}"
        copy += 1
    return name


def _named(project: FlpProject, arrangement: int) -> dict[str, bytearray]:
    max_track = MAX_TRACK if project.version >= (12, 9, 1) else 199
    named: dict[str, bytearray] = {}
    for clip in _read(project, arrangement):
        track = max_track - number(clip[12:14])
        named[_name(named, track, number(clip[:4]) / project.ppq)] = clip
    return named


def read(project: FlpProject, arrangement: int | None = None) -> list[dict]:
    known = project.channels()
    patterns = project.patterns()
    out = []
    for name, clip in _named(project, project.arrangement(arrangement)).items():
        position, _, item, length, _, _, _, flags, _, _, _ = CLIP.unpack_from(clip)
        entry = {
            "clip": name,
            "track": int(name.split("@")[0]),
            "start_beat": position / project.ppq,
            "length_beats": length / project.ppq,
            "mute": bool(flags & MUTED),
        }
        if item > ev.PATTERN_ITEM:
            pattern = item - ev.PATTERN_ITEM
            entry |= {"kind": "pattern", "pattern": pattern}
            entry["name"] = patterns.get(pattern, f"Pattern {pattern}")
        else:
            channel = known.get(item, {"type": ev.TYPE_AUDIO, "name": f"Channel {item}"})
            entry |= {"kind": KINDS.get(channel["type"], "audio"), "channel": item}
            entry["name"] = channel["name"]
        offset = _offset(clip, _trim_unit(project, item, known))
        if offset is not None:
            entry["offset_beats"] = round(offset, 4)
        out.append(entry)
    return out


def grouped(clips: list[dict]) -> list[dict]:
    """Clips of read() by what they play, so that a name is said once. A clip's own name holds
    its track and start; its value is its length, or what else it has besides."""
    groups: dict[tuple, dict] = {}
    for clip in clips:
        source = "pattern" if clip["kind"] == "pattern" else "channel"
        head = {key: clip[key] for key in ("arrangement", source) if key in clip}
        if source == "channel":
            head["kind"] = clip["kind"]
        head["name"] = clip["name"]
        group = groups.setdefault(tuple(head.items()), head | {"clips": {}})
        length = notes.short(clip["length_beats"])
        extra = {}
        if clip.get("offset_beats"):
            extra["offset_beats"] = notes.short(clip["offset_beats"])
        if clip.get("mute"):
            extra["mute"] = True
        group["clips"][clip["clip"]] = {"length_beats": length, **extra} if extra else length
    return list(groups.values())


def _single(value: float) -> int | float:
    """The fewest decimals that give the same 32 bit float, which tension is stored as."""
    stored = struct.pack("<f", value)
    return next(
        (
            notes.short(value, d)
            for d in range(1, 10)
            if struct.pack("<f", round(value, d)) == stored
        ),
        value,
    )


def point_rows(points: list[dict]) -> list[list]:
    """Automation points as [beat, value], then tension and shape if they say something."""
    out = []
    for point in points:
        # Beats without the noise of adding up distances, values without that of 32 bit floats
        row = [notes.short(point["beat"], 9), notes.short(point["value"], 7)]
        if point["tension"] or "shape" in point:
            row.append(_single(point["tension"]))
        if "shape" in point:
            row.append(point["shape"])
        out.append(row)
    return out


def as_point(point: dict | list) -> dict:
    """A point given as a row or as a dict, as a dict."""
    if isinstance(point, dict):
        return point
    if not (
        isinstance(point, list | tuple)
        and 2 <= len(point) <= 4
        and all(isinstance(value, int | float) for value in point)
    ):
        raise FlpError(f"A point row is [beat, value, tension, shape] in numbers, got {point!r}")
    return dict(zip(("beat", "value", "tension", "shape"), point, strict=False))


def _track(track: int) -> int:
    if not isinstance(track, int) or not 1 <= track <= MAX_TRACK:
        raise FlpError(f"Track must be a whole number from 1 to {MAX_TRACK}, got {track!r}")
    return track


def _resolve(
    project: FlpProject,
    spec: dict,
    known: dict[int, dict],
    patterns: dict[int, str],
    beats: Callable[[int], float],
) -> tuple[int, float]:
    """Playlist item and default length in beats of one new clip. `known` are the channels,
    where an audio channel made here is added; `beats` gives a pattern's length."""
    sources = [key for key in ("pattern", "channel", "audio_file") if spec.get(key) is not None]
    if len(sources) != 1:
        raise FlpError("Each clip needs exactly one of pattern, channel or audio_file")
    source, value = sources[0], spec[sources[0]]
    if source == "pattern":
        if value not in patterns:
            raise FlpError(f"Pattern {value} does not exist; there are {[*patterns]}")
        return ev.PATTERN_ITEM + value, beats(value)
    if source == "audio_file":
        channel = channels.audio_clip(project, value)
        known.setdefault(channel, {"type": ev.TYPE_AUDIO})
        return channel, spec["seconds"] * project.tempo / 60
    kind = known.get(value, {}).get("type")
    if kind == ev.TYPE_AUTOMATION:
        return value, project.whole_bars(automation.points(project, value)[-1]["beat"])
    if kind != ev.TYPE_AUDIO:
        raise FlpError(f"Channel {value} is not an audio or automation clip channel")
    if spec.get("length_beats") is None:
        raise FlpError("A clip of an existing audio channel needs length_beats")
    return value, math.inf


def add(project: FlpProject, specs: list[dict], arrangement: int | None = None) -> list[str]:
    """Add clips and return their names. One of an audio_file also says its seconds."""
    size = _editable_size(project)
    arrangement = project.arrangement(arrangement)
    # Bytes past the known layout are copied from a clip FL wrote
    existing = (clip for i in project.arrangement_blocks() for clip in _read(project, i))
    extra = next(existing, b"")[88:]
    known = project.channels()
    patterns = project.patterns()
    beats = cache(partial(notes.pattern_beats, project))
    made = []
    for spec in specs:
        track = _track(spec["track"])
        start, offset = spec["start_beat"], spec.get("offset_beats") or 0
        project.ticks(start, "Start")
        project.ticks(offset, "Offset")
        item, full = _resolve(project, spec, known, patterns, beats)
        if offset >= full:
            raise FlpError(f"offset_beats must be below the length of {full:g} beats")
        length = full - offset if spec.get("length_beats") is None else spec["length_beats"]
        project.ticks(length, "Length", 1)
        # FL cuts a clip to its pattern's length, so a longer one becomes several
        repeats = item > ev.PATTERN_ITEM
        end = start + length
        while project.ticks(end - start) > 0:
            part = min(full - offset, end - start) if repeats else length
            clip = _build(
                size,
                item,
                project.ticks(start),
                project.ticks(part, "Length", 1),
                track,
                spec.get("mute", False),
            )
            clip += extra
            # FL gives an untrimmed pattern or audio clip its source's whole length on loading.
            # That of an existing audio channel is not known (inf), so its clips are all trimmed
            cut = not _is_automation(item, known) and abs(full - part) * project.ppq >= 0.5
            if offset or cut:
                _trim(project, clip, offset, known)
            made.append(clip)
            start, offset = start + part, 0
    _store(project, arrangement, _read(project, arrangement) + made)
    return _names_of(project, arrangement, made)


def _names_of(project: FlpProject, arrangement: int, clips: list[bytearray]) -> list[str]:
    """The name of each of these clips as stored now; equal clips get one name each."""
    names = defaultdict(list)
    for name, clip in _named(project, arrangement).items():
        names[bytes(clip)].append(name)
    left = {clip: iter(found) for clip, found in names.items()}
    return [next(left[bytes(clip)]) for clip in clips]


def _is_automation(item: int, known: dict[int, dict]) -> bool:
    return known.get(item, {}).get("type") == ev.TYPE_AUTOMATION


def _trim_unit(project: FlpProject, item: int, known: dict[int, dict]) -> float:
    """What a clip's start and end count per beat: ticks, for audio milliseconds, else beats."""
    if item > ev.PATTERN_ITEM:
        return project.ppq
    return 1 if _is_automation(item, known) else 60000 / project.tempo


def _trim(project: FlpProject, clip: bytearray, offset: float, known: dict[int, dict]) -> None:
    """Make the clip start this many beats into its pattern or file."""
    start = project.ticks(offset, "Offset")
    length = number(clip[8:12])
    item = number(clip[6:8])
    if item > ev.PATTERN_ITEM:
        struct.pack_into("<II", clip, 24, start, start + length)
    else:
        unit = _trim_unit(project, item, known)
        struct.pack_into("<ff", clip, 24, offset * unit, (offset + length / project.ppq) * unit)


def _offset(clip: bytearray, unit: float) -> float | None:
    """Beats into the pattern or file at which a trimmed clip starts."""
    if number(clip[6:8]) > ev.PATTERN_ITEM:
        start = number(clip[24:28])
        return None if start == UNTRIMMED else start / unit
    start = struct.unpack_from("<f", clip, 24)[0]
    return start / unit if start >= 0 else None


def _pick(
    project: FlpProject, arrangement: int | None, names: list[str]
) -> tuple[int, list[bytearray], list[bytearray]]:
    """The arrangement's number, its clips, and the named ones among them."""
    _editable_size(project)
    arrangement = project.arrangement(arrangement)
    named = _named(project, arrangement)
    missing = [name for name in names if name not in named]
    if missing:
        raise FlpError(f"No clip {missing}. See fl_get_clips.")
    return arrangement, list(named.values()), [named[name] for name in names]


def _without(clips: list[bytearray], gone: list[bytearray]) -> list[bytearray]:
    ids = {id(clip) for clip in gone}  # by identity, clips can be equal
    return [clip for clip in clips if id(clip) not in ids]


def edit(project: FlpProject, edits: list[dict], arrangement: int | None = None) -> list[str]:
    """Move, resize, trim or mute clips. Returns their names now."""
    names = [change["clip"] for change in edits]
    if len(set(names)) < len(names):
        raise FlpError(f"Give each clip once: {names}")
    arrangement, clips, picked = _pick(project, arrangement, names)
    known = project.channels()
    beats = cache(partial(notes.pattern_beats, project))
    for change, clip in zip(edits, picked, strict=True):
        if change.get("start_beat") is not None:
            struct.pack_into("<I", clip, 0, project.ticks(change["start_beat"], "Start"))
        if change.get("track") is not None:
            struct.pack_into("<H", clip, 12, MAX_TRACK - _track(change["track"]))
        if change.get("mute") is not None:
            flags = number(clip[18:20]) & ~MUTED | (MUTED if change["mute"] else 0)
            struct.pack_into("<H", clip, 18, flags)
        old_length = number(clip[8:12])
        if change.get("length_beats") is not None:
            struct.pack_into("<I", clip, 8, project.ticks(change["length_beats"], "Length", 1))
        if change.get("length_beats") is not None or change.get("offset_beats") is not None:
            item = number(clip[6:8])
            offset = change.get("offset_beats")
            if offset is None:
                offset = _offset(clip, _trim_unit(project, item, known))
            if item > ev.PATTERN_ITEM:
                full = beats(item - ev.PATTERN_ITEM)
                if (offset or 0) + number(clip[8:12]) / project.ppq > full + 1e-6:
                    raise FlpError(
                        f"Clip {change['clip']} would be longer than its pattern of {full:g} "
                        "beats, which FL does not repeat in one clip. Add more clips"
                    )
            if offset is None and not _is_automation(item, known):
                # Untrimmed, FL would undo the new length (see add). An untrimmed audio clip
                # was as long as its file
                pattern = item > ev.PATTERN_ITEM
                whole = project.ticks(full) if pattern else old_length
                if number(clip[8:12]) != whole:
                    offset = 0
            if offset is not None:
                _trim(project, clip, offset, known)
    _store(project, arrangement, clips)
    return _names_of(project, arrangement, picked)


def remove(project: FlpProject, names: list[str], arrangement: int | None = None) -> None:
    arrangement, clips, picked = _pick(project, arrangement, names)
    _store(project, arrangement, _without(clips, picked))


def split(
    project: FlpProject, name: str, beats: list[float], arrangement: int | None = None
) -> list[str]:
    """Cut a clip at these positions on the playlist. Returns the names of the parts."""
    arrangement, clips, [clip] = _pick(project, arrangement, [name])
    start = number(clip[:4])
    end = start + number(clip[8:12])
    cuts = sorted({project.ticks(beat, "Cut") for beat in beats})
    if not cuts or cuts[0] <= start or cuts[-1] >= end:
        raise FlpError(
            f"Cuts must be inside {name}, {start / project.ppq:g} to {end / project.ppq:g}"
        )
    known = project.channels()
    offset = _offset(clip, _trim_unit(project, number(clip[6:8]), known)) or 0.0
    parts = []
    for left, right in zip([start, *cuts], [*cuts, end], strict=True):
        part = bytearray(clip)
        struct.pack_into("<I", part, 0, left)
        struct.pack_into("<I", part, 8, right - left)
        _trim(project, part, offset + (left - start) / project.ppq, known)
        parts.append(part)
    _store(project, arrangement, _without(clips, [clip]) + parts)
    return _names_of(project, arrangement, parts)


def drop_items(project: FlpProject, item: int) -> int:
    """Remove every clip of a pattern or channel in all arrangements. Returns how many."""
    dropped = 0
    for arrangement in project.arrangement_blocks():
        clips = _read(project, arrangement)
        kept = [clip for clip in clips if number(clip[6:8]) != item]
        if len(kept) != len(clips):
            _store(project, arrangement, kept)
            dropped += len(clips) - len(kept)
    return dropped


# Playlist track groups


GROUPED = 46  # byte of a track record: 1 = belongs to the track above


def _tracks(project: FlpProject, arrangement: int) -> list[int]:
    """Event index of every track record, track 1 first."""
    start, end = project.arrangement_blocks()[arrangement]
    return [k for k in range(start, end) if project.events[k][0] == ev.PLAYLIST_TRACK]


def grouped_tracks(project: FlpProject, arrangement: int | None = None) -> list[int]:
    """Tracks that are grouped under the track above them."""
    records = _tracks(project, project.arrangement(arrangement))
    return [
        track
        for track, k in enumerate(records, 1)
        if len(project.events[k][1]) > GROUPED and project.events[k][1][GROUPED]
    ]


def group_tracks(
    project: FlpProject, tracks: list[int], grouped: bool, arrangement: int | None = None
) -> None:
    """Group tracks under the one above, or take them out. The byte was derived from FL's
    demos: set on the indented tracks under a named one, never on track 1."""
    records = _tracks(project, project.arrangement(arrangement))
    for track in tracks:
        if grouped and _track(track) == 1:
            raise FlpError("Track 1 has no track above to be grouped under")
        if _track(track) > len(records) or len(project.events[records[track - 1]][1]) <= GROUPED:
            raise FlpError(f"The project stores no settings of track {track} to group it")
        k = records[track - 1]
        data = bytearray(project.events[k][1])
        data[GROUPED] = grouped
        project.events[k] = (ev.PLAYLIST_TRACK, bytes(data))


# Arrangements


def arrangements(project: FlpProject) -> dict[int, str]:
    out = {}
    for index, (start, end) in project.arrangement_blocks().items():
        k = project.find(ev.ARRANGEMENT_NAME, start, end)
        out[index] = project.decode(project.events[k][1]) if k is not None else "Arrangement"
    return out


def clone_arrangement(project: FlpProject, source: int | None, name: str, empty: bool) -> int:
    """Copy an arrangement with its tracks, with or without its clips. Returns the new index."""
    blocks = project.arrangement_blocks()
    start, end = blocks[project.arrangement(source)]
    index = max(blocks) + 1
    block = []
    for event_id, payload in project.events[start:end]:
        if event_id == ev.CURRENT_ARRANGEMENT:
            break  # the settings behind the last arrangement
        if event_id == ev.ARRANGEMENT_NEW:
            payload = struct.pack("<H", index)
        elif event_id == ev.ARRANGEMENT_NAME:
            payload = project.encode(name)
        elif event_id == ev.PLAYLIST and empty:
            payload = b""
        block.append((event_id, payload))
    last_start = blocks[max(blocks)][0]
    k = project.find(ev.CURRENT_ARRANGEMENT, last_start)
    k = len(project.events) if k is None else k
    project.events[k:k] = block
    return index


def select_arrangement(project: FlpProject, index: int) -> None:
    project.set_value(ev.CURRENT_ARRANGEMENT, project.arrangement(index))


def rename_arrangement(project: FlpProject, index: int, name: str) -> None:
    start, end = project.arrangement_blocks()[project.arrangement(index)]
    k = project.find(ev.ARRANGEMENT_NAME, start, end)
    if k is None:
        raise FlpError(f"Arrangement {index} has no name to change")
    project.events[k] = (ev.ARRANGEMENT_NAME, project.encode(name))
