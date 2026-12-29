"""Running several tools in one call."""

import contextlib
from types import SimpleNamespace

import pytest

from fl_mcp import core, server  # noqa: F401 - registers every tool
from fl_mcp.live import project
from fl_mcp.tools.session.batch import fl_batch


@pytest.fixture(autouse=True)
def tools(monkeypatch):
    def fl_double(number: int, times: int = 2) -> dict:
        if number < 0:
            raise ValueError("too low")
        return {"result": number * times}

    monkeypatch.setitem(core.functions, "fl_double", fl_double)
    edits = SimpleNamespace(project=None)
    monkeypatch.setattr(project, "one_reload", lambda: contextlib.nullcontext(edits))
    return edits


def double(**arguments) -> dict:
    return {"tool": "fl_double", "arguments": arguments}


def test_runs_all_in_order():
    assert fl_batch([double(number=1), double(number=2, times=3)]) == {
        "results": [{"result": 2}, {"result": 6}]
    }


@pytest.mark.parametrize(
    ("arguments", "error"),
    [
        ({"number": -1}, "too low"),
        ({"numbr": 1}, "numbr"),
        ({"number": "x"}, "integer"),
    ],
)
def test_stops_at_the_first_failure_and_keeps_what_is_done(arguments, error):
    out = fl_batch([double(number=1), double(**arguments), double(number=3)])
    assert out["results"] == [{"result": 2}]
    assert (out["failed"]["call"], out["failed"]["tool"]) == (1, "fl_double")
    assert error in out["failed"]["error"]


@pytest.mark.parametrize("name", ["fl_delete", "fl_close", "fl_click", "fl_look", "fl_batch"])
def test_some_tools_need_their_own_call_and_nothing_runs(name, monkeypatch):
    monkeypatch.setitem(core.functions, "fl_double", lambda **_: pytest.fail("ran"))
    with pytest.raises(ValueError, match=f"{name} must be called on its own"):
        fl_batch([double(number=1), {"tool": name}])


def test_unknown_tools_and_empty_batches_are_refused():
    with pytest.raises(ValueError, match="no tool 'fl_nothing'"):
        fl_batch([{"tool": "fl_nothing"}])
    with pytest.raises(ValueError, match="1 to 50"):
        fl_batch([])


def test_edits_fl_did_not_load_are_named(tools, monkeypatch):
    @contextlib.contextmanager
    def lost():
        yield tools
        raise RuntimeError("is restored")

    def fl_edit(waits: bool) -> dict:
        tools.project = "edited" if waits else None
        return {}

    monkeypatch.setattr(project, "one_reload", lost)
    monkeypatch.setitem(core.functions, "fl_edit", fl_edit)
    out = fl_batch([{"tool": "fl_edit", "arguments": {"waits": w}} for w in (True, False, True)])
    assert out == {"results": [{}, {}, {}], "failed": {"lost_calls": [2], "error": "is restored"}}
