"""Channel and step tools against a fake channel rack."""

import channels
import general
import mixer
import patterns
import plugins
import pytest

from fl_mcp.tools.sounds.channels import (
    fl_get_channels,
    fl_get_steps,
    fl_play_note,
    fl_quantize,
    fl_set_channel,
    fl_set_steps,
)

# FL's step parameter defaults: pitch, velocity, release, fine pitch, pan, mod x, mod y, shift
DEFAULTS = {0: 60, 1: 100, 2: 64, 3: 120, 4: 64, 5: 128, 6: 128, 8: 0}


class Rack:
    def __init__(self):
        self.ch = [self.channel("Kick"), self.channel("Lead")]
        self.bits = set()
        self.params = {}
        self.swing = 0.0
        self.notes = []
        self.writes = []

    @staticmethod
    def channel(name):
        return {
            "name": name,
            "color": -3659766,
            "vol": 0.78125,
            "pan": 0.0,
            "mute": 0,
            "solo": 0,
            "sel": 0,
            "fx": 0,
            "cents": 0,
            "range": 2,
        }

    def param(self, i, step, param, _global):
        if param == 7:
            return self.params.get((i, step, 7), step * 24)
        return self.params.get((i, step, param), DEFAULTS[param])


@pytest.fixture
def fl(monkeypatch):
    rack = Rack()

    def get(key):
        return lambda i, *_: rack.ch[i][key]

    def put(key):
        def write(i, value, *_):
            rack.writes.append(key)
            rack.ch[i][key] = value

        return write

    def volume(i, db=False, _global=False):
        return -5.2 if db else rack.ch[i]["vol"]

    def pitch(i, mode, _global):
        return rack.ch[i]["cents" if mode == 1 else "range"]

    def set_pitch(i, value, mode, *_):
        put("cents" if mode == 1 else "range")(i, value)

    def set_bit(i, step, on, _global):
        rack.bits.add((i, step)) if on else rack.bits.discard((i, step))
        for param in range(9):  # a note that goes away takes its values with it
            if not on:
                rack.params.pop((i, step, param), None)

    fakes = {
        channels: {
            "channelCount": lambda *_: len(rack.ch),
            "getChannelName": get("name"),
            "setChannelName": put("name"),
            "getChannelColor": get("color"),
            "setChannelColor": put("color"),
            "getChannelType": lambda i, *_: (0, 2)[i],
            "getChannelVolume": volume,
            "setChannelVolume": put("vol"),
            "getChannelPan": get("pan"),
            "setChannelPan": put("pan"),
            "isChannelMuted": get("mute"),
            "muteChannel": put("mute"),
            "isChannelSolo": get("solo"),
            "soloChannel": put("solo"),
            "isChannelSelected": get("sel"),
            "selectChannel": put("sel"),
            "getTargetFxTrack": get("fx"),
            "setTargetFxTrack": put("fx"),
            "getChannelPitch": pitch,
            "setChannelPitch": set_pitch,
            "showCSForm": lambda *a: rack.writes.append("editor"),
            "midiNoteOn": lambda *a: rack.notes.append(a),
            "getGridBit": lambda i, step, _g: (i, step) in rack.bits,
            "setGridBit": set_bit,
            "getCurrentStepParam": rack.param,
            "setStepParameterByIndex": lambda i, pat, step, param, value, _g: (
                rack.params.__setitem__((i, step, param), value)
            ),
            "quickQuantize": lambda *a: rack.writes.append(a),
        },
        plugins: {"isValid": lambda i, *_: i == 1, "getPluginName": lambda *_: "Sytrus"},
        patterns: {"patternNumber": lambda: 3, "getPatternLength": lambda _: 16},
        general: {"getRecPPQ": lambda: 96},
        mixer: {"trackCount": lambda: 10},
    }
    for module, functions in fakes.items():
        for name, fn in functions.items():
            monkeypatch.setattr(module, name, fn, raising=False)
    monkeypatch.setattr(channels, "setSwing", lambda v: setattr(rack, "swing", v), raising=False)
    monkeypatch.setattr(channels, "getSwing", lambda: rack.swing, raising=False)
    return rack


def test_list_is_compact_and_one_is_full(fl):
    kick, lead = fl_get_channels()
    assert kick == {
        "index": 0,
        "name": "Kick",
        "type": "sampler",
        "volume": 0.781,
        "mixer_track": 0,
    }
    assert (lead["type"], lead["plugin"]) == ("instrument", "Sytrus")
    one = fl_get_channels(0)
    assert one["mute"] is False and one["pitch_range"] == 2 and one["volume_db"] == -5.2
    assert (one["color"], one["plugin"], one["pan"]) == ("#c8280a", None, 0)


def test_a_plugin_named_like_its_channel_is_told_once(fl):
    fl.ch[1]["name"] = "Sytrus"
    assert "plugin" not in fl_get_channels()[1]
    assert fl_get_channels(1)["plugin"] == "Sytrus"


def test_the_setter_returns_only_what_was_set(fl):
    assert fl_set_channel(1, pan=-1) == {"index": 1, "name": "Lead", "pan": -1}
    assert fl_set_channel(1, show_editor=True) == {"index": 1, "name": "Lead"}


def test_a_name_that_fails_reads_empty(fl, monkeypatch):
    def name(i, *_):
        if i:
            raise TypeError("Index out of range")
        return "Kick"

    monkeypatch.setattr(channels, "getChannelName", name)
    from fl_mcp.live.link import command

    assert command("channels.names") == ["Kick", ""]


def test_set_everything_and_read_back(fl):
    info = fl_set_channel(
        1,
        name="Bass",
        color="#00FF80",
        volume=0.5,
        pan=-1,
        mute=True,
        solo=True,
        mixer_track=3,
        pitch_cents=300,
        pitch_range=4,
        select=True,
        show_editor=True,
    )
    assert info["name"] == "Bass" and info["color"] == "#00ff80" and info["mixer_track"] == 3
    assert info["mute"] and info["solo"] and info["selected"]
    assert (info["pitch_cents"], info["pitch_range"]) == (300, 4)
    assert "editor" in fl.writes
    off = fl_set_channel(1, mute=False, solo=False, select=False)
    assert (off["mute"], off["solo"], off["selected"]) == (False, False, False)


@pytest.mark.parametrize(
    "bad",
    [
        {"volume": 1.1},
        {"pan": -2},
        {"pitch_range": 49},
        {"color": "red"},
        {"mixer_track": 10},
        {"mixer_track": 9},  # the hidden "Current" track
        {"pitch_cents": 300},
        {},
    ],
)
def test_refused_before_any_write(fl, bad):
    with pytest.raises((ValueError, RuntimeError)):
        fl_set_channel(0, **bad)
    assert not fl.writes


@pytest.mark.parametrize("channel", [-1, 2])
def test_unknown_channel(fl, channel):
    with pytest.raises(RuntimeError, match="does not exist"):
        fl_get_channels(channel)


def test_play_note_is_released(fl):
    fl_play_note(0, 60, velocity=1, seconds=0.01)
    assert fl.notes == [(0, 60, 127), (0, 60, 0)]


@pytest.mark.parametrize(
    "bad", [{"midi": 128}, {"midi": 60, "velocity": 0}, {"midi": 60, "seconds": 11}]
)
def test_play_note_ranges(bridge, bad):
    with pytest.raises(ValueError):
        fl_play_note(0, **bad)
    assert not bridge


def test_steps_replace_the_row_and_read_back_in_natural_units(fl):
    fl.bits = {(0, 1)}
    row = fl_set_steps(
        0, steps=[0, {"step": 6, "velocity": 0.5, "pan": -1, "pitch": 72, "shift": 12}]
    )
    assert row == {
        "channel": 0,
        "pattern": 3,
        "length_steps": 16,
        "steps": [0, {"step": 6, "velocity": 0.5, "pan": -1, "pitch": 72, "shift": 12}],
    }
    assert fl.params[0, 6, 7] == 6 * 24 + 12  # FL takes the shift as a position
    assert fl_set_steps(0, steps=[6])["steps"] == [6]  # old values do not stick
    assert fl_set_steps(0, steps=[])["steps"] == []
    assert fl_get_steps(1)["steps"] == []


def test_every_fills_the_pattern_and_swing_is_reported(fl):
    fl.bits = {(0, 1)}
    row = fl_set_steps(0, every=4, offset=2, swing=0.3)
    assert row["steps"] == [2, 6, 10, 14] and row["swing"] == 0.3
    assert fl_set_steps(0, swing=0)["steps"] == [2, 6, 10, 14]


@pytest.mark.parametrize(
    ("step", "message"),
    [
        ({"step": 2, "velocity": 1.1}, "from 0 to 1"),
        ({"step": 2, "pan": -2}, "from -1 to 1"),
        ({"step": 2, "shift": 24}, "0 to 23"),
        ({"step": 2, "volume": 1}, "Unknown"),
        (-1, "integer"),
        (512, "integer"),
    ],
)
def test_bad_steps_are_refused_before_any_write(fl, step, message):
    fl.bits = {(0, 5)}
    with pytest.raises(RuntimeError, match=message):
        fl_set_steps(0, steps=[0, step])
    assert fl.bits == {(0, 5)}


@pytest.mark.parametrize(
    "bad", [{}, {"steps": [1], "every": 2}, {"every": 0}, {"every": 2, "offset": -1}, {"swing": 2}]
)
def test_set_steps_arguments(bridge, bad):
    with pytest.raises(ValueError):
        fl_set_steps(0, **bad)
    assert not bridge


def test_quantize(fl):
    assert fl_quantize(1) == {"channel": 1, "name": "Lead", "pattern": 3}
    assert fl.writes == [(1, 0, True)]


def test_an_offset_past_the_pattern_does_not_clear_the_row(fl):
    fl_set_steps(0, every=4)
    with pytest.raises(RuntimeError, match="offset"):
        fl_set_steps(0, every=4, offset=64)
    assert fl_get_steps(0)["steps"]


def test_a_closed_fader_has_no_level_in_db(monkeypatch):
    monkeypatch.setattr("channels.channelCount", lambda *_: 1)
    monkeypatch.setattr(
        "channels.getChannelVolume", lambda i, db=False, *_: float("-inf") if db else 0.0
    )
    assert fl_get_channels(0)["volume_db"] is None
