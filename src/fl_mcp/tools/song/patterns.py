"""Patterns."""

from __future__ import annotations

from fl_mcp.core import tool
from fl_mcp.live.link import command, wait_for


def _copy(pattern: int) -> int:
    # The copy can take the number that was current, so compare the whole list
    before = command("patterns.list")
    command("patterns.clone", pattern=pattern)
    if wait_for(lambda: command("patterns.list"), lambda now: now != before) == before:
        raise RuntimeError("FL did not copy the pattern. An empty one cannot be copied")
    return command("patterns.get")["index"]


@tool
def fl_set_pattern(
    pattern: int | None = None,
    name: str | None = None,
    color: str | None = None,
    length_steps: int | None = None,
    select: bool = True,
    copy_of: int | None = None,
) -> dict:
    """Change a pattern, start a new one, or copy one. Returns what was set.

    Args:
        pattern: Pattern number from 1. Default: the next empty pattern.
        name: "" restores the default name.
        color: "#RRGGBB".
        length_steps: 4 steps are one beat.
        select: Make it the current pattern.
        copy_of: Copy this pattern and change the copy. FL puts it right behind its source, so
            later patterns move up by one number, and selects it.
    """
    if not select and name is None and color is None and length_steps is None:
        raise ValueError("Nothing to set")
    if length_steps is not None and length_steps < 1:
        raise ValueError("length_steps must be 1 or more")
    if copy_of is not None:
        if pattern is not None or not select:
            raise ValueError("copy_of makes and selects its own pattern")
        pattern = _copy(copy_of)
    index = command(
        "patterns.set",
        pattern=pattern,
        name=name,
        color=color,
        length_steps=length_steps,
        select=select,
    )
    info = wait_for(
        lambda: command("patterns.get", pattern=index),
        lambda info: (
            (not name or info["name"] == name)
            and (color is None or info["color"] == color.lower())
            and (length_steps is None or info["length_steps"] == length_steps)
            and (not select or info["current"])
        ),
    )
    # FL's setter is undocumented: a refused length must not pass silently
    if length_steps is not None and info["length_steps"] != length_steps:
        raise RuntimeError(
            f"Pattern {index} is {info['length_steps']} steps long instead of {length_steps}"
        )
    result = {"index": index, "name": info["name"]}
    asked = (("color", color), ("length_steps", length_steps))
    result |= {key: info[key] for key, value in asked if value is not None}
    if info["current"] != select:  # only news if it is not as asked
        result["current"] = info["current"]
    return result
