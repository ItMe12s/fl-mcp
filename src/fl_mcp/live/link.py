"""Commands to the controller script inside FL Studio.

A command is written to a JSON file, a MIDI note on a virtual port wakes the script, and its
answer comes back in a second JSON file.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
import winreg
from collections.abc import Callable
from pathlib import Path
from threading import Lock
from typing import Any
from uuid import uuid4

import mido

TRIGGER_NOTE = 127
POLL = 0.01

_lock = Lock()  # one command file is shared by all tools
_port: Any = None
before_command: Callable[[], None] | None = None  # see project.one_reload


def _registry(key: str, value: str) -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            return os.path.expandvars(winreg.QueryValueEx(handle, value)[0])
    except OSError:
        return ""


def settings_dir() -> Path:
    """FL's Settings folder, also when its user data folder or Documents was moved."""
    override = os.environ.get("FL_MCP_SETTINGS_DIR")
    if override:
        return Path(override)
    shared = _registry(r"Software\Image-Line\Shared\Paths", "Shared data")
    documents = _registry(
        r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders", "Personal"
    )
    documents = documents or str(Path.home() / "Documents")
    roots = [Path(shared)] if shared else []
    roots.append(Path(documents) / "Image-Line")
    folders = [root / "FL Studio" / "Settings" for root in roots]
    return next((folder for folder in folders if folder.is_dir()), folders[-1])


def controller_dir() -> Path:
    return settings_dir() / "Hardware" / "FLStudioMCP"


def _choose_port(names: list[str]) -> str:
    wanted = os.environ.get("FL_MCP_MIDI_PORT")
    found = [n for n in names if (wanted in n if wanted else "loopmidi" in n.lower())]
    if not found:
        # Never guess: the first port is usually a synth or real hardware
        raise RuntimeError(
            f"No MIDI port {wanted or 'of loopMIDI'} found. Start loopMIDI, or set "
            f"FL_MCP_MIDI_PORT to one of: {names}"
        )
    return found[0]


def _open_port() -> Any:
    global _port
    if _port is None:
        _port = mido.open_output(_choose_port(mido.get_output_names()))
    return _port


def close() -> None:
    """Forget the MIDI port, so the next command opens it anew."""
    global _port
    if _port is not None:
        _port.close()
        _port = None


def _await_answer(path: Path, request_id: str, timeout: float) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    pause = 0.001  # FL mostly answers in 2 ms
    while time.monotonic() < deadline:
        with contextlib.suppress(OSError, ValueError):  # not there yet, or half written
            answer = json.loads(path.read_text(encoding="utf-8"))
            if answer.pop("id", None) == request_id:  # else a late answer to an earlier command
                path.unlink(missing_ok=True)
                return answer
        time.sleep(pause)
        pause = min(pause * 1.5, POLL)
    raise RuntimeError(
        f"FL Studio did not answer within {timeout:g} s. Check that it runs, shows no dialog and "
        "has the FL Studio MCP Controller enabled in Options > MIDI settings."
    )


def _exchange(request: dict[str, Any], timeout: float) -> dict[str, Any]:
    folder = controller_dir()
    command_file, answer_file = folder / "mcp_command.json", folder / "mcp_response.json"
    with _lock:
        port = _open_port()
        folder.mkdir(parents=True, exist_ok=True)
        answer_file.unlink(missing_ok=True)
        command_file.write_text(json.dumps(request), encoding="utf-8")
        port.send(mido.Message("note_on", note=TRIGGER_NOTE, velocity=127))
        try:
            return _await_answer(answer_file, request["id"], timeout)
        finally:
            # FL gets the note once it is free again, and must not run then what was given up
            command_file.unlink(missing_ok=True)


def command(action: str, *, timeout: float = 2.0, **params: Any) -> Any:
    """Run a controller command. Parameters that are None are left out. Raises on failure."""
    if before_command:
        before_command()
    request = {
        "id": uuid4().hex,
        "action": action,
        "params": {key: value for key, value in params.items() if value is not None},
    }
    answer = _exchange(request, timeout)
    if "error" in answer:
        raise RuntimeError(f"{action}: {answer['error']}")
    return answer["result"]


def wait_for(read: Callable[[], Any], done: Callable[[Any], bool], timeout: float = 1.0) -> Any:
    """Read until `done` accepts the value or time is up. FL applies some changes a tick later."""
    deadline = time.monotonic() + timeout
    while True:
        value = read()
        if done(value) or time.monotonic() >= deadline:
            return value
        time.sleep(0.05)
