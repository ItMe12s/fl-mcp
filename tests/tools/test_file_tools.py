"""The project file tools of notes, clips, sound and library, over a project held in memory."""

import pytest

from fl_mcp import audio
from fl_mcp.flp import FlpError, FlpProject, automation
from fl_mcp.music import midi_file
from fl_mcp.tools.song import clips, notes
from fl_mcp.tools.sounds import library, sound
from tests.flp_builder import build


class Memory:
    """Stands for edit_open_project: the file only changes when the change returns."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.saved = 0

    def read(self) -> FlpProject:
        return FlpProject(self.data)

    def edit(self, change):
        project = FlpProject(self.data)
        result = change(project)
        self.data = project.to_bytes()
        self.saved += 1
        return result


@pytest.fixture
def song(monkeypatch):
    memory = Memory(build(names=("Kick", "Lead"), effects={(1, 0): "Reverb"}, track_event=True))
    for module in (notes, clips, sound, library):
        monkeypatch.setattr(module, "edit_open_project", memory.edit)
        if module is not library:
            monkeypatch.setattr(module, "read_open_project", memory.read)
    return memory


def note(midi: int = 60, time: float = 0, **extra) -> dict:
    return {"midi": midi, "time": time, "duration": 1, **extra}


# Notes


def test_write_read_delete_notes(song):
    out = notes.fl_write_notes(1, [note(64, 1, velocity=1.0), note()], pattern=3)
    assert out == {"channel": 1, "pattern": 3, "notes_now": 2, "pattern_beats": 4}
    assert notes.fl_get_notes(1, 3)["notes"] == [[60, 0, 1], [64, 1, 1, 1]]
    assert notes.fl_delete_notes(1, [{"midi": 64, "time": 1}], 3)["notes_now"] == 1
    assert notes.fl_write_notes(1, [], 3, replace=True)["notes_now"] == 0
    assert notes.fl_get_notes(0)["pattern"] == 1
    assert len(notes.fl_get_notes(0)["notes"]) == 2


def test_chords_and_humanize(song):
    out = notes.fl_write_chords(1, "C", ["i", "VI"], pattern=2)
    assert (out["notes_now"], out["pattern_beats"]) == (6, 8)
    before = notes.fl_get_notes(1, 2)["notes"]
    notes.fl_humanize(1, velocity=0.2, timing=0.02, seed=1, pattern=2)
    after = notes.fl_get_notes(1, 2)["notes"]
    assert after != before
    assert sorted(row[0] for row in after) == sorted(row[0] for row in before)


@pytest.mark.parametrize(
    "call",
    [
        lambda: notes.fl_write_notes(1, []),
        lambda: notes.fl_write_notes(7, [note()]),
        lambda: notes.fl_write_notes(1, [note(), note(200)]),
        lambda: notes.fl_delete_notes(1, [note()]),
        lambda: notes.fl_humanize(1),
        lambda: notes.fl_write_chords(1, "H", [1]),
    ],
)
def test_bad_note_requests_save_nothing(song, call):
    with pytest.raises(ValueError):
        call()
    assert song.saved == 0


def test_pattern_zero_is_refused(song):
    with pytest.raises(ValueError):
        notes.fl_write_notes(1, [note()], pattern=0)


def test_midi_is_imported_into_channels_and_exported(song, tmp_path):
    source = tmp_path / "in.mid"
    midi_file.write_midi(
        source,
        [
            {"name": "a", "notes": [note(60, 0, velocity=0.8)]},
            {"name": "b", "notes": [note(72, 2, velocity=0.8)]},
        ],
        100,
        (4, 4),
    )
    listed = notes.fl_import_midi(str(source))
    numbers = {t["name"]: str(t["track"]) for t in listed["tracks"] if t["notes"]}
    assert song.saved == 0
    out = notes.fl_import_midi(str(source), {numbers["a"]: 1, numbers["b"]: 1}, pattern=2)
    assert out["notes_written"] == {1: 2}
    with pytest.raises(ValueError, match="No track"):
        notes.fl_import_midi(str(source), {"9": 1})

    exported = notes.fl_export_midi(str(tmp_path / "out.mid"), pattern=2)
    assert exported["tracks"] == ["Lead"]
    back = midi_file.read_midi(exported["path"])
    assert [(n["midi"], n["time"]) for t in back["tracks"] for n in t["notes"]] == [
        (60, 0),
        (72, 2),
    ]
    with pytest.raises(ValueError, match="no notes"):
        notes.fl_export_midi(str(tmp_path / "none.mid"), pattern=9)


# Clips


def test_add_list_edit_split_and_delete_clips(song):
    spec = {"pattern": 1, "track": 2, "start_beat": 4}
    assert clips.fl_add_clips([spec, spec]) == {"clips": ["2@4", "2@4#2"]}
    listed = clips.fl_get_clips()
    assert listed["patterns"] == [{"pattern": 1, "name": "Drums", "length_beats": 8}]
    assert "arrangements" not in listed
    assert clips.fl_edit_clips([{"clip": "2@4#2", "start_beat": 16}]) == {"clips": ["2@16"]}
    assert clips.fl_split_clip("2@16", [20]) == {"clips": ["2@16", "2@20"]}
    out = clips.fl_delete(clips=["2@4", "2@20"])
    assert out == {"clips_deleted": 2}
    assert list(clips.fl_get_clips()["clips"][0]["clips"]) == ["2@16"]


def test_an_audio_file_becomes_a_channel_with_its_length(song, monkeypatch, tmp_path):
    monkeypatch.setattr(audio, "seconds", lambda path: 3.0)
    wav = tmp_path / "boom.wav"
    wav.write_bytes(b"x")
    clips.fl_add_clips([{"audio_file": str(wav), "track": 1, "start_beat": 0}])
    only = clips.fl_get_clips()["clips"][0]
    assert (only["kind"], only["name"], only["clips"]) == ("audio", "boom", {"1@0": 6})


@pytest.mark.parametrize(
    "call",
    [
        lambda: clips.fl_add_clips([]),
        lambda: clips.fl_add_clips([{"pattern": 7, "track": 1, "start_beat": 0}]),
        lambda: clips.fl_edit_clips([{"clip": "9@0", "track": 1}]),
        lambda: clips.fl_edit_clips([]),
        lambda: clips.fl_set_automation(0, [{"beat": 0, "value": 0}]),
        lambda: clips.fl_add_automation("volume", [{"beat": 0, "value": 0}], 1),
        lambda: clips.fl_add_automation("volume", [{"beat": 0, "value": 0}], 1, channel=9),
        lambda: clips.fl_add_automation("volume", [{"beat": 0, "value": 0}], 501, channel=0),
        lambda: clips.fl_delete(),
        lambda: clips.fl_delete(channels=[0, 1]),
        lambda: clips.fl_delete(patterns=[1], channels=[9]),
        lambda: clips.fl_delete(effects=[{"track": 1, "slot": 5}]),
        lambda: clips.fl_set_arrangement(empty=True),
        lambda: clips.fl_set_arrangement(arrangement=4),
    ],
)
def test_bad_clip_requests_save_nothing(song, call):
    with pytest.raises((ValueError, KeyError)):
        call()
    assert song.saved == 0


def test_automation_is_added_changed_and_read(song):
    made = clips.fl_add_automation(
        "volume", [{"beat": 0, "value": 0}, {"beat": 4, "value": 1}], 3, channel=1, start_beat=8
    )
    assert made == {"channel": 2, "clip": "3@8"}
    out = clips.fl_set_automation(2, [{"beat": 0, "value": 0.5}])
    assert out == {"channel": 2, "points": 2}
    [found] = clips.fl_get_automation()["automation"]
    assert (found["name"], found["rec_event_ids"]) == ("Channel 1 volume", [1 << 16])
    assert clips.fl_get_clips()["clips"][0]["clips"] == {"3@8": 4}
    with pytest.raises(FlpError, match="not an automation"):
        clips.fl_get_automation(0)
    clips.fl_delete(channels=[0])
    assert automation.targets(song.read(), 1) == [0]


@pytest.mark.parametrize(
    ("args", "rec_id"),
    [
        (("pan", 2, None, None, None, None), 0x20001),
        (("plugin", 1, None, None, 3, None), 0x18003),
        (("volume", None, 1, None, None, None), 0x70401FC0),
        (("eq_bandwidth", None, 0, None, None, 2), 0x70001FE2),
        # a link FL itself wrote: mixer track 1, slot 5, parameter 0
        (("plugin", None, 1, 5, 0, None), 0x70458000),
        (("tempo", None, None, None, None, None), 0x40000005),
    ],
)
def test_control_ids(args, rec_id):
    assert clips._rec_id(*args) == rec_id


@pytest.mark.parametrize(
    "args",
    [
        ("volume", None, None, None, None, None),
        ("volume", 0, 1, None, None, None),
        ("stereo", 0, None, None, None, None),
        ("pitch", None, 1, None, None, None),
        ("plugin", None, 1, None, 0, None),
        ("plugin", 0, None, None, None, None),
        ("eq_gain", None, 1, None, None, 3),
        ("volume", None, 501, None, None, None),
    ],
)
def test_controls_that_do_not_exist_are_refused(args):
    with pytest.raises(ValueError):
        clips._rec_id(*args)


def test_arrangements_are_copied_renamed_and_selected(song):
    clips.fl_add_clips([{"pattern": 1, "track": 1, "start_beat": 0}])
    out = clips.fl_set_arrangement(name="Drop", copy=True, empty=True)
    assert out == {"arrangement": 1, "arrangements": {0: "Arrangement", 1: "Drop"}}
    assert clips.fl_get_clips()["clips"] == []
    assert clips.fl_set_arrangement(0, name="Intro")["arrangement"] == 0
    assert len(clips.fl_get_clips()["clips"]) == 1


def test_delete_takes_patterns_channels_and_effects(song):
    clips.fl_add_clips([{"pattern": 1, "track": 1, "start_beat": 0}])
    out = clips.fl_delete(patterns=[1], channels=[0, 0], effects=[{"track": 1, "slot": 0}])
    assert out == {"clips_deleted": 1, "channels": {0: "Lead"}, "patterns": {}}


# Sound


def test_set_sound_reports_the_envelopes_in_use(song):
    out = sound.fl_set_sound(1, {"envelopes": {"volume": {"attack_ms": 100}}, "echo": 0.5})
    assert out == {
        "channel": 1,
        "echo": 0.5,
        "envelopes": {"volume": {"enabled": True, "attack_ms": 100}},
    }
    out = sound.fl_set_sound(1, {"envelopes": {"pitch": {"lfo_cents": 100}}})
    assert out == {"channel": 1, "envelopes": {"pitch": {"lfo_cents": 100}}}
    assert list(sound.fl_get_sound(1)["envelopes"]) == ["volume", "pitch"]


@pytest.mark.parametrize(
    "settings",
    [
        {},
        {"echo": 0.5, "nope": 1},
        {"echo": 0.5, "envelopes": {"volume": {"attack_ms": -1}}},
        {"stretch_pitch_cents": 5000},
    ],
)
def test_a_bad_sound_setting_saves_nothing(song, settings):
    data = song.data
    with pytest.raises(ValueError):
        sound.fl_set_sound(1, settings)
    assert (song.saved, song.data) == (0, data)


@pytest.mark.parametrize(("to_slot", "expected"), [(None, 0), (4, 4)])
def test_move_effect(song, monkeypatch, to_slot, expected):
    monkeypatch.setattr(sound, "command", lambda action, track: {"effects": []})
    assert sound.fl_move_effect(1, 0, 2, to_slot) == {"track": 2, "slot": expected, "name": None}
    with pytest.raises(FlpError, match="empty"):
        sound.fl_move_effect(1, 0, 0, expected)


def test_move_effect_to_a_full_track_is_refused(song, monkeypatch):
    monkeypatch.setattr(
        sound, "command", lambda action, track: {"effects": [{"slot": n} for n in range(10)]}
    )
    with pytest.raises(ValueError, match="no empty slot"):
        sound.fl_move_effect(1, 0, 2)
    assert song.saved == 0


# Library


@pytest.fixture
def rack(monkeypatch, song):
    """The live commands of the library tools, answered from the file in memory."""
    sent = []

    def command(action, **params):
        sent.append((action, params))
        if action == "channels.list":
            found = song.read().channels()
            if params["channel"] not in found:
                raise RuntimeError("Channel does not exist")
            return found[params["channel"]]
        return None

    monkeypatch.setattr(library, "command", command)
    monkeypatch.setattr(library, "wait_for", lambda read, done, timeout=1.0: read())
    return sent


def test_cloning_names_the_copy_in_the_file(song, rack):
    out = library.fl_add_channel(clone=1, name="Lead 2")
    assert out["name"] == "Lead 2"
    assert [action for action, _ in rack] == ["channels.list"]
    library.fl_add_channel(clone=0, volume=0.5)
    assert (
        "channels.set",
        {"channel": 3, "name": None, "mixer_track": None, "volume": 0.5},
    ) in rack


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"clone": 0, "sample": "a.wav"},
        {"clone": 0, "volume": 2},
        {"clone": 9},
        {"sample": "missing.wav"},
    ],
)
def test_a_bad_new_channel_saves_nothing(song, rack, arguments):
    with pytest.raises(ValueError):
        library.fl_add_channel(**arguments)
    assert song.saved == 0


def test_replace_sound_with_a_sample_or_an_instrument(song, rack, monkeypatch, tmp_path):
    wav = tmp_path / "boom.wav"
    wav.write_bytes(b"x")
    assert library.fl_replace_sound(1, sample=str(wav))["index"] == 1
    assert song.read().channels()[1]["sample"] == str(wav.resolve())

    def add(preset):
        return song.edit(lambda p: library.channels.clone(p, 0, "Loaded"))

    monkeypatch.setattr(library, "_add", add)
    monkeypatch.setattr(library.library, "resolve_instrument", lambda name: tmp_path / "a.fst")
    assert library.fl_replace_sound(1, instrument="x")["name"] == "Lead"
    assert [c["name"] for c in song.read().channels().values()] == ["Kick", "Lead"]
    with pytest.raises(RuntimeError, match="does not exist"):
        library.fl_replace_sound(9, instrument="x")
    assert song.read().channel_count == 2


@pytest.mark.parametrize("replace", [False, True])
def test_a_flex_preset_is_named_in_the_new_channels_state(
    song, rack, monkeypatch, tmp_path, replace
):
    def add(preset):
        assert preset == tmp_path / "FLEX.fst"

        def new(project):
            state = (library.channels.ev.PLUGIN_STATE, bytes([1]) * 2707)
            index = library.channels.clone(project, 0, "FLEX")
            project.events.insert(project.channel_block(index)[1], state)
            return index

        return song.edit(new)

    preset = tmp_path / "Essential Strings.flexpack" / "Violins Sustain"
    resolve = {"x": preset, "FLEX": tmp_path / "FLEX.fst"}.__getitem__
    monkeypatch.setattr(library.library, "resolve_instrument", resolve)
    monkeypatch.setattr(library, "_add", add)
    monkeypatch.setattr(library.app, "require_stopped", lambda: None)
    stepped = []

    # FLEX still shows the old name for two reads after a step, and a step meanwhile is lost
    names = ["Violins Sustain"]

    def step(target, steps):
        assert len(names) == 1, "stepped while FLEX still loads"
        stepped.append(steps)
        names[1:] = [names[0], "Violins Sustain" if sum(stepped) == 0 else "Another"]

    def read_until(read, done, timeout=1.0):
        return next(name for name in iter(read, None) if done(name))

    monkeypatch.setattr(library, "fl_step_preset", step)
    monkeypatch.setattr(library, "wait_for", read_until)
    monkeypatch.setattr(library, "_preset", lambda _: names.pop(0) if names[1:] else names[0])
    if replace:
        channel = library.fl_replace_sound(1, instrument="x")["index"]
    else:
        channel = library.fl_add_channel(instrument="x")["index"]
    assert stepped == [1, -1]
    assert ("channels.set", "Violins Sustain") in [(a, p.get("name")) for a, p in rack]
    project = song.read()
    block = dict(project.events[slice(*project.channel_block(channel))])
    state = block[library.channels.ev.PLUGIN_STATE]
    assert len(state) == 2707 and state[:16] == bytes([1]) * 16 and state[2066:] == bytes([1]) * 641
    assert state[16:1041] == b"Essential Strings".ljust(1025, b"\0")
    assert state[1041:2066] == b"Violins Sustain".ljust(1025, b"\0")


def test_found_names_are_what_loading_takes(monkeypatch, tmp_path):
    presets = tmp_path / "presets"
    database = presets / "Plugin database" / "Installed" / "Generators" / "Fruity"
    ours = presets / "Channel presets"
    theirs = tmp_path / "patches" / "Channel presets"
    for folder, names in (
        (database, ["Sytrus"]),
        (ours, ["Root"]),
        (ours / "Pads", ["Warm pad", "Sytrus"]),
        (theirs / "Pads", ["Warm pad"]),
    ):
        folder.mkdir(parents=True, exist_ok=True)
        for name in names:
            (folder / f"{name}.fst").write_bytes(b"x")
    monkeypatch.setattr(library.library, "presets_dir", lambda: presets)
    monkeypatch.setattr(library.library, "patches_dir", lambda: tmp_path / "patches")
    monkeypatch.setenv("FL_MCP_SETTINGS_DIR", str(tmp_path / "user" / "Settings"))

    assert library.fl_find("instrument")["items"] == ["Sytrus"]
    found = library.fl_find("preset")["items"]
    assert sorted(found)[-2:] == ["Pads/Sytrus", "Pads/Warm pad"] and "./Root" in found
    paths = [library.library.resolve_instrument(name) for name in ["Sytrus", *found]]
    assert len(set(paths)) == 5  # each its own file, the second "Pads/Warm pad" by its path


def test_found_samples_come_by_folder(monkeypatch, tmp_path):
    for name in ("Kicks/a.wav", "Kicks/b.wav", "Snares/c.wav"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_bytes(b"x")
    out = library.fl_find("sample", folder=str(tmp_path))
    assert out == {
        "found": 3,
        "folders": {
            (tmp_path / "Kicks").as_posix(): ["a.wav", "b.wav"],
            (tmp_path / "Snares").as_posix(): ["c.wav"],
        },
    }
    folder, names = next(iter(out["folders"].items()))
    assert library._sample(f"{folder}/{names[0]}").is_file()


def test_the_new_channel_is_found_once_it_stays(monkeypatch):
    seen = iter([["Kick"], ["Kick"], ["Kick", ""], ["Kick", "Sytrus"], ["Kick", "Sytrus"]])
    handed = []
    monkeypatch.setattr(library, "command", lambda action: next(seen))
    monkeypatch.setattr(library.app, "hand_over", handed.append)
    monkeypatch.setattr(library.app, "open_dialog", lambda: None)
    monkeypatch.setattr(library.time, "sleep", lambda s: None)
    assert library._add("lead.fst") == 1
    assert handed == ["lead.fst"]


def test_a_load_that_adds_no_channel_fails(monkeypatch):
    monkeypatch.setattr(library, "command", lambda action: ["Kick"])
    monkeypatch.setattr(library.app, "hand_over", lambda path: None)
    monkeypatch.setattr(library.app, "open_dialog", lambda: None)
    monkeypatch.setattr(library, "LOAD_TIMEOUT", 0.01)
    monkeypatch.setattr(library.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError, match="No new channel"):
        library._add("lead.fst")


def test_next_to_a_channel_of_the_same_name_the_selected_one_is_new(monkeypatch):
    names = iter([["Kick", "Bass"]] + [["Kick", "Kick", "Bass"]] * 9)

    def command(action, channel=None):
        return next(names) if action == "channels.names" else {"selected": channel == 0}

    monkeypatch.setattr(library, "command", command)
    monkeypatch.setattr(library.app, "hand_over", lambda preset: None)
    monkeypatch.setattr(library.app, "open_dialog", lambda: None)
    monkeypatch.setattr(library.time, "sleep", lambda s: None)
    assert library._add(None) == 0
