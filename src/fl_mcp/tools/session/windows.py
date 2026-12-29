"""Looking at and operating FL's windows: for what no other tool reaches."""

import re
from typing import Literal

from fastmcp.utilities.types import Image

from fl_mcp.core import tool
from fl_mcp.live import app, ui
from fl_mcp.live.link import command

FL_WINDOWS = {
    "mixer": "Mixer",
    "channel_rack": "Channel rack",
    "playlist": "Playlist",
    "piano_roll": "Piano roll",
    "browser": "Browser",
}


def _open(window: str) -> ui.Form:
    """Bring one of FL's windows or a plugin's to the front of FL and return it."""
    if window in FL_WINDOWS:
        command("session.show_window", window=window)
        ui.settle()
        return ui.find(FL_WINDOWS[window])
    if match := re.fullmatch(r"channel:(\d+)", window):
        channel = int(match[1])
        command("channels.set", channel=channel, show_editor=True)
        name = command("channels.list", channel=channel)["name"]
    elif match := re.fullmatch(r"mixer:(\d+):(\d)", window):
        track, slot = int(match[1]), int(match[2])
        command("mixer.set_slot", track=track, slot=slot, show_editor=True)
        effects = command("mixer.track", track=track)["effects"]
        name = next(effect["name"] for effect in effects if effect["slot"] == slot)
    else:
        return ui.find(window)
    ui.settle()  # plugins draw themselves a little later
    # Of plugins with the same name the one just opened is in front
    for form in ui.forms():
        if form.is_plugin and form.name.startswith(name):
            return form
    raise RuntimeError(f"FL Studio opened no window named {name!r}")


def _show(form: ui.Form, region: tuple[int, int, int, int] | None = None) -> list:
    png = ui.picture(form, region)
    names = [other.name for other in ui.forms()]
    return [{"window": form.name, "open_windows": names}, Image(data=png, format="png")]


def _after() -> list:
    """What there is to see after an action: a menu or dialog it opened, else the same window."""
    ui.settle()
    return _show(ui.current())


@tool(reads=True)
def fl_look(window: str | None = None, region: list[int] | None = None) -> list:
    """Get a picture of one of FL Studio's windows, opening it if needed.

    Use fl_look, fl_click and fl_press only for what other tools cannot do, such as loading
    samples into FPC or Slicex, a plugin's own preset browser, Edison, or FL's menus. FL can stay
    behind other programs.

    Args:
        window: "mixer", "channel_rack", "playlist", "piano_roll", "browser", "main" (menus and
            toolbars), a plugin as "channel:N" or "mixer:TRACK:SLOT", or the start of a name in
            open_windows. Default: the open menu or dialog, else the window seen last.
        region: [x, y, width, height] in the window's last picture, to see small things larger.
    """
    if region is not None and (len(region) != 4 or min(region) < 0 or 0 in region[2:]):
        raise ValueError("region must be [x, y, width, height]")
    return _show(_open(window) if window else ui.current(), region and tuple(region))


@tool(destroys=True)
def fl_click(
    window: str,
    x: float,
    y: float,
    button: Literal["left", "right"] = "left",
    double: bool = False,
    drag_to: list[list[float]] | None = None,
    scroll: int | None = None,
    modifiers: list[Literal["shift", "ctrl", "alt"]] | None = None,
) -> list:
    """Click, drag or turn the wheel in a window. Returns a new picture of it, or of the menu or
    dialog that opened.

    Clicks and drags use the user's mouse pointer for a moment.
    Positions are pixels in the last picture of that window. Check the new picture: a click that
    missed changes nothing or the wrong thing. fl_history can undo most changes.

    Args:
        window: As for fl_look, which must have shown it before.
        x: From the left edge of the picture.
        y: From its top edge.
        button: Right opens the menu of most things in FL.
        double: Double click.
        drag_to: [x, y] positions to pass while holding the button, let go at the last one.
        scroll: Wheel steps instead of a click, 1 to 100, positive is up. Turns knobs too.
        modifiers: Keys held meanwhile. In FL, alt+click resets a knob.
    """
    if (drag_to is not None) + (scroll is not None) + double > 1:
        raise ValueError("Give only one of double, drag_to and scroll")
    if scroll is not None and not 1 <= abs(scroll) <= 100:
        raise ValueError("scroll must be 1 to 100 steps up or down")
    if drag_to is not None and (not drag_to or any(len(point) != 2 for point in drag_to)):
        raise ValueError("drag_to must hold [x, y] positions")
    form = _open(window)
    if scroll is not None:
        ui.scroll(form, x, y, scroll, modifiers)
    elif drag_to is not None:
        ui.drag(form, [(x, y), *map(tuple, drag_to)], button, modifiers)
    else:
        ui.click(form, x, y, button, double, modifiers)
    return _after()


@tool(destroys=True)
def fl_press(
    keys: list[str] | None = None,
    text: str | None = None,
    window: str | None = None,
    modifiers: list[Literal["shift", "ctrl", "alt"]] | None = None,
) -> list:
    """Press keys or type text in FL Studio. Returns a picture of the result.

    Args:
        keys: Pressed one after another: a letter, a digit, enter, escape, tab, space, backspace,
            delete, insert, home, end, page_up, page_down, left, right, up, down or f1 to f12. In
            an open menu, the underlined letter picks an entry.
        text: Text to type into the field that was clicked last.
        window: Where to press, as for fl_look. Default: the open menu or dialog, else what was
            clicked last.
        modifiers: Keys held meanwhile, as ["ctrl"] with keys ["c"].
    """
    if (keys is None) == (text is None) or not (keys or text):
        raise ValueError("Give either keys or text")
    form = _open(window) if window else None
    if text is not None:
        ui.type_text(text, form)
    else:
        ui.press(keys, modifiers, form)
    return _after()


@tool(destroys=True)
def fl_answer_dialog(answer: str | None = None, file: str | None = None) -> dict:
    """Answer the dialog FL Studio waits on, see it with fl_look.

    Args:
        answer: "enter", "escape", or the underlined letter of a button, as "y" for Yes.
        file: Full path to enter in a dialog that asks for a file to open or save.
    """
    if (answer is None) == (file is None):
        raise ValueError("Give either answer or file")
    if file is not None:
        ui.choose_file(file)
        return {"chosen": file, "dialog": app.open_dialog()}
    return {"answered": app.answer_dialog(answer), "dialog": app.open_dialog()}
