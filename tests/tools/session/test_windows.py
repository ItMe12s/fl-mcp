"""Finding windows, positions in pictures, and what is sent where, against a fake Windows."""

import channels
import pytest
import ui as fl_ui

from fl_mcp.live import app, ui
from fl_mcp.live.app import Window
from fl_mcp.tools.session import transport, windows

MAIN = Window(1, 10, app.MAIN_CLASS, "song.flp - FL Studio", True)
MENU = Window(90, 10, ui.MENU_CLASS, "", True)
CHILDREN = [
    (20, "TPluginForm", "\ue123 Bass (Master)"),
    (21, "TPluginForm", "Bass (Master)"),
    (22, "TFXForm", ""),
    (23, "TQuickBtn", "a button"),
]
BOXES = {1: (0, 0, 2000, 1000), 20: (100, 200, 1100, 700), 90: (300, 300, 500, 600)}


class User32:
    """Windows as far as ui.py asks it. Every window lies directly in the main one."""

    def __init__(self):
        self.sent = []  # (window, message, wparam, x, y)
        self.pointer = (5, 5)
        self.keys = []

    def GetWindowRect(self, hwnd, rect):
        box = BOXES.get(hwnd.value, (0, 0, 10, 10))
        rect._obj.left, rect._obj.top, rect._obj.right, rect._obj.bottom = box

    def ScreenToClient(self, hwnd, point):
        left, top, *_ = BOXES[hwnd.value]
        point._obj.x -= left
        point._obj.y -= top

    def PostMessageW(self, hwnd, message, wparam, lparam):
        place = getattr(lparam, "value", lparam)
        self.sent.append((hwnd.value, message, wparam.value, place & 0xFFFF, place >> 16))

    def GetCursorPos(self, point):
        point._obj.x, point._obj.y = self.pointer

    def SetCursorPos(self, x, y):
        self.pointer = (x, y)

    def IsWindowVisible(self, hwnd):
        return True

    def IsIconic(self, hwnd):
        return False

    def IsChild(self, parent, hwnd):
        return False

    def ChildWindowFromPointEx(self, hwnd, point, flags):
        return 0

    def SetThreadDpiAwarenessContext(self, context):
        pass


@pytest.fixture
def screen(monkeypatch):
    fake, top = User32(), [MAIN]
    monkeypatch.setattr(ui, "user32", fake)
    monkeypatch.setattr(ui, "_views", {})
    monkeypatch.setattr(ui, "_typing_into", None)
    monkeypatch.setattr(ui.time, "sleep", lambda s: None)
    monkeypatch.setattr(app, "windows", lambda: list(top))
    monkeypatch.setattr(app, "main_window", lambda *_: MAIN)
    monkeypatch.setattr(app, "children", lambda hwnd: CHILDREN)
    monkeypatch.setattr(app, "gone", lambda *_: True)
    fake.top = top
    return fake


def test_windows_are_listed_by_clean_and_different_names(screen):
    screen.top.insert(0, MENU)
    assert [form.name for form in ui.forms()] == [
        "menu",
        "Bass (Master)",
        "Bass (Master) #2",
        "Mixer",
        "main",
    ]
    assert ui.find("bass").hwnd == 20
    assert ui.find("Bass (Master) #2").hwnd == 21
    with pytest.raises(ValueError, match="Mixer"):
        ui.find("Reverb")


def test_the_window_seen_last_is_the_current_one(screen):
    assert ui.current().name == "main"
    ui._views.update({20: ui.View(0, 0, 1), 22: ui.View(0, 0, 1), 77: ui.View(0, 0, 1)})
    assert ui.current().name == "Mixer"  # 77 was closed meanwhile
    screen.top.insert(0, MENU)
    assert ui.current().name == "menu"


def test_a_detached_plugin_is_no_dialog(screen):
    screen.top.insert(0, Window(80, 10, "TPluginForm", "Reverb (Insert 1)", True))
    ui._views[22] = ui.View(0, 0, 1)
    assert ui.current().name == "Mixer"
    assert ui.find("Reverb").is_plugin


def test_typed_text_is_sent_in_the_characters_windows_knows(screen, monkeypatch):
    monkeypatch.setattr(app, "user32", screen)
    monkeypatch.setattr(app, "class_name", lambda hwnd: "TPluginForm")
    ui.type_text("a 🎵")
    assert [sent[1:3] for sent in screen.sent] == [
        (0x0102, unit) for unit in (0x61, 0x20, 0xD83C, 0xDFB5)
    ]
    screen.sent.clear()
    monkeypatch.setattr(app, "class_name", lambda hwnd: "TQuickEdit")
    ui.type_text("a b")
    assert [sent[1:3] for sent in screen.sent] == [
        (0x0102, 0x61),
        (0x0100, 0x20),
        (0x0101, 0x20),
        (0x0102, 0x62),
    ]


def test_a_click_counts_in_the_last_picture(screen):
    bass = ui.find("Bass")
    with pytest.raises(ValueError, match="Look at"):
        ui.click(bass, 1, 1)
    ui._views[20] = ui.View(40, 30, 2.0)
    ui.click(bass, 10, 20)
    assert screen.sent == [
        (20, 0x0200, 0, 60, 70),
        (20, 0x0201, 1, 60, 70),
        (20, 0x0202, 0, 60, 70),
    ]
    assert screen.pointer == (5, 5)
    with pytest.raises(ValueError, match="outside"):
        ui.click(bass, 900, 20)


def test_a_drag_passes_every_point_and_returns_the_pointer(screen):
    ui._views[20] = ui.View(0, 0, 1)
    ui.drag(ui.find("Bass"), [(10, 10), (50, 10), (50, 90)])
    places = [(x, y) for _, _, _, x, y in screen.sent]
    assert (places[0], places[-1]) == ((10, 10), (50, 90))
    assert (50, 10) in places
    assert [screen.sent[1][1], screen.sent[-1][1]] == [0x0201, 0x0202]
    assert screen.pointer == (5, 5)


def test_a_menu_entry_is_picked_with_enter_and_a_submenu_is_not(screen, monkeypatch):
    screen.top.insert(0, MENU)
    ui._views[90] = ui.View(0, 0, 1)
    ui.click(ui.find("menu"), 20, 20)
    assert [sent[:3] for sent in screen.sent] == [(90, 0x0100, 0x0D), (90, 0x0101, 0x0D)]
    screen.sent.clear()
    opened = iter([{90}, {90, 91}])
    monkeypatch.setattr(ui, "_menus", lambda: next(opened))
    ui.click(ui.find("menu"), 20, 20)
    assert screen.sent == []


def test_keys_are_checked_before_any_is_sent(screen):
    with pytest.raises(ValueError, match="Unknown key 'bogus'"):
        ui.press(["a", "bogus"])
    with pytest.raises(ValueError, match="Unknown modifiers"):
        ui.press(["a"], ["win"])
    assert screen.sent == []
    ui.press(["a", "7", "f12"])
    assert [sent[2] for sent in screen.sent] == [0x41, 0x41, 0x37, 0x37, 0x7B, 0x7B]


@pytest.mark.parametrize(
    ("call", "message"),
    [
        (lambda: windows.fl_look(region=[0, 0, 0, 5]), "region"),
        (lambda: windows.fl_look(region=[1, 2, 3]), "region"),
        (lambda: windows.fl_click("main", 1, 1, double=True, scroll=1), "only one"),
        (lambda: windows.fl_click("main", 1, 1, scroll=0), "1 to 100"),
        (lambda: windows.fl_click("main", 1, 1, drag_to=[[1]]), "positions"),
        (lambda: windows.fl_press(), "either"),
        (lambda: windows.fl_press(keys=["a"], text="a"), "either"),
        (lambda: windows.fl_answer_dialog(), "either"),
        (lambda: windows.fl_answer_dialog(file="kick.wav"), "full path"),
    ],
)
def test_a_bad_request_is_refused(screen, call, message):
    with pytest.raises(ValueError, match=message):
        call()
    assert screen.sent == []


def test_looking_opens_the_window_first(screen, monkeypatch, bridge):
    monkeypatch.setattr(ui, "picture", lambda form, region: b"png")
    shown = []
    monkeypatch.setattr(fl_ui, "showWindow", shown.append)
    monkeypatch.setattr(channels, "channelCount", lambda *_: 4)
    monkeypatch.setattr(channels, "getChannelName", lambda *_: "Bass")
    assert windows.fl_look("mixer")[0]["window"] == "Mixer"
    assert len(shown) == 1
    info, image = windows.fl_look("channel:3")
    assert info["window"] == "Bass (Master)"
    assert image.data == b"png"
    assert bridge == ["session.show_window", "channels.set", "channels.list"]
    monkeypatch.setattr(channels, "getChannelName", lambda *_: "Lead")
    with pytest.raises(RuntimeError, match="no window named 'Lead'"):
        windows.fl_look("channel:3")


def test_a_click_takes_the_names_fl_look_takes_and_shows_that_window(screen, monkeypatch):
    monkeypatch.setattr(ui, "picture", lambda form, region: b"png")
    monkeypatch.setattr(channels, "channelCount", lambda *_: 4)
    monkeypatch.setattr(channels, "getChannelName", lambda *_: "Bass")
    ui._views.update({20: ui.View(0, 0, 1), 22: ui.View(0, 0, 1)})  # the mixer seen last
    assert windows.fl_click("channel:3", 10, 20)[0]["window"] == "Bass (Master)"
    assert {sent[0] for sent in screen.sent} == {20}
    assert windows.fl_press(["a"], window="channel:3")[0]["window"] == "Bass (Master)"


def test_recording_tells_what_fl_asks(monkeypatch):
    monkeypatch.setattr(app, "open_dialog", lambda: "Recording")
    monkeypatch.setattr(transport, "_state", lambda: {"recording": True})
    monkeypatch.setattr(transport, "wait_for", lambda read, done: read())
    assert transport.fl_transport(action="record") == {"recording": True, "dialog": "Recording"}


@pytest.mark.parametrize(("key", "button"), [("enter", 5), ("n", 6)])
def test_a_dialog_of_windows_is_answered_by_its_buttons(monkeypatch, key, button):
    pressed = []
    style = {5: 1, 6: 0}

    class Fake:
        def GetWindowLongW(self, hwnd, index):
            return style[hwnd.value]

        def PostMessageW(self, hwnd, message, *_):
            pressed.append((hwnd.value, message))

    monkeypatch.setattr(app, "user32", Fake())
    monkeypatch.setattr(app, "windows", lambda: [Window(2, 10, "#32770", "Save As", True)])
    monkeypatch.setattr(app, "children", lambda _: [(5, "Button", "&Yes"), (6, "Button", "&No")])
    monkeypatch.setattr(app, "gone", lambda *_: True)
    app.answer_dialog(key)
    assert pressed == [(button, 0x00F5)]
    with pytest.raises(ValueError, match="no button"):
        app.answer_dialog("x")
