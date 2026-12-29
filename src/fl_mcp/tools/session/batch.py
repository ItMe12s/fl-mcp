"""Several tools in one call."""

from typing import Any, NotRequired, TypedDict

from pydantic import validate_call

from fl_mcp.core import destroying, functions, strict, tool
from fl_mcp.live import project

MOST = 50


@strict
class Call(TypedDict):
    tool: str
    arguments: NotRequired[dict[str, Any]]


def _refuse(name: str) -> None:
    if name not in functions:
        raise ValueError(f"There is no tool {name!r}")
    # The user may have allowed fl_batch once, but wants to be asked about each of these
    if name in destroying or name in ("fl_look", "fl_batch"):
        raise ValueError(f"{name} must be called on its own")


@tool
def fl_batch(calls: list[Call]) -> dict:
    """Run several tools in order, in one call. Those that reload the project share one reload as
    long as they follow each other, so put them together. Stops at the first that fails: "failed"
    tells which. Those before it are done, except "lost_calls".

    Args:
        calls: 1 to 50 of {"tool": "fl_write_notes", "arguments": {...}}. Not for fl_look and tools
            that delete, close or operate windows.
    """
    if not 1 <= len(calls) <= MOST:
        raise ValueError(f"Give 1 to {MOST} calls")
    for call in calls:
        _refuse(call["tool"])
    out: dict[str, Any] = {"results": []}
    waiting: list[int] = []  # calls whose edits FL has not loaded
    try:
        with project.one_reload() as edits:
            for number, call in enumerate(calls):
                try:
                    run = validate_call(functions[call["tool"]])
                    out["results"].append(run(**call.get("arguments", {})))
                except (KeyError, RuntimeError, ValueError, TypeError, OSError) as error:
                    text = f"Missing field: {error}" if isinstance(error, KeyError) else str(error)
                    out["failed"] = {"call": number, "tool": call["tool"], "error": text}
                    break
                waiting = [*waiting, number] if edits.project else []
    except RuntimeError as error:  # FL did not load the last edits
        out["failed"] = {"lost_calls": waiting, "error": str(error)}
    return out
