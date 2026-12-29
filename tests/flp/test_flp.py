"""The project file: round trips, channels, patterns, notes and effects."""

import os
import struct
from collections import Counter
from pathlib import Path

import pytest

from fl_mcp.flp import FlpError, FlpProject, automation, channels, mixer, notes, playlist
from fl_mcp.flp import events as ev
from tests.flp_builder import PPQ, build, note, payload, project, reload, text, u16

FL_DATA = Path(os.environ.get("PROGRAMFILES", "")) / "Image-Line" / "FL Studio 2026" / "Data"
REAL_FILES = sorted(FL_DATA.glob("Demo projects/**/*.flp")) + sorted(
    FL_DATA.glob("Templates/**/*.flp")
)


def _is_21(path: Path) -> bool:
    """Read only as far as the version event, which is the first one."""
    with path.open("rb") as file:
        head = file.read(64)
    start = head.find(b"FLdt") + 8
    return head[start] == ev.VERSION and int(head[start + 2 : start + 4]) >= 21


NEW_FILES = [path for path in REAL_FILES if _is_21(path)]
needs_fl = pytest.mark.skipif(not NEW_FILES, reason="FL Studio demo projects are not installed")


@pytest.mark.parametrize("version", ["12.9.0.1", "21.2.0.1", "25.2.0.1", "26.1.4.5589"])
def test_round_trip_is_byte_identical(version):
    data = build(version)
    assert FlpProject(data).to_bytes() == data


@pytest.mark.skipif(not REAL_FILES, reason="FL Studio demo projects are not installed")
def test_every_installed_project_round_trips():
    broken = []
    for path in REAL_FILES:
        data = path.read_bytes()
        found = FlpProject(data)
        if found.to_bytes() != data or len(found.channels()) != found.channel_count:
            broken.append(path.name)
    assert broken == []


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"RIFF1234", "Not an FL"),
        (build()[:-5], "truncated"),
        (build()[:14] + b"XXXX" + build()[18:], "data chunk"),
    ],
)
def test_broken_files_are_refused(data, message):
    with pytest.raises(FlpError, match=message):
        FlpProject(data)


def test_a_file_without_channels_has_no_channel_blocks():
    found = project(names=())
    assert (found.channel_blocks(), found.channels()) == ({}, {})


def test_save_replaces_the_file_and_leaves_no_temp(tmp_path):
    path = tmp_path / "song.flp"
    path.write_bytes(build())
    edited = FlpProject.load(path)
    playlist.add(edited, [{"pattern": 1, "track": 1, "start_beat": 0}])
    edited.save(path)
    assert playlist.read(FlpProject.load(path))[0]["name"] == "Drums"
    assert [p.name for p in tmp_path.iterdir()] == ["song.flp"]


def test_failed_save_keeps_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / "song.flp"
    path.write_bytes(b"old")
    edited = project()

    def fail(*_):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        edited.save(path)
    assert path.read_bytes() == b"old"
    assert [p.name for p in tmp_path.iterdir()] == ["song.flp"]


# References between channels, patterns, clips and links


def _blocks(found: FlpProject) -> dict[int, list]:
    return {i: found.events[s:e] for i, (s, e) in found.channel_blocks().items()}


def _rename_uniquely(found: FlpProject) -> None:
    # From the last block in the file, so inserting does not move the ones still to do
    for index, (start, end) in sorted(found.channel_blocks().items(), key=lambda b: -b[1][0]):
        event = (ev.CHANNEL_NAME, found.encode(f"ch{index}"))
        k = found.find(ev.CHANNEL_NAME, start, end)
        if k is None:
            found.events.insert(start + 1, event)
        else:
            found.events[k] = event


def _references(found: FlpProject) -> dict[str, Counter]:
    """Everything that points at a channel or pattern, with channels by name."""
    names = {i: channel["name"] for i, channel in found.channels().items()}

    def who(index):
        return names.get(index, f"missing {index}")

    out = {kind: Counter() for kind in ("notes", "clips", "links", "layers", "controls")}
    size = playlist.record_size(found)
    pattern = channel = arrangement = None
    for k, (event_id, data) in enumerate(found.events):
        if event_id == ev.PATTERN_NEW:
            pattern = ev.number(data)
        elif event_id == ev.CHANNEL_NEW:
            channel = ev.number(data)
        elif event_id == ev.ARRANGEMENT_NEW:
            arrangement = ev.number(data)
        elif event_id == ev.LAYER_CHILD:
            out["layers"][who(channel), who(ev.number(data))] += 1
        elif event_id == ev.NOTES:
            for r in ev.split(data, 24):
                out["notes"][pattern, who(ev.number(r[6:8])), bytes(r[:6] + r[8:])] += 1
        elif event_id == ev.PLAYLIST:
            for r in ev.split(data, size) if data else []:
                item = ev.number(r[6:8])
                owner = ("pattern", item - 0x5000) if item > 0x5000 else who(item)
                out["clips"][arrangement, owner, bytes(r[:6] + r[8:])] += 1
        elif event_id in (ev.REMOTE_LINK, ev.AUTOMATION_LINK):
            after = found.events[k + 1] if k + 1 < len(found.events) else (None, b"")
            formula = after[1] if after[0] == ev.LINK_FORMULA else None
            for r in ev.split(data, 20):
                source, target = ev.number(r[2:4]), ev.number(r[8:12])
                if event_id == ev.AUTOMATION_LINK:
                    source = who(source)
                if target >> 16 < 0xFFF:
                    target = (who(target >> 16), target & 0xFFFF)
                out["links"][event_id, source, target, formula] += 1
        elif event_id in (ev.PATTERN_CONTROLS, ev.START_CONTROLS):
            for r in ev.split(data, 12):
                owner = ev.number(r[6:8])
                owner = who(owner) if owner < 0xFFF else owner
                scope = pattern if event_id == ev.PATTERN_CONTROLS else None
                out["controls"][scope, owner, bytes(r[:6] + r[8:])] += 1
    return out


def _sounds(found: FlpProject) -> dict[str, list]:
    names = found.channels()
    return {
        names[i]["name"]: [e for e in block if e[0] not in (ev.CHANNEL_NEW, ev.LAYER_CHILD)]
        for i, block in _blocks(found).items()
    }


def _mentions(key: tuple, name: str) -> bool:
    return any(part == name or (isinstance(part, tuple) and name in part) for part in key)


def _most_referenced(found: FlpProject) -> int:
    counts, known = Counter(), found.channels()
    for kind in _references(found).values():
        for key, amount in kind.items():
            for index, channel in known.items():
                if _mentions(key, channel["name"]):
                    counts[index] += amount
    return counts.most_common(1)[0][0] if counts else 0


def check_remove_channel(found: FlpProject, victim: int) -> None:
    name = found.channels()[victim]["name"]
    before, sounds = _references(found), _sounds(found)
    expected_clips = sum(n for key, n in before["clips"].items() if key[1] == name)

    assert channels.remove(found, victim) == expected_clips
    after = reload(found)

    assert list(after.channel_blocks()) == list(range(len(sounds) - 1))
    assert after.channel_count == len(sounds) - 1
    del sounds[name]
    assert _sounds(after) == sounds
    for kind, entries in _references(after).items():
        kept = Counter({k: n for k, n in before[kind].items() if not _mentions(k, name)})
        assert entries == kept, kind


def check_clone_channel(found: FlpProject, source: int) -> None:
    before, sounds = _references(found), _sounds(found)
    made = channels.clone(found, source, "the clone")
    after = reload(found)

    assert after.channel_count == len(sounds) + 1 == made + 1
    original = sounds[after.channels()[source]["name"]]
    found_sounds = _sounds(after)
    assert found_sounds.pop("the clone") == [
        (i, after.encode("the clone") if i == ev.CHANNEL_NAME else data) for i, data in original
    ]
    assert found_sounds == sounds
    now = _references(after)
    for kind in ("notes", "clips", "links", "controls"):
        assert now[kind] == before[kind], kind


def check_clone_arrangement(found: FlpProject) -> None:
    before, events = _references(found), list(found.events)
    names = playlist.arrangements(found)
    source = found.arrangement()
    made = playlist.clone_arrangement(found, source, "Copy", empty=False)
    after = reload(found)

    assert playlist.arrangements(after) == {**names, made: "Copy"}
    start, end = after.arrangement_blocks()[made]
    end = after.find(ev.CURRENT_ARRANGEMENT, start, end) or end
    assert after.events[:start] + after.events[end:] == events
    clips = _references(after)["clips"]
    copied = Counter({(a, *rest): n for (a, *rest), n in clips.items() if a == made})
    assert copied == Counter(
        {(made, *rest): n for (a, *rest), n in before["clips"].items() if a == source}
    )


def check_remove_pattern(found: FlpProject, pattern: int) -> None:
    before, sounds, names = _references(found), _sounds(found), found.patterns()
    channels.remove_pattern(found, pattern)
    after = reload(found)

    del names[pattern]
    assert after.patterns() == names
    assert _sounds(after) == sounds
    now = _references(after)
    assert now["notes"] == Counter({k: n for k, n in before["notes"].items() if k[0] != pattern})
    assert now["clips"] == Counter(
        {k: n for k, n in before["clips"].items() if k[1] != ("pattern", pattern)}
    )
    assert now["links"] == before["links"]
    assert now["controls"] == Counter(
        {k: n for k, n in before["controls"].items() if k[0] != pattern}
    )


@needs_fl
@pytest.mark.parametrize("path", NEW_FILES, ids=lambda p: p.stem)
def test_edits_of_a_real_project_keep_every_reference(path):
    data = path.read_bytes()

    def fresh():
        found = FlpProject(data)
        _rename_uniquely(found)
        return found

    base = fresh()
    if base.channel_count > 1:
        for victim in {0, _most_referenced(base)}:
            check_remove_channel(fresh(), victim)
    check_clone_channel(fresh(), base.channel_count - 1)
    check_clone_arrangement(fresh())
    if base.patterns():
        check_remove_pattern(fresh(), min(base.patterns()))


def linked_project() -> FlpProject:
    """Channels Kick, Lead, Layer (holding Kick and Lead) and an automation clip on Lead."""
    found = project(names=("Kick", "Lead", "Layer"))
    start, end = found.channel_block(2)
    found.events[found.find(ev.CHANNEL_TYPE, start, end)] = (ev.CHANNEL_TYPE, bytes([3]))
    found.events[start + 1 : start + 1] = [(ev.LAYER_CHILD, u16(0)), (ev.LAYER_CHILD, u16(1))]
    notes.write(found, 1, 1, [{"midi": 64, "time": 1, "duration": 1}])
    notes.write(found, 2, 0, [{"midi": 65, "time": 0, "duration": 1}])
    made = automation.create(found, 1 << 16, [{"beat": 0, "value": 0}], "Lead volume")
    playlist.add(
        found,
        [
            {"pattern": 1, "track": 1, "start_beat": 0},
            {"pattern": 2, "track": 2, "start_beat": 0},
            {"channel": made, "track": 3, "start_beat": 0},
        ],
    )
    controls = struct.pack("<III", 0, (1 << 16) + 1, 5) + struct.pack("<III", 0, 5, 7)
    found.events.insert(found.find(ev.NOTES), (ev.PATTERN_CONTROLS, controls))
    k = found.find(ev.AUTOMATION_LINK)
    found.events.insert(k + 1, (ev.LINK_FORMULA, text("x")))
    return found


@pytest.mark.parametrize("victim", [0, 1, 2, 3])
def test_remove_channel_renumbers_every_reference(victim):
    check_remove_channel(linked_project(), victim)


def test_remove_channel_drops_the_formula_of_a_dropped_link():
    found = linked_project()
    channels.remove(found, 1)
    assert found.find(ev.LINK_FORMULA) is None
    assert found.find(ev.AUTOMATION_LINK) is None


def test_last_channel_cannot_be_removed():
    found = project()
    with pytest.raises(FlpError, match="at least one"):
        channels.remove(found, 0)
    assert found.to_bytes() == build()


def test_channel_of_a_later_fl_without_clips_can_be_removed():
    found = project(version="27.0.0.1", names=("Kick", "Lead"))
    channels.remove(found, 1)
    assert found.channel_count == 1


def test_clone_and_copy_of_an_arrangement_keep_references():
    check_clone_channel(linked_project(), 2)
    check_clone_arrangement(linked_project())
    check_remove_pattern(linked_project(), 1)
    with pytest.raises(FlpError, match="does not exist"):
        channels.remove_pattern(linked_project(), 9)


def test_empty_copy_of_an_arrangement_has_no_clips():
    found = linked_project()
    made = playlist.clone_arrangement(found, 0, "Empty", empty=True)
    assert playlist.read(found, made) == []
    assert len(playlist.read(found, 0)) == 3
    playlist.select_arrangement(found, made)
    assert found.arrangement() == made
    playlist.rename_arrangement(found, made, "Drop")
    assert playlist.arrangements(reload(found)) == {0: "Arrangement", made: "Drop"}


# Notes


def test_note_bytes_match_what_fl_writes():
    found = project()
    notes.write(found, 1, 0, [{"midi": 60, "time": 0, "duration": 1, "velocity": 100 / 128}], True)
    # position, 0x4000, channel, length, key, group, then FL's default property bytes
    assert payload(found, ev.NOTES) == bytes.fromhex(
        "0000000000400000600000003c0000007800400040648080"
    )


def test_every_note_property_round_trips():
    wanted = {
        "midi": 131,
        "time": 0.5,
        "duration": 0.25,
        "velocity": 1.0,
        "pan": 0.25,
        "release": 0.75,
        "cutoff": 1.0,
        "resonance": 0.0,
        "pitch_cents": -1200,
        "color": 15,
        "slide": True,
        "group": 2,
        "byte_17": 3,
    }
    found = project()
    notes.write(found, 2, 0, [wanted])
    assert notes.read(reload(found), 2, 0) == [wanted]


def test_new_patterns_are_stored_in_order_of_number_before_the_channels():
    found = project()
    for number in (5, 3, 999, 2):
        notes.write(found, number, 0, [{"midi": 60, "duration": 1}])
    ids = [event_id for event_id, _ in found.events]
    before = found.events[: ids.index(ev.CHANNEL_NEW)]
    with_notes = []
    for event_id, data in before:
        if event_id == ev.PATTERN_NEW:
            current = ev.number(data)
        elif event_id == ev.NOTES:
            with_notes.append(current)
    assert with_notes == [1, 2, 3, 5, 999]
    assert ids.count(ev.NOTES) == 5
    assert list(reload(found).patterns()) == [1, 2, 3, 5, 999]
    assert found.patterns()[1] == "Drums"


def test_new_pattern_goes_before_the_links_and_after_controls():
    found = linked_project()
    notes.write(found, 7, 0, [{"midi": 60, "duration": 1}])
    ids = [event_id for event_id, _ in found.events]
    assert ids.index(ev.AUTOMATION_LINK) > max(k for k, i in enumerate(ids) if i == ev.NOTES)
    assert ids[ids.index(ev.PATTERN_CONTROLS) - 1] == ev.PATTERN_NEW


def test_replace_and_delete_leave_other_channels_alone():
    found = linked_project()
    kick = notes.read(found, 1, 0)
    notes.write(found, 1, 1, [{"midi": 70, "time": 2, "duration": 1}], replace=True)
    assert [n["midi"] for n in notes.read(found, 1, 1)] == [70]
    doomed = [{"midi": 70, "time": 2}, {"midi": 60, "time": 0}]
    assert notes.delete(found, 1, 1, doomed) == 1
    assert notes.read(found, 1, 1) == []
    assert notes.read(reload(found), 1, 0) == kick
    records = ev.split(payload(found, ev.NOTES), 24)
    assert [ev.number(r[:4]) for r in records] == [0, 400]


@pytest.mark.parametrize(
    ("pattern", "channel", "bad"),
    [
        (0, 0, {}),
        (1000, 0, {}),
        (1, 9, {}),
        (1, 0, {"midi": 132}),
        (1, 0, {"midi": 60.0}),
        (1, 0, {"duration": -1}),
        (1, 0, {"time": float("nan")}),
        (1, 0, {"velocity": 100}),
        (1, 0, {"pitch_cents": 1300}),
        (1, 0, {"color": 256}),
    ],
)
def test_bad_notes_change_nothing(pattern, channel, bad):
    found = project()
    with pytest.raises(FlpError):
        good = {"midi": 60, "duration": 1}
        notes.write(found, pattern, channel, [good, good | bad], replace=True)
    assert found.to_bytes() == build()


def test_audio_and_automation_channels_play_no_notes():
    found = linked_project()
    with pytest.raises(FlpError, match="plays no notes"):
        notes.write(found, 1, 3, [{"midi": 60, "duration": 1}])


def test_pattern_length_is_the_set_one_or_the_last_note_in_whole_bars():
    found = project()
    assert notes.pattern_beats(found, 1) == 8  # the step at tick 400 is past the first bar
    found.events.insert(9, (ev.PATTERN_LENGTH, struct.pack("<I", 6 * PPQ)))
    assert notes.pattern_beats(found, 1) == 6


@needs_fl
def test_rewriting_real_notes_keeps_the_records():
    """Reading and writing back must not lose properties. Byte 17 is known to be lost."""
    path = next(p for p in NEW_FILES if p.stat().st_size < 200_000)
    found = FlpProject.load(path)
    pattern, channel = next(
        (p, c)
        for p in found.patterns()
        for c, info in found.channels().items()
        if info["type"] not in (4, 5) and notes.read(found, p, c)
    )
    before = sorted(bytes(r[:17] + r[18:]) for r in notes._records(found, pattern))
    notes.write(found, pattern, channel, notes.read(found, pattern, channel), replace=True)
    assert sorted(bytes(r[:17] + r[18:]) for r in notes._records(found, pattern)) == before


def test_rewriting_a_note_keeps_byte_17():
    found = project()
    record = bytearray(note(0, 48))
    record[17] = 12
    found.events[found.find(ev.NOTES)] = (ev.NOTES, bytes(record))
    notes.write(found, 1, 0, notes.read(found, 1, 0), replace=True)
    assert payload(found, ev.NOTES)[17] == 12


def marked_pattern() -> FlpProject:
    """Pattern 1 with a time marker and a set length behind it, as in FL's demo songs."""
    found = project()
    at = found.find(ev.PATTERN_NAME) + 1
    found.events[at:at] = [
        (148, bytes(4)),
        (33, b"\x04"),
        (34, b"\x04"),
        (205, text("4/4")),
        (ev.PATTERN_LENGTH, struct.pack("<I", 6 * PPQ)),
    ]
    return found


def test_set_length_counts_behind_a_time_marker():
    assert notes.pattern_beats(marked_pattern(), 1) == 6


def test_removing_a_pattern_takes_its_time_markers():
    found = marked_pattern()
    channels.remove_pattern(found, 1)
    assert found.find(148) is None


# Sounds


def test_take_sound_keeps_name_color_routing_levels_and_notes():
    found = project(names=("Lead", "Other", "Loaded"))
    values = {128: b"RGB\0", ev.CHANNEL_TARGET: u16(7), ev.CHANNEL_GROUP: struct.pack("<I", 2)}
    start, end = found.channel_block(0)
    found.events[start:end] = [(i, values.get(i, data)) for i, data in found.events[start:end]]
    levels = found.find(ev.CHANNEL_LEVELS, start, end)
    mine = bytes(range(12)) + found.events[levels][1][12:]
    found.events[levels] = (ev.CHANNEL_LEVELS, mine)
    start, end = found.channel_block(2)
    k = found.find(ev.PLUGIN_STATE, start, end)
    found.events.insert(end if k is None else k, (ev.PLUGIN_STATE, b"new synth"))
    their = found.find(ev.CHANNEL_LEVELS, start, found.channel_block(2)[1])
    theirs = found.events[their][1]
    found.events[their] = (ev.CHANNEL_LEVELS, b"\xee" * 12 + theirs[12:-4] + b"\x01\0\0\0")
    kept_notes = notes.read(found, 1, 0)

    channels.take_sound(found, 0, 2)
    found = reload(found)

    block = dict(_blocks(found)[0])
    assert [c["name"] for c in found.channels().values()] == ["Lead", "Other"]
    assert block[128] == b"RGB\0"
    assert (ev.number(block[ev.CHANNEL_TARGET]), ev.number(block[ev.CHANNEL_GROUP])) == (7, 2)
    assert block[ev.PLUGIN_STATE] == b"new synth"
    assert block[ev.CHANNEL_LEVELS][:12] == bytes(range(12))
    # behind pan, volume and pitch the filter and the rest come from the new sound
    assert block[ev.CHANNEL_LEVELS][12:] == theirs[12:-4] + b"\x01\0\0\0"
    assert notes.read(found, 1, 0) == kept_notes


def test_take_sound_refuses_an_automation_clip():
    found = linked_project()
    with pytest.raises(FlpError):
        channels.take_sound(found, 3, 0)


def test_set_sample_only_on_samplers_and_audio_clips():
    found = linked_project()
    channels.set_sample(found, 0, "C:/a.wav")
    channels.set_sample(found, 0, "C:/b.wav")
    assert reload(found).channels()[0]["sample"] == "C:/b.wav"
    assert [i for i, _ in _blocks(found)[0]].count(ev.SAMPLE_PATH) == 1
    for channel in (2, 3, 9):
        with pytest.raises(FlpError):
            channels.set_sample(found, channel, "C:/c.wav")


def test_audio_clip_channel_is_created_once():
    found = project()
    made = channels.audio_clip(found, r"C:\s\Loop.wav")
    assert channels.audio_clip(found, r"c:\S\loop.WAV") == made == 1
    assert reload(found).channels()[1] | {"mixer_track": 0} == {
        "type": ev.TYPE_AUDIO,
        "name": "Loop",
        "sample": r"C:\s\Loop.wav",
        "mixer_track": 0,
        "enabled": True,
    }


def test_sampler_preset_is_one_channel_with_the_sample():
    data = channels.sampler_preset(r"C:\s\kick.wav", "Kick")
    assert struct.unpack_from("<IHHH", data, 4) == (6, 0x20, 1, 96)
    preset = FlpProject(data)
    assert [event_id for event_id, _ in preset.events] == [199, 28, 64, 21, 0, 20, 196, 203]
    found = preset.channels()[0]
    assert (found["name"], found["sample"]) == ("Kick", r"C:\s\kick.wav")


# Effects


def slots(found: FlpProject) -> dict:
    """{(track, slot): effect name}, and the events in front of each track's first slot."""
    out, track, slot, block = {}, -1, 0, []
    for event_id, data in found.events:
        if event_id == ev.MIXER_TRACK:
            track, block = track + 1, []
        elif event_id == ev.MIXER_SLOT:
            ids = dict(block)
            if ev.PLUGIN_ID in ids:
                slot = ev.number(data)
                out[track, slot] = found.decode(ids[ev.PLUGIN_ID])
                assert struct.unpack_from("<II", ids[ev.PLUGIN_WRAPPER]) == (track, slot)
            block = []
        elif track >= 0:
            block.append((event_id, data))
    return out


@pytest.mark.parametrize("track_event", [False, True])
def test_moving_and_copying_effects(track_event):
    effects = {(1, 0): "Reverb", (1, 3): "Delay"}
    found = project(effects=effects, track_event=track_event)

    mixer.copy_effect(found, (1, 0), (2, 0), move=False)
    assert slots(found) == effects | {(2, 0): "Reverb"}
    mixer.copy_effect(found, (1, 3), (0, 9), move=True)
    assert slots(found) == {(1, 0): "Reverb", (2, 0): "Reverb", (0, 9): "Delay"}
    mixer.remove_effect(found, 1, 0)
    assert slots(reload(found)) == {(2, 0): "Reverb", (0, 9): "Delay"}
    assert [i for i, _ in found.events].count(53) == (3 if track_event else 0)


@pytest.mark.parametrize("track_event", [False, True])
def test_bad_effect_requests_change_nothing(track_event):
    options = {"effects": {(1, 0): "Reverb", (2, 0): "Delay"}, "track_event": track_event}
    found = project(**options)
    for source, target in (((1, 0), (2, 0)), ((0, 0), (0, 1)), ((1, 0), (9, 0)), ((1, 0), (2, 10))):
        with pytest.raises(FlpError):
            mixer.copy_effect(found, source, target, move=True)
    with pytest.raises(FlpError, match="empty"):
        mixer.remove_effect(found, 0, 0)
    assert found.to_bytes() == build(**options)


def test_an_effect_keeps_its_knobs_and_automation_when_moved():
    def setting(control, track, slot, value):
        return mixer.SETTING.pack(0, control, mixer._address(track, slot), value)

    def links(found):
        return [
            struct.unpack_from("<I", d, 8)[0] for i, d in found.events if i == ev.AUTOMATION_LINK
        ]

    found = project(effects={(1, 0): "Reverb"})
    volume = setting(0x1FC0, 1, 0, 9000)
    found.events.append(
        (
            ev.MIXER_SETTINGS,
            b"".join(
                [
                    setting(0x1F00, 1, 0, 0),
                    setting(0x1F01, 1, 0, 5120),
                    volume,
                    setting(0x1F01, 2, 3, 12800),
                ]
            ),
        )
    )
    targets = [0x70400000 | low for low in (0x8005, 0x1F01, 0x1FC0)]
    for target in targets:  # a parameter, the Mix knob, and the track's volume
        automation.create(found, target, [{"beat": 0, "value": 0}], "x")

    mixer.copy_effect(found, (1, 0), (2, 3), move=False)
    assert links(found) == targets[::-1] or links(found) == targets
    mixer.remove_effect(found, 2, 3)
    mixer.copy_effect(found, (1, 0), (2, 3), move=True)
    found = reload(found)
    data = payload(found, ev.MIXER_SETTINGS)
    settings = {
        mixer.SETTING.unpack(r)[1:3]: mixer.SETTING.unpack(r)[3] for r in ev.split(data, 12)
    }
    old, new = mixer._address(1, 0), mixer._address(2, 3)
    assert settings == {
        (0x1F00, new): 0,
        (0x1F01, new): 5120,
        (0x1FC0, old): 9000,
        (0x1F00, old): 1,
        (0x1F01, old): 12800,
    }
    assert set(links(found)) == {new << 16 | 0x8005, new << 16 | 0x1F01, targets[2]}

    mixer.remove_effect(found, 2, 3)
    assert links(found) == [targets[2]]


def test_added_tracks_are_empty_and_come_before_the_hidden_one():
    found = project(tracks=4, effects={(2, 0): "Reverb", (3, 1): "Delay"}, routes={2: [1], 3: []})
    before = found.copy()
    assert mixer.add_tracks(found, 2) == [3, 4]
    found = reload(found)
    assert found.value(ev.TRACK_COUNT) == 6
    for track, was in ((2, 2), (5, 3)):
        assert [i for i, _ in mixer._effect(found, track, was - 2)] == [
            i for i, _ in mixer._effect(before, was, was - 2)
        ]
    assert mixer._routed_to(found, 0) == [0, 1, 3, 4]
    for slot in range(10):
        assert len(set(mixer._slot(found, 4, slot))) == 1


@pytest.mark.parametrize(
    ("options", "count", "message"),
    [({}, 1, "all its tracks"), ({"tracks": 4, "routes": {}}, 499, "at most 500")],
)
def test_tracks_that_cannot_be_added(options, count, message):
    with pytest.raises(FlpError, match=message):
        mixer.add_tracks(project(**options), count)


def test_sidechain_is_the_place_among_the_tracks_routed_there():
    routes = {1: [5], 3: [0, 5], 4: [5]}
    found = project(tracks=7, effects={(5, 0): "Fruity Limiter"}, routes=routes)
    before = found.to_bytes()
    assert mixer.sidechain(found, 5, 0) == 0
    mixer.set_sidechain(found, 5, 0, 4)
    assert payload(reload(found), ev.PLUGIN_STATE) == bytes(164) + b"\3" + bytes(4)
    assert mixer.sidechain(found, 5, 0) == 4
    with pytest.raises(FlpError, match="not routed"):
        mixer.set_sidechain(found, 5, 0, 2)
    mixer.set_sidechain(found, 5, 0, 0)
    assert found.to_bytes() == before


@pytest.mark.parametrize(("target", "driver"), [(4, 2), (5, 0)])
def test_a_moved_limiter_keeps_its_sidechain_where_the_source_is_routed(target, driver):
    routes = {1: [4, 5], 2: [3, 4]}
    found = project(tracks=7, effects={(3, 0): "Fruity Limiter"}, routes=routes)
    mixer.set_sidechain(found, 3, 0, 2)
    mixer.copy_effect(found, (3, 0), (target, 1), move=True)
    assert mixer.sidechain(reload(found), target, 1) == driver


def test_only_a_known_limiter_takes_a_sidechain():
    found = project(effects={(1, 0): "Reverb", (2, 0): "Fruity Limiter"})
    k = [k for k, (i, _) in enumerate(found.events) if i == ev.PLUGIN_STATE][-1]
    found.events[k] = (ev.PLUGIN_STATE, bytes(170))
    for track, slot in ((1, 0), (1, 1), (2, 0)):
        with pytest.raises(FlpError, match="no Fruity Limiter"):
            mixer.set_sidechain(found, track, slot, 0)


def test_a_misspelled_note_field_is_refused():
    with pytest.raises(FlpError, match="start"):
        notes.write(project(), 1, 0, [{"midi": 60, "start": 8, "duration": 1}])
