"""Small FL Studio projects generated in code, so tests need no FL Studio."""

import struct

from fl_mcp.flp import FlpProject, channels
from fl_mcp.flp import events as ev

PPQ = 96


def text(value: str) -> bytes:
    return (value + "\0").encode("utf-16-le")


def u16(value: int) -> bytes:
    return struct.pack("<H", value)


def note(position: int, length: int, channel: int = 0, key: int = 60) -> bytes:
    """A note record with FL's default property bytes."""
    return struct.pack("<IHHIHH", position, 0x4000, channel, length, key, 0) + bytes.fromhex(
        "7800400040648080"
    )


def sampler_channel(index: int, name: str) -> list:
    block = dict.fromkeys([ev.CHANNEL_NEW, ev.CHANNEL_NAME])
    block |= {ev.CHANNEL_NEW: u16(index), ev.CHANNEL_NAME: text(name)}
    return [(i, block.get(i, payload)) for i, payload in channels.template("sampler")]


def effect(name: str, track: int, slot: int) -> list:
    """The events of an effect in a slot, without the marker that ends the slot."""
    return [
        (ev.PLUGIN_ID, text(name)),
        (ev.PLUGIN_WRAPPER, struct.pack("<II", track, slot) + b"window"),
        (ev.CHANNEL_NAME, text(name)),
        (ev.PLUGIN_STATE, bytes(169) if name == "Fruity Limiter" else b"state of " + name.encode()),
    ]


def mixer_events(tracks: int, effects: dict, track_event: bool, routes: dict | None) -> list:
    """`effects` is {(track, slot): name}. `track_event` adds what FL 26 puts before slot 0.

    With `routes`, {source: targets}, these are the mixer's tracks as FL 26 adds them, the
    last one its hidden "Current".
    """
    events = [] if routes is None else [(ev.TRACK_COUNT, u16(tracks))]
    for track in range(tracks):
        events.append((ev.MIXER_TRACK, bytes(12)))
        if track_event:
            events.append((53, b"\x0a"))
        for slot in range(10):
            if name := effects.get((track, slot)):
                events += effect(name, track, slot)
            events.append((ev.MIXER_SLOT, u16(slot)))
        if routes is not None:
            on = bytes(target in routes.get(track, [0]) for target in range(tracks))
            events += [(ev.TRACK_ROUTES, on), (ev.TRACK_OUTPUT, b"\xff" * 4)]
    return events


def build(
    version: str = "26.1.4.5589",
    playlist: bytes = b"",
    names: tuple = ("Kick",),
    effects: dict | None = None,
    track_event: bool = False,
    tracks: int = 3,
    routes: dict | None = None,
) -> bytes:
    """One pattern called "Drums", sampler channels, one arrangement and a mixer.

    The pattern holds a note of half a beat at 0 and a step at tick 400, both on channel 0.
    """
    parts = ev.parse_version(version.encode())
    events = [
        (ev.VERSION, version.encode() + b"\0"),
        (ev.SHORT_172, b"\x01\x00\x00" if parts >= (25,) else b"\x01\x00\x00\xc0"),
        (ev.TEMPO, struct.pack("<I", 120_000)),
        (ev.TIMESIG_NUM, b"\x04"),
        (ev.TIMESIG_DEN, b"\x04"),
        (ev.SONG_MODE, b"\x01"),
        (ev.CURRENT_PATTERN, u16(1)),
        (ev.PATTERN_NEW, u16(1)),
        (ev.NOTES, note(0, 48) + note(400, 0)),
        (ev.PATTERN_NEW, u16(1)),
        (ev.PATTERN_NAME, text("Drums")),
    ]
    for index, name in enumerate(names):
        events += sampler_channel(index, name)
    events += [
        (250, b"unknown event" * 20),
        (ev.ARRANGEMENT_NEW, u16(0)),
        (ev.ARRANGEMENT_NAME, text("Arrangement")),
        (ev.PLAYLIST, playlist),
        (ev.PLAYLIST_TRACK, bytes(70)),
        (ev.CURRENT_ARRANGEMENT, u16(0)),
        *mixer_events(tracks, effects or {}, track_event, routes),
    ]
    header = struct.pack("<hHH", 0, len(names), PPQ)
    return ev.to_file(events, parts, header)


def project(**options) -> FlpProject:
    return FlpProject(build(**options))


def reload(edited: FlpProject) -> FlpProject:
    return FlpProject(edited.to_bytes())


def payload(edited: FlpProject, event_id: int) -> bytes:
    return next(value for key, value in edited.events if key == event_id)
