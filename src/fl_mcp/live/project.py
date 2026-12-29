"""Save, open, create and edit FL Studio projects through the running FL.

FL's API does not tell the project's folder, only the file name in the window title. The path
comes from what was opened through this server, or from FL's recent files list, and a save is
confirmed by that file's modification time changing.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import struct
import time
import winreg
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path

from fl_mcp.flp import FlpProject
from fl_mcp.live import app, link
from fl_mcp.live.link import command, controller_dir, settings_dir

SAVE_TIMEOUT = 15.0
SAVE_RESEND = 2.0
LOAD_TIMEOUT = 60.0
DIALOG_GRACE = 2.0
POLL = 0.05
LOAD_POLL = 0.01  # must see a mark that FL shows for 0.03 s, see wait_loaded
SETTLE = 0.5
CHANGED_GRACE = 10.0
BACKUPS_KEPT = 10

_remembered: Path | None = None
_confirmed: tuple | None = None  # see _look


def _memory_file() -> Path:
    return controller_dir() / "mcp_project.txt"


def remember(path: Path) -> None:
    """Keep the open project's path, also for the next server process.

    FL adds a project to its recent files only later, so that list alone is not enough.
    """
    global _remembered
    _remembered = path
    with contextlib.suppress(OSError):  # only a convenience, see save_as
        _memory_file().write_text(str(path), encoding="utf-8")


def _last_project() -> list[Path]:
    # Other server processes share the FL, so the file is the newest. This process's own
    # memory covers a file that could not be written
    found = [_remembered] if _remembered else []
    with contextlib.suppress(OSError):
        found.insert(0, Path(_memory_file().read_text(encoding="utf-8").strip()))
    return found


def recent_projects() -> list[Path]:
    """FL's recent files from the registry (read only), newest version and entry first."""
    found: list[Path] = []
    for version in app.registry_versions():
        try:
            key_name = rf"Software\Image-Line\{version}\MRU"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_name) as key:
                values = [winreg.EnumValue(key, i) for i in range(winreg.QueryInfoKey(key)[1])]
        except OSError:
            continue
        numbered = sorted((int(n), v) for n, v, _ in values if n.isdigit())
        found += [Path(str(v)) for _, v in numbered]
    return found


def title_name() -> str | None:
    """What FL calls the open project: its file name or, if the project has a title in its info
    and shows that on opening, the title. None if it is untitled."""
    main = app.main_window()
    if main is None:
        raise RuntimeError("FL Studio is not running. Start it with fl_start.")
    title = re.match(r"(.+?)\s+[-\u2013\u2014]\s+FL Studio", main.title)
    return app.project_file_name(main.title) or (title[1].strip() if title else None)


def is_called(path: Path, name: str) -> bool:
    """Whether FL would call this file `name`."""
    if path.name.lower() == name.lower():
        return True
    if not name.lower().endswith(".flp"):
        with contextlib.suppress(OSError, ValueError, struct.error):
            return FlpProject.load(path).title.strip() == name
    return False


def candidates(name: str) -> list[Path]:
    """Existing files that could be the open project called `name`, likeliest first."""
    found: dict[str, Path] = {}
    for path in _last_project() + recent_projects():
        if path.is_file() and is_called(path, name):
            found.setdefault(os.path.normcase(os.path.abspath(path)), path)
    if not found:
        raise RuntimeError(
            f"Cannot tell where {name} is saved. Call fl_save_project with its full path."
        )
    return list(found.values())


def _look(path: Path) -> tuple:
    """What would differ if another project were open, or this file were another version."""
    undo = command("session.state")["undo"]
    return path, _stamp(path), title_name(), undo, command("channels.names")


def is_confirmed(path: Path) -> bool:
    """Whether a save or load showed that this is the open project's file, and still holds."""
    with contextlib.suppress(OSError, RuntimeError):
        return _confirmed is not None and _confirmed[0] == path and _look(path) == _confirmed
    return False


def _confirm(path: Path) -> None:
    global _confirmed
    remember(path)
    _confirmed = None
    with contextlib.suppress(OSError, RuntimeError):  # then the next look saves again
        _confirmed = _look(path)


def locate() -> Path:
    """The open project's file. It must be saved."""
    name = title_name()
    if name is None:
        raise RuntimeError(
            "The open project was never saved. Save it with fl_save_project and a path."
        )
    app.require_saved()
    # A new version of a song has its title, and a file name can be in two folders. The file
    # that changes when FL saves is the open one
    return next((path for path in candidates(name) if is_confirmed(path)), None) or save_project()


def _stamp(path: Path) -> tuple[int, int]:
    info = path.stat()
    return info.st_mtime_ns, info.st_size


def _raise_if_dialog(since: float | None) -> float | None:
    """Track how long a dialog has been open; raise once FL is evidently waiting on it."""
    dialog = app.open_dialog()
    if not dialog:
        return None
    since = since or time.monotonic()
    if time.monotonic() - since >= DIALOG_GRACE:
        raise RuntimeError(f"FL Studio waits on a dialog, see fl_answer_dialog: {dialog}")
    return since


def save_project(known: Path | None = None) -> Path:
    """Save the open project to its own file and return that file, `known` if it is not found.

    Unsaved changes overwrite what the composer last saved, so a backup of that is kept.
    """
    app.require_ready()
    name = title_name()
    if name is None:
        # FL would open a blocking Save As
        raise RuntimeError(
            "The open project was never saved. Save it with fl_save_project and a path."
        )
    before = {path: _stamp(path) for path in ([known] if known else candidates(name))}
    # Which of them is the open one shows only after the save
    old = {path: path.read_bytes() for path in before} if app.has_unsaved_changes() else {}
    try:
        command("session.save", timeout=SAVE_TIMEOUT)
    except RuntimeError:
        if not app.open_dialog():
            raise
    deadline = time.monotonic() + SAVE_TIMEOUT
    resend = time.monotonic() + SAVE_RESEND
    dialog_since = None
    last: dict[Path, tuple[int, int]] = {}
    while time.monotonic() < deadline:
        dialog_since = _raise_if_dialog(dialog_since)
        now = {}
        for path in before:
            # FL (26.2.3) puts the finished file in the place of the old one, 10 ms after its
            # answer. In between there is none
            with contextlib.suppress(FileNotFoundError):
                now[path] = _stamp(path)
        for path, stamp in now.items():
            # unchanged since the last look, so FL has finished writing
            if stamp[0] != before[path][0] and last.get(path) == stamp and not dialog_since:
                if path in old:
                    make_backup(path, old[path], before[path][0])
                _confirm(path)
                return path
        last = now
        # FL drops a save while it settles after a load, see wait_loaded: the composer may have
        # just opened this. A missing or changed file means it is writing
        if now == before and not dialog_since and time.monotonic() >= resend:
            with contextlib.suppress(RuntimeError):  # busy: the next look tells what it did
                command("session.save", timeout=SAVE_RESEND)
            resend = time.monotonic() + SAVE_RESEND
        time.sleep(POLL)
    listed = ", ".join(str(p) for p in before)
    raise RuntimeError(
        f"FL was told to save, but {listed} did not change, so it is not the open project's "
        "file. Call fl_save_project with the right path."
    )


def save_as(path: str | Path) -> Path:
    """Save the open project, also an untitled one, as a new file and continue in that.

    The old file stays as it was last saved. Given the open project's own file, saves there:
    that is how to tell where a project is that FL opened from an unknown folder.
    """
    path = Path(path).resolve()
    if path.suffix.lower() != ".flp":
        raise ValueError("The project path must end in .flp")
    app.require_ready()
    name = title_name()
    if path.exists():
        if name and is_called(path, name):
            return save_project(path)
        raise ValueError(f"{path} already exists. Pick another name")
    # FL's form takes a name only and puts an untitled project into its own Projects folder
    source = settings_dir().parent / "Projects" / path.stem / path.name
    if name is not None or source != path:  # it gets reopened
        app.require_stopped()
    old: dict[Path, bytes] = {}
    if name is not None:
        old = {file: file.read_bytes() for file in candidates(name)}
        source = save_project()
    else:
        if source.exists():
            raise ValueError(f"FL would save to {source}, which exists. Pick another name")
        with contextlib.suppress(RuntimeError):  # FL answers only once the form is gone
            command("session.save", timeout=0.5)
        app.name_new_project(path.stem)
        deadline = time.monotonic() + SAVE_TIMEOUT
        while not source.is_file():
            if time.monotonic() >= deadline:
                raise RuntimeError(f"FL Studio did not write {source}")
            time.sleep(POLL)
        remember(source)
    if source != path:
        app.require_stopped()  # before writing: a retry would find the new file there
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, path)
        open_project(path)
        # FL could only save to the old file, so take that back once the new one is open
        if source in old:
            source.write_bytes(old[source])
    return path


def _reload(path: Path) -> None:
    """Hand a project to FL and wait until it is loaded."""
    # The mark is a time selection, which FL only takes while the playlist is focused
    command("session.show_window", window="playlist")
    command("session.mark")
    if not command("session.is_marked"):
        raise RuntimeError("FL Studio did not focus its playlist. Click the playlist, then retry.")
    try:
        app.hand_over(path)
        wait_loaded(path)
        _confirm(path)
    except Exception:
        with contextlib.suppress(RuntimeError):  # FL is blocked; the selection is harmless
            command("session.unmark")
        raise


def wait_loaded(path: Path) -> None:
    """Wait until FL has finished loading `path` and answers again.

    About 0.1 s after it has loaded, FL (26.2.3) marks the project as changed: for 0.03 s if it
    is small, for 3 s if it has FLEX and many tracks. Before that is over, a tool would find
    changes nobody made, and FL drops every save. If it does not come, SETTLE is
    long enough. If it stays, the composer or a plugin has already changed something: that is no
    failed load.
    """
    deadline = time.monotonic() + LOAD_TIMEOUT
    dialog_since = loaded_since = None
    marked_changed = False
    while time.monotonic() < deadline:
        time.sleep(LOAD_POLL)
        dialog_since = _raise_if_dialog(dialog_since)
        if dialog_since:
            continue
        try:
            if loaded_since is None:
                if command("session.is_marked"):
                    continue
                if not is_called(path, title_name() or ""):
                    continue
                loaded_since = time.monotonic()
            waited = time.monotonic() - loaded_since
            if app.has_unsaved_changes() and waited < CHANGED_GRACE:
                marked_changed = True
            elif marked_changed or waited >= SETTLE:
                return
        except RuntimeError:  # FL does not answer while it loads
            continue
    raise RuntimeError(
        f"FL Studio did not load {path.name} within {LOAD_TIMEOUT:g} s. A trial FL Studio cannot "
        "reopen saved projects."
    )


def open_project(path: str | Path) -> Path:
    """Open a project in the running FL."""
    path = Path(path).resolve()
    if path.suffix.lower() != ".flp" or not path.is_file():
        raise RuntimeError(f"Not an existing .flp file: {path}")
    app.require_stopped()
    app.require_saved()
    _reload(path)
    return path


def default_template() -> Path:
    return app.find_fl_exe().parent / "Data" / "Templates" / "Minimal" / "Empty" / "Empty.flp"


def new_project(path: str | Path, template: str | Path | None = None) -> Path:
    """Create a project file from a template and open it."""
    path = Path(path).resolve()
    if path.suffix.lower() != ".flp":
        raise RuntimeError("The project path must end in .flp")
    if path.exists():
        raise RuntimeError(f"{path} already exists. Open it, or pick another name.")
    source = Path(template).resolve() if template else default_template()
    if not source.is_file():
        raise RuntimeError(f"No such template: {source}")
    # Check before writing anything
    app.require_stopped()
    app.require_saved()
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, path)
    return open_project(path)


def make_backup(path: Path, data: bytes | None = None, saved_ns: int = 0) -> Path:
    """Copy the project into its Backup folder, keeping the last few of these copies.

    `data` and `saved_ns` stand for the file as it was before a save: its bytes and its
    modification time, which backups() sorts by.
    """
    folder = path.parent / "Backup"
    folder.mkdir(exist_ok=True)
    made = datetime.now()
    # The clock is coarse: two backups in a row can get one time, which must not overwrite
    while (backup := folder / f"{path.stem}.mcp-{made:%Y%m%d-%H%M%S-%f}.flp").exists():
        made += timedelta(microseconds=1)
    if data is None:
        shutil.copy2(path, backup)
    else:
        backup.write_bytes(data)
        os.utime(backup, ns=(saved_ns, saved_ns))
    ours = re.compile(re.escape(path.stem) + r"\.mcp-\d{8}-\d{6}-\d{6}\.flp", re.IGNORECASE)
    for old in sorted(p for p in folder.iterdir() if ours.fullmatch(p.name))[:-BACKUPS_KEPT]:
        old.unlink()
    return backup


def backups(path: Path) -> list[Path]:
    """Copies kept by this server and by FL itself, newest first."""
    folders = (path.parent / "Backup", settings_dir().parent / "Projects" / "Backup")
    # FL names its own "song (overwritten at 12h30).flp"; "song (2)" is another project
    name = re.compile(rf"{re.escape(path.stem)}(\.mcp-[\d-]+| \([a-z].*\))\.flp", re.IGNORECASE)
    found = {
        copy for folder in folders for copy in folder.glob("*.flp") if name.fullmatch(copy.name)
    }
    return sorted(found, key=lambda copy: copy.stat().st_mtime, reverse=True)


def restore(copy: Path) -> Path:
    """Put a backup in the place of the open project, after backing that up too."""
    app.require_stopped()
    # Look before saving: the backup a save makes may push this copy out
    name = title_name()
    owners = [p for p in candidates(name) if copy in backups(p)] if name else []
    if name and not owners:
        raise ValueError(f"{copy} is not a backup of {name}")
    data = copy.read_bytes() if owners else b""
    path = save_project()
    if path not in owners:
        raise ValueError(f"{copy} is not a backup of {path}")
    _replace(path, lambda: path.write_bytes(data))
    return path


def _replace(path: Path, write: Callable[[], object]) -> None:
    """Back the project up, write its file anew and reload it. A failure puts it back."""
    # The composer may have pressed play or edited since the save
    app.require_stopped()
    app.require_saved()
    backup = make_backup(path)
    try:
        write()
        _reload(path)
    except Exception as error:
        shutil.copy2(backup, path)
        raise RuntimeError(
            f"Changing the project failed, the original {path.name} is restored on disk (copy "
            f"also at {backup}). Check what FL shows before saving there. Cause: {error}"
        ) from error


class _Edits:
    """Edits of the project file that FL has not loaded yet, see one_reload."""

    def __init__(self) -> None:
        self.path: Path | None = None
        self.project: FlpProject | None = None
        self.error: RuntimeError | None = None

    def apply[T](self, change: Callable[[FlpProject], T]) -> T:
        if self.project is None:
            app.require_stopped()
            self.path = save_project()
            self.project = FlpProject.load(self.path)
        trial = self.project.copy()  # a change that raises half way leaves nothing behind
        result = change(trial)
        self.project = trial
        return result

    def load(self) -> None:
        """Let FL load what is waiting."""
        if self.error:  # the edits are lost, which must not pass for an error of a later tool
            raise self.error
        edited, self.project = self.project, None  # first, as _replace sends commands itself
        if edited:
            try:
                _replace(self.path, lambda: edited.save(self.path))
            except Exception as error:  # also a full disk
                self.error = RuntimeError(str(error))
                raise self.error from error


_edits: _Edits | None = None


@contextlib.contextmanager
def one_reload() -> Iterator[_Edits]:
    """Let the project file edits made in here share one save and one reload.

    FL has to know them before it is asked for anything else, so any command loads them first.
    Those made before an exception are loaded too.
    """
    global _edits
    _edits = _Edits()
    link.before_command = _edits.load
    try:
        yield _edits
    finally:
        link.before_command = None
        edits, _edits = _edits, None
        edits.load()


def edit_open_project[T](change: Callable[[FlpProject], T]) -> T:
    """Save the open project, apply `change` to the file and reload it in FL.

    A backup is kept, and the original file is put back if anything fails after writing.
    Nothing is written or reopened if `change` raises.
    """
    if _edits:
        return _edits.apply(change)
    app.require_stopped()
    path = save_project()
    project = FlpProject.load(path)
    result = change(project)
    _replace(path, lambda: project.save(path))
    return result


def read_open_project() -> FlpProject:
    """Load the open project's file. Raises if FL holds changes the file does not have."""
    if _edits and _edits.project:
        return _edits.project.copy()
    return FlpProject.load(locate())
