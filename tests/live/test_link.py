"""The command files and MIDI trigger, with a fake port and a temporary settings folder."""

import json
import threading
import time

import pytest

from fl_mcp.live import link

EXCHANGE = link._exchange  # the real one: conftest replaces it for every test


@pytest.fixture
def fl(monkeypatch, tmp_path):
    """`answer(request)` writes what FL would; returns the folder and the notes sent."""
    monkeypatch.setenv("FL_MCP_SETTINGS_DIR", str(tmp_path))
    monkeypatch.setattr(link, "_exchange", EXCHANGE)
    folder = tmp_path / "Hardware" / "FLStudioMCP"
    response = folder / "mcp_response.json"

    class Fake:
        sent = []
        answer = None

        def send(self, message):
            self.sent.append((message.type, message.note))
            request = json.loads((folder / "mcp_command.json").read_text(encoding="utf-8"))
            if self.answer:
                self.answer(request, response)

    fake = Fake()
    fake.folder, fake.response = folder, response
    monkeypatch.setattr(link, "_open_port", lambda: fake)
    return fake


def reply(**fields):
    def answer(request, path):
        path.write_text(json.dumps({"id": request["id"], **fields}), encoding="utf-8")

    return answer


def later(text: str, path, delay: float = 0.05) -> None:
    def write():
        time.sleep(delay)
        path.write_text(text, encoding="utf-8")

    threading.Thread(target=write, daemon=True).start()


def test_command_sends_parameters_and_returns_the_result(fl):
    seen = []

    def answer(request, path):
        seen.append(request)
        reply(result=[1])(request, path)

    fl.answer = answer
    assert link.command("a.b", one=1, gone=None) == [1]
    assert (seen[0]["action"], seen[0]["params"]) == ("a.b", {"one": 1})
    assert fl.sent == [("note_on", link.TRIGGER_NOTE)]
    assert not fl.response.exists()


def test_an_error_of_fl_is_raised_with_the_action(fl):
    fl.answer = reply(error="no such channel")
    with pytest.raises(RuntimeError, match="a.b: no such channel"):
        link.command("a.b")


def test_silence_is_an_error(fl):
    with pytest.raises(RuntimeError, match="did not answer"):
        link.command("a.b", timeout=0.05)


def test_an_old_answer_file_is_not_taken(fl):
    fl.folder.mkdir(parents=True)
    fl.response.write_text('{"id": "old", "result": 1}', encoding="utf-8")
    with pytest.raises(RuntimeError, match="did not answer"):
        link.command("a.b", timeout=0.05)


def test_a_late_answer_with_another_id_is_ignored(fl):
    def answer(request, path):
        path.write_text('{"id": "old", "result": 1}', encoding="utf-8")
        later(json.dumps({"id": request["id"], "result": 2}), path)

    fl.answer = answer
    assert link.command("a.b") == 2


@pytest.mark.parametrize("cut", [10, -3])
def test_a_half_written_answer_is_read_again(fl, cut):
    def answer(request, path):
        full = json.dumps({"id": request["id"], "result": "Бас"}, ensure_ascii=False)
        path.write_bytes(full.encode()[:cut])  # -3 cuts inside a two byte character
        later(full, path)

    fl.answer = answer
    assert link.command("a.b") == "Бас"


@pytest.mark.parametrize(
    ("ports", "wanted", "chosen"),
    [
        (["Microsoft GS Wavetable Synth 0", "loopMIDI Port 1"], None, "loopMIDI Port 1"),
        (["loopMIDI Port 1", "My Cable 2"], "My Cable", "My Cable 2"),
        (["Microsoft GS Wavetable Synth 0"], None, None),
        (["loopMIDI Port 1"], "My Cable", None),
    ],
)
def test_never_falls_back_to_an_unrelated_port(monkeypatch, ports, wanted, chosen):
    if wanted:
        monkeypatch.setenv("FL_MCP_MIDI_PORT", wanted)
    else:
        monkeypatch.delenv("FL_MCP_MIDI_PORT", raising=False)
    if chosen:
        assert link._choose_port(ports) == chosen
    else:
        with pytest.raises(RuntimeError, match="FL_MCP_MIDI_PORT"):
            link._choose_port(ports)


@pytest.fixture
def registry(monkeypatch, tmp_path):
    values = {}
    monkeypatch.delenv("FL_MCP_SETTINGS_DIR", raising=False)
    monkeypatch.setattr(link, "_registry", lambda key, value: values.get(value, ""))
    return values


def settings(root):
    path = root / "FL Studio" / "Settings"
    path.mkdir(parents=True)
    return path


def test_moved_user_data_folder_wins_over_documents(registry, tmp_path):
    expected = settings(tmp_path / "D")
    settings(tmp_path / "OneDrive" / "Image-Line")
    registry |= {"Shared data": str(tmp_path / "D"), "Personal": str(tmp_path / "OneDrive")}
    assert link.settings_dir() == expected


def test_a_stale_user_data_entry_falls_back_to_documents(registry, tmp_path):
    expected = settings(tmp_path / "OneDrive" / "Image-Line")
    registry |= {"Shared data": str(tmp_path / "gone"), "Personal": str(tmp_path / "OneDrive")}
    assert link.settings_dir() == expected


def test_wait_for_returns_the_accepted_or_the_last_value():
    values = iter([1, 2, 3])
    assert link.wait_for(lambda: next(values), lambda v: v == 2) == 2
    assert link.wait_for(lambda: 7, lambda v: False, timeout=0.01) == 7


def test_a_command_given_up_is_never_run_later(fl, monkeypatch):
    from flmcp import registry

    ran = []
    monkeypatch.setattr(registry, "FOLDER", fl.folder)
    monkeypatch.setitem(registry.HANDLERS, "test.count", lambda: ran.append(1))
    with pytest.raises(RuntimeError, match="did not answer"):
        link.command("test.count", timeout=0.01)
    registry.answer_pending()  # the note comes through once FL is free
    assert ran == []

    def twice(request, path):
        registry.answer_pending()
        registry.answer_pending()  # the note of an earlier command

    fl.answer = twice
    link.command("test.count")
    assert ran == [1]
