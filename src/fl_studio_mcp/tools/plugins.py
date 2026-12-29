"""Loading effects, and the parameters and presets of loaded plugins."""

from __future__ import annotations

import time
from typing import TypedDict

from fl_studio_mcp.core import strict, tool
from fl_studio_mcp.library import find_plugins
from fl_studio_mcp.link import command, wait_for

# Plugins round to their own steps: 0.6 can read back as 0.60013
_TOLERANCE = 0.005


@strict
class Parameter(TypedDict):
    parameter: int | str
    value: float


@tool
def fl_load_effect(track: int, name: str) -> dict:
    """Load an effect into the next free slot of a mixer track. FL opens its window.

    Args:
        track: Mixer track, 0 = master.
        name: Installed effect, e.g. "Fruity Reeverb 2".
    """
    matches = find_plugins(name, "effect")
    exact = [entry for entry in matches if entry.name.lower() == name.strip().lower()]
    if not matches:
        raise ValueError(f"No installed effect matches {name!r}")
    if not exact and len(matches) > 1:
        names = [entry.name for entry in matches[:15]]
        raise ValueError(f"{name!r} matches several effects, use one of: {names}")
    path = str((exact or matches)[0].path)
    # Big plugins take seconds to load, and FL answers nothing meanwhile
    before = command("mixer.load", track=track, preset_path=path, timeout=30)

    def new_effects() -> list:
        effects = command("mixer.track", track=track, timeout=30)["effects"]
        return [e for e in effects if e["name"] and before.get(str(e["slot"])) != e["name"]]

    loaded = wait_for(new_effects, bool, timeout=10)
    if not loaded:
        raise RuntimeError(f"FL Studio did not load {path}")
    return {"track": track, **loaded[0]}


@tool
def fl_list_plugins() -> dict:
    """List every loaded instrument and effect with its target for the other plugin tools."""
    return {"plugins": command("plugins.list", timeout=10)}


@tool
def fl_get_plugin(target: str, query: str = "", limit: int = 64, start: int = 0) -> dict:
    """Get a plugin's preset and its named parameters, values from 0 to 1.

    Args:
        target: "channel:N" or "mixer:TRACK:SLOT", as fl_list_plugins reports it.
        query: Text the parameter name must contain.
        limit: Parameters per page, 1 to 128.
        start: Matches to skip: next_start of the previous page.
    """
    if not 1 <= limit <= 128 or start < 0:
        raise ValueError("limit must be 1 to 128 and start at least 0")
    return command(
        "plugins.get", target=target, query=query, limit=limit, start=start, timeout=15
    )


@tool
def fl_set_plugin(target: str, parameters: list[Parameter]) -> dict:
    """Set plugin parameters. Nothing is written if one of them is refused.

    Args:
        target: "channel:N" or "mixer:TRACK:SLOT".
        parameters: Each has parameter (exact name or index) and value (0 to 1). In the reply,
            verified false means the plugin reports another value than the one set.
    """
    if not parameters:
        raise ValueError("Nothing to set")
    for edit in parameters:
        parameter, value = edit["parameter"], edit["value"]
        if type(parameter) not in (int, str):
            raise ValueError(f"parameter must be a name or an index, not {parameter!r}")
        if type(value) not in (int, float) or not 0 <= value <= 1:
            raise ValueError(f"value must be 0 to 1, not {value!r}")
    indexes = command("plugins.set", target=target, parameters=parameters, timeout=15)
    wanted = [edit["value"] for edit in parameters]

    def verified(read: list) -> list:
        return [abs(p["value"] - v) <= _TOLERANCE for p, v in zip(read, wanted, strict=True)]

    read = wait_for(
        lambda: command("plugins.read", target=target, indexes=indexes),
        lambda values: all(verified(values)),
    )
    return {
        "target": target,
        "parameters": [{**p, "verified": ok} for p, ok in zip(read, verified(read), strict=True)],
    }


@tool
def fl_step_preset(target: str, steps: int = 1) -> dict:
    """Switch a plugin to a later or earlier preset.

    Args:
        target: "channel:N" or "mixer:TRACK:SLOT".
        steps: Presets to move, negative for backwards, -100 to 100.
    """
    if not 1 <= abs(steps) <= 100:
        raise ValueError("steps must be -100 to 100 and not 0")
    before = command("plugins.preset", target=target)["preset"]
    command("plugins.preset", target=target, steps=steps, timeout=15)
    # A plugin with one preset keeps its name, so an unchanged one is not an error
    wait_for(
        lambda: command("plugins.preset", target=target),
        lambda p: p["preset"] != before,
        timeout=0.5,
    )
    time.sleep(0.1)  # several steps show the names between first
    return {"target": target, **command("plugins.preset", target=target)}
