"""Playlist clips, automation, arrangements and deleting. FL's API can do none of this."""

from pathlib import Path
from typing import Literal, NotRequired, TypedDict

from fl_mcp import audio
from fl_mcp.core import strict, tool
from fl_mcp.flp import FlpProject, automation, mixer, notes, playlist
from fl_mcp.flp import channels as flp_channels
from fl_mcp.flp import markers as flp_markers
from fl_mcp.flp.events import TYPE_AUTOMATION
from fl_mcp.live.project import edit_open_project, read_open_project

# REC event ids, as in FL's midi.py
_CHANNEL = {"volume": 0, "pan": 1, "cutoff": 2, "resonance": 3, "pitch": 4}
_MIXER = {"volume": 0x1FC0, "pan": 0x1FC1, "stereo": 0x1FC2}
_EQ = {"eq_gain": 0x1FD0, "eq_frequency": 0x1FD8, "eq_bandwidth": 0x1FE0}
_GLOBAL = {"tempo": 0x40000005, "master_volume": 0x40000000}
_MIXER_BASE = 0x70000000
_PLUGIN = 0x8000
MOST_CLIPS = 500  # in one answer


@strict
class NewClip(TypedDict):
    track: int
    start_beat: float
    pattern: NotRequired[int]
    audio_file: NotRequired[str]
    channel: NotRequired[int]
    length_beats: NotRequired[float]
    offset_beats: NotRequired[float]
    mute: NotRequired[bool]


@strict
class ClipEdit(TypedDict):
    clip: str
    track: NotRequired[int]
    start_beat: NotRequired[float]
    length_beats: NotRequired[float]
    offset_beats: NotRequired[float]
    mute: NotRequired[bool]


@strict
class Point(TypedDict):
    beat: float
    value: float
    tension: NotRequired[float]
    shape: NotRequired[int]


@tool(reads=True)
def fl_get_clips(
    arrangement: int | None = None,
    track: int | None = None,
    from_beat: float | None = None,
    to_beat: float | None = None,
) -> dict:
    """List the playlist's clips, patterns and arrangements. Fails while there are unsaved
    changes.

    Clips are name (track@beat): beats long. Also time markers, channel groups, layers'
    channels and tracks grouped with the one above.

    Args:
        arrangement: Arrangement index (default: the current one).
        track: Only its clips.
        from_beat: Only clips after it.
        to_beat: Only clips before it.
    """
    project = read_open_project()
    index = project.arrangement(arrangement)
    found = [
        clip
        for clip in playlist.read(project, index)
        if (track is None or clip["track"] == track)
        and (from_beat is None or clip["start_beat"] + clip["length_beats"] > from_beat)
        and (to_beat is None or clip["start_beat"] < to_beat)
    ]
    total = len(found)
    rest_from = None
    if total > MOST_CLIPS:  # cut between two beats, to skip nothing
        found.sort(key=lambda clip: clip["start_beat"])
        rest_from = found[MOST_CLIPS]["start_beat"]
        if rest_from > found[0]["start_beat"]:
            found = [clip for clip in found if clip["start_beat"] < rest_from]
    out = {"arrangement": index, "clips": playlist.grouped(found)}
    if len(found) < total:
        out |= {"clips_total": total, "continue_from_beat": notes.short(rest_from)}
    if (track, from_beat, to_beat) != (None, None, None):
        return out
    names = playlist.arrangements(project)
    rest = {
        "arrangements": names if len(names) > 1 else None,
        "markers": flp_markers.read(project, index),
        "channel_groups": flp_channels.groups(project),
        "layers": flp_channels.layers(project),
        "grouped_tracks": playlist.grouped_tracks(project, index),
        "patterns": [
            {
                "pattern": n,
                "name": name,
                "length_beats": notes.short(notes.pattern_beats(project, n)),
            }
            for n, name in project.patterns().items()
        ],
    }
    return out | {key: value for key, value in rest.items() if value}


@tool
def fl_add_clips(clips: list[NewClip], arrangement: int | None = None) -> dict:
    """Place clips on the playlist, a whole song in one call. Reloads the project.

    Args:
        clips: Each has track (1-500), start_beat and one of pattern (number), audio_file or
            channel (an existing audio or automation clip channel). Optional: length_beats
            (default: the pattern's, file's or automation's length, needed for an existing
            audio channel; a longer pattern clip is repeated as several clips), offset_beats
            (start this far into the pattern or file) and mute.
        arrangement: Arrangement index (default: the current one).
    """
    if not clips:
        raise ValueError("No clips given")
    specs = []
    for clip in clips:
        spec = dict(clip)
        if file := spec.get("audio_file"):
            spec |= {"audio_file": str(Path(file).resolve()), "seconds": audio.seconds(file)}
        specs.append(spec)
    return {"clips": edit_open_project(lambda p: playlist.add(p, specs, arrangement))}


@tool
def fl_edit_clips(edits: list[ClipEdit], arrangement: int | None = None) -> dict:
    """Move, resize, trim or mute clips. Reloads the project. Returns their names now.

    Args:
        edits: Each has clip (name from fl_get_clips, "3@16" is track 3 at beat 16) and any of
            track, start_beat, length_beats, offset_beats, mute.
        arrangement: Arrangement index (default: the current one).
    """
    if not edits:
        raise ValueError("No edits given")
    return {"clips": edit_open_project(lambda p: playlist.edit(p, edits, arrangement))}


@tool
def fl_split_clip(clip: str, beats: list[float], arrangement: int | None = None) -> dict:
    """Cut a clip into parts, to rearrange, mute or delete some. Reloads the project.

    Args:
        clip: Name from fl_get_clips.
        beats: Where to cut, in beats on the playlist.
        arrangement: Arrangement index (default: the current one).
    """
    return {"clips": edit_open_project(lambda p: playlist.split(p, clip, beats, arrangement))}


def _need(name: str, value: int | None, high: int) -> int:
    if value is None or not 0 <= value <= high:
        raise ValueError(f"This control needs {name} from 0 to {high}, got {value}")
    return value


def _rec_id(
    control: str,
    channel: int | None,
    mixer_track: int | None,
    slot: int | None,
    param: int | None,
    eq_band: int | None,
) -> int:
    if control in _GLOBAL:
        return _GLOBAL[control]
    if (channel is None) == (mixer_track is None):
        raise ValueError("Give either channel or mixer_track")
    if channel is not None:
        base = _need("channel", channel, 0xFFE) << 16
        if control == "plugin":
            return base + _PLUGIN + _need("param", param, 0x7FFF)
        if control in _CHANNEL:
            return base + _CHANNEL[control]
        raise ValueError(f"A channel has {', '.join(_CHANNEL)} and plugin, not {control}")
    base = _MIXER_BASE + (_need("mixer_track", mixer_track, 500) * 64 << 16)
    if control == "plugin":
        slot = _need("slot", slot, 9) << 16
        return base + slot + _PLUGIN + _need("param", param, 0x7FFF)
    if control in _MIXER:
        return base + _MIXER[control]
    if control in _EQ:
        return base + _EQ[control] + _need("eq_band", eq_band, 2)
    raise ValueError(f"A mixer track has {', '.join([*_MIXER, *_EQ])} and plugin, not {control}")


@tool
def fl_add_automation(
    control: Literal[
        "volume",
        "pan",
        "pitch",
        "cutoff",
        "resonance",
        "stereo",
        "eq_gain",
        "eq_frequency",
        "eq_bandwidth",
        "plugin",
        "tempo",
        "master_volume",
    ],
    points: list[Point | list],
    track: int,
    channel: int | None = None,
    mixer_track: int | None = None,
    slot: int | None = None,
    param: int | None = None,
    eq_band: int | None = None,
    start_beat: float = 0.0,
    length_beats: float | None = None,
    name: str | None = None,
    arrangement: int | None = None,
) -> dict:
    """Automate a control of a channel, mixer track or plugin with a clip on the playlist.
    Reloads the project.

    Args:
        control: What to move. pitch, cutoff and resonance are a channel's; stereo and eq_* a
            mixer track's; "plugin" is a parameter of either's plugin.
        points: In order of beat, each [beat, value, tension] or a dict: beat from the clip's
            start, value 0-1 of the control's range (pan: 0.5 is center; pitch: 0.5 +
            semitones/96 at any pitch_range; mixer volume: 0.8 is 0 dB), optional
            tension (-1 to 1) bends the line to the point.
        track: Playlist track, 1-500.
        channel: Channel index, or
        mixer_track: Mixer track (0 = master).
        slot: Effect slot (0-9), for a mixer track's plugin.
        param: Parameter index of the plugin, see fl_get_plugin.
        eq_band: 0 low, 1 mid, 2 high.
        start_beat: Position of the clip.
        length_beats: Default: up to the last point, in whole bars.
        name: Name of the clip.
        arrangement: Arrangement index (default: the current one).
    """
    points = [playlist.as_point(point) for point in points]
    target = _rec_id(control, channel, mixer_track, slot, param, eq_band)
    owner = (
        ""
        if control in _GLOBAL
        else (f"Channel {channel} " if channel is not None else f"Mixer {mixer_track} ")
    )

    def change(project: FlpProject) -> dict:
        if channel is not None:
            project.channel_block(channel)
        made = automation.create(project, target, points, name or f"{owner}{control}")
        spec = {
            "channel": made,
            "track": track,
            "start_beat": start_beat,
            "length_beats": length_beats,
        }
        return {"channel": made, "clip": playlist.add(project, [spec], arrangement)[0]}

    return edit_open_project(change)


@tool(reads=True)
def fl_get_automation(channel: int | None = None) -> dict:
    """Read automation clips, points as [beat, value, tension, shape]. Fails while there are
    unsaved changes.

    Args:
        channel: Channel index of one automation clip (default: all).
    """
    project = read_open_project()
    known = project.channels()
    wanted = (
        [channel]
        if channel is not None
        else [index for index, found in known.items() if found["type"] == TYPE_AUTOMATION]
    )
    return {
        "automation": [
            {
                "channel": index,
                "points": playlist.point_rows(automation.points(project, index)),
                "name": known[index]["name"],
                "rec_event_ids": automation.targets(project, index),
            }
            for index in wanted
        ]
    }


@tool
def fl_set_automation(channel: int, points: list[Point | list]) -> dict:
    """Replace the points of an automation clip. Reloads the project. The clip keeps its length.

    Args:
        channel: Channel index of the automation clip, see fl_get_automation.
        points: As in fl_add_automation. A 4th item is the line's type (hold, stairs and so
            on): pass it along to keep it.
    """

    def change(project: FlpProject) -> dict:
        automation.set_points(project, channel, [playlist.as_point(p) for p in points])
        # FL needs a point at beat 0 and a second one, so there can be more than were sent
        return {"channel": channel, "points": len(automation.points(project, channel))}

    return edit_open_project(change)


@tool
def fl_set_arrangement(
    arrangement: int | None = None, name: str | None = None, copy: bool = False, empty: bool = False
) -> dict:
    """Switch to an arrangement, rename it, or make a new one. Reloads the project.

    Args:
        arrangement: Arrangement index (default: the current one).
        name: New name for it, or for the new one.
        copy: Make a new arrangement with the same tracks and clips, and switch to it.
        empty: With copy: leave the clips out.
    """
    if empty and not copy:
        raise ValueError("empty needs copy")

    def change(project: FlpProject) -> dict:
        index = project.arrangement(arrangement)
        if copy:
            index = playlist.clone_arrangement(project, index, name or "Arrangement", empty)
        elif name is not None:
            playlist.rename_arrangement(project, index, name)
        playlist.select_arrangement(project, index)
        return {"arrangement": index, "arrangements": playlist.arrangements(project)}

    return edit_open_project(change)


@tool(destroys=True)
def fl_delete(
    clips: list[str] | None = None,
    patterns: list[int] | None = None,
    channels: list[int] | None = None,
    effects: list[dict] | None = None,
    arrangement: int | None = None,
    markers: list[int] | None = None,
) -> dict:
    """Delete clips, patterns, channels, mixer effects and time markers. Reloads the project.

    Notes and clips of a deleted channel or pattern go with it, and the channels after a
    deleted one move up by one index. fl_restore_backup goes back; it keeps 10 states.

    Args:
        clips: Names from fl_get_clips.
        patterns: Pattern numbers.
        channels: Channel indexes, as they are before the call.
        effects: Each {"track": mixer track, "slot": 0-9}.
        arrangement: Where the clips and markers are (default: the current one).
        markers: Time marker numbers from fl_get_clips.
    """
    if not (clips or patterns or channels or effects or markers):
        raise ValueError("Nothing to delete")

    def change(project: FlpProject) -> dict:
        gone = 0
        if clips:
            playlist.remove(project, clips, arrangement)
            gone = len(set(clips))
        if markers:
            doomed = [{"marker": n, "delete": True} for n in set(markers)]
            flp_markers.edit(project, doomed, arrangement=arrangement)
        for effect in effects or []:
            mixer.remove_effect(project, effect["track"], effect["slot"])
        for number in patterns or []:
            gone += flp_channels.remove_pattern(project, number)
        # Highest first, so the other indexes stay valid
        for index in sorted(set(channels or []), reverse=True):
            gone += flp_channels.remove(project, index)
        left = {"markers": flp_markers.read(project, arrangement)} if markers else {}
        left["clips_deleted"] = gone
        if channels:  # their indexes moved
            left["channels"] = {index: c["name"] for index, c in project.channels().items()}
        if patterns:
            left["patterns"] = project.patterns()
        return left

    return edit_open_project(change)
