from collections import defaultdict
from types import SimpleNamespace

import channels
import device
import general
import midi
import mixer
import plugins
import pytest
import transport
import ui

from fl_mcp.tools.mix import mixer as tools
from tests.flp_builder import project

DEFAULTS = {
    "volume": 0.8,
    "pan": 0.0,
    "sep": 0.0,
    "color": -3659766,  # #c8280a, signed as FL returns it
    "mute": 0,
    "solo": 0,
    "armed": 0,
    "selected": 0,
    "polarity": 0,
    "swap": 0,
    "slots_on": 1,
}


@pytest.fixture
def fl(monkeypatch):
    """A mixer with 10 tracks and the hidden "Current" one."""
    state = SimpleNamespace(
        tracks=defaultdict(lambda: dict(DEFAULTS)),
        slots={},  # (track, slot) -> {"name", "mix", "on"}
        routes={(t, 0): 0.8 for t in range(1, 10)},
        rec={},
        eq=defaultdict(lambda: 0.5),
        channel_tracks=[],
        focused=None,
        escaped=0,
        stale={},  # getter name -> reads that still give the old value
    )

    def patch(module, **functions):
        for name, function in functions.items():
            monkeypatch.setattr(module, name, function, raising=False)

    def getter(key):
        return lambda t, *_: state.tracks[t][key]

    def setter(key):
        return lambda t, value, *_: state.tracks[t].__setitem__(key, value)

    def volume(t, mode=0):
        return state.tracks[t]["volume"] if mode == 0 else -1.5

    def separation(t):
        if state.stale.get("sep", 0):
            state.stale["sep"] -= 1
            return 0.0
        return state.tracks[t]["sep"]

    def set_eq(kind):
        return lambda t, band, value: state.eq.__setitem__((t, band, kind), value)

    def linked_value(event):
        plug, offset = event >> 16, event & 0xFFFF
        slot = state.slots[(plug >> 6, plug & 63)]
        return slot["on"] if offset == midi.REC_Plug_Mute else slot["mix"]

    def process_rec(event, value, flags):
        assert flags == midi.REC_MIDIController
        plug, offset = event >> 16, event & 0xFFFF
        key = {midi.REC_Plug_Mute: "on", midi.REC_Plug_MixLevel: "mix"}[offset]
        state.slots[(plug >> 6, plug & 63)][key] = value / midi.FromMIDI_Max

    def set_route(src, dst, on):
        if on:
            state.routes.setdefault((src, dst), 0.8)
        else:
            state.routes.pop((src, dst), None)

    # The stubs lack these; in FL they come from its own midi.py
    patch(midi, REC_Plug_Mute=1, REC_Plug_MixLevel=2, REC_Mixer_SS=3, REC_Mixer_Send_First=64)
    patch(
        mixer,
        trackCount=lambda: 11,
        getTrackName=lambda t: state.tracks[t].get("name", f"Insert {t}" if t else "Master"),
        setTrackName=setter("name"),
        getTrackVolume=volume,
        setTrackVolume=setter("volume"),
        getTrackPan=getter("pan"),
        setTrackPan=setter("pan"),
        getTrackStereoSep=separation,
        setTrackStereoSep=setter("sep"),
        getTrackColor=getter("color"),
        setTrackColor=setter("color"),
        isTrackMuted=getter("mute"),
        muteTrack=setter("mute"),
        isTrackSolo=getter("solo"),
        soloTrack=setter("solo"),
        isTrackArmed=getter("armed"),
        armTrack=lambda t: state.tracks[t].__setitem__("armed", 1 - state.tracks[t]["armed"]),
        isTrackSelected=getter("selected"),
        setActiveTrack=lambda t: state.tracks[t].__setitem__("selected", 1),
        selectTrack=lambda t: state.tracks[t].__setitem__("selected", 0),
        isTrackRevPolarity=getter("polarity"),
        revTrackPolarity=setter("polarity"),
        isTrackSwapChannels=getter("swap"),
        swapTrackChannels=setter("swap"),
        isTrackSlotsEnabled=getter("slots_on"),
        enableTrackSlots=setter("slots_on"),
        getEqBandCount=lambda: 3,
        getEqGain=lambda t, b, mode=0: (state.eq[t, b, "gain"] - 0.5) * 36,
        setEqGain=set_eq("gain"),
        getEqFrequency=lambda t, b, mode=0: state.eq[t, b, "freq"] * (1000 if mode else 1),
        setEqFrequency=set_eq("freq"),
        getEqBandwidth=lambda t, b: state.eq[t, b, "bw"],
        setEqBandwidth=set_eq("bw"),
        getTrackPluginId=lambda t, s: ((t << 6) + s) << 16,
        isTrackPluginValid=lambda t, s: (t, s) in state.slots,
        getRouteSendActive=lambda s, d: (s, d) in state.routes,
        setRouteTo=set_route,
        getRouteToLevel=lambda s, d: state.routes[s, d],
        setRouteToLevel=lambda s, d, level: state.routes.__setitem__((s, d), level),
        focusEditor=lambda t, s: setattr(state, "focused", ((t << 6) + s) << 16),
        getTrackPeaks=lambda t, side: state.tracks[t].get("peaks", (0.0, 0.0))[side],
    )
    patch(plugins, getPluginName=lambda t, s, *_: state.slots[t, s]["name"])
    patch(device, getLinkedValue=linked_value, getLinkedValueString=lambda event: "shown")
    patch(general, processRECEvent=process_rec)
    patch(
        channels,
        channelCount=lambda *_: len(state.channel_tracks),
        getTargetFxTrack=lambda i, *_: state.channel_tracks[i],
    )
    patch(
        ui,
        getFocused=lambda _: state.focused is not None,
        getFocusedFormID=lambda: state.focused,
        escape=lambda: (setattr(state, "focused", None), setattr(state, "escaped", 1)),
    )
    patch(transport, isPlaying=lambda: 1)
    return state


def effect(name="Fruity Limiter", mix=1.0, on=1.0):
    return {"name": name, "mix": mix, "on": on}


def test_overview_lists_every_track_in_use_and_no_other(fl):
    fl.slots[2, 3] = effect()  # an effect, but no name
    fl.channel_tracks = [3, 3]
    fl.tracks[4]["pan"] = 0.5
    fl.tracks[5]["volume"] = 0.5
    fl.tracks[6]["mute"] = 1
    fl.tracks[7]["name"] = "Insert vocals"
    used = tools.fl_get_mixer()["tracks"]
    assert [t["track"] for t in used] == [0, 2, 3, 4, 5, 6, 7]
    assert used[1]["effects"] == {"3": "Fruity Limiter"}
    assert used[2]["channels"] == [0, 1]


def test_the_list_leaves_out_what_is_at_its_default(fl):
    fl.channel_tracks = [1]
    fl.tracks[2]["mute"] = 1
    listed = tools.listed(
        {
            "track": 1,
            "name": "Insert 1",
            "volume": 0.8,
            "volume_db": 0.0,
            "pan": 0.0,
            "mute": False,
            "solo": False,
            "effects": [],
            "channels": [0],
        }
    )
    assert listed == {"track": 1, "name": "Insert 1", "channels": [0]}
    closed = tools.listed({"track": 2, "name": "x", "volume": 0.0, "volume_db": None})
    assert closed == {"track": 2, "name": "x", "volume_db": None}
    assert not {"volume", "color"} & set(tools.fl_get_mixer()["tracks"][1])


def test_the_setter_returns_only_what_was_set(fl):
    assert tools.fl_set_mixer_track(2, pan=-0.5) == {"track": 2, "name": "Insert 2", "pan": -0.5}
    out = tools.fl_set_mixer_track(2, volume_db=0, eq=[{"band": 1, "gain_db": 9}])
    assert set(out) == {"track", "name", "volume_db", "eq"}
    assert [(b["band"], b["gain_db"], b["frequency_hz"]) for b in out["eq"]] == [(1, 9, 500)]


def test_one_track_has_no_long_floats(fl):
    fl.tracks[1]["sep"] = 0.123456789
    fl.routes[1, 0] = 0.800000011920929
    info = tools.fl_get_mixer(1)
    assert info["stereo_separation"] == 0.1235 and info["sends_to"][0]["level"] == 0.8


def test_one_track_in_full(fl):
    fl.slots[2, 0] = effect(mix=0.15, on=0.0)
    fl.routes[5, 2] = 0.5
    info = tools.fl_get_mixer(2)
    assert info["color"] == "#c8280a" and info["volume_db"] == -1.5
    assert info["effects"] == [
        {"slot": 0, "name": "Fruity Limiter", "enabled": False, "mix": 0.15, "mix_display": "shown"}
    ]
    assert [(r["track"], r["level"]) for r in info["sends_to"]] == [(0, 0.8)]
    assert [(r["track"], r["level"]) for r in info["receives_from"]] == [(5, 0.5)]
    assert info["eq"][0] == {
        "band": 0,
        "gain_db": 0,
        "frequency_hz": 500,
        "frequency": 0.5,
        "bandwidth": 0.5,
    }


def test_closed_fader_has_no_db(fl):
    fl.tracks[1]["volume"] = 0.0
    assert tools.fl_get_mixer(1)["volume_db"] is None


@pytest.mark.parametrize("track", [-1, 10, 11])  # 10 is the hidden "Current" track
def test_missing_track(fl, track):
    with pytest.raises(RuntimeError, match="does not exist"):
        tools.fl_get_mixer(track)


def test_sets_all_fields(fl):
    info = tools.fl_set_mixer_track(
        2,
        name="Bass",
        color="#0A28C8",
        volume=0.6,
        pan=-0.5,
        mute=True,
        solo=True,
        armed=True,
        stereo_separation=0.25,
        eq=[{"band": 0, "gain_db": 9, "frequency": 0.2, "bandwidth": 0.7}],
        reverse_polarity=True,
        swap_channels=True,
        slots_enabled=False,
        select=True,
    )
    assert fl.tracks[2]["color"] == 0x0A28C8 and fl.eq[2, 0, "gain"] == 0.75
    assert info["name"] == "Bass" and info["armed"] and info["selected"]
    assert info["eq"][0]["gain_db"] == 9 and not info["slots_enabled"]
    info = tools.fl_set_mixer_track(2, armed=True, select=False)
    assert info["armed"] and not info["selected"]  # arming again does not toggle it off


@pytest.mark.parametrize(
    ("db", "volume"), [(0, 0.8), (5.595, 1.0), (-5.95, 0.6), (-9.18, 0.5), (-200, 0.0)]
)
def test_volume_in_db_follows_the_fader_curve(fl, db, volume):
    tools.fl_set_mixer_track(1, volume_db=db)
    assert fl.tracks[1]["volume"] == pytest.approx(volume, abs=0.001)


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"volume": 1.1},
        {"volume": 0.5, "volume_db": 0},
        {"volume_db": 6},
        {"pan": -2},
        {"stereo_separation": 1.5},
        {"eq": [{"band": 3}]},
        {"eq": [{"band": 0, "gain_db": 19}]},
        {"eq": [{"band": 0, "frequency": 2}]},
    ],
)
def test_bad_values_never_reach_fl(bridge, fields):
    with pytest.raises(ValueError):
        tools.fl_set_mixer_track(1, **fields)
    assert not bridge


def test_waits_for_a_late_value(fl, bridge):
    fl.stale["sep"] = 2
    assert tools.fl_set_mixer_track(1, stereo_separation=-0.5)["stereo_separation"] == -0.5
    assert bridge.count("mixer.track") == 3


def test_reports_a_change_fl_ignores(fl, monkeypatch):
    monkeypatch.setattr(mixer, "setTrackPan", lambda *_: None)
    with pytest.raises(RuntimeError, match="pan"):
        tools.fl_set_mixer_track(1, pan=1)


def test_peaks_are_held(fl, monkeypatch):
    levels = iter([0.5, 1.2, 0.1])
    monkeypatch.setattr(mixer, "getTrackPeaks", lambda t, side: next(levels, 0.1) if side else 0)
    result = tools.fl_get_peaks(1, seconds=0.1)["tracks"]
    assert result == [{"track": 1, "name": "Insert 1", "peak": 1.2, "db": 1.58, "clipping": True}]


def test_peaks_of_all_tracks_leave_out_silent_ones(fl):
    fl.tracks[3]["peaks"] = (0.25, 0.5)
    result = tools.fl_get_peaks(seconds=0.05)["tracks"]
    assert not any("clipping" in t for t in result)
    assert [(t["track"], t["peak"], t["db"] is None) for t in result] == [
        (0, 0, True),
        (3, 0.5, False),
    ]


def test_peaks_need_playback(fl, monkeypatch):
    monkeypatch.setattr(transport, "isPlaying", lambda: 0)
    with pytest.raises(RuntimeError, match="not playing"):
        tools.fl_get_peaks()


def test_sets_slot_mix_and_bypass(fl):
    fl.slots[1, 2] = effect()
    result = tools.fl_set_effect(1, 2, mix=0.25, enabled=False)
    assert result["mix"] == pytest.approx(0.25) and result["enabled"] is False
    assert set(result) == {"track", "slot", "name", "mix", "mix_display", "enabled"}


def test_shows_and_hides_the_editor(fl):
    fl.slots[1, 2] = effect()
    assert tools.fl_set_effect(1, 2, show_editor=True)["editor_focused"]
    assert not tools.fl_set_effect(1, 2, show_editor=False)["editor_focused"]
    assert fl.escaped


def test_escape_is_not_pressed_for_another_window(fl, monkeypatch):
    fl.slots[1, 2] = effect()
    monkeypatch.setattr(mixer, "focusEditor", lambda *_: None)
    tools.fl_set_effect(1, 2, show_editor=False)
    assert not fl.escaped


@pytest.mark.parametrize("args", [(1, 10, 0.5), (1, 2, 1.5), (1, 2, None)])
def test_bad_effect_request(bridge, args):
    with pytest.raises(ValueError):
        tools.fl_set_effect(*args)
    assert not bridge


def test_empty_slot(fl):
    with pytest.raises(RuntimeError, match="No plugin loaded"):
        tools.fl_set_effect(1, 2, mix=0.5)


def test_routes_only_to_the_target(fl):
    result = tools.fl_route_track(3, 9, level=0.6, only=True)
    assert [(s["track"], s["level"]) for s in result["sends_to"]] == [(9, 0.6)]
    assert tools.fl_route_track(3, 9, enabled=False)["sends_to"] == []


def test_refused_route_keeps_the_old_one(fl, monkeypatch):
    monkeypatch.setattr(mixer, "setRouteTo", lambda *_: None)
    with pytest.raises(RuntimeError, match="route"):
        tools.fl_route_track(3, 9, only=True)
    assert (3, 0) in fl.routes


@pytest.mark.parametrize(
    "kwargs",
    [{"target": 3}, {"target": 4, "level": 2}, {"target": 4, "enabled": False, "only": True}],
)
def test_bad_route(bridge, kwargs):
    with pytest.raises(ValueError):
        tools.fl_route_track(3, **kwargs)
    assert not bridge


@pytest.fixture
def saved(monkeypatch, fl):
    """Track 2 feeds track 9, which has a limiter. Returns the sidechains set in the file."""
    fl.slots[9, 0] = effect()
    fl.routes[2, 9] = 0.8
    found = []
    monkeypatch.setattr(tools, "edit_open_project", lambda change: change(None))
    monkeypatch.setattr(tools.flp_mixer, "set_sidechain", lambda *args: found.append(args[1:]))
    monkeypatch.setattr(tools.app, "require_stopped", lambda: None)
    return found


def test_sidechain_routes_the_source_silently_first(fl, saved):
    result = tools.fl_set_effect(9, 0, sidechain=4)
    assert result == {"track": 9, "slot": 0, "name": "Fruity Limiter", "sidechain": 4}
    assert fl.routes[4, 9] == 0 and fl.routes[4, 0] == 0.8
    assert saved == [(9, 0, 4)]


def test_sidechain_keeps_the_level_of_a_route_and_is_removed_with_0(fl, saved):
    assert tools.fl_set_effect(9, 0, sidechain=2)["sidechain"] == 2
    assert fl.routes[2, 9] == 0.8
    assert tools.fl_set_effect(9, 0, sidechain=0)["sidechain"] == 0
    assert fl.routes[2, 9] == 0.8


def test_no_route_for_another_plugin_or_a_feedback(fl, saved, monkeypatch):
    fl.slots[9, 1] = effect("Fruity Reeverb 2")
    with pytest.raises(ValueError, match="No Fruity Limiter"):
        tools.fl_set_effect(9, 1, sidechain=4)
    assert (4, 9) not in fl.routes
    for refused in ("setRouteTo", "setRouteToLevel"):
        monkeypatch.setattr(mixer, refused, lambda *_: None)
    with pytest.raises(RuntimeError, match="route"):
        tools.fl_set_effect(9, 0, sidechain=4)
    assert not saved


@pytest.mark.parametrize("sidechain", [-1, 9, 501])
def test_bad_sidechain(saved, sidechain):
    with pytest.raises(ValueError):
        tools.fl_set_effect(9, 0, sidechain=sidechain)
    assert not saved


def test_adds_tracks_to_the_project_file(monkeypatch):
    found = project(tracks=4, routes={})
    monkeypatch.setattr(tools, "edit_open_project", lambda change: change(found))
    assert tools.fl_add_mixer_tracks(2) == {"tracks": [3, 4]}
    with pytest.raises(ValueError):
        tools.fl_add_mixer_tracks(0)
