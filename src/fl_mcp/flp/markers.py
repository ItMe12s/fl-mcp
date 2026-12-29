"""Time markers of the playlist, among them the time signature changes.

The layout is that of FL's demo projects: position in ticks and kind share event 148, then
numerator, denominator, four events that are zero in every demo (FL before 21.3 wrote
none) and name. The
kinds are numbered as FL's marker menu actions (EEMarkerMode0 to 10 in FLEngine_x64.dll), which
fits the names in the demos ("Start", "7/4"). Markers inside patterns are not touched.
"""

import struct

from fl_mcp.flp import events as ev
from fl_mcp.flp.events import Event, FlpError, number
from fl_mcp.flp.project import FlpProject

KINDS = (
    "marker",
    "marker_loop",
    "marker_skip",
    "marker_pause",
    "loop",
    "start",
    "pattern_length",
    "bar_override",
    "time_signature",
    "start_recording",
    "stop_recording",
)
SIGNATURE = KINDS.index("time_signature")
MAX_TICKS = 0xFFFFFF


def _markers(project: FlpProject, arrangement: int) -> list[list[int]]:
    """The event indexes of each marker."""
    start, end = project.arrangement_blocks()[arrangement]
    found: list[list[int]] = []
    in_pattern = inside = False
    for k in range(start, end):
        event_id = project.events[k][0]
        # Projects without arrangements have the patterns in the same stretch
        if event_id == ev.PATTERN_NEW:
            in_pattern = True
        elif event_id not in ev.PATTERN_EVENTS:
            in_pattern = False
        inside = not in_pattern and (
            event_id == ev.MARKER or (inside and event_id in ev.MARKER_EVENTS)
        )
        if inside:
            if event_id == ev.MARKER:
                found.append([])
            found[-1].append(k)
    return found


def _entry(project: FlpProject, events: list[Event]) -> dict:
    values = dict(events)
    value = number(values[ev.MARKER])
    kind = value >> 24
    entry = {
        "beat": (value & MAX_TICKS) / project.ppq,
        "name": project.decode(values.get(ev.MARKER_NAME, b"")),
        "type": KINDS[kind] if kind < len(KINDS) else str(kind),
    }
    if kind == SIGNATURE:
        entry["numerator"] = number(values[ev.MARKER_NUMERATOR])
        entry["denominator"] = number(values[ev.MARKER_DENOMINATOR])
    return entry


def read(project: FlpProject, arrangement: int | None = None) -> list[dict]:
    """The markers in order; "marker" is the number edits take."""
    found = _markers(project, project.arrangement(arrangement))
    return [
        {"marker": n, **_entry(project, [project.events[k] for k in marker])}
        for n, marker in enumerate(found)
    ]


def _check_signature(numerator: int, denominator: int) -> None:
    if not 1 <= numerator <= 16 or denominator not in (2, 4, 8, 16):
        raise FlpError(
            f"A time signature is 1-16 over 2, 4, 8 or 16, not {numerator}/{denominator}"
        )


def _position(project: FlpProject, beat: float, kind: int) -> bytes:
    ticks = project.ticks(beat, "Marker position")
    if ticks > MAX_TICKS:
        raise FlpError(f"Beat {beat:g} is beyond what a marker can hold")
    return struct.pack("<I", ticks | kind << 24)


def _new_signature(
    project: FlpProject, beat: float, numerator: int, denominator: int
) -> list[Event]:
    _check_signature(numerator, denominator)
    extra = [(46, b"\0"), (45, b"\0"), (168, bytes(4)), (101, bytes(2))]
    return [
        (ev.MARKER, _position(project, beat, SIGNATURE)),
        (ev.MARKER_NUMERATOR, bytes([numerator])),
        (ev.MARKER_DENOMINATOR, bytes([denominator])),
        *extra,
        (ev.MARKER_NAME, project.encode(f"{numerator}/{denominator}")),
    ]


def _changed(project: FlpProject, events: list[Event], change: dict) -> list[Event]:
    values = dict(events)
    old = _entry(project, events)
    new: dict[int, bytes] = {}
    if change.get("beat") is not None:
        kind = number(values[ev.MARKER]) >> 24
        new[ev.MARKER] = _position(project, change["beat"], kind)
    name = change.get("name")
    if change.get("numerator") is not None or change.get("denominator") is not None:
        if old["type"] != "time_signature":
            raise FlpError(f"Marker {change['marker']} is no time signature change")
        top, bottom = (
            old[key] if change.get(key) is None else change[key]
            for key in ("numerator", "denominator")
        )
        _check_signature(top, bottom)
        new[ev.MARKER_NUMERATOR] = bytes([top])
        new[ev.MARKER_DENOMINATOR] = bytes([bottom])
        # FL's own name of such a marker follows its value
        if name is None and old["name"] == f"{old['numerator']}/{old['denominator']}":
            name = f"{top}/{bottom}"
    if name is not None:
        new[ev.MARKER_NAME] = project.encode(name)
    # A marker without a name may lack that event, which comes last
    return [(i, new.pop(i, payload)) for i, payload in events] + list(new.items())


def edit(
    project: FlpProject,
    edits: list[dict],
    signatures: list[dict] = (),
    arrangement: int | None = None,
) -> None:
    """Rename, move, change or delete markers and add time signature changes."""
    arrangement = project.arrangement(arrangement)
    found = _markers(project, arrangement)
    markers: list[list[Event] | None] = [[project.events[k] for k in m] for m in found]
    numbers = [e["marker"] for e in edits]
    if len(set(numbers)) < len(numbers) or not all(0 <= n < len(found) for n in numbers):
        raise FlpError(f"Give each marker once, from 0 to {len(found) - 1}: {numbers}")
    for change in edits:
        n = change["marker"]
        markers[n] = None if change.get("delete") else _changed(project, markers[n], change)
    kept = [marker for marker in markers if marker is not None]
    kept += [_new_signature(project, **signature) for signature in signatures]
    positions = [number(m[0][1]) for m in kept if number(m[0][1]) >> 24 == SIGNATURE]
    if len(set(positions)) < len(positions):
        raise FlpError("Two time signature changes would be at the same position")

    start, end = project.arrangement_blocks()[arrangement]
    if found:
        at = found[0][0]
    else:  # behind the clips, in front of the tracks
        at = project.find(ev.PLAYLIST_TRACK, start, end)
        at = end if at is None else at
    for k in sorted((k for m in found for k in m), reverse=True):
        del project.events[k]
    kept.sort(key=lambda m: number(m[0][1]) & MAX_TICKS)
    project.events[at:at] = [event for marker in kept for event in marker]
