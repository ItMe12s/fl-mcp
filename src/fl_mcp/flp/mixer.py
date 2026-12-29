"""The mixer: its tracks and the effects in their slots."""

import contextlib
import struct

from fl_mcp.flp import events as ev
from fl_mcp.flp.events import Event, FlpError, number
from fl_mcp.flp.project import FlpProject

SETTING = struct.Struct("<IHHi")  # 0, control, address, value
SLOT_DEFAULTS = {0x1F00: 1, 0x1F01: 12800}  # on, Mix at 100%
PLUGIN_PARAMS = 0x8000
MAX_INSERTS = 500
# Fruity Limiter's state: its size and where the sidechain input is
LIMITER_SIZE, SIDECHAIN_AT = 169, 164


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


def copy_effect(
    project: FlpProject, source: tuple[int, int], target: tuple[int, int], move: bool
) -> None:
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
    with contextlib.suppress(FlpError):  # no Fruity Limiter
        # The number a limiter keeps means another track here, and none if that is not routed here
        driver = sidechain(project, *source)
        routed = driver in _routed_to(project, target[0])
        set_sidechain(project, *target, driver if routed else 0)
    _knobs(project, source, target)
    if move:
        _links(project, source, target)
        remove_effect(project, *source)


def add_tracks(project: FlpProject, count: int) -> list[int]:
    """Add empty inserts behind the last one, routed to the master. Returns their numbers."""
    if project.find(ev.TRACK_COUNT) is None:
        raise FlpError("This project was saved by an FL Studio that has all its tracks already")
    starts = [k for k, (event_id, _) in enumerate(project.events) if event_id == ev.MIXER_TRACK]
    first = len(starts) - 1  # where the hidden "Current" track is now
    if first + count - 1 > MAX_INSERTS:
        raise FlpError(f"The mixer holds at most {MAX_INSERTS} inserts and has {first - 1}")
    end = project.find(ev.TRACK_OUTPUT, starts[-2]) + 1
    # FL fills in the rest, but without the route the first one would not reach the master
    track = [
        (ev.MIXER_TRACK, bytes.fromhex("000000004c00000000000000")),
        *((ev.MIXER_SLOT, slot.to_bytes(2, "little")) for slot in range(10)),
        (ev.TRACK_ROUTES, b"\1"),
        (ev.TRACK_OUTPUT, b"\xff" * 4),
    ]
    project.events[end:end] = track * count
    project.set_value(ev.TRACK_COUNT, len(starts) + count)
    return [*range(first, first + count)]


def _routed_to(project: FlpProject, target: int) -> list[int]:
    """The tracks routed to `target`, in track order."""
    track, found = -1, []
    for event_id, payload in project.events:
        if event_id == ev.MIXER_TRACK:
            track += 1
        elif event_id == ev.TRACK_ROUTES and payload[target : target + 1] == b"\1":
            found.append(track)
    return found


def _limiter(project: FlpProject, track: int, slot: int) -> int:
    """Index of the state of the Fruity Limiter in a slot."""
    begin, end = _slot(project, track, slot)
    k = project.find(ev.PLUGIN_STATE, begin, end)
    name = project.decode(dict(project.events[begin:end]).get(ev.PLUGIN_ID, b""))
    if name != "Fruity Limiter" or k is None or len(project.events[k][1]) != LIMITER_SIZE:
        raise FlpError(f"Slot {slot} of mixer track {track} holds no Fruity Limiter as FL 26 has")
    return k


def sidechain(project: FlpProject, track: int, slot: int) -> int:
    """The mixer track that drives the Fruity Limiter in a slot, 0 for none."""
    state = project.events[_limiter(project, track, slot)][1]
    # FL counts the place among the tracks routed to the limiter's track, from 1
    place = number(state[SIDECHAIN_AT : SIDECHAIN_AT + 4])
    return [0, *_routed_to(project, track)][place]


def set_sidechain(project: FlpProject, track: int, slot: int, source: int) -> None:
    """Drive the Fruity Limiter in a slot by a track that is routed to its track, 0 for none."""
    k = _limiter(project, track, slot)
    sources = [0, *_routed_to(project, track)]
    if source not in sources:
        raise FlpError(f"Mixer track {source} is not routed to track {track}")
    state = bytearray(project.events[k][1])
    state[SIDECHAIN_AT : SIDECHAIN_AT + 4] = struct.pack("<I", sources.index(source))
    project.events[k] = (ev.PLUGIN_STATE, bytes(state))
