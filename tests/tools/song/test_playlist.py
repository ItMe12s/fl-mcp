"""Playlist, marker and time selection tools against a fake arrangement."""

import arrangement
import general
import playlist
import pytest
import transport
import ui

from fl_mcp.tools.song.playlist import (
    fl_add_markers,
    fl_get_playlist,
    fl_go_to_marker,
    fl_select_time,
    fl_set_playlist_track,
)

STOCK = 0x485156
PPQ = 96


class Song:
    def __init__(self):
        self.tracks = {
            i: {"name": f"Track {i}", "color": STOCK, "mute": False, "solo": False}
            for i in range(1, 6)
        }
        self.markers = {}  # ticks: name
        self.ticks = 0
        self.playing = False
        self.mode = 0
        self.selection = (-1, -1)
        self.focused = False
        self.wraps = True

    def add(self, ticks, name):
        if self.markers.pop(ticks, None) is None:  # FL's call is a toggle
            self.markers[ticks] = name

    def name(self, i):
        times = sorted(self.markers)
        return self.markers[times[i]] if i < len(times) else ""

    def jump(self, delta, _select):
        later = [t for t in sorted(self.markers) if t > self.ticks]
        if later:
            self.ticks = later[0]
        elif self.wraps and self.markers:
            self.ticks = min(self.markers)

    def select(self, start, end):
        if self.focused:
            self.selection = (start, end)


@pytest.fixture
def fl(monkeypatch):
    song = Song()

    def get(key):
        return lambda i: song.tracks[i][key]

    def put(key):
        return lambda i, value: song.tracks[i].update({key: value})

    def toggle(key):
        return lambda i: song.tracks[i].update({key: not song.tracks[i][key]})

    fakes = {
        playlist: {
            "trackCount": lambda: len(song.tracks),
            "getTrackName": get("name"),
            "setTrackName": put("name"),
            "getTrackColor": get("color"),
            "setTrackColor": put("color"),
            "isTrackMuted": get("mute"),
            "muteTrack": toggle("mute"),
            "isTrackSolo": get("solo"),
            "soloTrack": toggle("solo"),
        },
        arrangement: {
            "getMarkerName": song.name,
            "addAutoTimeMarker": song.add,
            "jumpToMarker": song.jump,
            "selectionStart": lambda: song.selection[0],
            "selectionEnd": lambda: song.selection[1],
            "selectionSet": song.select,
            "selectionClear": lambda: song.select(-1, -1),
        },
        transport: {
            "isPlaying": lambda: song.playing,
            "start": lambda: setattr(song, "playing", not song.playing),
            "getLoopMode": lambda: song.mode,
            "setLoopMode": lambda: setattr(song, "mode", 1 - song.mode),
            "getSongPos": lambda m: song.ticks if m == 2 else 1000,
            "setSongPos": lambda t, _m: setattr(song, "ticks", t),
        },
        general: {"getRecPPQ": lambda: PPQ, "getRecPPB": lambda: PPQ * 4},
        ui: {"setFocused": lambda _w: setattr(song, "focused", True)},
    }
    for module, functions in fakes.items():
        for name, fn in functions.items():
            monkeypatch.setattr(module, name, fn, raising=False)
    monkeypatch.setattr("mixer.getCurrentTempo", lambda *_: 120000)
    return song


def test_only_changed_tracks_are_listed(fl):
    fl.tracks[2]["name"] = "Drums"
    fl.tracks[3]["color"] = 0xFF0000
    fl.tracks[4]["mute"] = True
    fl.tracks[5]["solo"] = True
    found = fl_get_playlist()
    assert found["count"] == 5 and not found["unlisted_muted"]
    assert [t["track"] for t in found["tracks"]] == [2, 3, 4, 5]
    assert set(found["tracks"][0]) == {"track", "name", "color"}
    assert found["tracks"][2]["mute"] is True


def test_a_solo_does_not_list_every_muted_track(fl):
    for i in (1, 2, 3, 4):
        fl.tracks[i]["mute"] = True
    fl.tracks[5]["solo"] = True
    found = fl_get_playlist()
    assert found["unlisted_muted"]
    assert [t["track"] for t in found["tracks"]] == [5]


def test_set_track_toggles_only_when_needed(fl):
    for _ in range(2):
        info = fl_set_playlist_track(2, name="Bass", color="#102030", mute=True, solo=True)
    assert info == {"track": 2, "name": "Bass", "color": "#102030", "mute": True, "solo": True}
    assert fl_set_playlist_track(2, mute=False) == {"track": 2, "name": "Bass", "mute": False}


@pytest.mark.parametrize("track", [0, -1, 6])
def test_track_range(fl, track):
    with pytest.raises(RuntimeError, match="1..5"):
        fl_set_playlist_track(track, name="x")


def test_set_track_needs_something(bridge):
    with pytest.raises(ValueError):
        fl_set_playlist_track(1)
    assert not bridge


def test_markers_by_beat_and_seconds(fl):
    result = fl_add_markers([{"name": "Drop", "seconds": 8}, {"name": "Intro", "beat": 0}])
    assert result["added"][0] == {"name": "Drop", "beat": 16, "seconds": 8}
    assert fl.markers == {0: "Intro", 16 * PPQ: "Drop"}
    assert fl_get_playlist()["markers"] == [
        {"index": 0, "name": "Intro"},
        {"index": 1, "name": "Drop"},
    ]


def test_adding_onto_a_marker_keeps_it(fl):
    fl.markers = {0: "Intro", 16 * PPQ: "Drop", 32 * PPQ: "Outro"}
    with pytest.raises(ValueError, match="already has the marker 'Drop'"):
        fl_add_markers([{"name": "Break", "beat": 16}])
    assert fl.markers == {0: "Intro", 16 * PPQ: "Drop", 32 * PPQ: "Outro"}


@pytest.mark.parametrize(
    "markers",
    [
        [],
        [{"name": "", "beat": 1}],
        [{"name": "a"}],
        [{"name": "a", "beat": 1, "seconds": 1}],
        [{"name": "a", "beat": -1}],
        [{"name": "a", "beat": 2}, {"name": "b", "seconds": 1}],
    ],
)
def test_bad_markers_add_nothing(fl, markers):
    with pytest.raises(ValueError):
        fl_add_markers(markers)
    assert not fl.markers


@pytest.mark.parametrize("wraps", [True, False])
@pytest.mark.parametrize("beats", [(0, 8, 16), (4, 8, 16), (0,), (4,)])
def test_go_to_marker(fl, beats, wraps):
    fl.wraps = wraps
    fl.markers = {beat * PPQ: f"M{beat}" for beat in beats}
    fl.ticks, fl.playing = 999, True
    for index, beat in enumerate(beats):
        assert fl_go_to_marker(index)["position_beats"] == beat
        assert fl_go_to_marker(f"m{beat}")["marker"] == f"M{beat}"
    assert fl.playing and fl.mode == 1


@pytest.mark.parametrize("wanted", [1, -1, "nope"])
def test_unknown_marker(fl, wanted):
    fl.markers = {0: "Intro"}
    with pytest.raises(ValueError, match="Intro"):
        fl_go_to_marker(wanted)


def test_select_time_focuses_the_playlist_and_clears(fl):
    assert fl_select_time(4, 8) == {"start_beat": 4, "end_beat": 8}
    assert fl.selection == (4 * PPQ, 8 * PPQ)
    assert fl_select_time() == {"start_beat": None, "end_beat": None}


@pytest.mark.parametrize("bad", [(1, None), (None, 2), (-1, 2), (4, 4)])
def test_select_time_range(bridge, bad):
    with pytest.raises(ValueError):
        fl_select_time(*bad)
    assert not bridge
