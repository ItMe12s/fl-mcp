"""The MCP server object and the decorator every tool uses."""

from __future__ import annotations

import functools
from collections.abc import Callable
from threading import Lock

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import ConfigDict, with_config

INSTRUCTIONS = """
Controls FL Studio on Windows. Start with fl_status, then fl_overview.

Positions and lengths are in beats (quarter notes) unless a field says seconds or steps.
Channel, mixer track, slot and playlist track numbers are the ones FL's own tools report:
channels from 0, mixer track 0 is the master, slots 0-9, patterns and playlist tracks from 1.

Three kinds of tools:
- Live tools change the running FL at once, and FL's undo covers most of them.
- Project file tools ("Reloads the project" in their text) save the project, edit the file,
  keep a backup and reopen it, about 2 seconds. That clears FL's undo; fl_restore_backup goes
  back instead. Send everything of one kind in one call. They need a project that has a file:
  fl_new_project, fl_start with a path, or fl_save_project with a path.
- fl_look, fl_click and fl_press see and operate any window of FL and its plugins, for what no
  other tool does. They are slower and less exact, so look at the picture after each step.

Judge sound with fl_render and fl_analyze_audio, not by guessing. Each effect slot has its own
Mix knob (dry/wet), which is not a plugin parameter: check it before judging an effect.
"""

mcp = FastMCP(name="fl-studio-mcp", instructions=INSTRUCTIONS)

# For a TypedDict parameter: a misspelled field is an error instead of being dropped silently
strict = with_config(ConfigDict(extra="forbid"))

# FastMCP runs calls that arrive together in parallel threads. There is one FL and one project
# file, so of two edits at once the later would undo the earlier.
_one_at_a_time = Lock()


def tool(fn: Callable) -> Callable:
    """Register a function as an MCP tool. What it raises becomes the tool's error message."""

    @functools.wraps(fn)
    def run(*args, **kwargs):
        try:
            with _one_at_a_time:
                return fn(*args, **kwargs)
        except KeyError as error:
            raise ToolError(f"Missing field: {error.args[0]}") from error
        except (RuntimeError, ValueError, TypeError, OSError) as error:
            raise ToolError(str(error)) from error

    mcp.tool(run)
    return fn
