"""Automation clips: a channel that holds points and is linked to a control."""

import math
import struct

from fl_mcp.flp import channels
from fl_mcp.flp import events as ev
from fl_mcp.flp.events import FlpError, number
from fl_mcp.flp.project import FlpProject

POINT = struct.Struct("<ddfI")  # beats since the point before, value, tension, mode
SHAPE = 0xFFFFFF  # part of the mode that says how the line to the point is drawn, 0 is a curve
HEADER = 21
COUNT = 17  # where the header holds the number of points
LINK = struct.Struct("<HHIIII")


def _check(points: list[dict]) -> list[tuple[float, float, float, int]]:
    if not points:
        raise FlpError("At least one automation point is required")
    out: list[tuple[float, float, float, int]] = []
    for point in points:
        beat, value = float(point["beat"]), float(point["value"])
        tension = float(point.get("tension", 0.0))
        if not (math.isfinite(beat) and beat >= 0):
            raise FlpError(f"Point beat must be 0 or more, got {beat}")
        if out and beat < out[-1][0]:
            raise FlpError("Points must be in order of beat")
        if not 0 <= value <= 1:
            raise FlpError(f"Point value must be 0 to 1, got {value}")
        if not -1 <= tension <= 1:
            raise FlpError(f"Point tension must be -1 to 1, got {tension}")
        shape = point.get("shape", 0)
        if not isinstance(shape, int) or not 0 <= shape <= SHAPE:
            raise FlpError(f"Point shape must be one that was read, got {shape!r}")
        out.append((beat, value, tension, shape))
    # FL needs a point at beat 0 and at least two points
    if out[0][0] > 0:
        out.insert(0, (0.0, out[0][1], 0.0, 0))
    if len(out) == 1:
        out.append((out[0][0] + 1.0, out[0][1], 0.0, 0))
    return out


def _encode(old: bytes, points: list[tuple[float, float, float, int]]) -> bytes:
    """Replace the points of an automation payload, keeping its header and tail."""
    tail = old[HEADER + POINT.size * number(old[COUNT:HEADER]) :]
    out = bytearray(old[:COUNT]) + struct.pack("<I", len(points))
    previous = 0.0
    for index, (beat, value, tension, shape) in enumerate(points):
        # The high byte FL stores follows the sign of the tension; the first point has none
        sign = (tension > 0) - (tension < 0)
        mode = 0 if not index else {-1: 0xFF, 0: 0x02, 1: 0x01}[sign] << 24
        out += POINT.pack(beat - previous, value, tension, mode | shape)
        previous = beat
    return bytes(out + tail)


def _find(project: FlpProject, channel: int) -> int:
    k = project.find(ev.AUTOMATION_DATA, *project.channel_block(channel))
    if k is None or project.channel_type(channel) != ev.TYPE_AUTOMATION:
        raise FlpError(f"Channel {channel} is not an automation clip")
    return k


def points(project: FlpProject, channel: int) -> list[dict]:
    data = project.events[_find(project, channel)][1]
    beat = 0.0
    out = []
    for index in range(number(data[COUNT:HEADER])):
        delta, value, tension, mode = POINT.unpack_from(data, HEADER + index * POINT.size)
        beat += delta
        out.append({"beat": beat, "value": value, "tension": tension})
        if mode & SHAPE:
            out[-1]["shape"] = mode & SHAPE
    return out


def set_points(project: FlpProject, channel: int, new: list[dict]) -> None:
    k = _find(project, channel)
    project.events[k] = (ev.AUTOMATION_DATA, _encode(project.events[k][1], _check(new)))


def targets(project: FlpProject, channel: int) -> list[int]:
    """REC event ids the automation channel is linked to."""
    links = (
        LINK.unpack(payload)
        for event_id, payload in project.events
        if event_id == ev.AUTOMATION_LINK and len(payload) == LINK.size
    )
    return [target for zero, source, _, target, _, _ in links if zero == 0 and source == channel]


def create(project: FlpProject, target: int, new: list[dict], name: str) -> int:
    """Make an automation channel linked to a REC event id. Returns its index."""
    checked = _check(new)
    template = dict(channels.template("automation"))
    channel = channels.append(
        project,
        "automation",
        {
            ev.CHANNEL_NAME: project.encode(name),
            ev.AUTOMATION_DATA: _encode(template[ev.AUTOMATION_DATA], checked),
        },
    )
    link = LINK.pack(0, channel, 0, target, 8, 0x1D5)
    project.events.insert(project.find(ev.CHANNEL_NEW), (ev.AUTOMATION_LINK, link))
    return channel
