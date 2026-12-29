"""Mixer tracks, their effect slots, routes and peak meters."""

import os

import channels
import device
import general
import midi
import mixer
import plugins
import transport
import ui

from flmcp.colors import hex_color, rgb
from flmcp.registry import handler

SLOTS = 10
SOLO_WITH_SOURCES_AND_SENDS = 3


def check_track(track):
    # trackCount() also counts the hidden "Current" track at the end
    if not 0 <= track < mixer.trackCount() - 1:
        raise ValueError(f"Mixer track {track} does not exist")


def _check_loaded(track, slot):
    check_track(track)
    if not mixer.isTrackPluginValid(track, slot):
        raise ValueError(f"No plugin loaded in slot {slot} of mixer track {track}")


def _event(track, slot, offset):
    """REC event ID of a slot control. Track-level controls use slot 0."""
    return mixer.getTrackPluginId(track, slot) + offset


def _set_rec(event_id, value):
    # REC_MIDIController makes FL read the value on the 0..FromMIDI_Max scale
    general.processRECEvent(event_id, round(value * midi.FromMIDI_Max), midi.REC_MIDIController)


def _slot_names(track):
    return {
        slot: plugins.getPluginName(track, slot, False, True)
        for slot in range(SLOTS)
        if mixer.isTrackPluginValid(track, slot)
    }


def slot_state(track, slot):
    """A loaded slot's on/off switch and its Mix (dry/wet) knob."""
    mix_event = _event(track, slot, midi.REC_Plug_MixLevel)
    if hasattr(mixer, "getPluginMixLevel"):  # API 37+
        mix = mixer.getPluginMixLevel(track, slot)
    else:
        mix = device.getLinkedValue(mix_event)
    return {
        # The "mute" event is 1 while the effect is on
        "enabled": device.getLinkedValue(_event(track, slot, midi.REC_Plug_Mute)) >= 0.5,
        "mix": round(mix, 4),
        "mix_display": device.getLinkedValueString(mix_event),
    }


def _route(src, dst, other):
    """The route from src to dst, described by the end that is `other`."""
    send_event = _event(src, 0, midi.REC_Mixer_Send_First + dst)
    if hasattr(mixer, "getRouteToLevel"):  # API 36+
        level = mixer.getRouteToLevel(src, dst)
    else:
        level = device.getLinkedValue(send_event)
    return {
        "track": other,
        "name": mixer.getTrackName(other),
        "level": level,
        "level_display": device.getLinkedValueString(send_event),
    }


def _other_tracks(track):
    return (other for other in range(mixer.trackCount() - 1) if other != track)


def _sends(track):
    return [
        _route(track, dst, dst)
        for dst in _other_tracks(track)
        if mixer.getRouteSendActive(track, dst)
    ]


def _summary(track):
    volume = mixer.getTrackVolume(track)
    return {
        "track": track,
        "name": mixer.getTrackName(track),
        "volume": round(volume, 4),
        # A closed fader is -infinity dB, which JSON cannot hold
        "volume_db": round(mixer.getTrackVolume(track, 1), 2) if volume > 0 else None,
        "pan": round(mixer.getTrackPan(track), 4),
        "mute": bool(mixer.isTrackMuted(track)),
        "solo": bool(mixer.isTrackSolo(track)),
    }


@handler("mixer.effects")
def effects(track):
    """The loaded slots, without the rest of mixer.track."""
    check_track(track)
    return [
        {"slot": slot, "name": name, **slot_state(track, slot)}
        for slot, name in _slot_names(track).items()
    ]


@handler("mixer.sends")
def sends(track):
    check_track(track)
    return {"name": mixer.getTrackName(track), "sends_to": _sends(track)}


@handler("mixer.track")
def track_info(track):
    check_track(track)
    eq = [
        {
            "band": band,
            "gain_db": round(mixer.getEqGain(track, band, 1), 2),
            "frequency_hz": round(mixer.getEqFrequency(track, band, 1)),
            "frequency": round(mixer.getEqFrequency(track, band), 4),
            "bandwidth": round(mixer.getEqBandwidth(track, band), 4),
        }
        for band in range(mixer.getEqBandCount())
    ]
    separation_event = _event(track, 0, midi.REC_Mixer_SS)
    return {
        **_summary(track),
        "color": hex_color(mixer.getTrackColor(track)),
        "armed": bool(mixer.isTrackArmed(track)),
        "selected": bool(mixer.isTrackSelected(track)),
        "stereo_separation": mixer.getTrackStereoSep(track),
        "stereo_separation_display": device.getLinkedValueString(separation_event),
        "eq": eq,
        "reverse_polarity": bool(mixer.isTrackRevPolarity(track)),
        "swap_channels": bool(mixer.isTrackSwapChannels(track)),
        "slots_enabled": bool(mixer.isTrackSlotsEnabled(track)),
        "effects": effects(track),
        "sends_to": _sends(track),
        "receives_from": [
            _route(src, track, src)
            for src in _other_tracks(track)
            if mixer.getRouteSendActive(src, track)
        ],
    }


@handler("mixer.tracks")
def tracks_in_use():
    routed = {}
    for channel in range(channels.channelCount(True)):
        routed.setdefault(channels.getTargetFxTrack(channel, True), []).append(channel)
    used = []
    for track in range(mixer.trackCount() - 1):
        info = _summary(track)
        effects = [{"slot": slot, "name": name} for slot, name in _slot_names(track).items()]
        named = info["name"] not in ("", f"Insert {track}")
        changed = abs(info["volume"] - 0.8) > 0.001 or abs(info["pan"]) > 0.001 or info["mute"]
        if track == 0 or named or effects or track in routed or changed:
            used.append({**info, "effects": effects, "channels": routed.get(track, [])})
    return used


@handler("mixer.set")
def set_track(
    track,
    name=None,
    color=None,
    volume=None,
    pan=None,
    mute=None,
    solo=None,
    armed=None,
    stereo_separation=None,
    eq=(),
    reverse_polarity=None,
    swap_channels=None,
    slots_enabled=None,
    select=None,
):
    # FL applies some of these after this callback returns: read back with mixer.track
    check_track(track)
    color = None if color is None else rgb(color)
    if name is not None:
        mixer.setTrackName(track, name)
    if color is not None:
        mixer.setTrackColor(track, color)
    if volume is not None:
        mixer.setTrackVolume(track, volume)
    if pan is not None:
        mixer.setTrackPan(track, pan)
    if mute is not None:
        mixer.muteTrack(track, int(mute))
    if solo is not None:
        mixer.soloTrack(track, int(solo), SOLO_WITH_SOURCES_AND_SENDS)
    if armed is not None and bool(mixer.isTrackArmed(track)) != armed:
        mixer.armTrack(track)  # only toggles
    if stereo_separation is not None:
        mixer.setTrackStereoSep(track, stereo_separation, midi.PIM_None)
    for band in eq:
        if "gain_db" in band:
            mixer.setEqGain(track, band["band"], band["gain_db"] / 36 + 0.5)  # 0..1 is -18..18
        if "frequency" in band:
            mixer.setEqFrequency(track, band["band"], band["frequency"])
        if "bandwidth" in band:
            mixer.setEqBandwidth(track, band["band"], band["bandwidth"])
    # Despite their "toggle" docstrings, these three set the value passed
    if reverse_polarity is not None:
        mixer.revTrackPolarity(track, reverse_polarity)
    if swap_channels is not None:
        mixer.swapTrackChannels(track, swap_channels)
    if slots_enabled is not None:
        mixer.enableTrackSlots(track, slots_enabled)
    if select:
        mixer.setActiveTrack(track)  # selects only this one
    elif select is False and mixer.isTrackSelected(track):
        mixer.selectTrack(track)  # toggles


@handler("mixer.load")
def load(track, preset_path):
    """Load a .fst preset into the next free slot. Returns the slots as they were before."""
    check_track(track)
    if not os.path.isfile(preset_path):
        raise ValueError(f"Preset file not found: {preset_path}")
    before = _slot_names(track)
    if len(before) == SLOTS:
        raise ValueError(f"All {SLOTS} effect slots of mixer track {track} are full")
    # The API has no "load plugin" call, but the audio editor launcher (the Mackie script uses
    # it to drop Edison on a track) loads any .fst into the next free slot. It only takes paths
    # relative to FL's Data/System folder, and native plugins need the exact relative path.
    # midi.py is in <FL Studio>/Shared/Python/Lib
    fl_folder = os.path.dirname(midi.__file__)
    for _ in range(3):
        fl_folder = os.path.dirname(fl_folder)
    try:
        preset = os.path.relpath(preset_path, os.path.join(fl_folder, "Data", "System"))
    except ValueError:
        raise ValueError("The preset must be on the same drive as FL Studio") from None
    ui.launchAudioEditor(False, "", track, preset, "")
    return before


@handler("mixer.set_slot")
def set_slot(track, slot, mix=None, enabled=None, show_editor=None):
    # FL applies slot changes after this callback returns: read back with mixer.effects
    _check_loaded(track, slot)
    if mix is not None:
        if hasattr(mixer, "setPluginMixLevel"):  # API 37+
            mixer.setPluginMixLevel(track, slot, mix, midi.PIM_None)
        else:
            _set_rec(_event(track, slot, midi.REC_Plug_MixLevel), mix)
    if enabled is not None:
        _set_rec(_event(track, slot, midi.REC_Plug_Mute), 1.0 if enabled else 0.0)
    if show_editor is not None:
        mixer.focusEditor(track, slot)  # to hide it, it has to be focused first


@handler("mixer.editor")
def editor(track, slot, close=False):
    """Whether the slot's plugin window has the focus, closing it if asked."""
    focused = bool(ui.getFocused(midi.widPluginEffect)) and (
        ui.getFocusedFormID() == mixer.getTrackPluginId(track, slot)
    )
    if close and focused:
        ui.escape()  # only when it is this window: Escape would close any other one
    return {"focused": focused}


@handler("mixer.route")
def route(source, target, enabled=True, level=None, only=False):
    check_track(source)
    check_track(target)
    mixer.setRouteTo(source, target, enabled)
    if only and mixer.getRouteSendActive(source, target):
        # FL's "Route to this track only". After the new route, so a refused one keeps the old
        for other in _other_tracks(source):
            if other != target and mixer.getRouteSendActive(source, other):
                mixer.setRouteTo(source, other, False)
    if level is not None:
        if hasattr(mixer, "setRouteToLevel"):  # API 36+
            mixer.setRouteToLevel(source, target, level)
        else:
            _set_rec(_event(source, 0, midi.REC_Mixer_Send_First + target), level)
    mixer.afterRoutingChanged()


@handler("mixer.peaks")
def peaks(track=None):
    """[track, name, peak] of the given track, or of the master and every track with signal."""
    if track is not None:
        check_track(track)
    found = []
    for t in range(mixer.trackCount() - 1) if track is None else [track]:
        peak = max(mixer.getTrackPeaks(t, 0), mixer.getTrackPeaks(t, 1))
        # This is polled: names are only asked for where they are used
        if track is not None or t == 0 or peak > 0.0001:
            found.append([t, mixer.getTrackName(t), peak])
    return {"playing": bool(transport.isPlaying()), "peaks": found}
