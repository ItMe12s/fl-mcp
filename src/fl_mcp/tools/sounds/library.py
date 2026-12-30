"""Finding sounds, and adding, cloning and replacing channels."""

import re
import tempfile
import time
from functools import partial
from pathlib import Path
from typing import Literal

from fl_mcp.core import check_range, tool
from fl_mcp.flp import FlpProject, channels
from fl_mcp.live import app, library
from fl_mcp.live.link import command, wait_for
from fl_mcp.live.project import edit_open_project
from fl_mcp.tools.sounds.channels import listed
from fl_mcp.tools.sounds.plugins import fl_step_preset

LOAD_TIMEOUT = 30.0


@tool(reads=True)
def fl_find(
    kind: Literal["instrument", "effect", "preset", "effect_preset", "sample"],
    query: str = "",
    folder: str | None = None,
    limit: int = 25,
) -> dict:
    """Search what is installed: instruments, effects, their presets, audio samples.
    Samples come as folder: file names; join both for the path.

    Args:
        kind: What to look for.
        query: Words that must all be in the name or its folder.
        folder: For samples: search here, not in FL's packs and browser folders.
        limit: Most results to return, 1 to 1000.
    """
    check_range("limit", limit, 1, 1000)
    if kind == "preset":
        found = library.find_presets(query)
    elif kind == "effect_preset":
        found = library.find_effect_presets(query)
    elif kind == "sample":
        found = library.find_samples(query, folder)
    else:
        found = library.find_plugins(query, kind)
    shown = found[:limit]
    if kind == "sample":
        folders: dict[str, list[str]] = {}
        for item in shown:
            folders.setdefault(item.path.parent.as_posix(), []).append(item.path.name)
        return {"found": len(found), "folders": folders}
    if kind in ("instrument", "effect"):  # a plugin's own name always means the plugin
        return {"found": len(found), "items": [item.name for item in shown]}
    return {"found": len(found), "items": _references(shown)}


def _references(presets: list[library.Item]) -> list[str]:
    """Each as "folder/name", which loading takes; the path for a second preset of the same one."""
    seen: set[str] = set()
    found = []
    for item in presets:
        reference = f"{item.folder}/{item.name}"
        found.append(str(item.path) if reference.lower() in seen else reference)
        seen.add(reference.lower())
    return found


def _add(preset: Path) -> int:
    """Hand a preset to FL, wait for the new channel to settle and return its index."""
    before = command("channels.names")
    app.hand_over(preset)
    deadline = time.monotonic() + LOAD_TIMEOUT
    last = None
    while time.monotonic() < deadline:
        time.sleep(0.3)
        if dialog := app.open_dialog():
            raise RuntimeError(f"FL Studio opened a dialog: {dialog}. See fl_answer_dialog")
        try:
            names = command("channels.names")
        except RuntimeError:  # FL does not answer while it loads
            continue
        # A channel appears before its plugin is loaded, and a rename is lost then
        if len(names) > len(before) and names == last:
            # Next to one of the same name any could be the new one: FL selects that
            fits = [i for i in range(len(names)) if names[:i] + names[i + 1 :] == before]
            chosen = [i for i in fits if len(fits) > 1 and _describe(i)["selected"]]
            return (chosen or fits or [len(before)])[-1]
        last = names
    raise RuntimeError(f"No new channel appeared within {LOAD_TIMEOUT:g} s")


def _sample(path: str) -> Path:
    file = Path(path).resolve()
    if file.suffix.lower() not in library.AUDIO_TYPES or not file.is_file():
        raise ValueError(f"Not an existing {'/'.join(library.AUDIO_TYPES)} file: {file}")
    return file


def _add_sample(sample: Path, name: str) -> int:
    with tempfile.TemporaryDirectory(prefix="fl-sample-", ignore_cleanup_errors=True) as temp:
        preset = Path(temp) / (re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name) + ".fst")
        preset.write_bytes(channels.sampler_preset(str(sample), name))
        return _add(preset)


def _describe(channel: int) -> dict:
    return command("channels.list", channel=channel)


def _preset(target: str) -> str:
    return command("plugins.preset", target=target)["preset"]


def _load(found: Path) -> int:
    """Add a channel for a resolved instrument. A FLEX preset has no file FL could load, so
    plain FLEX is added and told the preset's name."""
    if found.parent.suffix.lower() not in library.FLEX_PACKS:
        return _add(found)
    app.require_stopped()  # the edit reloads: refuse before FLEX is added
    index = _add(library.resolve_instrument("FLEX"))
    edit_open_project(lambda p: channels.set_flex_preset(p, index, found.parent.stem, found.name))
    # From the name FLEX loads the sound but keeps its filter, delay and reverb knobs as they
    # were. Stepping to a preset sets those too
    target = f"channel:{index}"
    fl_step_preset(target, 1)
    # A preset with large samples loads for longer than a step waits. Stepping back before the
    # next preset is there gets lost, and FLEX ends up on that next one
    wait_for(partial(_preset, target), lambda name: name != found.name, timeout=LOAD_TIMEOUT)
    fl_step_preset(target, -1)
    now = wait_for(partial(_preset, target), found.name.__eq__, timeout=LOAD_TIMEOUT)
    if now != found.name:
        raise RuntimeError(f"FLEX loaded {now!r} instead of {found.name!r} on channel {index}")
    command("channels.set", channel=index, name=found.name)  # as a loaded .fst does
    return index


@tool
def fl_add_channel(
    instrument: str | None = None,
    sample: str | None = None,
    clone: int | None = None,
    name: str | None = None,
    mixer_track: int | None = None,
    volume: float | None = None,
    layer: list[int] | None = None,
) -> dict:
    """Add a channel: an instrument, a sample, a copy of another channel, or a layer.

    Cloning copies every setting but no notes. Cloning, layering or loading a FLEX preset
    reloads the project.

    Args:
        instrument: Instrument name, preset name or .fst path, see fl_find.
        sample: Audio file for a new sampler channel (.wav, .mp3, .ogg, .flac, .wv).
        clone: Channel to copy.
        name: Name of the new channel.
        mixer_track: Mixer track to route it to.
        volume: 0.0 to 1.0.
        layer: Channels a new layer channel plays together.
    """
    if sum(source is not None for source in (instrument, sample, clone, layer)) != 1:
        raise ValueError("Give exactly one of instrument, sample, clone or layer")
    check_range("volume", volume, 0, 1)
    if clone is not None:
        index = edit_open_project(lambda p: channels.clone(p, clone, name))
    elif layer is not None:
        index = edit_open_project(lambda p: channels.add_layer(p, layer, name))
    elif sample is not None:
        file = _sample(sample)
        index = _add_sample(file, name or file.stem)
    else:
        index = _load(library.resolve_instrument(instrument))
    changes = {
        "name": name if instrument or sample else None,
        "mixer_track": mixer_track,
        "volume": volume,
    }
    if any(value is not None for value in changes.values()):
        command("channels.set", channel=index, **changes)
    made = wait_for(
        lambda: _describe(index),
        lambda c: (
            (not name or c["name"] == name)
            and (mixer_track is None or c["mixer_track"] == mixer_track)
        ),
    )
    made = {"index": index, **listed(made)}
    return made if layer is None else {**made, "layer": list(dict.fromkeys(layer))}


def _replaced(channel: int) -> dict:
    """What another sound can change of a channel."""
    now = listed(_describe(channel))
    return {"index": channel, **{key: now[key] for key in ("name", "type", "plugin") if key in now}}


@tool(destroys=True)
def fl_replace_sound(
    channel: int,
    instrument: str | None = None,
    sample: str | None = None,
    layer: list[int] | None = None,
) -> dict:
    """Give a channel another sound. Notes, name, color, volume, pan and mixer track stay. Reloads
    the project.

    Args:
        channel: Channel index.
        instrument: Instrument name, preset name or .fst path, see fl_find.
        sample: Audio file, for a sampler or audio clip channel; its settings stay too.
        layer: For a layer channel: the channels it plays from now on.
    """
    if sum(source is not None for source in (instrument, sample, layer)) != 1:
        raise ValueError("Give one of instrument, sample or layer")
    if layer is not None:
        edit_open_project(lambda p: channels.set_layer(p, channel, layer))
        return {**_replaced(channel), "layer": list(dict.fromkeys(layer))}
    if sample is not None:
        path = str(_sample(sample))
        edit_open_project(lambda p: channels.set_sample(p, channel, path))
        return _replaced(channel)
    preset = library.resolve_instrument(instrument)
    # Refuse before anything is loaded
    if _describe(channel)["type"] in ("audio", "automation"):
        raise ValueError(f"Channel {channel} is a clip and plays no notes")
    source = _load(preset)
    if source <= channel:  # FL put the new one in front
        channel += 1

    def change(project: FlpProject) -> None:
        channels.take_sound(project, channel, source)

    edit_open_project(change)
    return _replaced(channel - (source < channel))  # the added channel is gone again
