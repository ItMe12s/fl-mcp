"""Seeing and operating FL's windows, for what neither its API nor the project file reaches.

Pictures come from a window and clicks go to it directly, so FL can stay behind other programs and
nothing takes the focus. FL's own windows and its plugins' are children of its main window; menus,
dialogs and detached windows stand alone.
"""

from __future__ import annotations

import contextlib
import ctypes
import itertools
import math
import re
import struct
import time
from collections.abc import Iterator
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

from fl_mcp import audio
from fl_mcp.live import app

user32, gdi32 = app.user32, ctypes.WinDLL("gdi32")
# Handles do not fit the int that ctypes assumes
for _function in (
    user32.GetWindowDC,
    gdi32.CreateCompatibleDC,
    gdi32.CreateCompatibleBitmap,
    gdi32.SelectObject,
    user32.ChildWindowFromPointEx,
    user32.GetDlgItem,
):
    _function.restype = wintypes.HANDLE
gdi32.CreateCompatibleDC.argtypes = gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.GetDIBits.argtypes = [
    wintypes.HDC,
    wintypes.HBITMAP,
    wintypes.UINT,
    wintypes.UINT,
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.UINT,
]
user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ChildWindowFromPointEx.argtypes = [wintypes.HWND, wintypes.POINT, wintypes.UINT]

MAX_PIXELS = 1400
MENU_CLASS = "TQuickPopupMenuWindow"
# FL's windows inside the main one. None: named by its caption
FORMS = {
    "TPluginForm": None,
    "TEventEditForm": None,
    "TStepSeqForm": "Channel rack",
    "TFXForm": "Mixer",
    "TSampleListForm": "Browser",
}
MOVE, WHEEL = 0x0200, 0x020A
BUTTONS = {"left": (0x0201, 0x0202, 1), "right": (0x0204, 0x0205, 2)}  # down, up, held flag
KEYS = {
    "enter": 0x0D,
    "escape": 0x1B,
    "tab": 0x09,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "insert": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "page_up": 0x21,
    "page_down": 0x22,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    **{f"f{n}": 0x6F + n for n in range(1, 13)},
}
MODIFIERS = {"shift": (0x10, 4), "ctrl": (0x11, 8), "alt": (0x12, 0)}  # key, flag for the mouse


@dataclass(frozen=True)
class Form:
    name: str
    hwnd: int
    loose: bool = False  # not a child of the main window
    is_popup: bool = False  # a menu or dialog
    is_plugin: bool = False

    @property
    def box(self) -> tuple[int, int, int, int]:
        """Left, top, right and bottom on the screen."""
        rect = wintypes.RECT()
        user32.GetWindowRect(wintypes.HWND(self.hwnd), ctypes.byref(rect))
        return rect.left, rect.top, rect.right, rect.bottom


@dataclass(frozen=True)
class View:
    """The part of a window a picture showed, to find its pixels on the screen again."""

    left: int
    top: int
    scale: float  # window pixels per picture pixel


_views: dict[int, View] = {}
_typing_into: int | None = None


def _see_real_pixels() -> None:
    """Without this a scaled screen shifts every position. It holds for the calling thread."""
    user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))


def forms() -> list[Form]:
    """FL's open windows: those outside the main window first, itself last."""
    _see_real_pixels()
    main = app.main_window()
    if main is None:
        raise RuntimeError("FL Studio is not running. Start it with fl_start.")
    if user32.IsIconic(wintypes.HWND(main.hwnd)):
        # Minimized, it draws nothing. This brings it back without taking the focus
        user32.ShowWindow(wintypes.HWND(main.hwnd), 4)
        time.sleep(0.5)
    found: dict[str, Form] = {}

    def add(name: str, hwnd: int, **kind: bool) -> None:
        # The icons in captions are characters of FL's own font
        base = name = re.sub(r"[\ue000-\uf8ff]", "", name).strip()
        copy = 2
        while name in found:
            name = f"{base} #{copy}"
            copy += 1
        found[name] = Form(name, hwnd, **kind)

    for window in app.windows():
        if window.cls in FORMS:  # detached by its user
            add(
                FORMS[window.cls] or window.title,
                window.hwnd,
                loose=True,
                is_plugin=window.cls == "TPluginForm",
            )
        elif window.cls not in (app.MAIN_CLASS, "TApplication"):
            add(
                "menu" if window.cls == MENU_CLASS else window.title or window.cls,
                window.hwnd,
                loose=True,
                is_popup=True,
            )
    for hwnd, cls, title in app.children(main.hwnd):
        if cls in FORMS and user32.IsWindowVisible(wintypes.HWND(hwnd)):
            add(FORMS[cls] or title, hwnd, is_plugin=cls == "TPluginForm")
    add("main", main.hwnd)
    return list(found.values())


def current() -> Form:
    """The open menu or dialog, else the window a picture was last made of, else the main one."""
    known = forms()
    if popup := next((form for form in known if form.is_popup), None):
        return popup
    by_handle = {form.hwnd: form for form in known}
    return next((by_handle[hwnd] for hwnd in reversed(_views) if hwnd in by_handle), known[-1])


def settle(timeout: float = 3.0) -> None:
    """Wait until no window opens or closes any more."""
    deadline = time.monotonic() + timeout
    before = None
    while time.monotonic() < deadline:
        now = {form.hwnd for form in forms()}
        if now == before:
            return
        before = now
        time.sleep(0.3)


def find(name: str) -> Form:
    """A window by the start of its name."""
    known = forms()
    wanted = name.lower()
    # An exact name wins over one that only starts like it
    for form in sorted(known, key=lambda form: form.name.lower() != wanted):
        if form.name.lower().startswith(wanted):
            return form
    raise ValueError(f"No open window {name!r}. Open are {[form.name for form in known]}")


def _bitmap(hwnd: int, width: int, height: int) -> bytes:
    """The window's pixels, four bytes each, blue first."""
    window = wintypes.HWND(hwnd)
    screen = user32.GetWindowDC(window)
    memory = gdi32.CreateCompatibleDC(screen)
    bitmap = gdi32.CreateCompatibleBitmap(screen, width, height)
    try:
        gdi32.SelectObject(memory, bitmap)
        if not user32.PrintWindow(window, memory, 2):  # 2: also what the graphics card draws
            raise RuntimeError("Windows gave no picture of this window")
        head = ctypes.create_string_buffer(
            struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        )
        pixels = ctypes.create_string_buffer(width * height * 4)
        gdi32.GetDIBits(memory, bitmap, 0, height, pixels, head, 0)
        return pixels.raw
    finally:
        gdi32.DeleteDC(memory)
        gdi32.DeleteObject(bitmap)
        user32.ReleaseDC(window, screen)


def picture(form: Form, region: tuple[int, int, int, int] | None = None) -> bytes:
    """A PNG of the window, or of the region (x, y, width, height) of its last picture.

    Positions for `click` and the like count in pixels of this picture.
    """
    _see_real_pixels()
    if not form.loose:
        # A window behind another one of FL's shows that one. This does not activate it
        user32.SetWindowPos(wintypes.HWND(form.hwnd), None, 0, 0, 0, 0, 0x0013)
        time.sleep(0.2)
    left, top, right, bottom = form.box
    width, height = right - left, bottom - top
    x, y, w, h = 0, 0, width, height
    if region:
        old = _views.get(form.hwnd, View(0, 0, 1))
        x, y = old.left + region[0] * old.scale, old.top + region[1] * old.scale
        x, y = round(min(max(x, 0), width - 1)), round(min(max(y, 0), height - 1))
        w = max(1, min(round(region[2] * old.scale), width - x))
        h = max(1, min(round(region[3] * old.scale), height - y))
    # The AI's eyes shrink bigger pictures, and then its positions would be off. A region is
    # enlarged, up to three times
    scale = max(1 / 3 if region else 1, max(w, h) / MAX_PIXELS)
    size = f"{max(1, round(w / scale))}:{max(1, round(h / scale))}"
    png = audio.make_png(
        _bitmap(form.hwnd, width, height), width, height, f"crop={w}:{h}:{x}:{y},scale={size}"
    )
    _views.pop(form.hwnd, None)  # the last one in it is the window seen last
    _views[form.hwnd] = View(x, y, scale)
    return png


def _on_screen(form: Form, x: float, y: float) -> tuple[int, int]:
    """Where a position in the window's last picture is on the screen."""
    view = _views.get(form.hwnd)
    if view is None:
        raise ValueError(f"Look at {form.name!r} first: positions count in its last picture")
    left, top, right, bottom = form.box
    spot = round(left + view.left + x * view.scale), round(top + view.top + y * view.scale)
    if not (left <= spot[0] < right and top <= spot[1] < bottom):
        raise ValueError(f"({x:g}, {y:g}) is outside {form.name!r}")
    return spot


def _control_at(form: Form, spot: tuple[int, int]) -> int:
    """The innermost control at a place on the screen."""
    hwnd = form.hwnd
    while True:
        point = wintypes.POINT(*spot)
        user32.ScreenToClient(wintypes.HWND(hwnd), ctypes.byref(point))
        # 5: skip invisible and transparent ones
        inner = user32.ChildWindowFromPointEx(wintypes.HWND(hwnd), point, 5)
        if not inner or inner == hwnd:
            return hwnd
        hwnd = inner


def _mouse(hwnd: int, message: int, held: int, spot: tuple[int, int]) -> None:
    point = wintypes.POINT(*spot)
    if message != WHEEL:  # which counts from the corner of the screen
        user32.ScreenToClient(wintypes.HWND(hwnd), ctypes.byref(point))
    place = (point.y & 0xFFFF) << 16 | point.x & 0xFFFF
    user32.PostMessageW(wintypes.HWND(hwnd), message, wintypes.WPARAM(held), wintypes.LPARAM(place))


def _key(hwnd: int, code: int) -> None:
    for message in (0x0100, 0x0101):  # down, up
        user32.PostMessageW(wintypes.HWND(hwnd), message, wintypes.WPARAM(code), 0)


@contextlib.contextmanager
def _held(keys: list[str]) -> Iterator[int]:
    """Hold modifier keys for FL alone. Gives their flags for mouse messages."""
    if unknown := set(keys) - set(MODIFIERS):
        raise ValueError(f"Unknown modifiers {sorted(unknown)}; there are {[*MODIFIERS]}")
    if not keys:
        yield 0
        return
    # FL asks Windows for the state of these keys. Joined to its input, that can be set for it
    us = ctypes.windll.kernel32.GetCurrentThreadId()
    fl = user32.GetWindowThreadProcessId(wintypes.HWND(app.main_window().hwnd), None)
    if not user32.AttachThreadInput(us, fl, True):
        raise RuntimeError("Windows does not let modifier keys be held for FL Studio")
    before = (ctypes.c_ubyte * 256)()
    user32.GetKeyboardState(before)
    try:
        held = (ctypes.c_ubyte * 256)(*before)
        for key in keys:
            held[MODIFIERS[key][0]] = 0x80
        user32.SetKeyboardState(held)
        yield sum(MODIFIERS[key][1] for key in keys)
        time.sleep(0.1)
    finally:
        user32.SetKeyboardState(before)
        user32.AttachThreadInput(us, fl, False)


@contextlib.contextmanager
def _borrowed_pointer() -> Iterator[None]:
    """FL looks where the real pointer is, so it is used for a moment and put back."""
    before = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(before))
    try:
        yield
    finally:
        user32.SetCursorPos(before.x, before.y)


def _menus() -> set[int]:
    return {window.hwnd for window in app.windows() if window.cls == MENU_CLASS}


def click(
    form: Form,
    x: float,
    y: float,
    button: str = "left",
    double: bool = False,
    modifiers: list[str] | None = None,
) -> None:
    global _typing_into
    _see_real_pixels()
    spot = _on_screen(form, x, y)
    if form.name.startswith("menu"):
        # A menu takes no clicks from messages, but the real pointer marks the entry under it and
        # opens its submenu. A posted move on top of that would break both
        open_menus = _menus()
        with _borrowed_pointer():
            user32.SetCursorPos(*spot)
            time.sleep(0.5)
            if _menus() <= open_menus:  # no new one, so this entry has no submenu
                _key(form.hwnd, KEYS["enter"])
                app.gone(form.hwnd, 2)  # it stays until the command is done
        return
    hwnd = _control_at(form, spot)
    down, up, held = BUTTONS[button]
    # Many buttons of FL ignore a click unless the real pointer is over them
    with _borrowed_pointer(), _held(modifiers or []) as k:
        user32.SetCursorPos(*spot)
        time.sleep(0.2)
        _mouse(hwnd, MOVE, k, spot)
        _mouse(hwnd, down, held | k, spot)
        time.sleep(0.05)
        _mouse(hwnd, up, k, spot)
        if double:
            _mouse(hwnd, down + 2, held | k, spot)
            _mouse(hwnd, up, k, spot)
        time.sleep(0.1)  # until FL has handled it
    _typing_into = hwnd


def drag(
    form: Form,
    points: list[tuple[float, float]],
    button: str = "left",
    modifiers: list[str] | None = None,
) -> None:
    """Press at the first point, pass the others and let go at the last."""
    _see_real_pixels()
    spots = [_on_screen(form, *point) for point in points]
    hwnd = _control_at(form, spots[0])
    down, up, held = BUTTONS[button]
    with _borrowed_pointer(), _held(modifiers or []) as k:
        user32.SetCursorPos(*spots[0])
        _mouse(hwnd, MOVE, k, spots[0])
        _mouse(hwnd, down, held | k, spots[0])
        time.sleep(0.05)
        for start, end in itertools.pairwise(spots):
            steps = max(4, min(40, math.dist(start, end) // 6))
            for n in range(1, int(steps) + 1):
                spot = (
                    round(start[0] + (end[0] - start[0]) * n / steps),
                    round(start[1] + (end[1] - start[1]) * n / steps),
                )
                user32.SetCursorPos(*spot)
                _mouse(hwnd, MOVE, held | k, spot)
                time.sleep(0.015)
        _mouse(hwnd, up, k, spots[-1])
        time.sleep(0.15)  # FL still reads the pointer when it handles the last message


def scroll(form: Form, x: float, y: float, clicks: int, modifiers: list[str] | None = None) -> None:
    """Turn the mouse wheel, up for positive clicks."""
    _see_real_pixels()
    spot = _on_screen(form, x, y)
    hwnd = _control_at(form, spot)
    with _held(modifiers or []) as k:
        for _ in range(abs(clicks)):
            _mouse(hwnd, WHEEL, ((120 if clicks > 0 else -120) & 0xFFFF) << 16 | k, spot)
            time.sleep(0.02)


def press(keys: list[str], modifiers: list[str] | None = None, form: Form | None = None) -> None:
    """Press keys one after another: names from KEYS, letters or digits."""
    codes = [
        KEYS.get(key.lower()) or (ord(key.upper()) if re.fullmatch("[a-zA-Z0-9]", key) else 0)
        for key in keys
    ]
    if 0 in codes:
        raise ValueError(f"Unknown key {keys[codes.index(0)]!r}; use a letter, digit or {[*KEYS]}")
    hwnd = _keyboard_target(form)
    with _held(modifiers or []):
        for code in codes:
            _key(hwnd, code)
            time.sleep(0.05)


def type_text(text: str, form: Form | None = None) -> None:
    hwnd = _keyboard_target(form)
    units = text.encode("utf-16-le")  # Windows takes an emoji as two characters
    for (unit,) in struct.iter_unpack("<H", units):
        user32.PostMessageW(wintypes.HWND(hwnd), 0x0102, wintypes.WPARAM(unit), 0)


def _keyboard_target(form: Form | None) -> int:
    """The control clicked last in the given window or the current one, else the window."""
    form = form or current()
    if _typing_into and user32.IsChild(wintypes.HWND(form.hwnd), wintypes.HWND(_typing_into)):
        return _typing_into
    return form.hwnd


def choose_file(path: str) -> None:
    """Fill in the open file dialog of Windows and confirm it."""
    file = Path(path)
    if not file.is_absolute() or not file.parent.is_dir():
        raise ValueError(f"Not a full path in an existing folder: {path}")
    dialog = app.find_dialog(app.windows())
    fields = (
        []
        if dialog is None or dialog.cls != app.WINDOWS_DIALOG
        else [
            hwnd
            for hwnd, cls, _ in app.children(dialog.hwnd)
            if cls == "Edit" and user32.IsWindowVisible(wintypes.HWND(hwnd))
        ]
    )
    if not fields:
        raise RuntimeError("No file dialog is open")
    user32.SendMessageW(  # WM_SETTEXT, and only with backslashes
        wintypes.HWND(fields[-1]), 0x000C, 0, ctypes.c_wchar_p(str(file))
    )
    button = user32.GetDlgItem(wintypes.HWND(dialog.hwnd), 1)  # Open or Save
    user32.PostMessageW(wintypes.HWND(button), 0x00F5, 0, 0)  # BM_CLICK
    if not app.gone(dialog.hwnd, 3):
        raise RuntimeError(f"The file was not taken yet, Windows shows: {app.open_dialog()}")
