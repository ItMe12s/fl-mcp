"""Saving, noticing a finished load, undo and FL's windows."""

import arrangement
import general
import midi
import transport
import ui

from flmcp.registry import handler

WINDOWS = {
    "mixer": midi.widMixer,
    "channel_rack": midi.widChannelRack,
    "playlist": midi.widPlaylist,
    "piano_roll": midi.widPianoRoll,
    "browser": midi.widBrowser,
}
UNDO_FLAGS = midi.UF_PR | midi.UF_PL | midi.UF_Knob | midi.UF_SSLooping

_load_mark = None
_selection_before_mark = (-1, -1)


def time_selection():
    return arrangement.selectionStart(), arrangement.selectionEnd()


def select_time(start, end):
    if end > start >= 0:
        arrangement.selectionSet(start, end)
    else:
        arrangement.selectionClear()


@handler("session.state")
def state():
    return {
        "unsaved_changes": general.getChangedFlag() != 0,
        "playing": transport.isPlaying() != 0,
        "recording": transport.isRecording() != 0,
        "undo": general.getUndoLevelHint(),  # "2/36": one of 36 steps undone
        "fl_version": ui.getVersion(),
    }


@handler("session.save")
def save():
    # Only for a project that has a file: an untitled one opens a blocking Save As
    transport.globalTransport(midi.FPT_Save, 1)


@handler("session.mark")
def mark():
    """Make a time selection that disappears once FL has loaded a project.

    FL (26.2.3) does not call OnProjectLoad here. The selection is stored in projects but does
    not count as an unsaved change, so a load replaces it with the file's own.
    """
    global _load_mark, _selection_before_mark
    _selection_before_mark = time_selection()
    _load_mark = (1, 3) if _selection_before_mark != (1, 3) else (1, 5)
    select_time(*_load_mark)


@handler("session.is_marked")
def is_marked():
    return _load_mark is not None and time_selection() == _load_mark


@handler("session.unmark")
def unmark():
    """Undo session.mark after a load that did not happen."""
    global _load_mark
    if _load_mark is not None and time_selection() == _load_mark:
        select_time(*_selection_before_mark)
    _load_mark = None


@handler("session.undo")
def undo(redo=False):
    # The history moves only after this callback: read it with a separate command
    general.undoDown() if redo else general.undoUp()


@handler("session.save_undo_point")
def save_undo_point(name):
    general.saveUndo(name, UNDO_FLAGS)


@handler("session.windows")
def windows():
    return {
        "visible": [name for name, index in WINDOWS.items() if ui.getVisible(index)],
        "focused": next((name for name, index in WINDOWS.items() if ui.getFocused(index)), None),
        "caption": ui.getFocusedFormCaption(),
    }


@handler("session.show_window")
def show_window(window, visible=True, focus=True):
    index = WINDOWS[window]
    if visible:
        ui.showWindow(index)
        if focus:
            ui.setFocused(index)
    else:
        ui.hideWindow(index)
