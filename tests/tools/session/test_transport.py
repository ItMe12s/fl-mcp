"""Transport and overview tools against a fake FL."""

import arrangement
import channels
import general
import mixer
import patterns
import playlist
import pytest
import transport
import ui

from fl_mcp.tools.session.transport import fl_overview, fl_transport

PPQ = 96


@pytest.fixture
def fl(monkeypatch):
    """A transport that applies changes only when the state is read again, as FL does."""
    s = {
        "playing": False,
        "recording": False,
        "mode": 0,
        "ticks": 0,
        "tempo": 130000,
        "bar": 4,
        "metronome": False,
        "speed": None,
    }
    late = []

    def later(fn):
        return lambda *args: late.append(lambda: fn(*args))

    def read():
        while late:
            late.pop(0)()
        return s["playing"]

    def flip(key, value=lambda: None):
        return later(lambda *_: s.update({key: not s[key]}))

    monkeypatch.setattr(transport, "isPlaying", read)
    monkeypatch.setattr(transport, "isRecording", lambda: s["recording"])
    monkeypatch.setattr(transport, "start", flip("playing"))
    monkeypatch.setattr(transport, "stop", later(lambda: s.update(playing=False, ticks=0)))
    monkeypatch.setattr(transport, "record", flip("recording"))
    monkeypatch.setattr(transport, "getLoopMode", lambda: s["mode"])
    monkeypatch.setattr(transport, "setLoopMode", later(lambda: s.update(mode=1 - s["mode"])))
    monkeypatch.setattr(transport, "getSongPos", lambda m: s["ticks"] if m == 2 else 1500)
    monkeypatch.setattr(transport, "setSongPos", later(lambda t, m: s.update(ticks=t)))
    monkeypatch.setattr(transport, "getSongPosHint", lambda: "2:01:00")
    monkeypatch.setattr(transport, "getSongLength", lambda m: 768 if m == 2 else 4000)
    monkeypatch.setattr(transport, "setPlaybackSpeed", lambda v: s.update(speed=v))
    monkeypatch.setattr(transport, "globalTransport", flip("metronome"))
    monkeypatch.setattr(ui, "isMetronomeEnabled", lambda: s["metronome"])
    monkeypatch.setattr(mixer, "getCurrentTempo", lambda *_: s["tempo"])
    monkeypatch.setattr(general, "getRecPPQ", lambda: PPQ)
    monkeypatch.setattr(general, "getRecPPB", lambda: PPQ * s["bar"])
    monkeypatch.setattr(
        general, "processRECEvent", later(lambda _id, value, _flags: s.update(tempo=value))
    )
    monkeypatch.setattr(general, "setNumerator", lambda n: s.update(bar=n), raising=False)
    monkeypatch.setattr(general, "setDenominator", lambda n: None, raising=False)
    return s


def test_no_arguments_only_reports(fl, bridge):
    assert fl_transport() == {
        "playing": False,
        "recording": False,
        "mode": "pattern",
        "position_beats": 0,
        "position_seconds": 1.5,
        "position_text": "2:01:00",
        "song_length_beats": 8,
        "song_length_seconds": 4,
        "tempo": 130,
        "beats_per_bar": 4,
        "metronome": False,
    }
    assert bridge == ["transport.state"]


@pytest.mark.parametrize("raw", [130000, 130.0])
def test_tempo_in_either_unit(fl, raw):
    fl["tempo"] = raw
    assert fl_transport()["tempo"] == 130


def test_play_does_not_pause_and_late_values_are_waited_for(fl):
    assert fl_transport("play")["playing"]
    assert fl_transport("play")["playing"]
    assert not fl_transport("pause")["playing"]
    assert not fl_transport("pause")["playing"]


def test_record_toggles(fl):
    assert fl_transport("record")["recording"]
    assert not fl_transport("record")["recording"]


def test_settings_and_position(fl):
    state = fl_transport(
        mode="song",
        tempo=90.5,
        time_signature="3/4",
        metronome=True,
        speed=2,
        position_beats=4,
    )
    assert (state["mode"], state["tempo"], state["beats_per_bar"]) == ("song", 90.5, 3)
    assert state["metronome"] and state["position_beats"] == 4
    assert fl["speed"] == 2 and fl["ticks"] == 4 * PPQ
    # What is on already is not toggled off again
    again = fl_transport(mode="song", metronome=True)
    assert again["mode"] == "song" and again["metronome"]


@pytest.mark.parametrize(
    "bad",
    [
        {"tempo": 9},
        {"tempo": 523},
        {"speed": 5},
        {"position_beats": -1},
        {"time_signature": "4"},
        {"time_signature": "17/4"},
        {"time_signature": "4/3"},
    ],
)
def test_ranges_are_refused_before_fl(bridge, bad):
    with pytest.raises(ValueError):
        fl_transport(**bad)
    assert not bridge


def test_overview_collects_every_area(fl, monkeypatch, bridge):
    from flmcp import registry  # the one the bridge loaded

    monkeypatch.setitem(registry.HANDLERS, "mixer.tracks", lambda: [{"track": 0}])
    monkeypatch.setattr(channels, "channelCount", lambda *_: 0)
    monkeypatch.setattr(patterns, "patternNumber", lambda: 1)
    monkeypatch.setattr(patterns, "patternMax", lambda: 1)
    monkeypatch.setattr(playlist, "trackCount", lambda: 0)
    monkeypatch.setattr(arrangement, "getMarkerName", lambda i: "")
    overview = fl_overview()
    assert bridge == ["overview.all"]
    assert overview["mixer"] == [{"track": 0}]
    assert overview["transport"] == {
        "tempo": 130, "beats_per_bar": 4, "mode": "pattern", "position_beats": 0,
        "song_length_beats": 8, "playing": False, "recording": False,
    }
    assert [p["index"] for p in overview["patterns"]] == [1]
    assert overview["channels"] == [] and overview["markers"] == []
    assert overview["playlist"]["tracks"] == []
