import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import channels
import device
import general
import midi
import mixer
import plugins
import pytest
import ui

try:
    import fl_studio_mcp.library  # noqa: F401
except ImportError:  # the tools only need find_plugins, which every test here replaces
    sys.modules["fl_studio_mcp.library"] = ModuleType("fl_studio_mcp.library")
    sys.modules["fl_studio_mcp.library"].find_plugins = None

from fl_studio_mcp.tools import plugins as tools

# A VST: thousands of parameters, nearly all unnamed
NAMES = ["Drive", "Mix", "Mix", *[""] * 4236, "Stereo  Wide"]


@pytest.fixture
def fl(monkeypatch):
    """One instrument on channel 1 and the same plugin on track 3, slot 9."""
    state = SimpleNamespace(
        values={(1, -1): {0: 0.25, 1: 0.5}, (3, 9): {0: 0.25, 1: 0.5}},
        preset=4,
        writes=[],
        safe=True,
    )

    def patch(module, **functions):
        for name, function in functions.items():
            monkeypatch.setattr(module, name, function, raising=False)

    def value(i, index, slot, use_global):
        assert use_global
        return state.values[index, slot].get(i, 0.0)

    def set_value(new, i, index, slot, pickup, use_global):
        assert pickup == midi.PIM_None and use_global
        state.writes.append(i)
        state.values[index, slot][i] = new

    def step(by):
        return lambda *_: setattr(state, "preset", state.preset + by)

    def name(index, slot, flag, preset, use_global):
        assert (flag, preset, use_global) == (midi.FPN_Preset, midi.GPN_GetCurrentPreset, True)
        return f"Preset {state.preset}"

    patch(midi, REC_Plug_Mute=1, REC_Plug_MixLevel=2, REC_Mixer_SS=3)  # not in the stubs
    patch(channels, channelCount=lambda *_: 2, getChannelName=lambda i, *_: "Lead")
    patch(mixer, trackCount=lambda: 6, getTrackName=lambda t: "Bus")
    patch(mixer, getTrackPluginId=lambda t, s: ((t << 6) + s) << 16)
    patch(device, getLinkedValue=lambda _: 1.0, getLinkedValueString=lambda _: "100%")
    patch(general, safeToEdit=lambda: state.safe)
    patch(
        plugins,
        isValid=lambda i, s=-1, g=False: g and (i, s) in state.values,
        getPluginName=lambda i, s, user, g: "Serum",
        getParamCount=lambda *_: len(NAMES),
        getParamName=lambda i, *_: NAMES[i],
        getParamValue=value,
        setParamValue=set_value,
        getParamValueString=lambda i, index, slot, pickup, g: f"{value(i, index, slot, g):.0%}",
        getName=name,
        getPresetCount=lambda *_: 100,
        nextPreset=step(1),
        prevPreset=step(-1),
    )
    return state


def test_lists_instruments_and_effects(fl):
    assert tools.fl_list_plugins()["plugins"] == [
        {"target": "channel:1", "plugin": "Serum", "name": "Lead"},
        {"target": "mixer:3:9", "plugin": "Serum", "name": "Bus"},
    ]


def test_pages_named_parameters_of_a_huge_plugin(fl):
    first = tools.fl_get_plugin("channel:1", limit=3)
    assert (first["matching"], first["next_start"], first["preset"]) == (4, 3, "Preset 4")
    assert "slot" not in first
    last = tools.fl_get_plugin("channel:1", limit=3, start=3)
    assert last["next_start"] is None
    assert last["parameters"] == [
        {"index": 4239, "name": "Stereo  Wide", "value": 0.0, "value_text": "0%"}
    ]


def test_search_and_the_slot_mix_of_an_effect(fl):
    result = tools.fl_get_plugin("mixer:3:9", query="stereo wide")
    assert [p["index"] for p in result["parameters"]] == [4239]
    assert result["slot"] == {"enabled": True, "mix": 1.0, "mix_display": "100%"}


def test_missing_display_text_is_empty(fl, monkeypatch):
    def fail(*_):
        raise TypeError

    monkeypatch.setattr(plugins, "getParamValueString", fail)
    assert tools.fl_get_plugin("channel:1", "drive")["parameters"][0]["value_text"] == ""


@pytest.mark.parametrize(
    "target", ["channel:0", "channel:9", "mixer:5:0", "mixer:3:10", "channel:-1", "3"]
)
def test_no_plugin_at_target(fl, target):
    with pytest.raises(RuntimeError, match="No plugin|target must be"):
        tools.fl_get_plugin(target)


@pytest.mark.parametrize(("limit", "start"), [(0, 0), (129, 0), (1, -1)])
def test_bad_page(bridge, limit, start):
    with pytest.raises(ValueError):
        tools.fl_get_plugin("channel:1", limit=limit, start=start)
    assert not bridge


def test_sets_by_name_or_index_in_one_instance_only(fl):
    result = tools.fl_set_plugin(
        "mixer:3:9", [{"parameter": "  DRIVE ", "value": 0.4}, {"parameter": 1, "value": 0.7}]
    )
    assert result["parameters"] == [
        {"index": 0, "name": "Drive", "value": 0.4, "value_text": "40%", "verified": True},
        {"index": 1, "name": "Mix", "value": 0.7, "value_text": "70%", "verified": True},
    ]
    assert fl.values[1, -1] == {0: 0.25, 1: 0.5}


@pytest.mark.parametrize(
    ("parameter", "message"),
    [
        ("mix", r"indexes \[1, 2\]"),
        ("Cutoff", "0 parameters"),
        (3, "no parameter"),  # unnamed
        (5000, "no parameter"),
        (-1, "no parameter"),
        (0, "twice"),
    ],
)
def test_one_refused_parameter_writes_nothing(fl, parameter, message):
    edits = [{"parameter": "Drive", "value": 0.4}, {"parameter": parameter, "value": 0.4}]
    with pytest.raises(RuntimeError, match=message):
        tools.fl_set_plugin("channel:1", edits)
    assert not fl.writes


def test_nothing_is_written_while_fl_is_unsafe_to_edit(fl):
    fl.safe = False
    with pytest.raises(RuntimeError, match="not safe"):
        tools.fl_set_plugin("channel:1", [{"parameter": 0, "value": 0.4}])
    assert not fl.writes


@pytest.mark.parametrize(
    "edits",
    [
        [],
        [{"parameter": 0, "value": 1.1}],
        [{"parameter": 0, "value": float("nan")}],
        [{"parameter": 0, "value": True}],
        [{"parameter": True, "value": 0.5}],
    ],
)
def test_bad_values_never_reach_fl(bridge, edits):
    with pytest.raises(ValueError):
        tools.fl_set_plugin("channel:1", edits)
    assert not bridge


@pytest.mark.parametrize(("stored", "verified"), [(0.60013, True), (1.0, False)])
def test_returns_what_the_plugin_kept_without_writing_again(fl, monkeypatch, stored, verified):
    def round_off(new, i, index, slot, *_):
        fl.writes.append(i)
        fl.values[index, slot][i] = stored

    monkeypatch.setattr(plugins, "setParamValue", round_off)
    [result] = tools.fl_set_plugin("channel:1", [{"parameter": 0, "value": 0.6}])["parameters"]
    assert (result["value"], result["verified"], fl.writes) == (stored, verified, [0])


@pytest.mark.parametrize("steps", [3, -2])
def test_steps_presets(fl, steps):
    result = tools.fl_step_preset("channel:1", steps)
    assert result == {"target": "channel:1", "preset": f"Preset {4 + steps}", "preset_count": 100}


@pytest.mark.parametrize("steps", [0, 101])
def test_bad_step_count(bridge, steps):
    with pytest.raises(ValueError):
        tools.fl_step_preset("channel:1", steps)
    assert not bridge


def installed(monkeypatch, *names):
    entries = [SimpleNamespace(name=name, path=Path(__file__)) for name in names]
    monkeypatch.setattr(tools, "find_plugins", lambda query, kind: entries)


@pytest.fixture
def rack(fl, monkeypatch):
    """Track 2 with one effect; loading fills slot 1 only after some reads."""
    slots = {0: "Fruity Limiter"}
    launched = []
    reads = []

    def valid(track, slot):
        if launched and slot == 1:
            reads.append(slot)
            return len(reads) > 2
        return slot in slots

    monkeypatch.setattr(mixer, "isTrackPluginValid", valid)
    monkeypatch.setattr(plugins, "getPluginName", lambda t, s, *_: slots.get(s, "Reverb"))
    monkeypatch.setattr(ui, "launchAudioEditor", lambda *args: launched.append(args))
    return SimpleNamespace(slots=slots, launched=launched)


def test_loads_an_effect_that_shows_up_late(rack, monkeypatch):
    installed(monkeypatch, "Reverb Pro", "Reverb")
    result = tools.fl_load_effect(2, " reverb ")
    assert (result["track"], result["slot"], result["name"]) == (2, 1, "Reverb")
    [(reuse, filename, track, preset, guid)] = rack.launched
    assert (track, preset.endswith("test_plugins.py")) == (2, True)


@pytest.mark.parametrize(
    ("names", "message"), [((), "No installed effect"), (("Reverb A", "Reverb B"), "several")]
)
def test_effect_name_must_be_clear(bridge, monkeypatch, names, message):
    installed(monkeypatch, *names)
    with pytest.raises(ValueError, match=message):
        tools.fl_load_effect(2, "reverb")
    assert not bridge


def test_full_track(rack, monkeypatch):
    installed(monkeypatch, "Reverb")
    rack.slots.update(dict.fromkeys(range(10), "Fruity Limiter"))
    with pytest.raises(RuntimeError, match="full"):
        tools.fl_load_effect(2, "Reverb")
    assert not rack.launched
