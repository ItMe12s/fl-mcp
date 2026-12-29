"""The MCP server object and the decorator every tool uses."""

from __future__ import annotations

import functools
import msvcrt
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib.metadata import version
from pathlib import Path
from threading import Lock

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.tools import Tool
from pydantic import ConfigDict, with_config

INSTRUCTIONS = """
Controls FL Studio on Windows, next to the person who composes in it. Start with fl_status and
fl_overview, then call fl_changes once: later calls tell what is different since.

Positions and lengths are in beats (quarter notes) unless a field says seconds or steps.
Channel, mixer track, slot and playlist track numbers are the ones FL's own tools report:
channels from 0, mixer track 0 is the master, slots 0-9, patterns and playlist tracks from 1.
Lists leave out what is at its default: pan 0, mixer volume 0 dB, not muted, no plugin and so on.

Three kinds of tools:
- Live tools change the running FL at once, and FL's undo covers most of them.
- Project file tools ("Reloads the project" in their text) save the project, edit the file,
  keep a backup and reopen it, about a second. That clears FL's undo; fl_restore_backup goes
  back instead. Send everything of one kind in one call, and several such calls in one fl_batch:
  they share one reload. They need a project that has a file:
  fl_new_project, fl_start with a path, or fl_save_project with a path. They wait while the song
  plays, then fail: do not stop playback you did not start, ask or try later.
- fl_look, fl_click and fl_press see and operate any window of FL and its plugins, for what no
  other tool does. They are slower and less exact, so look at the picture after each step.

Judge sound with fl_render and fl_analyze_audio, not by guessing. Each effect slot has its own
Mix knob (dry/wet), which is not a plugin parameter: check it before judging an effect.

It is the composer's song:
- "This" channel, pattern or track is the one under "focus" in fl_status.
- They edit too. Call fl_changes before you continue after a pause, and build on what you find.
- Change only what was asked for. For anything open to taste, offer two or three ideas first.
- Add rather than replace: a new pattern, channel or arrangement leaves theirs to compare with.
  Name what you add.
- Work in small steps and say after each what changed, where, and how to go back.
"""

LOCK_FILE = Path(tempfile.gettempdir()) / "fl-mcp.lock"
LOCK_TIMEOUT = 30.0

mcp = FastMCP(name="fl-mcp", instructions=INSTRUCTIONS, version=version("fl-mcp"))

# For a TypedDict parameter: a misspelled field is an error instead of being dropped silently
strict = with_config(ConfigDict(extra="forbid"))

# FastMCP runs calls that arrive together in parallel threads. There is one FL and one project
# file, so of two edits at once the later would undo the earlier.
_one_at_a_time = Lock()


@contextmanager
def _only_server() -> Iterator[None]:
    """Keep out the servers of other AI clients, which share this FL. Windows frees the lock of
    a server that ends."""
    with LOCK_FILE.open("a+b") as file:
        deadline = time.monotonic() + LOCK_TIMEOUT
        while True:
            file.seek(0)
            try:
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError(
                        "Another AI client is using FL Studio right now. Try again later."
                    ) from None
                time.sleep(0.05)
        try:
            yield
        finally:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)


# Every tool's function by name, for fl_batch
functions: dict[str, Callable] = {}
destroying: set[str] = set()


def _shorten(parameters: dict) -> None:
    """Describe an optional parameter as one to leave out, not as one that may be null too.

    That is a tenth of the text every AI reads before it starts. Null is still accepted.
    """
    for schema in parameters.get("properties", {}).values():
        kinds = [kind for kind in schema.get("anyOf", []) if kind != {"type": "null"}]
        if schema.get("default", ...) is None and kinds:
            del schema["anyOf"], schema["default"]
            schema.update(kinds[0] if len(kinds) == 1 else {"anyOf": kinds})


def tool(fn: Callable | None = None, *, reads: bool = False, destroys: bool = False) -> Callable:
    """Register a function as an MCP tool. What it raises becomes the tool's error message.

    AI clients use the labels to decide what to ask the user about: `reads` changes neither the
    project nor files, `destroys` is there to delete, discard or close, operates windows or can
    overwrite a file. fl_batch does not run those.
    """
    if fn is None:
        return functools.partial(tool, reads=reads, destroys=destroys)

    @functools.wraps(fn)
    def run(*args, **kwargs):
        try:
            with _one_at_a_time, _only_server():
                return fn(*args, **kwargs)
        except KeyError as error:
            raise ToolError(f"Missing field: {error.args[0]}") from error
        except (RuntimeError, ValueError, TypeError, OSError) as error:
            raise ToolError(str(error)) from error

    made = Tool.from_function(
        run,
        annotations={"readOnlyHint": reads, "destructiveHint": destroys, "openWorldHint": False},
        # Results are plain dicts, so a schema would say nothing and cost every AI tokens
        output_schema=None,
    )
    _shorten(made.parameters)
    mcp.add_tool(made)
    functions[fn.__name__] = fn
    if destroys:
        destroying.add(fn.__name__)
    return fn


def check_range(name: str, value: float | None, low: float, high: float) -> None:
    """Refuse a value outside low to high. None means it was not given."""
    if value is not None and not low <= value <= high:
        raise ValueError(f"{name} must be from {low:g} to {high:g}, not {value}")


def brief(item: dict, defaults: dict) -> dict:
    """The item without the fields that are at their default, which only cost the AI context."""
    return {
        key: value for key, value in item.items() if key not in defaults or value != defaults[key]
    }
