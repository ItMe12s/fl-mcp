"""Channels: adding, cloning, removing, and swapping their sound."""

import struct
from importlib import resources
from pathlib import Path

from fl_mcp.flp import events as ev
from fl_mcp.flp import playlist
from fl_mcp.flp.events import Event, FlpError, number
from fl_mcp.flp.project import FlpProject

# What makes the sound, as opposed to name, color, routing, group and mixer settings
SOUND_EVENTS = {ev.CHANNEL_TYPE, ev.PLUGIN_ID, ev.PLUGIN_WRAPPER, ev.PLUGIN_STATE, ev.SAMPLE_PATH}


def template(name: str) -> list[Event]:
    """A channel block as FL Studio 26 saved it in a new project: "sampler" or "automation"."""
    return ev.parse((resources.files(__package__) / "data" / f"{name}.bin").read_bytes())


def _insert(project: FlpProject, block: list[Event]) -> int:
    """Put a channel block behind the other channels and patterns. Returns its index."""
    index = max(project.channel_blocks(), default=-1) + 1
    at = project.find(ev.ARRANGEMENT_NEW)
    at = project.find(ev.PLAYLIST) if at is None else at
    at = len(project.events) if at is None else at
    project.events[at:at] = [(ev.CHANNEL_NEW, struct.pack("<H", index)), *block[1:]]
    project.channel_count += 1
    return index


def append(project: FlpProject, kind: str, replace: dict[int, bytes]) -> int:
    """Add a channel from a template with some of its events replaced."""
    replace = {ev.CHANNEL_GROUP: bytes(4), ev.CHANNEL_TARGET: bytes(2), **replace}
    return _insert(project, [(i, replace.get(i, payload)) for i, payload in template(kind)])


def audio_clip(project: FlpProject, path: str) -> int:
    """The audio clip channel playing this file, created if there is none."""
    for index, channel in project.channels().items():
        if channel["type"] == ev.TYPE_AUDIO and channel["sample"].lower() == path.lower():
            return index
    return append(
        project,
        "sampler",
        {
            ev.CHANNEL_TYPE: bytes([ev.TYPE_AUDIO]),
            ev.CHANNEL_NAME: project.encode(Path(path).stem),
            ev.SAMPLE_PATH: project.encode(path),
        },
    )


def add_layer(project: FlpProject, children: list[int], name: str | None = None) -> int:
    """A layer channel, which plays these channels together. Returns its index."""
    index = append(
        project,
        "sampler",
        {ev.CHANNEL_TYPE: bytes([ev.TYPE_LAYER]), ev.CHANNEL_NAME: project.encode(name or "Layer")},
    )
    start, end = project.channel_block(index)
    # No layer in FL's demos has event 132, every sampler has
    project.events[start:end] = [e for e in project.events[start:end] if e[0] != 132]
    set_layer(project, index, children)
    return index


def layers(project: FlpProject) -> dict[int, list[int]]:
    """Layer channel to the channels it plays."""
    blocks = project.channel_blocks()
    return {
        index: [number(p) for i, p in project.events[slice(*blocks[index])] if i == ev.LAYER_CHILD]
        for index, channel in project.channels().items()
        if channel["type"] == ev.TYPE_LAYER
    }


def set_layer(project: FlpProject, channel: int, children: list[int]) -> None:
    """Replace the channels a layer plays. In FL's demos only the layer itself names them."""
    known = project.channels()
    if known.get(channel, {}).get("type") != ev.TYPE_LAYER:
        raise FlpError(f"Channel {channel} is no layer channel")
    for child in children:
        if known.get(child, {}).get("type") not in (ev.TYPE_SAMPLER, ev.TYPE_INSTRUMENT):
            raise FlpError(f"A layer plays samplers and instruments, channel {child} is neither")
    start, end = project.channel_block(channel)
    block = [e for e in project.events[start:end] if e[0] != ev.LAYER_CHILD]
    # FL writes them behind the mixer track
    target = (ev.CHANNEL_TARGET, ev.CHANNEL_TARGET_OLD)
    at = next((k + 1 for k, e in enumerate(block) if e[0] in target), len(block))
    block[at:at] = [(ev.LAYER_CHILD, struct.pack("<H", c)) for c in dict.fromkeys(children)]
    project.events[start:end] = block


# Channel groups of the rack


def _group_names(project: FlpProject) -> list[str]:
    return [project.decode(p) for i, p in project.events if i == ev.CHANNEL_GROUP_NAME]


def groups(project: FlpProject) -> dict[str, list[int]]:
    """Group name to its channels."""
    names = _group_names(project)
    out: dict[str, list[int]] = {name: [] for name in names}
    for index, (start, end) in project.channel_blocks().items():
        k = project.find(ev.CHANNEL_GROUP, start, end)
        if k is not None and number(project.events[k][1]) < len(names):
            out[names[number(project.events[k][1])]].append(index)
    return out


def _add_group(project: FlpProject, name: str) -> int:
    """The index of the group with this name, which is added if there is none."""
    names = _group_names(project)
    if name in names:
        return names.index(name)
    # FL writes the names in front of the shown group
    at = project.find(ev.CHANNEL_FILTER)
    if at is None:
        raise FlpError("The project has no channel groups")
    project.events.insert(at, (ev.CHANNEL_GROUP_NAME, project.encode(name)))
    return len(names)


def move_to_group(project: FlpProject, channels: list[int], name: str) -> None:
    group = struct.pack("<I", _add_group(project, name))
    blocks = project.channel_blocks()
    for channel in channels:
        # channel_block raises for a channel that is not there
        start, end = blocks.get(channel) or project.channel_block(channel)
        k = project.find(ev.CHANNEL_GROUP, start, end)
        if k is None:
            raise FlpError(f"Channel {channel} has no group to change")
        project.events[k] = (ev.CHANNEL_GROUP, group)


def _existing_group(project: FlpProject, name: str) -> int:
    names = _group_names(project)
    if name not in names:
        raise FlpError(f"No channel group {name!r}; there are {names}")
    return names.index(name)


def _name_events(project: FlpProject) -> list[int]:
    return [k for k, (i, _) in enumerate(project.events) if i == ev.CHANNEL_GROUP_NAME]


def rename_group(project: FlpProject, name: str, new_name: str) -> None:
    index = _existing_group(project, name)
    if not new_name or new_name in _group_names(project):
        raise FlpError(f"The new name {new_name!r} is empty or taken")
    k = _name_events(project)[index]
    project.events[k] = (ev.CHANNEL_GROUP_NAME, project.encode(new_name))


def delete_group(project: FlpProject, name: str) -> None:
    """Remove a group. Its channels go to "Unsorted"."""
    if name == "Unsorted":
        raise FlpError("Unsorted is where the channels of a deleted group go, it stays")
    _existing_group(project, name)
    if members := groups(project)[name]:
        move_to_group(project, members, "Unsorted")
    gone = _existing_group(project, name)
    del project.events[_name_events(project)[gone]]
    # Later groups move up, in the channels and in the group the rack shows
    for k, (event_id, payload) in enumerate(project.events):
        if event_id in (ev.CHANNEL_GROUP, ev.CHANNEL_FILTER):
            value = int.from_bytes(payload, "little", signed=True)
            if value >= gone:
                value = -1 if value == gone else value - 1
                project.events[k] = (event_id, value.to_bytes(len(payload), "little", signed=True))


def clone(project: FlpProject, channel: int, name: str | None = None) -> int:
    """Copy a channel with all its settings, without its notes. Returns the copy's index."""
    start, end = project.channel_block(channel)
    name = name or project.channels()[channel]["name"] + " (2)"
    return _insert(
        project,
        [
            (i, project.encode(name) if i == ev.CHANNEL_NAME else payload)
            for i, payload in project.events[start:end]
        ],
    )


def set_sample(project: FlpProject, channel: int, path: str) -> None:
    """Make a sampler or audio clip channel play another file, keeping its settings."""
    start, end = project.channel_block(channel)
    if project.channel_type(channel) not in (ev.TYPE_SAMPLER, ev.TYPE_AUDIO):
        raise FlpError(f"Channel {channel} is no sampler. Use an instrument preset for it")
    event = (ev.SAMPLE_PATH, project.encode(path))
    k = project.find(ev.SAMPLE_PATH, start, end)
    if k is None:
        # An empty sampler has no path; FL writes it behind event 20
        k = project.find(20, start, end)
        project.events.insert(end if k is None else k + 1, event)
    else:
        project.events[k] = event


def set_flex_preset(project: FlpProject, channel: int, pack: str, preset: str) -> None:
    """Make a FLEX channel play another preset. Its state names both in NUL padded fields."""
    start, end = project.channel_block(channel)
    k = project.find(ev.PLUGIN_STATE, start, end)
    if k is None or len(project.events[k][1]) < 2066:
        raise FlpError(f"Channel {channel} has no FLEX state")
    state = bytearray(project.events[k][1])
    for at, name in ((16, pack), (1041, preset)):
        state[at : at + 1025] = name.encode("ascii", "replace")[:1024].ljust(1025, b"\0")
    project.events[k] = (ev.PLUGIN_STATE, bytes(state))


def take_sound(project: FlpProject, channel: int, source: int) -> None:
    """Give a channel the sound of another one, and remove that other channel."""
    start, end = project.channel_block(source)
    if project.channels().get(channel, {}).get("type") in (ev.TYPE_AUDIO, ev.TYPE_AUTOMATION):
        raise FlpError(f"Channel {channel} is an audio or automation clip and plays no notes")
    sound = project.events[start:end]
    keep = {ev.CHANNEL_NAME, ev.CHANNEL_TARGET, ev.CHANNEL_TARGET_OLD, ev.CHANNEL_GROUP, 128}
    start, end = project.channel_block(channel)
    mine = {i: payload for i, payload in project.events[start:end] if i in keep}
    levels = next(p for i, p in project.events[start:end] if i == ev.CHANNEL_LEVELS)
    block = [
        # Pan, volume and pitch come first; the filter behind them is part of the sound
        (i, levels[:12] + payload[12:] if i == ev.CHANNEL_LEVELS else mine.get(i, payload))
        for i, payload in sound
    ]
    project.events[start:end] = [project.events[start], *block[1:]]
    remove(project, source)


def remove(project: FlpProject, channel: int) -> int:
    """Remove a channel with its notes, clips and links, and renumber the ones after it.

    Returns how many clips went with it. FL fills a gap in the numbers with an empty channel,
    so everything that names a later channel has to move.
    """
    start, end = project.channel_block(channel)
    if len(project.channel_blocks()) == 1:
        raise FlpError("A project needs at least one channel")
    dropped = playlist.drop_items(project, channel)
    start, end = project.channel_block(channel)
    # Size of a record, where it names a channel, and below which value that is a channel
    layouts = {
        ev.CHANNEL_NEW: (2, 0, ev.CHANNEL_ITEMS),
        ev.LAYER_CHILD: (2, 0, ev.CHANNEL_ITEMS),
        ev.NOTES: (24, 6, ev.CHANNEL_ITEMS),
        ev.START_CONTROLS: (12, 6, ev.CHANNEL_ITEMS),
        ev.PATTERN_CONTROLS: (12, 6, ev.CHANNEL_ITEMS),
        ev.REMOTE_LINK: (20, 10, ev.CHANNEL_ITEMS),  # its source is a MIDI controller
        ev.AUTOMATION_LINK: (20, 10, ev.CHANNEL_ITEMS),
    }
    if any(event_id == ev.PLAYLIST and payload for event_id, payload in project.events):
        layouts[ev.PLAYLIST] = (playlist.record_size(project), 6, ev.PATTERN_ITEM)

    def without(payload: bytes, size: int, at: int, limit: int) -> bytes:
        kept = []
        for record in ev.split(payload, size):
            owner = number(record[at : at + 2])
            if channel < owner < limit:
                struct.pack_into("<H", record, at, owner - 1)
            if owner != channel:
                kept.append(record)
        return b"".join(kept)

    events: list[Event] = []
    link_dropped = False
    for k, (event_id, payload) in enumerate(project.events):
        if start <= k < end or (event_id == ev.LINK_FORMULA and link_dropped):
            continue
        before = payload
        if event_id in layouts:
            payload = without(payload, *layouts[event_id])
        if event_id == ev.AUTOMATION_LINK:
            payload = without(payload, 20, 2, ev.CHANNEL_ITEMS)  # the automation clip itself
        link_dropped = event_id == ev.AUTOMATION_LINK and not payload
        if payload or not before or event_id in (ev.PLAYLIST, ev.START_CONTROLS):
            events.append((event_id, payload))
    project.events = events
    project.channel_count -= 1
    return dropped


def remove_pattern(project: FlpProject, pattern: int) -> int:
    """Remove a pattern and its clips. Returns how many clips went with it."""
    if pattern not in project.patterns():
        raise FlpError(f"Pattern {pattern} does not exist; there are {[*project.patterns()]}")
    dropped = playlist.drop_items(project, ev.PATTERN_ITEM + pattern)
    kept = []
    inside = False
    for event_id, payload in project.events:
        if event_id == ev.PATTERN_NEW:
            inside = number(payload) == pattern
        elif event_id not in ev.PATTERN_EVENTS:
            inside = False
        if not inside:
            kept.append((event_id, payload))
    project.events = kept
    return dropped


def sampler_preset(path: str, name: str) -> bytes:
    """A one-channel .fst that makes FL add a sampler channel with this sample."""
    version = (20, 8, 3, 2304)

    def text(value: str) -> bytes:
        return (value + "\0").encode("utf-16-le")

    events = [
        (ev.VERSION, ".".join(map(str, version)).encode() + b"\0"),
        (28, b"\x03"),
        (ev.CHANNEL_NEW, bytes(2)),
        (ev.CHANNEL_TYPE, b"\0"),
        (ev.CHANNEL_ENABLED, b"\x01"),
        (20, b"\0"),
        (ev.SAMPLE_PATH, text(path)),
        (ev.CHANNEL_NAME, text(name)),
    ]
    return ev.to_file(events, version, struct.pack("<HHH", 0x20, 1, 96))
