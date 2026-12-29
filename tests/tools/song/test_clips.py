"""The clip tools: clips under what they play, parts of the playlist, points as rows."""

import asyncio

import pytest
from fastmcp import Client

from fl_mcp import server
from fl_mcp.flp import FlpProject
from fl_mcp.tools.song import clips
from tests.flp_builder import build
from tests.tools.test_file_tools import Memory


@pytest.fixture
def song(monkeypatch):
    memory = Memory(build(names=("Kick", "Lead")))
    monkeypatch.setattr(clips, "edit_open_project", memory.edit)
    monkeypatch.setattr(clips, "read_open_project", memory.read)
    return memory


def test_clips_are_listed_under_what_they_play(song):
    spec = {"pattern": 1, "track": 2, "start_beat": 0, "length_beats": 4}
    clips.fl_add_clips(
        [
            spec,
            spec,
            {**spec, "start_beat": 8, "offset_beats": 2, "length_beats": 2},
            {**spec, "track": 3, "start_beat": 16.5, "mute": True},
        ]
    )
    assert clips.fl_get_clips() == {
        "arrangement": 0,
        "clips": [
            {
                "pattern": 1,
                "name": "Drums",
                "clips": {
                    "2@0": 4,
                    "2@0#2": 4,
                    "2@8": {"length_beats": 2, "offset_beats": 2},
                    "3@16.5": {"length_beats": 4, "mute": True},
                },
            }
        ],
        "patterns": [{"pattern": 1, "name": "Drums", "length_beats": 8}],
    }


def test_a_track_or_range_gives_only_those_clips(song):
    spec = {"pattern": 1, "length_beats": 4}
    clips.fl_add_clips(
        [{**spec, "track": track, "start_beat": start} for track in (1, 2) for start in (0, 4, 8)]
    )

    def names(**ask):
        out = clips.fl_get_clips(**ask)
        assert set(out) == {"arrangement", "clips"}
        return [name for group in out["clips"] for name in group["clips"]]

    assert names(track=2) == ["2@0", "2@4", "2@8"]
    assert names(from_beat=4, to_beat=8) == ["1@4", "2@4"]
    assert names(track=1, from_beat=11) == ["1@8"]
    assert names(to_beat=0) == []


def test_arrangements_are_listed_only_when_there_are_several(song):
    assert "arrangements" not in clips.fl_get_clips()
    clips.fl_set_arrangement(name="Drop", copy=True)
    assert clips.fl_get_clips()["arrangements"] == {0: "Arrangement", 1: "Drop"}


def test_points_are_rows_both_ways(song):
    clips.fl_add_automation(
        "volume", [[0, 0.25], {"beat": 2, "value": 0.5, "tension": 0.3}, [4, 1, 0, 2]], 3, channel=0
    )
    [found] = clips.fl_get_automation()["automation"]
    assert found["points"] == [[0, 0.25], [2, 0.5, 0.3], [4, 1, 0, 2]]
    assert clips.fl_set_automation(2, found["points"]) == {"channel": 2, "points": 3}
    assert clips.fl_get_automation(2)["automation"][0]["points"] == found["points"]
    # A point at beat 0 and a second one are added
    assert clips.fl_set_automation(2, [[1, 0.5]]) == {"channel": 2, "points": 2}


def test_rows_pass_the_server_and_a_bad_one_is_refused(song):
    async def call(points):
        async with Client(server.mcp) as client:
            return await client.call_tool(
                "fl_add_automation",
                {"control": "tempo", "points": points, "track": 1},
                raise_on_error=False,
            )

    assert not asyncio.run(call([[0, 0.5], [4, 1]])).is_error
    bad = asyncio.run(call([[0]]))
    assert bad.is_error and "point row" in bad.content[0].text
    assert song.saved == 1


def test_a_long_playlist_comes_in_parts_that_skip_nothing(monkeypatch):
    found = [
        {
            "clip": f"1@{n}",
            "track": 1,
            "start_beat": n // 2,
            "length_beats": 1,
            "mute": False,
            "kind": "pattern",
            "pattern": 1,
            "name": "Arp",
        }
        for n in reversed(range(12))
    ]
    monkeypatch.setattr(clips, "MOST_CLIPS", 5)
    monkeypatch.setattr(clips.playlist, "read", lambda *_: found)
    monkeypatch.setattr(clips, "read_open_project", lambda: FlpProject(build()))
    first = clips.fl_get_clips()
    assert (first["clips_total"], first["continue_from_beat"]) == (12, 2)
    seen, at = set(), 0
    while at is not None:
        part = clips.fl_get_clips(from_beat=at)
        seen |= set(part["clips"][0]["clips"])
        at = part.get("continue_from_beat")
    assert len(seen) == 12


def test_a_clip_is_edited_once_per_call(song):
    clips.fl_add_clips([{"pattern": 1, "track": 1, "start_beat": 0}])
    with pytest.raises(ValueError, match="each clip once"):
        clips.fl_edit_clips([{"clip": "1@0", "mute": True}, {"clip": "1@0", "track": 2}])
