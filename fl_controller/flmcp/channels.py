"""The channel rack: channels, preview notes and the current pattern's steps."""

import channels
import general
import midi
import mixer
import patterns
import plugins

from flmcp.colors import hex_color, rgb
from flmcp.registry import handler

TYPES = {
    midi.CT_Sampler: "sampler",
    midi.CT_Hybrid: "instrument",
    midi.CT_GenPlug: "instrument",
    midi.CT_Layer: "layer",
    midi.CT_AudioClip: "audio",
    midi.CT_AutoClip: "automation",
}
# name: (FL parameter, stored default, highest stored value, stored zero, stored per unit)
STEP_PARAMS = {
    "velocity": (1, 100, 128, 0, 128),
    "pan": (4, 64, 128, 64, 64),
    "pitch": (0, 60, 131, 0, 1),
    "fine_pitch": (3, 120, 240, 120, 0.1),
    "release": (2, 64, 128, 0, 128),
    "cutoff": (5, 128, 255, 0, 255),
    "resonance": (6, 128, 255, 0, 255),
    "repeat": (8, 0, 255, 0, 1),
}
SHIFT = 7  # FL reads and writes it as the note's position in the pattern, in ticks
MAX_STEPS = 512


def _check(channel):
    if not 0 <= channel < channels.channelCount(True):
        raise ValueError(f"Channel {channel} does not exist")


def _name(channel):
    try:
        return channels.getChannelName(channel, True)
    except TypeError:  # FL raised "Index out of range" for a channel it had just counted
        return ""


def _info(i, full=False):
    plugin = plugins.getPluginName(i, -1, False, True) if plugins.isValid(i, -1, True) else None
    info = {
        "index": i,
        "name": _name(i),
        "type": TYPES.get(channels.getChannelType(i, True), "unknown"),
        "plugin": plugin,
        "color": hex_color(channels.getChannelColor(i, True)),
        # The volume getter's 2nd argument asks for dB, it is not useGlobalIndex
        "volume": round(channels.getChannelVolume(i, False, True), 3),
        "pan": round(channels.getChannelPan(i, True), 3),
        "mixer_track": channels.getTargetFxTrack(i, True),
    }
    flags = {
        "mute": bool(channels.isChannelMuted(i, True)),
        "solo": bool(channels.isChannelSolo(i, True)),
        "selected": bool(channels.isChannelSelected(i, True)),
    }
    pitch = {
        "pitch_cents": channels.getChannelPitch(i, 1, True),
        "pitch_range": channels.getChannelPitch(i, 2, True),
    }
    if full:
        # A closed fader is -infinity dB, which JSON cannot hold
        db = round(channels.getChannelVolume(i, True, True), 1) if info["volume"] > 0 else None
        return {**info, **flags, **pitch, "volume_db": db}
    # In the list, only what is on or bent
    bent = pitch if pitch["pitch_cents"] else {}
    return {**info, **{key: True for key, on in flags.items() if on}, **bent}


@handler("channels.names")
def names():
    return [_name(i) for i in range(channels.channelCount(True))]


@handler("channels.list")
def list_channels(channel=None):
    if channel is None:
        return [_info(i) for i in range(channels.channelCount(True))]
    _check(channel)
    return _info(channel, full=True)


@handler("channels.set")
def set_channel(
    channel,
    name=None,
    color=None,
    volume=None,
    pan=None,
    mute=None,
    solo=None,
    mixer_track=None,
    pitch_cents=None,
    pitch_range=None,
    select=None,
    show_editor=None,
):
    # Refuse before the first change
    _check(channel)
    color = None if color is None else rgb(color)
    if mixer_track is not None and not 0 <= mixer_track < mixer.trackCount():
        raise ValueError(f"Mixer track {mixer_track} does not exist")
    if pitch_cents is not None:
        limit = 100 * (pitch_range or channels.getChannelPitch(channel, 2, True))
        if abs(pitch_cents) > limit:
            raise ValueError(f"pitch_cents must be within +/-{limit} (the pitch range)")

    if name is not None:
        channels.setChannelName(channel, name, True)
    if color is not None:
        channels.setChannelColor(channel, color, True)
    # 3rd argument of the volume, pan and pitch setters is the pickup mode
    if volume is not None:
        channels.setChannelVolume(channel, volume, midi.PIM_None, True)
    if pan is not None:
        channels.setChannelPan(channel, pan, midi.PIM_None, True)
    # The stubs give soloChannel no value, FL takes the same as muteChannel (checked on 26.1.4)
    if solo is not None:
        channels.soloChannel(channel, int(solo), True)
    if mute is not None:
        channels.muteChannel(channel, int(mute), True)
    if mixer_track is not None:
        channels.setTargetFxTrack(channel, mixer_track, True)
    if pitch_range is not None:
        channels.setChannelPitch(channel, pitch_range, 2, midi.PIM_None, True)
    if pitch_cents is not None:
        channels.setChannelPitch(channel, pitch_cents, 1, midi.PIM_None, True)
    if select is not None:
        channels.selectChannel(channel, int(select), True)
    if show_editor is not None:
        # showEditor does nothing for a channel without a plugin
        channels.showCSForm(channel, int(show_editor), True)


@handler("channels.note")
def note(channel, note, velocity):
    _check(channel)
    channels.midiNoteOn(channel, note, velocity)  # takes a global index; velocity 0 ends the note


def _read_step(channel, step, ticks):
    changed = {}
    for name, (param, default, _top, zero, scale) in STEP_PARAMS.items():
        stored = channels.getCurrentStepParam(channel, step, param, True)
        if stored != default:
            value = (stored - zero) / scale
            changed[name] = int(value) if value.is_integer() else round(value, 3)
    shift = channels.getCurrentStepParam(channel, step, SHIFT, True) - step * ticks
    if shift:
        changed["shift"] = shift
    return {"step": step, **changed} if changed else step


def _parse_step(item, ticks):
    """A step index or {"step": n, field: value} as (step, {FL parameter: stored value})."""
    values = dict(item) if isinstance(item, dict) else {"step": item}
    step = values.pop("step", None)
    if type(step) is not int or not 0 <= step < MAX_STEPS:
        raise ValueError(f"A step must be an integer from 0 to {MAX_STEPS - 1}, got {step!r}")
    stored = {}
    for name, value in values.items():
        if name == "shift":
            if type(value) is not int or not 0 <= value < ticks:
                raise ValueError(f"shift must be an integer from 0 to {ticks - 1} ticks")
            stored[SHIFT] = step * ticks + value
            continue
        if name not in STEP_PARAMS:
            raise ValueError(f"Unknown step field {name}: use {', '.join(STEP_PARAMS)} or shift")
        param, _default, top, zero, scale = STEP_PARAMS[name]
        stored[param] = round(value * scale + zero)
        if not 0 <= stored[param] <= top:
            low, high = (0 - zero) / scale, (top - zero) / scale
            raise ValueError(f"{name} must be from {low:g} to {high:g}")
    return step, stored


@handler("channels.steps")
def steps(channel, swing=False):
    _check(channel)
    pattern = patterns.patternNumber()
    length = patterns.getPatternLength(pattern)
    ticks = general.getRecPPQ() // 4
    result = {
        "channel": channel,
        "pattern": pattern,
        "length_steps": length,
        "steps": [
            _read_step(channel, step, ticks)
            for step in range(length)
            if channels.getGridBit(channel, step, True)
        ],
    }
    if swing:
        result["swing"] = channels.getSwing()
    return result


@handler("channels.set_steps")
def set_steps(channel, steps=None, every=None, offset=0, swing=None):
    """Returns the steps that are on now, or None when the row was left alone."""
    _check(channel)
    pattern = patterns.patternNumber()
    length = patterns.getPatternLength(pattern)
    if every is not None:
        if offset >= length:
            raise ValueError(f"offset must be below the pattern's {length} steps")
        steps = range(offset, length, every)
    wanted = None
    if steps is not None:
        ticks = general.getRecPPQ() // 4
        wanted = dict(_parse_step(item, ticks) for item in steps)  # all checked before a write
    if swing is not None:
        channels.setSwing(swing)  # the channel rack's one knob, for every channel
    if wanted is None:
        return None
    # All off first: a step that stayed on would keep its old values
    for step in range(max([length, *(step + 1 for step in wanted)])):
        channels.setGridBit(channel, step, 0, True)
    for step, values in wanted.items():
        channels.setGridBit(channel, step, 1, True)
        # FL ignores values of a step that is off
        for param, value in values.items():
            channels.setStepParameterByIndex(channel, pattern, step, param, value, True)
    return sorted(wanted)


@handler("channels.quantize")
def quantize(channel):
    _check(channel)
    channels.quickQuantize(channel, 0, True)  # 0: note ends too, not only starts
    return {"channel": channel, "name": _name(channel), "pattern": patterns.patternNumber()}
