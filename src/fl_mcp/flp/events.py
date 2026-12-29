"""The events an FL Studio project file consists of: ids, record layouts, reading and writing.

Events are kept as (id, payload) pairs and written back untouched unless an edit needs them.
"""

import struct

# One byte
CHANNEL_ENABLED = 0
SONG_MODE = 9
TIMESIG_NUM = 17
TIMESIG_DEN = 18
CHANNEL_TYPE = 21
CHANNEL_TARGET_OLD = 22  # mixer track, before CHANNEL_TARGET
# Two bytes
CHANNEL_NEW = 64
PATTERN_NEW = 65
CURRENT_PATTERN = 67
LAYER_CHILD = 94
MIXER_SLOT = 98  # ends the events of one effect slot
ARRANGEMENT_NEW = 99
CURRENT_ARRANGEMENT = 100
TRACK_COUNT = 103  # with master and "Current", only from an FL that adds tracks when needed
CHANNEL_TARGET = 104
# Four bytes
CHANNEL_GROUP = 145
CHANNEL_FILTER = 146  # the group the rack shows, -1 is all
TRACK_OUTPUT = 147  # ends a mixer track
TEMPO = 156
PATTERN_LENGTH = 164  # ticks, only for patterns with a set length
SHORT_172 = 172
# Any size
PATTERN_NAME = 193
TITLE = 194
SAMPLE_PATH = 196
VERSION = 199
PLUGIN_ID = 201
CHANNEL_NAME = 203  # also the name of an effect in a slot
PLUGIN_WRAPPER = 212
PLUGIN_STATE = 213
START_CONTROLS = 216
CHANNEL_LEVELS = 219  # pan, volume, pitch, then the filter
PATTERN_CONTROLS = 223
NOTES = 224
MIXER_SETTINGS = 225
REMOTE_LINK = 226
AUTOMATION_LINK = 227
LINK_FORMULA = 230  # text, belongs to the link in front of it
PLAYLIST = 233
AUTOMATION_DATA = 234
TRACK_ROUTES = 235  # one byte per target track, 1 is on
MIXER_TRACK = 236
PLAYLIST_TRACK = 238
CHANNEL_GROUP_NAME = 231  # one per group, CHANNEL_GROUP is an index into them
# A time marker: MARKER (position, kind in the top byte), then the others
MARKER = 148
MARKER_NUMERATOR = 33
MARKER_DENOMINATOR = 34
MARKER_NAME = 205
MARKER_EVENTS = {MARKER, MARKER_NUMERATOR, MARKER_DENOMINATOR, 45, 46, 101, 168, MARKER_NAME}
ARRANGEMENT_NAME = 241

# Everything FL writes after a PATTERN_NEW, before and after the channels
PATTERN_EVENTS = {
    NOTES,
    PATTERN_CONTROLS,
    160,
    161,
    PATTERN_NAME,
    150,
    157,
    158,
    25,
    26,
    162,
    PATTERN_LENGTH,
    52,
    171,
    252,
    253,
    *MARKER_EVENTS,  # a time marker inside the pattern
}

TYPE_SAMPLER, TYPE_INSTRUMENT, TYPE_LAYER, TYPE_AUDIO, TYPE_AUTOMATION = 0, 2, 3, 4, 5

PATTERN_ITEM = 0x5000  # playlist items above this are patterns, below it channels
CHANNEL_ITEMS = 0xFFF  # REC ids below this << 16 belong to channels

Event = tuple[int, bytes]
Version = tuple[int, ...]


class FlpError(ValueError):
    """The file or the requested edit is not something we can safely handle."""


def number(data: bytes) -> int:
    return int.from_bytes(data, "little")


def split(data: bytes, size: int) -> list[bytearray]:
    return [bytearray(data[at : at + size]) for at in range(0, len(data), size)]


def parse_version(payload: bytes) -> Version:
    text = payload.rstrip(b"\0").decode("ascii", "replace")
    try:
        return tuple(int(part) for part in text.split("."))
    except ValueError:
        return ()


def _fixed_size(event_id: int, version: Version) -> int | None:
    # FL 25 and 26 write event 172 with 3 bytes, although its id says 4
    if event_id == SHORT_172 and version[:1] >= (25,):
        return 3
    return None if event_id >= 192 else (1, 2, 4)[event_id // 64]


def parse(data: bytes) -> list[Event]:
    events: list[Event] = []
    version: Version = ()
    pos = 0
    while pos < len(data):
        event_id = data[pos]
        pos += 1
        size = _fixed_size(event_id, version)
        if size is None:
            size = shift = 0
            while True:
                byte = data[pos]
                pos += 1
                size |= (byte & 127) << shift
                shift += 7
                if byte < 128:
                    break
        payload = data[pos : pos + size]
        pos += size
        events.append((event_id, payload))
        if event_id == VERSION:
            version = parse_version(payload)
    if pos != len(data):
        raise FlpError("Corrupt project file: an event runs past the end of the data")
    return events


def serialize(events: list[Event], version: Version) -> bytes:
    out = bytearray()
    for event_id, payload in events:
        out.append(event_id)
        if _fixed_size(event_id, version) is None:
            size = len(payload)
            while size > 127:
                out.append(size & 127 | 128)
                size >>= 7
            out.append(size)
        out += payload
    return bytes(out)


def to_file(events: list[Event], version: Version, header: bytes, trailing: bytes = b"") -> bytes:
    body = serialize(events, version)
    return b"".join(
        (
            b"FLhd",
            struct.pack("<I", len(header)),
            header,
            b"FLdt",
            struct.pack("<I", len(body)),
            body,
            trailing,
        )
    )
