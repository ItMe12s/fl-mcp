"""The short forms of notes, clips and points: they are read back as what they came from."""

import json
import random
import struct

import pytest

from fl_mcp.flp import FlpError, FlpProject, automation, notes, playlist
from fl_mcp.flp import events as ev
from tests.flp.test_flp import NEW_FILES, needs_fl
from tests.flp_builder import project

SILENT = (ev.TYPE_AUDIO, ev.TYPE_AUTOMATION)


def through_json(value):
    return json.loads(json.dumps(value))


def rewrite(found: FlpProject, pattern: int, channel: int) -> None:
    """Write back what rows() makes of the notes and compare the notes read then."""
    before = notes.read(found, pattern, channel)
    shown, shared = through_json(notes.rows(before))
    notes.write(found, pattern, channel, shown, replace=True, shared=shared)
    assert notes.read(found, pattern, channel) == before


def test_four_decimals_keep_every_tick():
    for ppq in range(24, 961):
        for tick in [*range(0, ppq + 1), *range(10**7, 10**7 + 50)]:
            assert round(notes.short(tick / ppq) * ppq) == tick, (ppq, tick)


def test_every_stored_velocity_is_kept():
    for stored in range(129):
        assert round(notes._velocity(round(stored / 128, 4)) * 128) == stored


@pytest.mark.parametrize("ppq", [24, 96, 384, 960])
@pytest.mark.parametrize("varied", [False, True])
def test_generated_notes_round_trip(ppq, varied):
    rng = random.Random(ppq)
    found = project()
    found.ppq = ppq
    made = []
    for _ in range(300):
        note = {
            "midi": rng.randrange(132),
            "time": rng.randrange(ppq * 64) / ppq,
            "duration": rng.randrange(ppq * 4) / ppq,
            "velocity": rng.randrange(129) / 128,
            "release": 0.0,
        }
        if varied and rng.random() < 0.3:
            note |= {
                "pan": rng.randrange(129) / 128,
                "slide": True,
                "color": rng.randrange(16),
                "pitch_cents": rng.randrange(-120, 121) * 10,
                "cutoff": rng.randrange(256) / 255,
            }
        made.append(note)
    notes.write(found, 1, 0, made, replace=True)
    shown, shared = notes.rows(notes.read(found, 1, 0))
    assert shared == {"release": 0.0}
    assert any(isinstance(n, dict) for n in shown) == varied
    rewrite(found, 1, 0)


def test_rows_leave_out_the_default_velocity_and_whole_numbers_their_point():
    found = project()
    notes.write(
        found,
        1,
        0,
        [[60, 0, 1], [62, 1.5, 0.25, 1], {"midi": 64, "time": 2, "duration": 1, "pan": 0}],
        replace=True,
    )
    assert notes.rows(notes.read(found, 1, 0)) == (
        [
            [60, 0, 1],
            [62, 1.5, 0.25, 1],
            {"midi": 64, "time": 2, "duration": 1, "velocity": 0.8, "pan": 0.0},
        ],
        {},
    )


@pytest.mark.parametrize(
    "row", [[60, 0], [60, 0, 1, 1, 1], [60, "0", 1], [60, 0, None], [True, 0, 1], "60", 60]
)
def test_a_malformed_row_is_refused(row):
    with pytest.raises(FlpError, match="note row"):
        notes.write(project(), 1, 0, [row])


def test_delete_takes_midi_and_time_of_a_row_and_ignores_the_rest():
    found = project()
    assert notes.delete(found, 1, 0, [[60, 0, "anything", None, 5]]) == 1
    with pytest.raises(FlpError, match=r"\[midi, time\]"):
        notes.delete(found, 1, 0, [[60]])


@needs_fl
def test_the_notes_of_the_demo_projects_round_trip():
    count = 0
    for path in NEW_FILES:
        found = FlpProject.load(path)
        used = {
            (pattern, int.from_bytes(record[6:8], "little"))
            for pattern, event_id, payload in found.pattern_events()
            if event_id == ev.NOTES
            for record in ev.split(payload, notes.SIZE)
        }
        known = found.channels()
        for pattern, channel in used:
            if channel in known and known[channel]["type"] not in SILENT:
                rewrite(found, pattern, channel)
                count += 1
    assert count


def ungrouped(groups: list[dict]) -> dict:
    """Clip name to everything the grouped form says about it."""
    out = {}
    for group in groups:
        source = {key: value for key, value in group.items() if key != "clips"}
        for name, value in group["clips"].items():
            value = value if isinstance(value, dict) else {"length_beats": value}
            assert name not in out
            out[name] = source | value
    return out


@needs_fl
def test_the_grouped_clips_of_the_demo_projects_lose_nothing():
    count = 0
    for path in NEW_FILES:
        found = FlpProject.load(path)
        for arrangement in found.arrangement_blocks():
            try:
                clips = playlist.read(found, arrangement)
            except FlpError:
                continue
            said = ungrouped(through_json(playlist.grouped(clips)))
            assert len(said) == len(clips)
            for clip in clips:
                back = said[clip["clip"]]
                track, start = clip["clip"].split("#")[0].split("@")
                assert int(track) == clip["track"]
                assert found.ticks(float(start)) == found.ticks(clip["start_beat"])
                assert back["name"] == clip["name"]
                assert back.get("pattern", back.get("channel")) == clip.get(
                    "pattern", clip.get("channel")
                )
                assert back.get("kind", "pattern") == clip["kind"]
                assert found.ticks(back["length_beats"]) == found.ticks(clip["length_beats"])
                assert back.get("mute", False) == clip["mute"]
                assert back.get("offset_beats", 0) == pytest.approx(
                    clip.get("offset_beats", 0), abs=5e-5
                )
                count += 1
    assert count


@needs_fl
def test_the_points_of_the_demo_projects_round_trip():
    count = 0
    for path in NEW_FILES:
        found = FlpProject.load(path)
        for channel, info in found.channels().items():
            if info["type"] != ev.TYPE_AUTOMATION:
                continue
            before = automation.points(found, channel)
            rows = through_json(playlist.point_rows(before))
            try:
                automation.set_points(found, channel, [playlist.as_point(r) for r in rows])
            except FlpError:  # FL's own points that the writer does not take as dicts either
                with pytest.raises(FlpError):
                    automation.set_points(found, channel, before)
                continue
            after = automation.points(found, channel)
            assert len(after) == len(before)
            for old, new in zip(before, after, strict=True):
                assert new["beat"] == pytest.approx(old["beat"], abs=1e-8)
                assert new["value"] == pytest.approx(old["value"], abs=1e-7)
                assert struct.pack("<f", new["tension"]) == struct.pack("<f", old["tension"])
                assert new.get("shape") == old.get("shape")
            count += 1
    assert count


@pytest.mark.parametrize("row", [[0], [0, 1, 0, 0, 0], [0, "1"], "01"])
def test_a_malformed_point_row_is_refused(row):
    with pytest.raises(FlpError, match="point row"):
        playlist.as_point(row)
