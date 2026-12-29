"""Time markers, layer channels and both kinds of groups, edited in the project file."""

import struct

import pytest

from fl_mcp.flp import FlpError, FlpProject, channels, markers, playlist
from fl_mcp.flp import events as ev
from fl_mcp.tools.song import clips
from fl_mcp.tools.song import playlist as tools
from fl_mcp.tools.sounds import library
from tests.flp_builder import PPQ, project, reload, text
from tests.tools.test_file_tools import Memory


def marker(beat: float, name: str, kind: int = 0, sig: tuple = (4, 4)) -> list:
    """A marker as FL 24 and later write it."""
    return [
        (ev.MARKER, struct.pack("<I", int(beat * PPQ) | kind << 24)),
        (33, bytes([sig[0]])),
        (34, bytes([sig[1]])),
        (46, b"\0"),
        (45, b"\0"),
        (168, bytes(4)),
        (101, bytes(2)),
        (ev.MARKER_NAME, text(name)),
    ]


def marked(*made: list):
    """A project with these markers, and one more inside its pattern."""
    found = project()
    at = found.find(ev.PATTERN_NAME) + 1
    found.events[at:at] = marker(1, "in pattern")
    at = found.find(ev.PLAYLIST) + 1
    found.events[at:at] = [event for one in made for event in one]
    return found


def test_markers_are_read_without_those_of_patterns():
    found = marked(marker(0, "Intro", 5), marker(6.5, "7/4", 8, (7, 4)))
    assert markers.read(found) == [
        {"marker": 0, "beat": 0, "name": "Intro", "type": "start"},
        {
            "marker": 1,
            "beat": 6.5,
            "name": "7/4",
            "type": "time_signature",
            "numerator": 7,
            "denominator": 4,
        },
    ]


def test_marker_edits_keep_every_other_byte():
    found = marked(marker(0, "Intro"), marker(8, "Drop"), marker(16, "Out", 3))
    before = list(found.events)
    markers.edit(found, [])
    assert found.events == before

    markers.edit(found, [{"marker": 1, "name": "Verse", "beat": 24.25}])
    out = reload(found)
    assert [(m["name"], m["beat"], m["type"]) for m in markers.read(out)] == [
        ("Intro", 0, "marker"),
        ("Out", 16, "marker_pause"),
        ("Verse", 24.25, "marker"),
    ]
    # the moved marker changed its position and name only, and went behind the others
    moved = marker(24.25, "Verse")
    at = before.index(marker(0, "Intro")[0])
    assert out.events == [
        *before[:at],
        *marker(0, "Intro"),
        *marker(16, "Out", 3),
        *moved,
        *before[at + 24 :],
    ]


def test_time_signatures_are_added_and_changed():
    found = project()
    markers.edit(found, [], [{"beat": 8, "numerator": 7, "denominator": 8}])
    markers.edit(found, [], [{"beat": 0, "numerator": 3, "denominator": 4}])
    out = reload(found)
    assert out.events[out.find(ev.PLAYLIST) + 1 : out.find(ev.PLAYLIST_TRACK)] == [
        *marker(0, "3/4", 8, (3, 4)),
        *marker(8, "7/8", 8, (7, 8)),
    ]
    markers.edit(out, [{"marker": 0, "numerator": 5}, {"marker": 1, "name": "bridge"}])
    markers.edit(out, [{"marker": 1, "denominator": 4}])
    assert [(m["name"], m["numerator"], m["denominator"]) for m in markers.read(out)] == [
        ("5/4", 5, 4),
        ("bridge", 7, 4),
    ]


def test_a_marker_without_a_name_event_can_be_named():
    found = marked(marker(4, "")[:1])
    markers.edit(found, [{"marker": 0, "name": "Drop"}])
    assert markers.read(reload(found))[0]["name"] == "Drop"


@pytest.mark.parametrize(
    ("edits", "signatures"),
    [
        ([{"marker": 2}], []),
        ([{"marker": 0, "delete": True}, {"marker": 0, "name": "x"}], []),
        ([{"marker": 0, "numerator": 3}], []),
        ([{"marker": 0, "beat": -1}], []),
        ([{"marker": 1, "denominator": 3}], []),
        ([{"marker": 1, "numerator": 0}], []),
        ([], [{"beat": 4, "numerator": 3, "denominator": 4}]),
        ([], [{"beat": 8, "numerator": 0, "denominator": 4}]),
    ],
)
def test_bad_marker_edits_are_refused(edits, signatures):
    found = marked(marker(0, "Intro"), marker(4, "3/4", 8, (3, 4)))
    before = list(found.events)
    with pytest.raises(FlpError):
        markers.edit(found, edits, signatures)
    assert found.events == before


def test_a_layer_is_a_sampler_block_of_type_3_with_its_children():
    found = project(names=("Kick", "Clap"))
    assert channels.add_layer(found, [1, 0, 1]) == 2
    out = reload(found)
    assert out.channel_count == 3
    assert out.channels()[2] | {"mixer_track": 0} == {
        "type": 3,
        "name": "Layer",
        "sample": "",
        "mixer_track": 0,
        "enabled": True,
    }
    start, end = out.channel_block(2)
    ids = [i for i, _ in out.events[start:end]]
    assert 132 not in ids
    assert ids[ids.index(ev.CHANNEL_TARGET) + 1 :][:2] == [ev.LAYER_CHILD] * 2
    assert channels.layers(out) == {2: [1, 0]}

    channels.set_layer(out, 2, [0])
    assert channels.layers(out) == {2: [0]}
    channels.remove(out, 0)  # the child goes, the layer stays


@pytest.mark.parametrize(("channel", "children"), [(0, [1]), (2, [2]), (2, [7])])
def test_a_bad_layer_is_refused(channel, children):
    found = project(names=("Kick", "Clap"))
    channels.add_layer(found, [0])
    before = list(found.events)
    with pytest.raises(FlpError):
        channels.set_layer(found, channel, children)
    assert found.events == before


def grouped_project() -> bytes:
    """Three channels in the groups Audio and Drums, the rack showing Drums; five tracks."""
    found = project(names=("a", "b", "c"))
    for channel, group in ((0, 0), (1, 1), (2, 1)):
        start, end = found.channel_block(channel)
        k = found.find(ev.CHANNEL_GROUP, start, end)
        found.events[k] = (ev.CHANNEL_GROUP, struct.pack("<I", group))
    at = found.find(ev.PATTERN_NEW)
    found.events[at:at] = [
        (ev.CHANNEL_GROUP_NAME, text("Audio")),
        (ev.CHANNEL_GROUP_NAME, text("Drums")),
        (ev.CHANNEL_FILTER, struct.pack("<i", 1)),
    ]
    k = found.find(ev.PLAYLIST_TRACK)
    found.events[k : k + 1] = [
        (ev.PLAYLIST_TRACK, struct.pack("<I", n) + bytes(66)) for n in range(1, 6)
    ]
    return found.to_bytes()


def shown(found) -> int:
    return struct.unpack("<i", found.events[found.find(ev.CHANNEL_FILTER)][1])[0]


def test_channel_groups_are_filled_renamed_and_deleted():
    found = FlpProject(grouped_project())
    assert channels.groups(found) == {"Audio": [0], "Drums": [1, 2]}
    channels.move_to_group(found, [0, 2], "Bass")
    assert channels.groups(found) == {"Audio": [], "Drums": [1], "Bass": [0, 2]}
    channels.rename_group(found, "Bass", "Low")
    channels.delete_group(found, "Audio")
    out = reload(found)
    assert channels.groups(out) == {"Drums": [1], "Low": [0, 2]}
    assert shown(out) == 0  # still Drums
    channels.delete_group(out, "Drums")
    assert channels.groups(out) == {"Low": [0, 2], "Unsorted": [1]}
    assert shown(out) == -1  # the shown group is gone: all
    for call in (
        lambda: channels.delete_group(out, "Unsorted"),
        lambda: channels.delete_group(out, "nope"),
        lambda: channels.rename_group(out, "Low", "Unsorted"),
    ):
        with pytest.raises(FlpError):
            call()


def test_grouping_tracks_sets_one_byte():
    found = FlpProject(grouped_project())
    before = list(found.events)
    playlist.group_tracks(found, [3, 4], True)
    assert playlist.grouped_tracks(found) == [3, 4]
    changed = [(a[1], b[1]) for a, b in zip(before, found.events, strict=True) if a != b]
    assert len(changed) == 2
    assert all([k for k in range(70) if a[k] != b[k]] == [46] for a, b in changed)
    playlist.group_tracks(found, [3, 4], False)
    assert found.events == before
    for tracks in ([1], [6], [0]):
        with pytest.raises(FlpError):
            playlist.group_tracks(found, tracks, True)


@pytest.fixture
def song(monkeypatch):
    memory = Memory(grouped_project())
    for module in (tools, clips, library):
        monkeypatch.setattr(module, "edit_open_project", memory.edit)
    monkeypatch.setattr(clips, "read_open_project", memory.read)
    return memory


def test_the_tools_edit_and_list(song):
    out = tools.fl_edit_markers(time_signatures=[{"beat": 4, "numerator": 3, "denominator": 4}])
    assert [m["name"] for m in out["markers"]] == ["3/4"]
    tools.fl_edit_markers(time_signatures=[{"beat": 8, "numerator": 4, "denominator": 4}])
    out = tools.fl_edit_markers(edits=[{"marker": 0, "name": "waltz"}])
    assert [m["name"] for m in out["markers"]] == ["waltz"]  # a rename: that one only
    out = tools.fl_edit_markers(edits=[{"marker": 1, "delete": True}])
    assert [m["name"] for m in out["markers"]] == ["waltz"]
    assert tools.fl_set_group(tracks=[2]) == {"grouped_tracks": [2]}
    out = tools.fl_set_group("Drums", new_name="Perc")
    assert out == {"channel_groups": {"Perc": [1, 2]}}
    assert tools.fl_set_group("Keys", channels=[0]) == {"channel_groups": {"Keys": [0]}}
    listed = clips.fl_get_clips()
    assert [m["name"] for m in listed["markers"]] == ["waltz"]
    assert listed["channel_groups"] == {"Audio": [], "Perc": [1, 2], "Keys": [0]}
    assert listed["grouped_tracks"] == [2]
    assert tools.fl_set_group("Keys", delete=True) == {"channel_groups": {"Unsorted": [0]}}
    out = clips.fl_delete(markers=[0])
    assert out["markers"] == [] and "markers" not in clips.fl_get_clips()


@pytest.mark.parametrize(
    "call",
    [
        lambda: tools.fl_edit_markers(),
        lambda: tools.fl_set_group(),
        lambda: tools.fl_set_group("Drums"),
        lambda: tools.fl_set_group(channels=[0]),
        lambda: tools.fl_set_group("Drums", channels=[0], delete=True),
        lambda: tools.fl_set_group("Drums", tracks=[2]),
        lambda: tools.fl_set_group("Drums", channels=[9]),
        lambda: clips.fl_delete(markers=[0]),
    ],
)
def test_bad_tool_requests_save_nothing(song, call):
    with pytest.raises(ValueError):
        call()
    assert song.saved == 0


def test_a_layer_channel_is_added_and_rewired(song, monkeypatch):
    def command(action, **params):
        return song.read().channels()[params["channel"]] if action == "channels.list" else None

    monkeypatch.setattr(library, "command", command)
    monkeypatch.setattr(library, "wait_for", lambda read, done, timeout=1.0: read())
    made = library.fl_add_channel(layer=[0, 1], name="Stack")
    assert (made["type"], made["name"], made["layer"]) == (3, "Stack", [0, 1])
    assert library.fl_replace_sound(3, layer=[2])["layer"] == [2]
    assert channels.layers(song.read()) == {3: [2]}
