"""Loaded instruments and effects: their parameters and presets.

A plugin is named by a target: "channel:N" or "mixer:TRACK:SLOT".
"""

import re
import unicodedata

import channels
import general
import midi
import mixer
import plugins

from flmcp.mixer import SLOTS, slot_state
from flmcp.registry import handler


def _locate(target):
    """The (index, slot) FL's plugin functions take. Slot -1 is a channel."""
    match = re.fullmatch(r"channel:(\d+)|mixer:(\d+):(\d)", target)
    if not match:
        raise ValueError('target must be "channel:N" or "mixer:TRACK:SLOT" with slot 0-9')
    channel, track, slot = match.groups()
    if channel is not None:
        index, slot = int(channel), -1
        exists = index < channels.channelCount(True)
    else:
        index, slot = int(track), int(slot)
        exists = index < mixer.trackCount() - 1  # the last one is the hidden "Current" track
    if not (exists and plugins.isValid(index, slot, True)):
        raise ValueError(f"No plugin at {target}")
    return index, slot


def _name(index, slot):
    # The third argument is userName, not useGlobalIndex
    return plugins.getPluginName(index, slot, False, True)


def _fold(name):
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def _names(index, slot):
    count = plugins.getParamCount(index, slot, True)
    return [plugins.getParamName(i, index, slot, True) for i in range(count)]


def _parameter(i, index, slot):
    try:
        # The fourth argument is pickupMode, not useGlobalIndex
        text = plugins.getParamValueString(i, index, slot, midi.PIM_None, True)
    except (RuntimeError, TypeError, ValueError):
        text = ""  # a display text is optional for plugins
    return {
        "index": i,
        "name": plugins.getParamName(i, index, slot, True),
        "value": plugins.getParamValue(i, index, slot, True),
        "value_text": text,
    }


@handler("plugins.list")
def list_loaded():
    found = []
    for i in range(channels.channelCount(True)):
        if plugins.isValid(i, -1, True):
            name = channels.getChannelName(i, True)
            found.append({"target": f"channel:{i}", "plugin": _name(i, -1), "name": name})
    for track in range(mixer.trackCount() - 1):
        for slot in range(SLOTS):
            if plugins.isValid(track, slot, True):
                found.append(
                    {
                        "target": f"mixer:{track}:{slot}",
                        "plugin": _name(track, slot),
                        "name": mixer.getTrackName(track),
                    }
                )
    return found


@handler("plugins.get")
def get(target, query="", limit=64, start=0):
    index, slot = _locate(target)
    names = _names(index, slot)
    wanted = _fold(query)
    # VSTs report 4240 parameters, mostly unnamed ones they do not use
    matches = [i for i, name in enumerate(names) if name.strip() and wanted in _fold(name)]
    page = matches[start : start + limit]
    result = {
        "target": target,
        "plugin": _name(index, slot),
        **preset(target),
        "matching": len(matches),
        "parameters": [_parameter(i, index, slot) for i in page],
        "next_start": start + limit if start + limit < len(matches) else None,
    }
    if slot >= 0:
        # The slot's Mix knob scales the whole effect but is not a plugin parameter
        result["slot"] = slot_state(index, slot)
    return result


@handler("plugins.read")
def read(target, indexes):
    index, slot = _locate(target)
    return [_parameter(i, index, slot) for i in indexes]


@handler("plugins.set")
def set_parameters(target, parameters):
    """Write all values, or none if one is refused. Returns the indexes, to read back later."""
    index, slot = _locate(target)
    names = _names(index, slot)
    values = {}
    for edit in parameters:
        parameter = edit["parameter"]
        if isinstance(parameter, str):
            found = [i for i, name in enumerate(names) if _fold(name) == _fold(parameter)]
            if len(found) != 1:
                raise ValueError(
                    f"{len(found)} parameters are named {parameter!r}, at indexes {found[:20]}. "
                    "Give the index."
                )
            parameter = found[0]
        if not 0 <= parameter < len(names) or not names[parameter].strip():
            raise ValueError(f"{target} has no parameter {parameter}")
        if parameter in values:
            raise ValueError(f"Parameter {parameter} is given twice")
        values[parameter] = edit["value"]
    if not general.safeToEdit():
        raise RuntimeError("FL Studio says it is not safe to edit now")
    for parameter, value in values.items():
        # The fifth argument is pickupMode: a true value there makes FL ignore the write
        plugins.setParamValue(value, parameter, index, slot, midi.PIM_None, True)
    return list(values)


@handler("plugins.preset")
def preset(target, steps=0):
    """Step through the presets. Returns the preset as it was before: the name may change only
    after this callback returns."""
    index, slot = _locate(target)
    before = {
        "preset": plugins.getName(index, slot, midi.FPN_Preset, midi.GPN_GetCurrentPreset, True),
        "preset_count": plugins.getPresetCount(index, slot, True),
    }
    step = plugins.nextPreset if steps > 0 else plugins.prevPreset
    for _ in range(abs(steps)):
        step(index, slot, True)
    return before
