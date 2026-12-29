"""The note tools: rows, shared properties, ranges and the 500 limit."""

import pytest

from fl_mcp.tools.song import notes
from tests.flp_builder import build
from tests.tools.test_file_tools import Memory


@pytest.fixture
def song(monkeypatch):
    memory = Memory(build(names=("Kick", "Lead")))
    monkeypatch.setattr(notes, "edit_open_project", memory.edit)
    monkeypatch.setattr(notes, "read_open_project", memory.read)
    return memory


def test_rows_and_dicts_are_written_mixed_and_read_back(song):
    notes.fl_write_notes(1, [[60, 0, 1], {"midi": 64, "time": 1, "duration": 1, "slide": True}],
                         all={"release": 0})
    out = notes.fl_get_notes(1)
    assert out["all"] == {"release": 0.0}
    assert out["notes"] == [
        [60, 0, 1],
        {"midi": 64, "time": 1, "duration": 1, "velocity": 0.8, "slide": True},
    ]
    assert "notes_total" not in out and "continue_from_beat" not in out
    notes.fl_write_notes(1, out["notes"], replace=True, all=out["all"])
    assert notes.fl_get_notes(1) == out
    assert notes.fl_delete_notes(1, out["notes"])["notes_now"] == 0


def test_a_part_of_the_notes_says_how_many_there_are(song):
    notes.fl_write_notes(1, [[60, beat, 1] for beat in range(8)])
    out = notes.fl_get_notes(1, from_beat=2, to_beat=4)
    assert out["notes"] == [[60, 2, 1], [60, 3, 1]]
    assert out["notes_total"] == 8 and "continue_from_beat" not in out


def test_more_than_500_notes_are_read_in_parts(song):
    # Three notes per beat, so the 500th is not the last of its beat
    notes.fl_write_notes(1, [[60 + n % 3, n // 3, 1] for n in range(1200)])
    seen, start = [], None
    while True:
        out = notes.fl_get_notes(1, from_beat=start)
        assert len(out["notes"]) <= 500 and out["notes_total"] == 1200
        seen += out["notes"]
        if "continue_from_beat" not in out:
            break
        start = out["continue_from_beat"]
    assert len(seen) == 1200 == len({(row[0], row[1]) for row in seen})


def test_more_than_500_notes_on_one_beat_come_together(song):
    notes.fl_write_notes(1, [[60, 0, 1]] * 600 + [[60, 1, 1]])
    out = notes.fl_get_notes(1)
    assert (len(out["notes"]), out["continue_from_beat"]) == (600, 1)


def test_a_bad_row_saves_nothing(song):
    for call in (lambda: notes.fl_write_notes(1, [[60, 0]]),
                 lambda: notes.fl_delete_notes(1, [[60]]),
                 lambda: notes.fl_write_notes(1, [[60.5, 0, 1]])):
        with pytest.raises(ValueError):
            call()
    assert song.saved == 0
