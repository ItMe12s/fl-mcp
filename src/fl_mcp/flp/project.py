"""A project file: loading, saving and looking things up. The other modules edit it."""

from __future__ import annotations

import itertools
import math
import os
import struct
import tempfile
from collections.abc import Iterator
from copy import copy
from pathlib import Path

from fl_mcp.flp import events as ev
from fl_mcp.flp.events import Event, FlpError, number


class FlpProject:
    def __init__(self, data: bytes) -> None:
        if data[:4] != b"FLhd":
            raise FlpError("Not an FL Studio project file")
        header_end = 8 + number(data[4:8])
        self._format, self.channel_count, self.ppq = struct.unpack_from("<hHH", data, 8)
        self._header_extra = data[14:header_end]
        if data[header_end : header_end + 4] != b"FLdt":
            raise FlpError("Corrupt project file: data chunk not found")
        start = header_end + 8
        end = start + number(data[header_end + 4 : start])
        if end > len(data):
            raise FlpError("Corrupt project file: it is truncated")
        self.events: list[Event] = ev.parse(data[start:end])
        self._trailing = data[end:]

    @classmethod
    def load(cls, path: str | os.PathLike) -> FlpProject:
        return cls(Path(path).read_bytes())

    def copy(self) -> FlpProject:
        """One to change on its own. Events are never changed in place, so they are shared."""
        other = copy(self)
        other.events = [*self.events]
        return other

    def to_bytes(self) -> bytes:
        header = struct.pack("<hHH", self._format, self.channel_count, self.ppq)
        return ev.to_file(self.events, self.version, header + self._header_extra, self._trailing)

    def save(self, path: str | os.PathLike) -> None:
        """Replace the file in one step, so a crash cannot leave half of it."""
        handle, temp = tempfile.mkstemp(suffix=".tmp", dir=Path(path).resolve().parent)
        try:
            with os.fdopen(handle, "wb") as out:
                out.write(self.to_bytes())
            os.replace(temp, path)
        finally:
            Path(temp).unlink(missing_ok=True)

    # Lookups

    def find(self, event_id: int, start: int = 0, end: int | None = None) -> int | None:
        """Index of the first event with this id."""
        stop = len(self.events) if end is None else end
        return next((k for k in range(start, stop) if self.events[k][0] == event_id), None)

    def value(self, event_id: int, default: int = 0) -> int:
        k = self.find(event_id)
        return default if k is None else number(self.events[k][1])

    def set_value(self, event_id: int, value: int) -> None:
        """Change an event that must exist, keeping its size."""
        k = self.find(event_id)
        if k is None:
            raise FlpError(f"The project has no event {event_id}")
        self.events[k] = (event_id, value.to_bytes(len(self.events[k][1]), "little"))

    @property
    def version(self) -> ev.Version:
        k = self.find(ev.VERSION)
        return () if k is None else ev.parse_version(self.events[k][1])

    @property
    def _codec(self) -> str:
        return "utf-16-le" if self.version >= (11, 5) else "cp1252"

    def decode(self, payload: bytes) -> str:
        return payload.decode(self._codec, "replace").rstrip("\0")

    def encode(self, text: str) -> bytes:
        return (text + "\0").encode(self._codec, "replace")

    @property
    def title(self) -> str:
        """The title in the project's info."""
        k = self.find(ev.TITLE)
        return "" if k is None else self.decode(self.events[k][1])

    # Time

    @property
    def tempo(self) -> float:
        value = self.value(ev.TEMPO)
        if not value:
            raise FlpError("The project has no tempo event")
        return value / 1000

    @property
    def current_pattern(self) -> int:
        return self.value(ev.CURRENT_PATTERN, 1)

    @property
    def bar_beats(self) -> float:
        return 4 * self.value(ev.TIMESIG_NUM, 4) / self.value(ev.TIMESIG_DEN, 4)

    def whole_bars(self, beats: float) -> float:
        """The length in beats, rounded up to bars, at least one."""
        # Added up offsets carry float noise that must not make another bar
        return max(1, math.ceil(beats / self.bar_beats - 1e-6)) * self.bar_beats

    def ticks(self, beats: float, what: str = "Position", minimum: int = 0) -> int:
        if not math.isfinite(beats):
            raise FlpError(f"{what} must be a number of beats, got {beats}")
        ticks = round(beats * self.ppq)
        if ticks < minimum:
            raise FlpError(f"{what} must be {'positive' if minimum else '0 or more'}, got {beats}")
        return ticks

    # Blocks of events

    def channel_blocks(self) -> dict[int, tuple[int, int]]:
        """Channel index to its range of events."""
        blocks = {}
        starts = (ev.CHANNEL_NEW, ev.PATTERN_NEW, ev.ARRANGEMENT_NEW)
        marks = [k for k, (event_id, _) in enumerate(self.events) if event_id in starts]
        for start, end in itertools.pairwise([*marks, len(self.events)]):
            event_id, payload = self.events[start]
            if event_id == ev.CHANNEL_NEW:
                blocks[number(payload)] = (start, end)
        return blocks

    def channel_block(self, channel: int) -> tuple[int, int]:
        blocks = self.channel_blocks()
        if channel not in blocks:
            raise FlpError(f"No channel {channel}; channels: {list(blocks)}")
        return blocks[channel]

    def channel_type(self, channel: int) -> int:
        """The type of a channel that must exist, without reading all the others."""
        start, end = self.channel_block(channel)
        return number(dict(self.events[start:end]).get(ev.CHANNEL_TYPE, b""))

    def channels(self) -> dict[int, dict]:
        """Channel index to type, name, sample file, mixer track and whether it is on."""
        out = {}
        for index, (start, end) in self.channel_blocks().items():
            found = dict(self.events[start:end])
            target = found.get(ev.CHANNEL_TARGET, found.get(ev.CHANNEL_TARGET_OLD, b""))
            out[index] = {
                "type": number(found.get(ev.CHANNEL_TYPE, b"")),
                "name": self.decode(found.get(ev.CHANNEL_NAME, b"")) or f"Channel {index}",
                "sample": self.decode(found.get(ev.SAMPLE_PATH, b"")),
                "mixer_track": number(target),
                "enabled": found.get(ev.CHANNEL_ENABLED) != b"\0",
            }
        return out

    def pattern_events(self) -> Iterator[tuple[int, int, bytes]]:
        """(pattern number, event id, payload) of everything stored for patterns."""
        current = None
        for event_id, payload in self.events:
            if event_id == ev.PATTERN_NEW:
                current = number(payload)
                yield current, event_id, payload
            elif event_id not in ev.PATTERN_EVENTS:
                current = None
            elif current is not None:
                yield current, event_id, payload

    def patterns(self) -> dict[int, str]:
        """Pattern number to name, for every pattern stored in the project."""
        names: dict[int, str] = {}
        for pattern, event_id, payload in self.pattern_events():
            names.setdefault(pattern, f"Pattern {pattern}")
            if event_id == ev.PATTERN_NAME:
                names[pattern] = self.decode(payload)
        return dict(sorted(names.items()))

    def arrangement_blocks(self) -> dict[int, tuple[int, int]]:
        new = ev.ARRANGEMENT_NEW
        starts = [k for k, (event_id, _) in enumerate(self.events) if event_id == new]
        if not starts:
            return {0: (0, len(self.events))}
        ends = [*starts[1:], len(self.events)]
        return {number(self.events[s][1]): (s, e) for s, e in zip(starts, ends, strict=True)}

    def arrangement(self, index: int | None = None) -> int:
        """The given arrangement if it exists, the current one for None."""
        index = self.value(ev.CURRENT_ARRANGEMENT) if index is None else index
        known = list(self.arrangement_blocks())
        if index not in known:
            raise FlpError(f"No arrangement {index}; the project has {known}")
        return index
