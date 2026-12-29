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
    tells which, those before it are done.

    Args:
        calls: 1 to 50 of {"tool": "fl_write_notes", "arguments": {...}}. Not for fl_look and tools
            that delete, close or operate windows.
    """
    if not 1 <= len(calls) <= MOST:
        raise ValueError(f"Give 1 to {MOST} calls")
    for call in calls:
        _refuse(call["tool"])
    results = []
    with project.one_reload():
        for number, call in enumerate(calls):
            try:
                run = validate_call(functions[call["tool"]])
                results.append(run(**call.get("arguments", {})))
            except KeyError as error:
                failure = f"Missing field: {error.args[0]}"
            except (RuntimeError, ValueError, TypeError, OSError) as error:
                failure = str(error)
            else:
                continue
            return {"results": results,
                    "failed": {"call": number, "tool": call["tool"], "error": failure}}
    return {"results": results}
