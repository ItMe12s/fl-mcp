# fl-mcp

An MCP server that lets an AI use FL Studio on Windows like a person does, without mouse or keyboard.
Python 3.12, FL Studio 2024 or later, tested with 26.2.3 only.

## Layout

| Path | What |
|---|---|
| `src/fl_mcp/core.py` | The server object, its instructions, `@tool`, `check_range` |
| `src/fl_mcp/prompts.py` | The prompts the composer picks |
| `src/fl_mcp/server.py` | Entry point, imports every tool module |
| `src/fl_mcp/live/` | The running FL: commands, processes and dialogs, windows, project files, library, changes |
| `src/fl_mcp/flp/` | The project file format. Pure code, knows nothing of a running FL |
| `src/fl_mcp/audio/` | Measuring and converting audio with ffmpeg |
| `src/fl_mcp/music/` | MIDI files; chords and humanizing |
| `src/fl_mcp/tools/session/` | Tools for FL itself, projects, transport, changes and windows |
| `src/fl_mcp/tools/sounds/` | Tools for channels, the library, plugins and sound design |
| `src/fl_mcp/tools/song/` | Tools for patterns, notes, clips and the playlist |
| `src/fl_mcp/tools/mix/` | Tools for the mixer, rendering and audio files |
| `fl_controller/` | Runs inside FL: `device_FLStudioMCP.py` and one `flmcp/` module per area |
| `tests/` | pytest, folders mirror `src/fl_mcp/`. Tools run on the real controller code and API stubs |

## Three ways into FL

- **Live**: a tool calls `command` (`live/link.py`), a function with `@handler("domain.action")` in `fl_controller/flmcp/` runs in FL.
  Use it for everything FL's scripting API can do.
- **Project file**: `edit_open_project(change)` (`live/project.py`) saves, lets `change` edit an `FlpProject`, and reloads.
  Use it only for what the API cannot do.
- **Windows**: `live/ui.py` posts messages to FL's windows, so nothing takes the focus.
  FL also looks where the real pointer is, which is borrowed for a moment.
  For what the other two cannot reach.
  Never build a tool on fixed positions: they change with plugin, size and version.

## Rules

- Imports go one way: `tools` use `live`, `flp`, `audio` and `music`, never the other way round.
  `flp`, `audio` and `music` import nothing from `live` and know nothing of a running FL.
- A new tool goes in the `tools/` module of its area (modules are found by themselves), a new handler in the `fl_controller/flmcp/` module of its area.
- `@tool(reads=True)` for a tool that changes neither the project nor files, `@tool(destroys=True)` for one that is there to delete, discard or close, operates windows or can overwrite a file.
  AI clients decide by these when to ask, and `fl_batch` does not run the second kind.
- Every answer costs the AI context: lists leave out defaults (`core.brief`), a setter returns what was set, notes and points are rows, a long list comes in parts.
  Say nothing twice.
- `edit_open_project` inside `fl_batch` only collects edits; any `command` makes FL load them first.
- Anything that reloads or closes the project goes through `project.edit_open_project` or calls `app.require_stopped`, so the composer is not cut off while listening.
- A tool is a plain function with `@tool`, typed parameters and a Google style docstring: the whole docstring is what the AI reads, so say units, ranges and defaults, and nothing else.
  The text of a tool that reloads the project says "Reloads the project".
- Tools and handlers return data (dict or list, a picture for windows), never sentences.
  Failures are raised: `ValueError` for a bad request, `RuntimeError` for FL.
  No `{"error": ...}`, no try/except that only rewraps.
- After a change return the state FL reports now, read back in a new command if FL applies it late (`wait_for`).
  Never report what was asked for as if it had happened.
- One tool per thing with optional fields, not one tool per field.
  `None` means "leave as is".
  A setter with nothing to set is a `ValueError`.
- Check ranges in one place: in the tool if FL is not needed to know them (`core.check_range` for numbers), else in the handler.
- Handlers take keyword parameters and use FL's API directly.
  Channel indexes are always global (`useGlobalIndex=True`), effect slots 0-9, `midi.*` constants instead of numbers.
  Inside FL there is no `winreg`, no `ctypes`, no `os.replace`.
- A comment says why, most of all where FL behaves unexpectedly.
  Keep such findings.
- No new dependencies.
  No code for later.
  Line length 100 in code, one sentence per line in docs.
- Findings about FL's file format are proven by rendering a changed project and measuring it, not by reading values back.
  Compare what you write with what FL writes for the same thing: FLEX loads a preset by name, but only its own preset step sets the knobs.
  Render twice before you blame an edit: two renders of one file can differ in their first seconds.
  README.md lists every tool.
- `uv run ruff format --check .`, `uv run ruff check .` and `uv run pytest -q` must pass.
  Changes to `fl_controller/` reach FL after `install.ps1` and a restart of FL.
