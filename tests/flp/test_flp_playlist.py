"""Playlist clips, record layouts and automation clips."""

import struct

import pytest

from fl_mcp.flp import FlpError, FlpProject, automation, channels, notes, playlist
from fl_mcp.flp import events as ev
from tests.flp.test_flp import NEW_FILES, needs_fl
from tests.flp_builder import PPQ, build, payload, project, reload

POINTS = [
    {"beat": 0, "value": 0.2},
    {"beat": 2, "value": 1.0, "tension": -0.5},
    {"beat": 6, "value": 0.0, "tension": 0.5},
]


def clip(track: int, start_beat: float, **extra) -> dict:
    return {"pattern": 1, "track": track, "start_beat": start_beat, **extra}


def records(found: FlpProject) -> list[bytes]:
    return ev.split(payload(found, ev.PLAYLIST), playlist.record_size(found))


@pytest.mark.parametrize(
    ("version", "size"),
    [
        ("21.2.0.1", 60),
        ("24.1.2.1", 60),
        ("24.2.99.1", 80),
        ("25.2.0.1", 80),
        ("26.1.4.1", 88),
        ("26.2.3.1", 88),
    ],
)
def test_clip_record_size_of_each_version(version, size):
    found = project(version=version)
    assert playlist.add(found, [clip(3, 4, mute=True)]) == ["3@4"]
    assert len(payload(found, ev.PLAYLIST)) == size
    assert playlist.read(reload(found)) == [
        {
            "clip": "3@4",
            "track": 3,
            "start_beat": 4.0,
            "length_beats": 8.0,
            "mute": True,
            "kind": "pattern",
            "pattern": 1,
            "name": "Drums",
        }
    ]


def test_record_bytes_match_what_fl_26_writes():
    found = project()
    playlist.add(found, [clip(1, 1)])
    record = payload(found, ev.PLAYLIST)
    assert struct.unpack_from("<IHHIHHHHI", record) == (
        96,
        0x5000,
        0x5001,
        768,
        499,
        0,
        120,
        64,
        0x80806440,
    )
    assert record[24:32] == b"\xff" * 8
    assert record[64:72] == struct.pack("<d", 1.0)
    assert record[76:80] == b"\xff" * 4


def test_a_new_major_version_needs_clips_that_prove_the_size():
    with pytest.raises(FlpError, match="27"):
        playlist.add(project(version="27.0.0.1"), [clip(1, 0)])
    known = project()
    playlist.add(known, [clip(1, 0)])
    found = project(version="27.0.0.1", playlist=payload(known, ev.PLAYLIST))
    playlist.add(found, [clip(2, 0)])
    assert len(payload(found, ev.PLAYLIST)) == 2 * 88


def test_longer_records_keep_their_extra_bytes():
    known = project()
    playlist.add(known, [clip(1, 0)])
    old = payload(known, ev.PLAYLIST) + b"ABCDEFGH"
    found = project(version="26.9.0.1", playlist=old)
    playlist.add(found, [clip(2, 8)])
    data = payload(found, ev.PLAYLIST)
    assert len(data) == 2 * 96
    assert data[:96] == old
    assert data[-8:] == b"ABCDEFGH"


def test_fl_20_clips_are_read_but_not_edited():
    record = struct.pack("<IHHIHHHHIII", 0, 0x5000, 0x5001, 384, 499, 0, 120, 64, 0, 0, 0)
    found = project(version="20.8.3.1", playlist=record)
    assert playlist.read(found)[0]["clip"] == "1@0"
    for edit in (
        lambda: playlist.remove(found, ["1@0"]),
        lambda: playlist.add(found, [clip(2, 0)]),
        lambda: playlist.edit(found, [{"clip": "1@0", "mute": True}]),
        lambda: playlist.split(found, "1@0", [1]),
    ):
        with pytest.raises(FlpError, match="FL Studio 21"):
            edit()


def test_a_clip_longer_than_its_pattern_is_repeated():
    found = project()  # the pattern is 8 beats long
    assert playlist.add(found, [clip(1, 0, length_beats=18, offset_beats=2)]) == [
        "1@0",
        "1@6",
        "1@14",
    ]
    assert [(c["length_beats"], c.get("offset_beats")) for c in playlist.read(found)] == [
        (6, 2),
        (8, None),
        (4, 0),  # cut off, so trimmed
    ]
    with pytest.raises(FlpError, match="below"):
        playlist.add(found, [clip(2, 0, offset_beats=8)])


def test_a_clip_of_an_existing_audio_channel():
    found = audio_project()
    assert playlist.add(found, [{"channel": 1, "track": 2, "start_beat": 0, "length_beats": 2}])


def test_clips_at_one_position_get_numbered_names():
    found = project()
    assert playlist.add(found, [clip(2, 4), clip(2, 4), clip(2, 4, length_beats=1)]) == [
        "2@4",
        "2@4#2",
        "2@4#3",
    ]
    playlist.edit(found, [{"clip": "2@4#2", "mute": True}])
    assert [(c["clip"], c["mute"]) for c in playlist.read(found)] == [
        ("2@4", False),
        ("2@4#2", True),
        ("2@4#3", False),
    ]
    playlist.remove(found, ["2@4"])
    assert [(c["clip"], c["mute"]) for c in playlist.read(found)] == [
        ("2@4", True),
        ("2@4#2", False),
    ]


def test_edit_moves_resizes_and_unmutes():
    found = project()
    playlist.add(found, [clip(1, 0, mute=True), clip(2, 8)])
    names = playlist.edit(
        found, [{"clip": "1@0", "track": 500, "start_beat": 16.5, "length_beats": 2, "mute": False}]
    )
    assert names == ["500@16.5"]
    assert [c["start_beat"] for c in playlist.read(found)] == [8, 16.5]  # stored in order
    moved = playlist.read(reload(found))[1]
    assert (moved["track"], moved["length_beats"], moved["mute"]) == (500, 2, False)
    assert moved["offset_beats"] == 0  # trimmed, or FL would stretch it back


def test_a_trim_keeps_its_end_in_step_with_the_length():
    found = project()
    playlist.add(found, [clip(1, 0, offset_beats=1, length_beats=4)])
    assert struct.unpack_from("<II", payload(found, ev.PLAYLIST), 24) == (PPQ, 5 * PPQ)
    playlist.edit(found, [{"clip": "1@0", "length_beats": 2}])
    assert struct.unpack_from("<II", payload(found, ev.PLAYLIST), 24) == (PPQ, 3 * PPQ)
    playlist.edit(found, [{"clip": "1@0", "offset_beats": 0}])
    assert playlist.read(found)[0]["offset_beats"] == 0


@pytest.mark.parametrize("offset", [0, 1.5])
def test_split_parts_join_seamlessly(offset):
    found = project()
    playlist.add(found, [clip(1, 4, length_beats=6, offset_beats=offset), clip(2, 0)])
    names = playlist.split(found, "1@4", [9, 6, 9])
    assert names == ["1@4", "1@6", "1@9"]
    parts = [c for c in playlist.read(reload(found)) if c["track"] == 1]
    assert [(c["start_beat"], c["length_beats"], c["offset_beats"]) for c in parts] == [
        (4, 2, offset),
        (6, 3, offset + 2),
        (9, 1, offset + 5),
    ]


@pytest.mark.parametrize("beats", [[], [4], [12], [3], [6, 13]])
def test_a_split_outside_the_clip_is_refused(beats):
    found = project()
    playlist.add(found, [clip(1, 4, length_beats=8)])
    data = found.to_bytes()
    with pytest.raises(FlpError, match="inside"):
        playlist.split(found, "1@4", beats)
    assert found.to_bytes() == data


@pytest.mark.parametrize(
    "bad",
    [
        {"pattern": 9},
        {"track": 0},
        {"track": 501},
        {"track": 1.5},
        {"start_beat": -1},
        {"length_beats": 0},
        {"offset_beats": -1},
        {"pattern": None},
        {"pattern": None, "channel": 0},
        {"channel": 0},
    ],
)
def test_one_bad_clip_stores_no_clip(bad):
    found = project()
    with pytest.raises(FlpError):
        playlist.add(found, [clip(1, 0), clip(1, 0) | bad])
    assert playlist.read(found) == []


def test_unknown_clip_and_arrangement_are_refused():
    found = project()
    for call in (
        lambda: playlist.remove(found, ["1@0"]),
        lambda: playlist.read(found, 3),
        lambda: playlist.add(found, [clip(1, 0)], 3),
    ):
        with pytest.raises(FlpError):
            call()


def test_clips_of_one_arrangement_leave_the_other_alone():
    found = project()
    playlist.add(found, [clip(1, 0)])
    other = playlist.clone_arrangement(found, 0, "B", empty=False)
    playlist.add(found, [clip(2, 0)], other)
    playlist.remove(found, ["1@0"], other)
    assert [c["clip"] for c in playlist.read(found, 0)] == ["1@0"]
    assert [c["clip"] for c in playlist.read(found, other)] == ["2@0"]
    assert channels.remove_pattern(found, 1) == 2


def test_a_name_says_the_exact_beat():
    assert playlist.add(project(), [clip(1, 1000.125)]) == ["1@1000.125"]


# Audio clips. FL stores their trim in milliseconds (checked against FL's demo songs:
# end - start is the clip's length in beats times 60000 / tempo), automation clips in beats.


def audio_project(start_ms: float = -1.0, end_ms: float = -1.0) -> FlpProject:
    """One audio clip of 4 beats at beat 0, at 120 BPM so a beat is 500 ms."""
    found = project()
    playlist.add(
        found, [{"audio_file": "C:/s/loop.wav", "seconds": 2.0, "track": 1, "start_beat": 0}]
    )
    record = bytearray(payload(found, ev.PLAYLIST))
    struct.pack_into("<ff", record, 24, start_ms, end_ms)
    k = found.find(ev.PLAYLIST)
    found.events[k] = (ev.PLAYLIST, bytes(record))
    return found


def trims(found: FlpProject) -> list[tuple]:
    return [struct.unpack_from("<ff", record, 24) for record in records(found)]


def test_audio_clip_length_comes_from_its_seconds():
    found = audio_project()
    only = playlist.read(found)[0]
    assert (only["kind"], only["name"], only["length_beats"]) == ("audio", "loop", 4)
    assert "offset_beats" not in only
    playlist.edit(found, [{"clip": "1@0", "mute": True}])
    assert trims(found) == [(-1.0, -1.0)]


def test_audio_trim_is_read_in_beats():
    assert playlist.read(audio_project(1000, 3000))[0]["offset_beats"] == 2


def test_muting_a_trimmed_audio_clip_keeps_its_trim():
    found = audio_project(1000, 3000)
    playlist.edit(found, [{"clip": "1@0", "mute": True}])
    assert trims(found) == [(1000, 3000)]


def test_split_audio_parts_join_seamlessly():
    found = audio_project()
    playlist.split(found, "1@0", [2])
    assert trims(found) == [(0, 1000), (1000, 2000)]


# FL gives an untrimmed clip its source's whole length when it loads the project

UNTRIMMED_PATTERN = (0xFFFFFFFF, 0xFFFFFFFF)
UNTRIMMED_CHANNEL = (-1.0, -1.0)


def pattern_trims(found: FlpProject) -> list[tuple]:
    return [struct.unpack_from("<II", record, 24) for record in records(found)]


@pytest.mark.parametrize(
    ("length", "trim"), [(4, (0, 4 * PPQ)), (8, UNTRIMMED_PATTERN), (None, UNTRIMMED_PATTERN)]
)
def test_only_a_shortened_pattern_clip_is_added_trimmed(length, trim):
    found = project()  # the pattern is 8 beats long
    playlist.add(found, [clip(1, 0, length_beats=length)])
    assert pattern_trims(found) == [trim]


def test_the_cut_off_last_repeat_is_added_trimmed():
    found = project()
    playlist.add(found, [clip(1, 0, length_beats=20)])
    assert pattern_trims(found) == [UNTRIMMED_PATTERN, UNTRIMMED_PATTERN, (0, 4 * PPQ)]


@pytest.mark.parametrize(
    ("length", "trim"),
    [(3, (0, 1500)), (5, (0, 2500)), (4, UNTRIMMED_CHANNEL), (None, UNTRIMMED_CHANNEL)],
)
def test_an_audio_file_clip_of_another_length_is_added_trimmed(length, trim):
    found = project()
    spec = {"audio_file": "C:/s/loop.wav", "seconds": 2.0, "track": 1, "start_beat": 0}
    playlist.add(found, [spec | {"length_beats": length}])
    assert trims(found) == [trim]


def test_a_clip_of_an_existing_audio_channel_is_added_trimmed():
    found = audio_project()  # the channel's whole length is not known from the project
    playlist.add(found, [{"channel": 1, "track": 2, "start_beat": 8, "length_beats": 4}])
    assert trims(found) == [UNTRIMMED_CHANNEL, (0, 2000)]


def test_a_shortened_automation_clip_stays_untrimmed():
    found, made = automated()
    playlist.add(found, [{"channel": made, "track": 2, "start_beat": 0, "length_beats": 2}])
    assert trims(found) == [UNTRIMMED_CHANNEL]
    playlist.edit(found, [{"clip": "2@0", "length_beats": 1}])
    assert trims(found) == [UNTRIMMED_CHANNEL]


def test_an_edit_trims_a_pattern_clip_only_when_it_gets_shorter():
    found = project()
    playlist.add(found, [clip(1, 0)])
    playlist.edit(found, [{"clip": "1@0", "length_beats": 8}])
    assert pattern_trims(found) == [UNTRIMMED_PATTERN]
    playlist.edit(found, [{"clip": "1@0", "length_beats": 4}])
    assert pattern_trims(found) == [(0, 4 * PPQ)]


@pytest.mark.parametrize(
    ("length", "trim"), [(4, UNTRIMMED_CHANNEL), (3, (0, 1500)), (5, (0, 2500))]
)
def test_an_edit_trims_an_audio_clip_only_when_its_length_changes(length, trim):
    found = audio_project()
    playlist.edit(found, [{"clip": "1@0", "length_beats": length}])
    assert trims(found) == [trim]


@needs_fl
def test_an_edit_of_nothing_changes_no_clip_of_a_demo_song():
    for path in NEW_FILES:
        found = FlpProject.load(path)
        for arrangement in found.arrangement_blocks():
            names = [c["clip"] for c in playlist.read(found, arrangement)]
            before = records_of(found, arrangement)
            if names:
                playlist.edit(found, [{"clip": name} for name in names], arrangement)
            assert records_of(found, arrangement) == before, path.name


def records_of(found: FlpProject, arrangement: int) -> bytes:
    start, end = found.arrangement_blocks()[arrangement]
    k = found.find(ev.PLAYLIST, start, end)
    return b"" if k is None else found.events[k][1]


# Automation


def automated(target: int = 0x70001FC0, points: list = POINTS):
    found = project()
    return found, automation.create(found, target, points, "Master vol")


def test_automation_is_created_linked_and_read_back():
    found, made = automated()
    playlist.add(found, [{"channel": made, "track": 2, "start_beat": 4}])
    found = reload(found)

    assert (made, found.channel_count) == (1, 2)
    assert found.channels()[1]["name"] == "Master vol"
    assert found.channels()[1]["type"] == ev.TYPE_AUTOMATION
    assert automation.targets(found, 1) == [0x70001FC0]
    assert automation.points(found, 1) == [{"tension": 0, **point} for point in POINTS]
    only = playlist.read(found)[0]
    assert (only["kind"], only["channel"], only["length_beats"]) == ("automation", 1, 8)
    assert payload(found, ev.PLAYLIST)[24:32] == struct.pack("<ff", -1, -1)
    ids = [event_id for event_id, _ in found.events]
    assert ids.index(ev.AUTOMATION_LINK) < ids.index(ev.CHANNEL_NEW)


def test_point_bytes_hold_deltas_and_the_sign_of_the_tension():
    found, made = automated()
    data = payload(found, ev.AUTOMATION_DATA)
    stored = [automation.POINT.unpack_from(data, 21 + 24 * n) for n in range(3)]
    assert struct.unpack_from("<I", data, 17) == (3,)
    assert [point[0] for point in stored] == [0, 2, 4]
    assert [point[3] >> 24 for point in stored] == [0, 0xFF, 0x01]


def test_set_points_keeps_header_and_tail_and_pads_from_beat_zero():
    found, made = automated()
    k = found.find(ev.AUTOMATION_DATA)
    old = found.events[k][1]
    tail = old[21 + 24 * 3 :]
    automation.set_points(found, made, [{"beat": 3, "value": 0.5}])
    new = found.events[k][1]
    assert new[:17] == old[:17]
    assert new[21 + 24 * 2 :] == tail
    assert [(p["beat"], p["value"]) for p in automation.points(found, made)] == [(0, 0.5), (3, 0.5)]
    automation.set_points(found, made, [{"beat": 0, "value": 1}])
    assert [p["beat"] for p in automation.points(found, made)] == [0, 1]


@pytest.mark.parametrize(
    "points",
    [
        [],
        [{"beat": 0, "value": 2}],
        [{"beat": -1, "value": 0}],
        [{"beat": float("inf"), "value": 0}],
        [{"beat": 0, "value": float("nan")}],
        [{"beat": 2, "value": 0}, {"beat": 1, "value": 0}],
        [{"beat": 0, "value": 0, "tension": 2}],
    ],
)
def test_bad_points_add_no_channel(points):
    found = project()
    with pytest.raises(FlpError):
        automation.create(found, 5, points, "a")
    assert found.to_bytes() == build()


def test_points_of_another_channel_are_refused():
    with pytest.raises(FlpError, match="not an automation"):
        automation.points(project(), 0)


def test_writing_points_back_keeps_the_curve_shape():
    found, made = automated()
    k = found.find(ev.AUTOMATION_DATA)
    data = bytearray(found.events[k][1])
    struct.pack_into("<I", data, 21 + 24 + 20, 0x0200000A)
    found.events[k] = (ev.AUTOMATION_DATA, bytes(data))
    automation.set_points(found, made, automation.points(found, made))
    assert struct.unpack_from("<I", found.events[k][1], 21 + 24 + 20)[0] & 0xFF == 0x0A


def test_a_pattern_clip_uses_the_length_of_its_notes():
    found = project()
    notes.write(found, 2, 0, [{"midi": 60, "time": 4, "duration": 1}])
    playlist.add(found, [{"pattern": 2, "track": 1, "start_beat": 0}])
    assert playlist.read(found)[0]["length_beats"] == 8
