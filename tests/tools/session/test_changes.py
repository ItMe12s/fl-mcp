"""The handlers behind fl_overview, fl_status's focus and fl_changes, on FL's API stubs."""

import arrangement
import channels
import general
import mixer
import patterns
import playlist
import pytest
import ui

from fl_mcp.live import app, changes, project
from fl_mcp.live.link import command
from fl_mcp.tools.session.changes import fl_changes
from fl_mcp.tools.session.projects import fl_status


@pytest.fixture
def fl(monkeypatch):
    monkeypatch.setattr(general, "getRecPPQ", lambda: 96)
    monkeypatch.setattr(general, "getRecPPB", lambda: 384)
    monkeypatch.setattr(channels, "channelCount", lambda *_: 0)
    monkeypatch.setattr(mixer, "trackCount", lambda: 2)
    monkeypatch.setattr(mixer, "getTrackName", lambda i: "Master")
    monkeypatch.setattr(mixer, "getTrackVolume", lambda *_: 0.8)
    monkeypatch.setattr(mixer, "getTrackPan", lambda i: 0)
    monkeypatch.setattr(mixer, "isTrackPluginValid", lambda *_: False)
    monkeypatch.setattr(mixer, "trackNumber", lambda: 3)
    monkeypatch.setattr(patterns, "patternNumber", lambda: 2)
    monkeypatch.setattr(patterns, "patternMax", lambda: 2)
    monkeypatch.setattr(patterns, "isPatternDefault", lambda i: i == 2)
    monkeypatch.setattr(patterns, "getPatternName", lambda i: f"Pattern {i}")
    monkeypatch.setattr(patterns, "getPatternColor", lambda i: 0)
    monkeypatch.setattr(patterns, "getPatternLength", lambda i: 16)
    monkeypatch.setattr(playlist, "trackCount", lambda: 3)
    monkeypatch.setattr(playlist, "getTrackName", lambda i: "Drums" if i == 1 else f"Track {i}")
    monkeypatch.setattr(playlist, "getTrackColor", lambda i: 0x485156)
    monkeypatch.setattr(playlist, "isTrackMuted", lambda i: False)
    monkeypatch.setattr(playlist, "isTrackSolo", lambda i: False)
    monkeypatch.setattr(arrangement, "getMarkerName", lambda i: "")
    monkeypatch.setattr(channels, "selectedChannel", lambda *_, **__: -1)
    monkeypatch.setattr(ui, "getFocusedFormCaption", lambda: "Playlist")


def test_the_snapshot_leaves_out_an_untouched_current_pattern(fl):
    assert [p["index"] for p in command("overview.all")["patterns"]] == [1, 2]
    snapshot = command("overview.snapshot")
    assert [p["index"] for p in snapshot["patterns"]] == [1]
    assert snapshot["playlist"]["color"] == "#485156"


def test_focus(fl, monkeypatch):
    assert command("overview.focus") == {
        "channel": None,
        "pattern": 2,
        "mixer_track": 3,
        "window": "Playlist",
    }
    monkeypatch.setattr(channels, "selectedChannel", lambda *_, **__: 4)
    assert command("overview.focus")["channel"] == 4


def test_status_tells_the_focus(fl, monkeypatch):
    monkeypatch.setattr(app, "main_window", lambda: type("W", (), {"title": "FL Studio"})())
    monkeypatch.setattr(app, "open_dialog", lambda: None)
    assert fl_status()["focus"]["pattern"] == 2


def test_fl_changes_reads_without_saving(fl, monkeypatch, bridge):
    monkeypatch.setattr(changes, "_last", None)
    monkeypatch.setattr(project, "title_name", lambda: None)
    assert fl_changes()["first_look"]
    monkeypatch.setattr(playlist, "getTrackName", lambda i: f"Track {i}")
    assert fl_changes()["playlist"] == {"changed": [{"track": 1, "name": ["Drums", "Track 1"]}]}
    assert bridge == ["overview.snapshot", "overview.snapshot"]
