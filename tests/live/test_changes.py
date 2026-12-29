"""What fl_changes finds: the pure comparison, and which snapshot it is compared with."""

import pytest

from fl_mcp.flp import FlpProject, automation, markers, notes, playlist
from fl_mcp.live import app, changes, project
from tests.flp_builder import build


def channel(index: int, name: str, **extra) -> dict:
    return {
        "index": index,
        "name": name,
        "plugin": None,
        "volume": 0.78,
        "pan": 0.0,
        "mixer_track": 0,
        **extra,
    }


def mixer(track: int, name: str, **extra) -> dict:
    return {
        "track": track,
        "name": name,
        "volume": 0.8,
        "volume_db": 0.0,
        "pan": 0.0,
        "mute": False,
        "solo": False,
        "effects": [],
        "channels": [],
        **extra,
    }


def live(**areas) -> dict:
    playlist_area = {"count": 500, "unlisted_muted": False, "color": "#485156", "tracks": []}
    return {
        "transport": {"tempo": 130.0, "beats_per_bar": 4, "position_beats": 0, "playing": False},
        "patterns": [],
        "channels": [],
        "playlist": playlist_area,
        "markers": [],
        "mixer": [],
        **areas,
    }


def test_playing_and_selecting_are_not_changes():
    before = live(channels=[channel(0, "Kick", selected=True)])
    after = live(channels=[channel(0, "Kick")])
    after["transport"] |= {"position_beats": 9, "playing": True}
    assert changes.diff_live(before, after) == {}


def test_changed_items_give_only_the_fields_that_differ():
    before = live(channels=[channel(0, "Kick")], patterns=[{"index": 1, "name": "A"}])
    after = live(
        channels=[channel(0, "Kick", volume=0.5, mute=True), channel(1, "Snare")],
        patterns=[{"index": 2, "name": "B"}],
        markers=[{"index": 0, "name": "Drop"}],
    )
    after["transport"]["tempo"] = 140.0
    assert changes.diff_live(before, after) == {
        "transport": {"tempo": [130.0, 140.0]},
        "channels": {
            "added": [channel(1, "Snare")],
            "changed": [{"index": 0, "name": "Kick", "volume": [0.78, 0.5], "mute": [False, True]}],
        },
        "patterns": {"added": [{"index": 2, "name": "B"}], "removed": [{"index": 1, "name": "A"}]},
        "markers": {"added": [{"index": 0, "name": "Drop"}]},
    }


def test_a_rename_is_a_change_and_a_deleted_channel_only_moves_the_others():
    before = live(channels=[channel(0, "Kick"), channel(1, "Hat"), channel(2, "Bass")])
    renamed = live(channels=[channel(0, "Kick"), channel(1, "Clap"), channel(2, "Bass")])
    assert changes.diff_live(before, renamed)["channels"] == {
        "changed": [{"index": 1, "name": ["Hat", "Clap"]}]
    }
    deleted = live(channels=[channel(0, "Hat"), channel(1, "Bass")])
    assert changes.diff_live(before, deleted)["channels"] == {
        "removed": [channel(0, "Kick")],
        "moved": [{"name": "Hat", "index": [1, 0]}, {"name": "Bass", "index": [2, 1]}],
    }


def test_tracks_left_out_of_the_overview_count_as_untouched():
    named = {"track": 3, "name": "Drums", "color": "#485156", "mute": False, "solo": False}
    before = live()
    after = live(mixer=[mixer(2, "Insert 2", volume=0.5), mixer(4, "Insert 4", channels=[1])])
    after["playlist"]["tracks"] = [named]
    assert changes.diff_live(before, after) == {
        "playlist": {"changed": [{"track": 3, "name": ["Track 3", "Drums"]}]},
        "mixer": {"changed": [{"track": 2, "name": "Insert 2", "volume": [0.8, 0.5]}]},
    }
    assert changes.diff_live(after, before)["mixer"]["changed"][0]["volume"] == [0.5, 0.8]


# The file and the snapshots


class Fl:
    """A running FL with one project file."""

    def __init__(self, folder) -> None:
        self.live = live(channels=[channel(0, "Kick"), channel(1, "Lead")])
        self.name = "song.flp"
        self.unsaved = False
        self.paths = [folder / "song.flp"]
        self.paths[0].write_bytes(build(names=("Kick", "Lead")))

    def edit(self, change) -> None:
        loaded = FlpProject.load(self.paths[0])
        change(loaded)
        loaded.save(self.paths[0])


@pytest.fixture
def fl(monkeypatch, tmp_path):
    fake = Fl(tmp_path)

    def command(action, **_):
        assert action == "overview.snapshot"  # nothing that saves or changes
        return fake.live

    monkeypatch.setattr(changes, "command", command)
    monkeypatch.setattr(changes, "_last", None)
    monkeypatch.setattr(project, "title_name", lambda: fake.name)
    monkeypatch.setattr(project, "candidates", lambda name: fake.paths)
    monkeypatch.setattr(app, "has_unsaved_changes", lambda: fake.unsaved)
    return fake


def a_note(midi: int, time: float = 1) -> dict:
    return {"midi": midi, "time": time, "duration": 1}


def test_first_look_then_nothing(fl):
    assert changes.since_last_look() == {
        "first_look": True,
        "project": "song.flp",
        "notes_and_clips": "current",
    }
    assert changes.since_last_look() == {
        "project": "song.flp",
        "changed": False,
        "notes_and_clips": "current",
    }


def test_notes_clips_and_automation(fl):
    fl.edit(lambda p: automation.create(p, 0, [{"beat": 0, "value": 0}], "Sweep"))
    changes.since_last_look()

    def change(p):
        notes.write(p, 1, 1, [a_note(64), a_note(67)])
        playlist.add(p, [{"pattern": 1, "track": 2, "start_beat": 4}])
        automation.set_points(p, 2, [{"beat": 0, "value": 1}, {"beat": 4, "value": 0}])

    fl.edit(change)
    out = changes.since_last_look()
    assert out["changed"]
    (entry,) = out["notes"]
    assert (entry["pattern"], entry["channel"], entry["name"]) == (1, 1, "Lead")
    assert (entry["added"], entry["removed"]) == (2, 0)
    assert entry["added_notes"] == [[64, 1, 1], [67, 1, 1]] and "all" not in entry
    assert out["clips"] == {"added": [{"pattern": 1, "name": "Drums", "clips": {"2@4": 8}}]}
    (swept,) = out["automation"]["changed"]
    assert swept["channel"] == 2
    assert swept["points"][1] == [[0, 1], [4, 0]]

    fl.edit(lambda p: playlist.edit(p, [{"clip": "2@4", "mute": True}]))
    assert changes.since_last_look()["clips"] == {
        "changed": [{"clip": "2@4", "name": "Drums", "mute": [False, True]}]
    }


def test_long_note_lists_are_cut(fl):
    changes.since_last_look()
    fl.edit(lambda p: notes.write(p, 1, 1, [a_note(40 + n) for n in range(20)]))
    (entry,) = changes.since_last_look()["notes"]
    assert entry["added"] == 20 and len(entry["added_notes"]) == 16


def test_a_property_all_changed_notes_share_is_said_once(fl):
    changes.since_last_look()
    fl.edit(lambda p: notes.write(p, 1, 1, [a_note(64), a_note(67)], shared={"release": 0}))
    (entry,) = changes.since_last_look()["notes"]
    assert entry["all"] == {"release": 0.0} and entry["added_notes"] == [[64, 1, 1], [67, 1, 1]]


def test_notes_follow_their_channel_when_one_before_it_goes(fl):
    fl.edit(lambda p: notes.write(p, 1, 1, [a_note(64)]))
    changes.since_last_look()
    fl.paths[0].write_bytes(build(names=("Lead",)))  # its one channel now holds the kick's notes
    fl.edit(lambda p: notes.write(p, 1, 0, [a_note(64)], replace=True))
    out = changes.since_last_look()
    assert [(e["name"], e["added"], e["removed"]) for e in out["notes"]] == [("Kick", 0, 2)]


@pytest.mark.parametrize(
    ("spoil", "why"),
    [
        (lambda fl: setattr(fl, "name", None), "left out: the project was never saved"),
        (lambda fl: setattr(fl, "paths", fl.paths * 2), "left out: several files have this name"),
        (lambda fl: fl.paths[0].write_bytes(b"no"), "left out: the file cannot be read"),
    ],
)
def test_without_a_sure_file_only_fl_is_compared(fl, spoil, why):
    spoil(fl)
    assert changes.since_last_look()["notes_and_clips"] == why
    fl.live = live()
    out = changes.since_last_look()
    assert out["notes_and_clips"] == why and len(out["channels"]["removed"]) == 2
    assert "notes" not in out


def test_the_older_file_part_is_kept_until_a_new_one_can_be_read(fl, monkeypatch):
    changes.since_last_look()
    good = fl.paths
    fl.edit(lambda p: notes.write(p, 1, 1, [a_note(64)]))
    fl.paths = good * 2
    assert "notes" not in changes.since_last_look()
    fl.paths, fl.unsaved = good, True
    out = changes.since_last_look()
    assert out["notes_and_clips"] == "as last saved" and out["notes"][0]["added"] == 1


def test_a_file_part_read_for_the_first_time_is_not_compared(fl):
    good = fl.paths
    fl.paths = good * 2
    changes.since_last_look()
    fl.paths = good
    assert changes.since_last_look()["notes_and_clips"] == "not compared: first read of the file"


def test_another_project_is_a_first_look(fl, tmp_path):
    changes.since_last_look()
    fl.name = "song 2.flp"  # saved as
    assert changes.since_last_look()["first_look"]
    fl.paths = [tmp_path / "other" / "song 2.flp"]  # same name, another folder
    fl.paths[0].parent.mkdir()
    fl.paths[0].write_bytes(build())
    assert changes.since_last_look()["first_look"]


def test_moved_markers_and_new_time_signatures_are_seen():
    song = FlpProject(build())
    before = changes.file_part(song)
    markers.edit(song, [], [{"beat": 8, "numerator": 3, "denominator": 4}])
    middle = changes.file_part(song)
    assert changes.diff_files(before, middle)["markers"]["added"][0]["numerator"] == 3
    markers.edit(song, [{"marker": 0, "beat": 16}])
    moved = changes.diff_files(middle, changes.file_part(song))["markers"]["changed"]
    assert moved == [{"marker": 0, "name": "3/4", "beat": [8, 16]}]
