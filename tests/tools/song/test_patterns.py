"""Pattern tools against a fake pattern list."""

import patterns
import pytest

from fl_mcp.live.link import command
from fl_mcp.tools.song.patterns import fl_set_pattern


@pytest.fixture
def fl(monkeypatch):
    s = {"current": 1, "used": {1: {"name": "Drums", "color": 0x565148, "length": 16}}}

    def pattern(i):
        return s["used"].get(i, {"name": f"Pattern {i}", "color": 0, "length": 16})

    def setter(key):
        return lambda i, value: s["used"].setdefault(i, pattern(i)).update({key: value})

    def next_empty(_flags):
        s["current"] = next(i for i in range(1, 9) if i not in s["used"])

    def clone(index=None):
        copy = max(s["used"]) + 1
        s["used"][copy] = dict(pattern(index or s["current"]))
        s["current"] = copy

    fakes = {
        "patternNumber": lambda: s["current"],
        "patternMax": lambda: 8,
        "getPatternName": lambda i: pattern(i)["name"],
        "getPatternColor": lambda i: pattern(i)["color"],
        "getPatternLength": lambda i: pattern(i)["length"],
        "isPatternDefault": lambda i: i not in s["used"],
        "setPatternName": setter("name"),
        "setPatternColor": setter("color"),
        "setPatternLength": setter("length"),
        "jumpToPattern": lambda i: s.update(current=i),
        "findFirstNextEmptyPat": next_empty,
        "clonePattern": clone,
    }
    for name, fn in fakes.items():
        monkeypatch.setattr(patterns, name, fn, raising=False)
    return s


def test_lists_used_and_current(fl):
    fl["current"] = 4
    found = command("patterns.list")
    assert [(p["index"], p["current"]) for p in found] == [(1, False), (4, True)]
    assert found[0] == {
        "index": 1,
        "name": "Drums",
        "color": "#565148",
        "length_steps": 16,
        "current": False,
    }


def test_no_number_takes_the_next_empty_pattern(fl):
    info = fl_set_pattern(name="Verse", color="#FF0000", length_steps=32)
    assert info == {"index": 2, "name": "Verse", "color": "#ff0000", "length_steps": 32}


def test_without_select_the_current_pattern_stays(fl):
    assert fl_set_pattern(name="Verse", select=False) == {"index": 2, "name": "Verse"}
    assert fl_set_pattern(5, name="Drop", select=False) == {"index": 5, "name": "Drop"}
    assert fl["current"] == 1
    assert fl_set_pattern(1, name="Drums", select=False)["current"]  # it stays the current one
    assert fl_set_pattern(5) == {"index": 5, "name": "Drop"} and fl["current"] == 5


@pytest.mark.parametrize("index", [0, -1, 9])
def test_numbers_fl_would_invent_patterns_for_are_refused(fl, index):
    with pytest.raises(RuntimeError, match="out of range"):
        fl_set_pattern(index, name="x")
    with pytest.raises(RuntimeError, match="out of range"):
        fl_set_pattern(copy_of=index)
    assert fl["used"].keys() == {1}


def test_a_length_fl_refuses_is_an_error(fl, monkeypatch):
    monkeypatch.setattr(patterns, "setPatternLength", lambda *_: None, raising=False)
    with pytest.raises(RuntimeError, match="16 steps long instead of 32"):
        fl_set_pattern(1, length_steps=32)


@pytest.mark.parametrize("bad", [{"length_steps": 0}, {"pattern": 1, "select": False},
                                 {"pattern": 1, "copy_of": 2}])
def test_arguments(bridge, bad):
    with pytest.raises(ValueError):
        fl_set_pattern(**bad)
    assert not bridge


def test_copy(fl):
    fl["current"] = 3
    info = fl_set_pattern(copy_of=1, name="Fill")
    assert info["index"] == fl["current"] == 2 and info["name"] == "Fill"
    assert fl["used"][1]["name"] == "Drums"


def test_a_clone_that_did_not_happen_is_an_error(fl, monkeypatch):
    monkeypatch.setattr(patterns, "clonePattern", lambda *_: None)
    with pytest.raises(RuntimeError, match="copy"):
        fl_set_pattern(copy_of=1)
