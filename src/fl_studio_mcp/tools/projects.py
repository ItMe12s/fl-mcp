"""FL Studio itself, its projects and their backups."""

import tempfile
from datetime import datetime
from pathlib import Path
from typing import Literal

from fl_studio_mcp import app, audio, project
from fl_studio_mcp.core import tool
from fl_studio_mcp.link import close, command, wait_for


@tool
def fl_status() -> dict:
    """Whether FL Studio runs and answers, the open project, unsaved changes, undo and dialogs.

    A dialog blocks FL until it is answered, see fl_answer_dialog.
    """
    main = app.main_window()
    if main is None:
        return {"running": False}
    name = app.project_file_name(main.title)
    out = {"running": True, "project": name, "path": None, "dialog": app.open_dialog()}
    try:
        close()  # a restarted loopMIDI needs a new connection
        out |= {"connected": True, **command("session.state")}
        out["windows"] = command("session.windows")
        if name:
            # Several files can have this name; saving tells which one is open
            paths = [str(path) for path in project.candidates(name)]
            out |= {"path": paths[0]} if len(paths) == 1 else {"possible_paths": paths}
    except RuntimeError as error:
        out.setdefault("connected", False)
        out["problem"] = str(error)
    return out


def _flp(path: str) -> Path:
    file = Path(path).resolve()
    if file.suffix.lower() != ".flp" or not file.is_file():
        raise ValueError(f"Not an existing .flp file: {file}")
    return file


@tool
def fl_start(path: str | None = None) -> dict:
    """Start FL Studio if it is not running, and open a project in it.

    Refuses to open one while the open project has unsaved changes.

    Args:
        path: The .flp to open. Only open files you trust: FL before 2026.2 can run code hidden
            in a project.
    """
    file = _flp(path) if path else None
    if app.fl_processes():
        if file:
            project.open_project(file)
        return fl_status()
    app.start_fl(file)
    if file:
        project.remember(file)

    def state() -> dict | None:
        try:
            return command("session.state", timeout=1)
        except RuntimeError:
            return None

    if wait_for(state, bool, timeout=60) is None:
        raise RuntimeError(f"FL Studio started but does not answer. Dialog: {app.open_dialog()}")
    return fl_status()


@tool
def fl_close(unsaved: Literal["save", "discard"] | None = None) -> dict:
    """Close FL Studio. Refuses while there are unsaved changes, unless told what to do.

    Args:
        unsaved: "discard" throws unsaved changes away for good.
    """
    app.close_fl(unsaved)
    return {"running": False}


@tool
def fl_new_project(path: str, template: str | None = None) -> dict:
    """Create a project file and open it. Refuses while the open project has unsaved changes.

    Args:
        path: New .flp, must not exist yet.
        template: .flp to start from (default: FL's Empty template).
    """
    return {"path": str(project.new_project(path, template))}


@tool
def fl_save_project(path: str | None = None) -> dict:
    """Save the open project.

    Args:
        path: New .flp to save as and continue in, leaving the old file as it was last saved.
            Needed for a project never saved before, which FL also keeps in its own Projects
            folder. The open project's own path, if a tool cannot tell its folder.
    """
    return {"path": str(project.save_as(path) if path else project.save_project())}


@tool
def fl_restore_backup(backup: str | None = None) -> dict:
    """List the open project's backups, or go back to one. Reloads the project.

    Project file tools make a backup before each change. The state before going back is
    backed up as well.

    Args:
        backup: Path from the list. Omit to list them, newest first.
    """
    if backup:
        return {"path": str(project.restore(Path(backup))), "restored": backup}
    return {"backups": [
        {"path": str(copy), "saved": f"{datetime.fromtimestamp(copy.stat().st_mtime):%F %T}"}
        for copy in project.backups(project.locate())
    ]}


@tool
def fl_answer_dialog(answer: str | None = None) -> dict:
    """Look at the dialog FL Studio waits on, or answer it.

    Args:
        answer: "enter", "escape", or the underlined letter of a button, as "y" for Yes. Omit
            to get a picture of the dialog first.
    """
    if answer:
        return {"answered": app.answer_dialog(answer), "dialog": app.open_dialog()}
    dialog = app.find_dialog(app.windows())
    if dialog is None:
        return {"dialog": None}
    picture = Path(tempfile.mkdtemp(prefix="fl-dialog-")) / "dialog.png"
    audio.grab_window(dialog.hwnd, picture)
    return {"dialog": app.open_dialog(), "picture": str(picture)}


@tool
def fl_history(
    action: Literal["undo", "redo", "save_point"], steps: int = 1, name: str = "MCP"
) -> dict:
    """Undo, redo, or save a named undo point before a series of live changes.

    FL does not track every change made by a tool, pattern names for example.

    Args:
        action: What to do.
        steps: How many steps to undo or redo.
        name: Name of the undo point.
    """
    if steps < 1:
        raise ValueError("steps must be 1 or more")
    done = 0
    if action == "save_point":
        command("session.save_undo_point", name=name)
        done = 1
    else:
        for _ in range(steps):
            before = command("session.state")["undo"]
            command("session.undo", redo=action == "redo")
            after = wait_for(
                lambda: command("session.state")["undo"],
                lambda now, before=before: now != before,
                timeout=0.5,
            )
            if after == before:
                break
            done += 1
    return {"done": done, "undo": command("session.state")["undo"]}


@tool
def fl_window(
    window: Literal["mixer", "channel_rack", "playlist", "piano_roll", "browser"],
    visible: bool = True,
) -> dict:
    """Show or hide one of FL's windows, for the person watching. Tools do not need it.

    Args:
        window: The window.
        visible: False hides it.
    """
    command("session.show_window", window=window, visible=visible)
    return command("session.windows")
