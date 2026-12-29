# FL Studio MCP

An MCP server that lets an AI use FL Studio on Windows like a person does, without mouse or
keyboard. Python 3.12, FL Studio 2024 or later, checked with 26.2.3.

## Layout

| Path | What |
|---|---|
| `src/fl_studio_mcp/core.py` | The server object, its instructions, the `@tool` decorator |
| `src/fl_studio_mcp/link.py` | `command("domain.action", **params)` to the controller, `wait_for` |
| `src/fl_studio_mcp/app.py` | The FL program: processes, windows, dialogs, handing it files |
| `src/fl_studio_mcp/ui.py` | Pictures of FL's windows, and clicks and keys sent to them |
| `src/fl_studio_mcp/project.py` | Saving, opening and editing the open project's file |
| `src/fl_studio_mcp/flp/` | The project file format. Pure code, knows nothing of a running FL |
| `src/fl_studio_mcp/audio.py` | Measuring and converting audio with ffmpeg |
| `src/fl_studio_mcp/library.py` | Finding installed plugins, presets and samples |
| `src/fl_studio_mcp/midi_file.py`, `harmony.py` | MIDI files; chords and humanizing |
| `src/fl_studio_mcp/tools/` | The MCP tools, one module per area. Thin: check, call, shape |
| `fl_controller/` | Runs inside FL: `device_FLStudioMCP.py` and one `flmcp/` module per area |
| `tests/` | pytest. Tools run against the real controller code on FL's API stubs |

## Three ways into FL

- **Live**: a tool calls `command`, a function with `@handler("domain.action")` in
  `fl_controller/flmcp/` runs in FL. Use it for everything FL's scripting API can do.
- **Project file**: `project.edit_open_project(change)` saves, lets `change` edit an `FlpProject`,
  and reloads. Use it only for what the API cannot do.
- **Windows**: `ui.py` posts messages to FL's windows, so nothing takes the focus. FL also looks
  where the real pointer is, which is borrowed for a moment. For what the other two cannot reach. Never build a tool on fixed positions: they change with plugin, size and version.

## Rules

- A tool is a plain function with `@tool`, typed parameters and a Google style docstring: the
  first line and `Args:` are what the AI reads, so say units, ranges and defaults, and nothing
  else. The text of a tool that reloads the project says "Reloads the project".
- Tools and handlers return data (dict or list, a picture for windows), never sentences. Failures
  are raised: `ValueError` for a bad request, `RuntimeError` for FL. No `{"error": ...}`, no
  try/except that only rewraps.
- After a change return the state FL reports now, read back in a new command if FL applies it
  late (`wait_for`). Never report what was asked for as if it had happened.
- One tool per thing with optional fields, not one tool per field. `None` means "leave as is".
  A setter with nothing to set is a `ValueError`.
- Check ranges in one place: in the tool if FL is not needed to know them, else in the handler.
- Handlers take keyword parameters and use FL's API directly. Channel indexes are always global
  (`useGlobalIndex=True`), effect slots 0-9, `midi.*` constants instead of numbers. Inside FL
  there is no `winreg`, no `ctypes`, no `os.replace`.
- A comment says why, most of all where FL behaves unexpectedly. Keep such findings.
- No new dependencies. No code for later. Line length 100.
- Findings about FL's file format are proven by rendering a changed project and measuring it, not
  by reading values back. README.md lists every tool.
- `uv run ruff check .` and `uv run pytest -q` must pass. Changes to `fl_controller/` reach FL
  after `install.ps1` and a restart of FL.
