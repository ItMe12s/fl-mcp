"""Several areas at once, so that one command tells what would take many."""

import channels
import mixer
import patterns
import ui

from flmcp.registry import HANDLERS, handler

AREAS = {
    "transport": "transport.state",
    "patterns": "patterns.list",
    "channels": "channels.list",
    "playlist": "playlist.tracks",
    "markers": "playlist.markers",
    "mixer": "mixer.tracks",
}


@handler("overview.all")
def overview():
    # Looked up when called: the other modules may register after this one
    return {area: HANDLERS[action]() for area, action in AREAS.items()}


@handler("overview.snapshot")
def snapshot():
    """The overview, made fit for comparing with a later one."""
    out = overview()
    # The current pattern is listed even if untouched, and switching patterns is not an edit
    out["patterns"] = [p for p in out["patterns"] if not patterns.isPatternDefault(p["index"])]
    # FL does not tell its stock colour: take it from a track that was not listed as changed
    tracks = out["playlist"]
    listed = {t["track"] for t in tracks["tracks"]}
    spare = next((i for i in range(1, tracks["count"] + 1) if i not in listed), None)
    tracks["color"] = None if spare is None else HANDLERS["playlist.tracks"](track=spare)["color"]
    return out


@handler("overview.focus")
def focus():
    channel = channels.selectedChannel(canBeNone=True, offset=0, indexGlobal=True)
    return {
        "channel": None if channel < 0 else channel,  # -1: none is selected
        "pattern": patterns.patternNumber(),
        "mixer_track": mixer.trackNumber(),
        "window": ui.getFocusedFormCaption(),
    }
