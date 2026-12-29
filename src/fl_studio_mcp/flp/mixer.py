"""Effects in the mixer's slots."""

import struct

from fl_studio_mcp.flp import events as ev
from fl_studio_mcp.flp.events import Event, FlpError, number
from fl_studio_mcp.flp.project import FlpProject

SETTING = struct.Struct("<IHHi")  # 0, control, address, value
SLOT_DEFAULTS = {0x1F00: 1, 0x1F01: 12800}  # on, Mix at 100%
PLUGIN_PARAMS = 0x8000


def _slot(project: FlpProject, track: int, slot: int) -> tuple[int, int]:
    """Range of the events of an effect slot, empty if it holds none. Track 0 is the master."""
    starts = [k for k, (event_id, _) in enumerate(project.events) if event_id == ev.MIXER_TRACK]
    if not 0 <= track < len(starts):
        raise FlpError(f"The project has no mixer track {track}. FL 26 adds them when needed")
    begin = starts[track] + 1
    for k in range(begin, len(project.events)):
        event_id, payload = project.events[k]
        if event_id == ev.MIXER_TRACK:
            break
        if event_id == ev.MIXER_SLOT:
            if number(payload) == slot:
                # FL 26 writes an event of the track itself in front of slot 0
                ids = [i for i, _ in project.events[begin:k]]
                return (begin + ids.index(ev.PLUGIN_ID) if ev.PLUGIN_ID in ids else k), k
            begin = k + 1
    raise FlpError(f"Mixer track {track} has no slot {slot}")


def _effect(project: FlpProject, track: int, slot: int) -> list[Event]:
    begin, end = _slot(project, track, slot)
    if begin == end:
        raise FlpError(f"Slot {slot} of mixer track {track} is empty")
    return project.events[begin:end]


def _address(track: int, slot: int) -> int:
    """High half of the REC ids of a slot, which mixer settings and links use."""
    return 0x7000 + track * 64 + slot


def _knobs(project: FlpProject, source: tuple[int, int], target: tuple[int, int] | None) -> None:
    """Copy a slot's switch and Mix knob to another slot, or reset them for None."""
    k = project.find(ev.MIXER_SETTINGS)
    if k is None:
        return
    records = ev.split(project.events[k][1], SETTING.size)
    known = {SETTING.unpack(record)[1:3]: n for n, record in enumerate(records)}
    for setting, default in SLOT_DEFAULTS.items():
        at = known.get((setting, _address(*source)))
        if target is None:
            if at is not None:
                records[at][8:] = struct.pack("<i", default)
            continue
        value = default if at is None else SETTING.unpack(records[at])[3]
        record = bytearray(SETTING.pack(0, setting, _address(*target), value))
        if (n := known.get((setting, _address(*target)))) is not None:
            records[n] = record
        else:
            records.append(record)
    project.events[k] = (ev.MIXER_SETTINGS, b"".join(records))


def _links(project: FlpProject, source: tuple[int, int], target: tuple[int, int] | None) -> None:
    """Point automation and MIDI links of a slot to another slot, or drop them for None."""
    kept: list[Event] = []
    dropped = False
    for event_id, payload in project.events:
        if event_id == ev.LINK_FORMULA and dropped:
            continue
        dropped = False
        if event_id in (ev.AUTOMATION_LINK, ev.REMOTE_LINK) and len(payload) == 20:
            control = number(payload[8:12])
            low = control & 0xFFFF
            # Track controls share the address of slot 0
            of_slot = low in SLOT_DEFAULTS or low >= PLUGIN_PARAMS
            if control >> 16 == _address(*source) and of_slot:
                if target is None:
                    dropped = True
                    continue
                control = _address(*target) << 16 | low
                payload = payload[:8] + struct.pack("<I", control) + payload[12:]
        kept.append((event_id, payload))
    project.events = kept


def remove_effect(project: FlpProject, track: int, slot: int) -> None:
    """Empty a slot, with what automates it."""
    _effect(project, track, slot)
    begin, end = _slot(project, track, slot)
    del project.events[begin:end]
    _knobs(project, (track, slot), None)
    _links(project, (track, slot), None)


def copy_effect(project: FlpProject, source: tuple[int, int], target: tuple[int, int],
                move: bool) -> None:
    """Copy or move an effect with its settings to an empty slot, both as (track, slot).

    What automates the effect moves along, but a copy is not automated.
    """
    begin, end = _slot(project, *target)
    if begin != end:
        raise FlpError(f"Slot {target[1]} of mixer track {target[0]} is not empty")
    block = [
        # The plugin's window remembers the track and slot it belongs to
        (i, struct.pack("<II", *target) + data[8:] if i == ev.PLUGIN_WRAPPER else data)
        for i, data in _effect(project, *source)
    ]
    project.events[begin:begin] = block
    _knobs(project, source, target)
    if move:
        _links(project, source, target)
        remove_effect(project, *source)
