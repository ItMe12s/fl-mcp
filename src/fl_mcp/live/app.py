"""The FL Studio program on this computer: finding it, its windows and handing it files.

`FL64.exe "<file>"` run while FL is open passes the file to the running FL and exits. That is
the only way to open a project or add a channel, which FL's scripting API cannot do.
"""

from __future__ import annotations

import ctypes
import os
import re
import struct
import subprocess
import time
import winreg
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from fl_mcp.live.link import _registry, command

EXE_NAMES = ("fl64.exe", "fl.exe")
MAIN_CLASS = "TFruityLoopsMainForm"
# FL's message box, its Save As, its missing files list and the box Windows draws
MESSAGE_CLASS = "TMsgForm"
SAVE_AS_CLASS = "TNewProjForm"
WINDOWS_DIALOG = "#32770"
DIALOG_CLASSES = (MESSAGE_CLASS, SAVE_AS_CLASS, "TMissingPluginsForm", WINDOWS_DIALOG)
HAND_OVER_TIMEOUT = 15.0
CLOSE_TIMEOUT = 30.0
PLAY_WAIT = 10.0
PLAY_POLL = 0.5
_WM_CLOSE = 0x0010

kernel32 = ctypes.WinDLL("kernel32")
user32 = ctypes.WinDLL("user32")


@dataclass(frozen=True)
class Window:
    """A visible top-level window of an FL Studio process."""

    hwnd: int
    pid: int
    cls: str
    title: str
    enabled: bool


def _process_path(pid: int) -> str:
    kernel32.OpenProcess.restype = wintypes.HANDLE
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buffer))
        ok = kernel32.QueryFullProcessImageNameW(
            wintypes.HANDLE(handle), 0, buffer, ctypes.byref(size)
        )
        return buffer.value if ok else ""
    finally:
        kernel32.CloseHandle(wintypes.HANDLE(handle))


def fl_processes() -> dict[int, str]:
    """Running FL Studio processes as {pid: exe path, empty if it cannot be read}."""

    class Entry(ctypes.Structure):  # PROCESSENTRY32W
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snapshot = wintypes.HANDLE(kernel32.CreateToolhelp32Snapshot(0x2, 0))  # processes
    found: dict[int, str] = {}
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(entry)
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            if entry.szExeFile.lower() in EXE_NAMES:
                found[entry.th32ProcessID] = _process_path(entry.th32ProcessID)
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return found


def list_windows(pids: set[int]) -> list[Window]:
    """Visible top-level windows belonging to the given processes."""
    found: list[Window] = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def look(hwnd: int, _: int) -> bool:
        handle = wintypes.HWND(hwnd)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        if pid.value in pids and user32.IsWindowVisible(handle):
            title = ctypes.create_unicode_buffer(1024)
            user32.GetWindowTextW(handle, title, len(title))
            enabled = bool(user32.IsWindowEnabled(handle))
            found.append(Window(hwnd, pid.value, class_name(hwnd), title.value, enabled))
        return True

    user32.EnumWindows(callback_type(look), 0)
    return found


def class_name(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(wintypes.HWND(hwnd), buffer, len(buffer))
    return buffer.value


def children(hwnd: int) -> list[tuple[int, str, str]]:
    """Handle, class and text of a window's controls. Delphi labels are not among them."""
    found: list[tuple[int, str, str]] = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def look(child: int, _: int) -> bool:
        buffer = ctypes.create_unicode_buffer(1024)
        # WM_GETTEXT with SMTO_ABORTIFHUNG: a busy FL must not hang the server
        user32.SendMessageTimeoutW(
            wintypes.HWND(child), 0x000D, len(buffer), buffer, 0x2, 500, None
        )
        found.append((child, class_name(child), buffer.value.strip()))
        return True

    user32.EnumChildWindows(wintypes.HWND(hwnd), callback_type(look), 0)
    return found


def windows() -> list[Window]:
    pids = set(fl_processes())
    return list_windows(pids) if pids else []


def main_window(found: list[Window] | None = None) -> Window | None:
    found = windows() if found is None else found
    return next((w for w in found if w.cls == MAIN_CLASS), None)


def find_dialog(found: list[Window]) -> Window | None:
    """The window FL is waiting on, if any."""
    dialog = next((w for w in found if w.cls in DIALOG_CLASSES), None)
    if dialog:
        return dialog
    main = main_window(found)
    if main is None or main.enabled:
        return None
    # A modal window of another class disables the main window
    return next((w for w in found if w.cls != MAIN_CLASS and w.enabled and w.title), None)


def open_dialog() -> str | None:
    """Title (and text, if readable) of the dialog that blocks FL, or None."""
    dialog = find_dialog(windows())
    if dialog is None:
        return None
    title = dialog.title or dialog.cls
    text = " / ".join(text for _, _, text in children(dialog.hwnd) if text not in ("", title))
    return f"{title}: {text[:300]}" if text else title  # a file dialog has a lot of it


def project_file_name(title: str) -> str | None:
    """The .flp name in FL's window title, or None for an untitled project."""
    pattern = r"\s*\*?\s*(.+?\.flp)\s*\*?(?:\s+[-\u2013\u2014]\s+FL Studio.*)?$"
    found = re.match(pattern, title, re.IGNORECASE)
    return found.group(1) if found else None


def registry_versions() -> list[str]:
    """FL's version keys in the registry, newest first."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Image-Line") as root:
            names = [winreg.EnumKey(root, i) for i in range(winreg.QueryInfoKey(root)[0])]
    except OSError:
        return []
    versions = [name for name in names if re.fullmatch(r"FL Studio[ \d.]*", name)]
    return sorted(versions, key=lambda n: [int(x) for x in re.findall(r"\d+", n)], reverse=True)


def _registry_exe() -> str:
    return _registry(r"Software\Image-Line\Shared\Paths", "FL Studio")


def find_fl_exe() -> Path:
    """FL64.exe: FL_MCP_EXE, the running FL, the registry, then the newest installed one."""
    override = os.environ.get("FL_MCP_EXE")
    if override:
        if Path(override).is_file():
            return Path(override)
        raise RuntimeError(f"FL_MCP_EXE points to no file: {override}")
    for candidate in (*fl_processes().values(), _registry_exe()):
        if os.path.basename(candidate).lower() in EXE_NAMES and Path(candidate).is_file():
            return Path(candidate)
    root = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Image-Line"
    installed = sorted(
        root.glob("FL Studio*/FL64.exe"),
        key=lambda p: [int(n) for n in re.findall(r"\d+", p.parent.name)],
    )
    if not installed:
        raise RuntimeError("FL64.exe not found. Set FL_MCP_EXE to its full path.")
    return installed[-1]


def has_unsaved_changes() -> bool:
    return command("session.state")["unsaved_changes"]


def require_saved() -> None:
    """Refuse anything that would make FL ask to save changes."""
    if has_unsaved_changes():
        raise RuntimeError(
            "The open project has unsaved changes. Save it first (fl_save_project, or File > "
            'Save in FL), or close FL with fl_close and unsaved="discard".'
        )


def require_ready() -> Window:
    """The main window of the one running FL, with no dialog open and not recording."""
    processes = fl_processes()
    if not processes:
        raise RuntimeError("FL Studio is not running. Start it with fl_start.")
    if len(processes) > 1:
        raise RuntimeError("More than one FL Studio is running. Close all but one.")
    dialog = open_dialog()
    if dialog:
        raise RuntimeError(f"FL Studio is showing a dialog, answer it first: {dialog}")
    main = main_window()
    if main is None:
        raise RuntimeError("FL Studio is still starting. Try again when its window is open.")
    if command("session.state")["recording"]:
        raise RuntimeError("FL Studio is recording. Stop it first.")
    return main


def require_stopped() -> Window:
    """require_ready, then give the song PLAY_WAIT seconds to end.

    For all that reloads or closes the project, which would cut the composer off.
    """
    main = require_ready()
    deadline = time.monotonic() + PLAY_WAIT
    while command("session.state")["playing"]:
        if time.monotonic() >= deadline:
            raise RuntimeError(
                "The song is playing: the composer is listening. Try again later or ask them. "
                "Stop playback with fl_transport only if you started it."
            )
        time.sleep(PLAY_POLL)
    return main


def hand_over(path: str | Path) -> None:
    """Give a .flp or .fst to the running FL. Loading is not confirmed here."""
    path = Path(path).resolve()
    if not path.is_file():
        raise RuntimeError(f"No such file: {path}")
    require_ready()
    if path.suffix.lower() == ".flp":
        require_saved()
    helper = subprocess.Popen(
        [str(find_fl_exe()), str(path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        helper.wait(timeout=HAND_OVER_TIMEOUT)
    except subprocess.TimeoutExpired:
        # Not killed: it may be a second FL (the open one runs as administrator)
        raise RuntimeError(
            "FL64.exe did not pass the file on and exit. Check whether a second FL Studio "
            "started, and close it."
        ) from None


def _start_from_desktop(args: list[str]) -> int:
    """Start a program as a child of the Windows desktop. Returns the process id.

    A child joins its parent's job, and the MCP SDK for Python ends the server's job with the
    client: FL would be killed, unsaved work included. CREATE_BREAKAWAY_FROM_JOB does not help,
    in nested jobs it succeeds but the child stays in the job.
    """
    user32.GetShellWindow.restype = wintypes.HWND
    kernel32.OpenProcess.restype = wintypes.HANDLE
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(user32.GetShellWindow()), ctypes.byref(pid))
    desktop = wintypes.HANDLE(kernel32.OpenProcess(0x0080, False, pid))  # PROCESS_CREATE_PROCESS
    if not desktop:
        raise RuntimeError("FL Studio would close together with this AI app. Start it yourself.")
    size = ctypes.c_size_t(256)  # more than one attribute needs
    attributes = ctypes.create_string_buffer(size.value)
    startup = (ctypes.c_size_t * 14)()  # STARTUPINFOEXW: its size first, the attributes last
    startup[0], startup[13] = ctypes.sizeof(startup), ctypes.addressof(attributes)
    info = (ctypes.c_size_t * 3)()  # PROCESS_INFORMATION: two handles, then two 32 bit ids
    parent = ctypes.c_size_t(0x00020000)  # PROC_THREAD_ATTRIBUTE_PARENT_PROCESS
    line = ctypes.create_unicode_buffer(subprocess.list2cmdline(args))
    flags = 0x00080000 | subprocess.DETACHED_PROCESS  # EXTENDED_STARTUPINFO_PRESENT
    started = (
        kernel32.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size))
        and kernel32.UpdateProcThreadAttribute(
            attributes, 0, parent, ctypes.byref(desktop), ctypes.c_size_t(8), None, None
        )
        and kernel32.CreateProcessW(None, line, None, None, False, flags, None, None, startup, info)
    )
    error = None if started else ctypes.WinError()
    for handle in (desktop.value, *info[:2]):
        kernel32.CloseHandle(wintypes.HANDLE(handle))
    if error:
        raise error
    return info[2] & 0xFFFFFFFF


def start_fl(project: str | Path | None = None) -> int:
    """Start FL detached from this server, so it outlives it. Returns the process id."""
    if fl_processes():
        raise RuntimeError("FL Studio is already running.")
    args = [str(find_fl_exe())]
    if project is not None:
        args.append(str(Path(project).resolve()))
    return _start_from_desktop(args)


def _press(hwnd: int, key: str) -> None:
    """Post a key to one of FL's windows. Needs no focus and moves no mouse."""
    if key in ("enter", "escape"):
        for message in (0x0100, 0x0101):  # WM_KEYDOWN, WM_KEYUP
            user32.PostMessageW(wintypes.HWND(hwnd), message, 0x0D if key == "enter" else 0x1B, 0)
    else:
        user32.PostMessageW(wintypes.HWND(hwnd), 0x0102, ord(key), 0)  # WM_CHAR


def type_text(hwnd: int, text: str) -> None:
    """Post text to a field, needs no focus either."""
    of_fl = class_name(hwnd) == "TQuickEdit"
    # Windows takes an emoji as two characters
    for (unit,) in struct.iter_unpack("<H", text.encode("utf-16-le")):
        # FL's own fields drop a space that comes as a character. Elsewhere the key would play
        messages = (0x0100, 0x0101) if of_fl and unit == 0x20 else (0x0102,)
        for message in messages:
            user32.PostMessageW(wintypes.HWND(hwnd), message, wintypes.WPARAM(unit), 0)


def gone(hwnd: int, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while user32.IsWindowVisible(wintypes.HWND(hwnd)):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)
    return True


def _press_button(hwnd: int, key: str) -> None:
    """Press a button of a dialog Windows draws, which takes no keys from messages."""
    if key == "escape":
        user32.PostMessageW(wintypes.HWND(hwnd), _WM_CLOSE, 0, 0)
        return
    buttons = [(child, text) for child, cls, text in children(hwnd) if cls == "Button"]
    for child, text in buttons:
        style = user32.GetWindowLongW(wintypes.HWND(child), -16)
        is_default = style & 0xF == 1 or len(buttons) == 1
        if is_default if key == "enter" else f"&{key}" in text.lower():
            user32.PostMessageW(wintypes.HWND(child), 0x00F5, 0, 0)  # BM_CLICK
            return
    raise ValueError(f"The dialog has no button for {key!r}: {[text for _, text in buttons]}")


def answer_dialog(key: str) -> str:
    """Answer the open dialog: "enter", "escape" or a button's underlined letter."""
    dialog = find_dialog(windows())
    if dialog is None:
        raise RuntimeError("FL Studio shows no dialog")
    if key not in ("enter", "escape") and len(key) != 1:
        raise ValueError('The answer must be "enter", "escape" or one letter')
    if dialog.cls == WINDOWS_DIALOG:
        _press_button(dialog.hwnd, key.lower())
    else:
        _press(dialog.hwnd, key.lower())
    if not gone(dialog.hwnd):
        raise RuntimeError(f"The dialog {dialog.title!r} did not take {key!r}")
    return dialog.title


def name_new_project(name: str) -> None:
    """Fill in the Save As form FL 26 opens when an untitled project is saved."""
    deadline = time.monotonic() + 5
    while not (form := next((w for w in windows() if w.cls == SAVE_AS_CLASS), None)):
        if time.monotonic() >= deadline:
            raise RuntimeError("FL Studio did not open its Save As form. Save the project by hand")
        time.sleep(0.2)
    # The name field is the first control in the panel with this caption, its text is selected
    kids = children(form.hwnd)
    panel = next(i for i, (_, _, text) in enumerate(kids) if text == "Name and location")
    field = kids[panel + 1][0]
    type_text(field, name)
    _press(field, "enter")
    if not gone(form.hwnd, 10):
        raise RuntimeError(f"FL Studio did not accept the project name {name!r}")


def close_fl(unsaved: str | None = None) -> None:
    """Close FL the normal way. With unsaved work it needs to know: "save" or "discard"."""
    main = require_stopped()
    if unsaved is None:
        require_saved()
    user32.PostMessageW(wintypes.HWND(main.hwnd), _WM_CLOSE, 0, 0)
    deadline = time.monotonic() + CLOSE_TIMEOUT
    while fl_processes():
        time.sleep(0.5)
        dialog = find_dialog(windows())
        if dialog and dialog.cls == MESSAGE_CLASS and unsaved:
            answer_dialog("y" if unsaved == "save" else "n")
            unsaved = None
        elif dialog:
            raise RuntimeError(f"FL Studio did not close, it is asking: {open_dialog()}")
        if time.monotonic() >= deadline:
            raise RuntimeError(f"FL Studio did not close within {CLOSE_TIMEOUT:g} s.")
