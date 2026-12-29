"""project.py, app.py and render.py. FL, its windows and its processes are all faked."""

import os
from datetime import datetime
from pathlib import Path

import pytest

from fl_mcp import audio
from fl_mcp.flp import FlpProject, automation, channels, playlist
from fl_mcp.flp import events as ev
from fl_mcp.live import app, project
from fl_mcp.live.app import Window
from fl_mcp.tools.mix import render
from fl_mcp.tools.session import projects
from tests.flp_builder import build

MAIN = Window(1, 10, app.MAIN_CLASS, "song.flp - FL Studio 2026", True)


class FakeFL:
    """Saves by touching `saves_to`; loading a handed over file clears the mark."""

    def __init__(self, path: Path) -> None:
        self.saves_to = path
        self.title = f"{path.name} - FL Studio 2026"
        self.processes = {10: ""}
        self.unsaved = False
        self.undo = "1/1"
        self.recording = False
        self.playing = 0  # how many more looks find the song playing
        self.dialog = None
        self.dialog_on_save = None
        self.ignored_saves = 0  # FL drops these
        self.writes = None
        self.marked = False
        self.playlist_focuses = True
        self.loads = True
        self.handed = []
        self.sent = []

    def command(self, action, *, timeout=2.0, **params):
        self.sent.append(action)
        if action == "session.state":
            self.playing -= 1
            return {
                "unsaved_changes": self.unsaved,
                "recording": self.recording,
                "playing": self.playing >= 0,
                "undo": self.undo,
            }
        if action == "channels.names":
            return ["Kick"]
        if action == "session.save":
            if self.dialog_on_save:
                self.dialog = self.dialog_on_save
                raise RuntimeError("FL Studio did not answer")
            if self.ignored_saves:
                self.ignored_saves -= 1
                return None
            if self.writes is not None:
                self.saves_to.write_bytes(self.writes)
            info = self.saves_to.stat()
            os.utime(self.saves_to, ns=(info.st_atime_ns, info.st_mtime_ns + 10**9))
            self.unsaved = False
        if action == "session.mark":
            self.marked = self.playlist_focuses
        if action == "session.unmark":
            self.marked = False
        return self.marked if action == "session.is_marked" else None

    def hand_over(self, path):
        self.handed.append(Path(path).read_bytes())
        if self.loads:
            self.marked = False
            self.title = f"{Path(path).name} - FL Studio 2026"


@pytest.fixture(autouse=True)
def no_processes(monkeypatch):
    """Nothing here may start FL or send it anything."""

    def refuse(*args, **kwargs):
        raise AssertionError(f"tried to start {args}")

    monkeypatch.setattr(app.subprocess, "Popen", refuse)
    monkeypatch.setattr(app, "fl_processes", lambda: {})


@pytest.fixture
def fl(monkeypatch, tmp_path):
    path = tmp_path / "song.flp"
    path.write_bytes(build())
    fake = FakeFL(path)
    fake.path = path
    monkeypatch.setattr(app, "command", fake.command)
    monkeypatch.setattr(project, "command", fake.command)
    monkeypatch.setattr(app, "hand_over", fake.hand_over)
    monkeypatch.setattr(app, "fl_processes", lambda: fake.processes)
    monkeypatch.setattr(app, "open_dialog", lambda: fake.dialog)
    monkeypatch.setattr(
        app, "main_window", lambda found=None: Window(1, 10, app.MAIN_CLASS, fake.title, True)
    )
    monkeypatch.setattr(project, "_remembered", None)
    monkeypatch.setattr(project, "_confirmed", None)
    monkeypatch.setattr(project, "_memory_file", lambda: tmp_path / "mcp_project.txt")
    monkeypatch.setattr(project, "recent_projects", lambda: [path])
    monkeypatch.setattr(project, "settings_dir", lambda: tmp_path / "FL Studio" / "Settings")
    for name, value in (
        ("POLL", 0.002),
        ("LOAD_POLL", 0.002),
        ("SETTLE", 0.004),
        ("CHANGED_GRACE", 0.05),
        ("SAVE_TIMEOUT", 0.25),
        ("SAVE_RESEND", 0.02),
        ("LOAD_TIMEOUT", 0.25),
        ("DIALOG_GRACE", 0.01),
    ):
        monkeypatch.setattr(project, name, value)
    monkeypatch.setattr(app, "PLAY_WAIT", 0.05)
    monkeypatch.setattr(app, "PLAY_POLL", 0.002)
    return fake


def rename_channel(found: FlpProject) -> str:
    found.events[found.find(ev.CHANNEL_NAME)] = (ev.CHANNEL_NAME, found.encode("Edited"))
    return "done"


# Saving


def test_save_picks_the_file_that_changes(fl, monkeypatch, tmp_path):
    other = tmp_path / "old" / "song.flp"
    other.parent.mkdir()
    other.write_bytes(b"other")
    monkeypatch.setattr(project, "recent_projects", lambda: [other, fl.path])
    assert project.save_project() == fl.path


def test_of_two_projects_with_one_name_the_open_one_is_found(fl, monkeypatch, tmp_path):
    other = tmp_path / "old" / "song.flp"
    other.parent.mkdir()
    other.write_bytes(b"other")
    monkeypatch.setattr(project, "recent_projects", lambda: [other, fl.path])
    fl.unsaved = True
    with pytest.raises(RuntimeError, match="unsaved"):
        project.locate()
    fl.unsaved = False
    assert project.locate() == fl.path
    # Remembering one is no proof: the user may have opened the other by hand
    project.remember(other)
    assert project.locate() == fl.path


def test_save_fails_when_the_file_does_not_change(fl, tmp_path):
    fl.saves_to = tmp_path / "elsewhere.flp"
    fl.saves_to.write_bytes(b"")
    with pytest.raises(RuntimeError, match="did not change"):
        project.save_project()


def test_a_save_fl_ignores_is_sent_again(fl):
    fl.ignored_saves = 1  # as it does while it settles after a load
    fl.unsaved, fl.writes = True, b"newer"
    original = fl.path.read_bytes()
    assert project.save_project() == fl.path
    assert fl.sent.count("session.save") == 2
    assert [copy.read_bytes() for copy in project.backups(fl.path)] == [original]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"title": "FL Studio 2026"}, "never saved"),
        ({"processes": {}}, "not running"),
        ({"processes": {10: "", 11: ""}}, "More than one"),
        ({"dialog": "Confirm"}, "dialog"),
        ({"recording": True}, "recording"),
    ],
)
def test_save_refuses(fl, change, message):
    vars(fl).update(change)
    with pytest.raises(RuntimeError, match=message):
        project.save_project()
    assert "session.save" not in fl.sent


def test_a_dialog_that_opens_on_save_blocks_it(fl):
    fl.dialog_on_save = "Missing samples"
    with pytest.raises(RuntimeError, match="dialog.*Missing samples"):
        project.save_project()


def test_a_project_from_an_unknown_folder_is_named_by_its_path(fl, monkeypatch, tmp_path):
    monkeypatch.setattr(project, "recent_projects", lambda: [])
    with pytest.raises(RuntimeError, match="fl_save_project with its full path"):
        project.save_project()
    other = tmp_path / "old" / "song.flp"
    other.parent.mkdir()
    other.write_bytes(b"other")
    with pytest.raises(RuntimeError, match="did not change"):
        project.save_as(other)
    assert project.save_as(fl.path) == fl.path.resolve()
    assert project.locate() == fl.path.resolve()


def test_save_as_copies_and_continues_in_the_new_file(fl, tmp_path):
    new = tmp_path / "sub" / "new.flp"
    last_saved = fl.path.read_bytes()
    fl.writes = b"with unsaved work"
    assert project.save_as(new) == new.resolve()
    assert new.read_bytes() == b"with unsaved work"
    assert fl.path.read_bytes() == last_saved
    assert fl.title.startswith("new.flp")
    with pytest.raises(ValueError, match="exists"):
        project.save_as(fl.path)
    with pytest.raises(ValueError, match=".flp"):
        project.save_as(tmp_path / "new.wav")


# Opening and editing


@pytest.mark.parametrize("action", ["open", "new", "edit", "read"])
def test_unsaved_work_is_never_discarded(fl, tmp_path, action):
    fl.unsaved = action != "edit"
    new = tmp_path / "new.flp"
    calls = {
        "open": lambda: project.open_project(fl.path),
        "new": lambda: project.new_project(new, template=fl.path),
        "read": lambda: project.read_open_project(),
        # saved by the edit, then changed by hand while the edit was made
        "edit": lambda: project.edit_open_project(lambda p: setattr(fl, "unsaved", True)),
    }
    with pytest.raises(RuntimeError, match="unsaved"):
        calls[action]()
    assert fl.handed == [] and not new.exists()
    assert not (fl.path.parent / "Backup").exists()


def test_edit_writes_backs_up_and_reloads(fl):
    original = fl.path.read_bytes()
    assert project.edit_open_project(rename_channel) == "done"
    assert FlpProject.load(fl.path).channels()[0]["name"] == "Edited"
    assert fl.handed == [fl.path.read_bytes()]
    assert [b.read_bytes() for b in (fl.path.parent / "Backup").iterdir()] == [original]


@pytest.mark.parametrize("breaks", ["loads", "playlist_focuses"])
def test_a_failed_reload_restores_the_file(fl, breaks):
    original = fl.path.read_bytes()
    setattr(fl, breaks, False)
    with pytest.raises(RuntimeError, match="restored"):
        project.edit_open_project(rename_channel)
    assert fl.path.read_bytes() == original
    assert not fl.marked


def test_a_change_that_raises_writes_and_reopens_nothing(fl):
    original = fl.path.read_bytes()

    def change(found):
        rename_channel(found)
        raise ValueError("bad change")

    with pytest.raises(ValueError, match="bad change"):
        project.edit_open_project(change)
    assert fl.path.read_bytes() == original
    assert fl.handed == [] and not (fl.path.parent / "Backup").exists()


def test_open_reports_a_load_that_did_not_happen(fl):
    fl.loads = False
    with pytest.raises(RuntimeError, match="trial"):
        project.open_project(fl.path)
    assert not fl.marked


def test_a_project_another_server_opened_is_found(fl, monkeypatch, tmp_path):
    monkeypatch.setattr(project, "recent_projects", lambda: [])
    project.remember(fl.path)
    other = tmp_path / "other.flp"
    other.write_bytes(build())
    project._memory_file().write_text(str(other), encoding="utf-8")
    assert project.candidates("other.flp") == [other]


def test_the_path_is_kept_if_it_cannot_be_written(fl, monkeypatch, tmp_path):
    monkeypatch.setattr(project, "recent_projects", lambda: [])
    monkeypatch.setattr(project, "_memory_file", lambda: tmp_path / "gone" / "mcp_project.txt")
    project.remember(fl.path)
    assert project.candidates("song.flp") == [fl.path]


def test_the_path_is_known_to_the_next_server_process(fl, monkeypatch):
    monkeypatch.setattr(project, "recent_projects", lambda: [])
    project.open_project(fl.path)
    monkeypatch.setattr(project, "_remembered", None)
    assert project.locate() == fl.path.resolve()


# Backups


def old_backups(folder: Path, stem: str, count: int) -> list[Path]:
    folder.mkdir(exist_ok=True)
    made = [folder / f"{stem}.mcp-20000101-000000-{i:06d}.flp" for i in range(count)]
    for i, path in enumerate(made):
        path.write_bytes(b"old %d" % i)
        os.utime(path, (1000 + i, 1000 + i))
    return made


def test_only_our_oldest_backups_are_pruned(fl):
    folder = fl.path.parent / "Backup"
    old = old_backups(folder, "song", 12)
    foreign = [folder / "song (overwritten at 2h00).flp", *old_backups(folder, "song 2", 11)]
    foreign[0].write_bytes(b"fl")
    newest = project.make_backup(fl.path)
    ours = sorted(p.name for p in folder.glob("song.mcp-*"))
    assert ours == [*(p.name for p in old[-9:]), newest.name]
    assert all(p.exists() for p in foreign)


def test_backups_made_at_the_same_time_do_not_overwrite(fl, monkeypatch):
    class Stopped(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2030, 1, 1)

    monkeypatch.setattr(project, "datetime", Stopped)
    assert project.make_backup(fl.path) != project.make_backup(fl.path)


def test_restore_puts_a_backup_in_place_and_keeps_the_present(fl):
    original = fl.path.read_bytes()
    project.edit_open_project(rename_channel)
    edited = fl.path.read_bytes()
    first = project.backups(fl.path)[-1]
    assert project.restore(first) == fl.path
    assert fl.path.read_bytes() == original == fl.handed[-1]
    assert edited in [b.read_bytes() for b in project.backups(fl.path)]


def test_a_failed_restore_keeps_the_present(fl):
    [old] = old_backups(fl.path.parent / "Backup", "song", 1)
    present = fl.path.read_bytes()
    fl.loads = False
    with pytest.raises(RuntimeError, match="restored on disk"):
        project.restore(old)
    assert fl.path.read_bytes() == present


def test_restore_refuses_a_file_that_is_no_backup(fl, tmp_path):
    original = fl.path.read_bytes()
    foreign = tmp_path / "other.flp"
    foreign.write_bytes(b"foreign")
    with pytest.raises(ValueError, match="not a backup"):
        project.restore(foreign)
    assert fl.path.read_bytes() == original


def test_restore_refuses_the_backup_of_another_project(fl):
    [other] = old_backups(fl.path.parent / "Backup", "song 2", 1)
    with pytest.raises(ValueError, match="not a backup"):
        project.restore(other)


def test_the_oldest_of_ten_backups_can_be_restored(fl):
    oldest = old_backups(fl.path.parent / "Backup", "song", project.BACKUPS_KEPT)[0]
    project.restore(oldest)
    assert fl.path.read_bytes() == b"old 0"


# The composer is listening

FOREVER = float("inf")


def backup_files(fl) -> list[Path]:
    return sorted((fl.path.parent / "Backup").glob("*.flp"))


def test_playback_that_stops_in_time_is_waited_for(fl):
    fl.playing = 3
    assert project.edit_open_project(rename_channel) == "done"
    assert len(fl.handed) == 1


@pytest.mark.parametrize("action", ["edit", "restore", "open", "new", "save_as", "close"])
def test_a_playing_song_is_left_alone(fl, monkeypatch, tmp_path, action):
    [old] = old_backups(fl.path.parent / "Backup", "song", 1)
    original = fl.path.read_bytes()
    posted = []
    monkeypatch.setattr(
        app,
        "user32",
        type("User32", (), {"PostMessageW": lambda self, *args: posted.append(args)})(),
    )
    fl.playing, fl.unsaved = FOREVER, action in ("edit", "restore", "save_as")
    new = tmp_path / "new.flp"
    calls = {
        "edit": lambda: project.edit_open_project(rename_channel),
        "restore": lambda: project.restore(old),
        "open": lambda: project.open_project(fl.path),
        "new": lambda: project.new_project(new, template=fl.path),
        "save_as": lambda: project.save_as(new),
        "close": lambda: app.close_fl(),
    }
    with pytest.raises(RuntimeError, match="composer is listening.*fl_transport.*started"):
        calls[action]()
    assert "session.save" not in fl.sent and "session.mark" not in fl.sent
    assert fl.path.read_bytes() == original and not new.exists()
    assert fl.handed == [] and posted == [] and backup_files(fl) == [old]


def test_playback_started_during_an_edit_stops_the_reload(fl):
    original = fl.path.read_bytes()

    def change(found):
        rename_channel(found)
        fl.playing = FOREVER

    with pytest.raises(RuntimeError, match="listening"):
        project.edit_open_project(change)
    assert fl.path.read_bytes() == original
    assert fl.handed == [] and not (fl.path.parent / "Backup").exists()


def test_playback_started_during_save_as_writes_no_new_file(fl, monkeypatch, tmp_path):
    save = project.save_project

    def save_then_play():
        saved = save()
        fl.playing = FOREVER
        return saved

    monkeypatch.setattr(project, "save_project", save_then_play)
    with pytest.raises(RuntimeError, match="listening"):
        project.save_as(tmp_path / "new.flp")
    assert not (tmp_path / "new.flp").exists() and fl.handed == []


def test_reading_and_saving_do_not_wait(fl):
    fl.playing = FOREVER
    assert project.save_project() == fl.path
    assert project.save_as(fl.path) == fl.path.resolve()
    assert project.locate() == fl.path.resolve()
    project.read_open_project()


# Unsaved work


def test_saving_unsaved_work_keeps_the_last_saved_file(fl):
    original = fl.path.read_bytes()
    os.utime(fl.path, (5000, 5000))
    fl.unsaved, fl.writes = True, b"newer"
    project.save_project()
    [copy] = project.backups(fl.path)
    assert copy.read_bytes() == original
    assert copy.stat().st_mtime == 5000


def test_saving_a_clean_project_keeps_no_copy(fl):
    project.save_project()
    assert not (fl.path.parent / "Backup").exists()


def test_only_the_open_project_of_that_name_is_backed_up(fl, monkeypatch, tmp_path):
    other = tmp_path / "old" / "song.flp"
    other.parent.mkdir()
    other.write_bytes(b"other")
    monkeypatch.setattr(project, "recent_projects", lambda: [other, fl.path])
    fl.unsaved = True
    project.save_project()
    assert len(backup_files(fl)) == 1
    assert not (other.parent / "Backup").exists()


def test_an_edit_of_unsaved_work_keeps_both_earlier_states(fl):
    original = fl.path.read_bytes()
    fl.unsaved, fl.writes = True, build(names=("Unsaved",))
    project.edit_open_project(rename_channel)
    assert [b.read_bytes() for b in backup_files(fl)] == [original, fl.writes]


def test_the_oldest_backup_survives_until_restored_over_unsaved_work(fl):
    oldest = old_backups(fl.path.parent / "Backup", "song", project.BACKUPS_KEPT)[0]
    fl.unsaved = True
    project.restore(oldest)
    assert fl.path.read_bytes() == b"old 0"


# app.py


@pytest.mark.parametrize(
    ("title", "name"),
    [
        ("t1.flp - FL Studio 2026", "t1.flp"),
        ("my song - v2.flp - FL Studio 2026", "my song - v2.flp"),
        ("*t1.flp - FL Studio 2026", "t1.flp"),
        ("t1.flp* - FL Studio 2026", "t1.flp"),
        ("FL Studio 2026", None),
    ],
)
def test_project_file_name(title, name):
    assert app.project_file_name(title) == name


def test_find_dialog_by_class_or_by_a_disabled_main_window():
    box = Window(2, 10, "TMsgForm", "Confirm", True)
    plugin = Window(3, 10, "TPluginForm", "Sytrus", True)
    assert app.find_dialog([MAIN, plugin]) is None
    assert app.find_dialog([MAIN, box]) == box
    disabled = Window(1, 10, app.MAIN_CLASS, "t1.flp", False)
    assert app.find_dialog([disabled, plugin]) == plugin


@pytest.fixture
def program(monkeypatch, tmp_path):
    """A running FL whose helper process is only recorded."""
    state = {"processes": {10: ""}, "dialog": None, "recording": False, "unsaved": False}
    started = []

    class Helper:
        def __init__(self, args, **kwargs):
            started.append(args)

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(app, "fl_processes", lambda: state["processes"])
    monkeypatch.setattr(app, "open_dialog", lambda: state["dialog"])
    monkeypatch.setattr(app, "main_window", lambda found=None: MAIN)
    monkeypatch.setattr(
        app,
        "command",
        lambda action, **_: {
            "recording": state["recording"],
            "unsaved_changes": state["unsaved"],
            "playing": False,
        },
    )
    monkeypatch.setattr(app, "find_fl_exe", lambda: tmp_path / "FL64.exe")
    monkeypatch.setattr(app.subprocess, "Popen", Helper)
    for name in ("song.flp", "lead.fst"):
        (tmp_path / name).write_bytes(b"x")
    return state, started, tmp_path


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("processes", {}, "not running"),
        ("processes", {10: "", 11: ""}, "More than one"),
        ("dialog", "Confirm", "dialog"),
        ("recording", True, "recording"),
        ("unsaved", True, "unsaved"),
    ],
)
def test_hand_over_refuses(program, key, value, message):
    state, started, folder = program
    state[key] = value
    with pytest.raises(RuntimeError, match=message):
        app.hand_over(folder / "song.flp")
    assert started == []


def test_hand_over_of_a_preset_does_not_mind_unsaved_changes(program):
    state, started, folder = program
    state["unsaved"] = True
    app.hand_over(folder / "lead.fst")
    assert started == [[str(folder / "FL64.exe"), str((folder / "lead.fst").resolve())]]


def test_close_refuses_unsaved_work(program, monkeypatch):
    state, _, _ = program
    state["unsaved"] = True
    posted = []
    monkeypatch.setattr(
        app,
        "user32",
        type("User32", (), {"PostMessageW": lambda self, *args: posted.append(args)})(),
    )
    with pytest.raises(RuntimeError, match="unsaved"):
        app.close_fl()
    assert posted == []


@pytest.mark.parametrize(("unsaved", "key"), [("save", "y"), ("discard", "n")])
def test_close_answers_the_save_question(program, monkeypatch, unsaved, key):
    state, _, _ = program
    state["unsaved"] = True
    pressed = []
    box = Window(2, 10, app.MESSAGE_CLASS, "Confirm", True)

    def post(self, hwnd, message, w, lparam):
        pressed.append((hwnd.value, message, w))

    monkeypatch.setattr(app, "user32", type("User32", (), {"PostMessageW": post})())
    monkeypatch.setattr(app, "windows", lambda: [MAIN, box])

    def answer(sent):
        pressed.append(sent)
        state["processes"] = {}

    monkeypatch.setattr(app, "answer_dialog", answer)
    monkeypatch.setattr(app.time, "sleep", lambda s: None)
    app.close_fl(unsaved)
    assert pressed == [(MAIN.hwnd, 0x0010, 0), key]


def test_dialog_text_does_not_repeat_the_title(monkeypatch):
    box = Window(2, 10, app.MESSAGE_CLASS, "Confirm", True)
    monkeypatch.setattr(app, "windows", lambda: [MAIN, box])
    parts = [(1, "TNewCaption", "Confirm"), (2, "TVectorPanel", ""), (3, "TQuickBtn", "Yes")]
    monkeypatch.setattr(app, "children", lambda hwnd: parts)
    assert app.open_dialog() == "Confirm: Yes"


def test_answering_without_a_dialog_is_refused(monkeypatch):
    monkeypatch.setattr(app, "windows", lambda: [MAIN])
    with pytest.raises(RuntimeError, match="no dialog"):
        app.answer_dialog("enter")


def test_starting_a_second_fl_is_refused(monkeypatch):
    monkeypatch.setattr(app, "fl_processes", lambda: {1: ""})
    with pytest.raises(RuntimeError, match="already"):
        app.start_fl()


def test_newest_installed_fl_wins(monkeypatch, tmp_path):
    for name in ("FL Studio 9", "FL Studio 2026", "FL Studio 21"):
        folder = tmp_path / "Image-Line" / name
        folder.mkdir(parents=True)
        (folder / "FL64.exe").write_bytes(b"x")
    monkeypatch.delenv("FL_MCP_EXE", raising=False)
    monkeypatch.setenv("PROGRAMFILES", str(tmp_path))
    monkeypatch.setattr(app, "_registry_exe", lambda: "")
    assert app.find_fl_exe().parent.name == "FL Studio 2026"
    monkeypatch.setenv("FL_MCP_EXE", str(tmp_path / "gone.exe"))
    with pytest.raises(RuntimeError, match="no file"):
        app.find_fl_exe()


# render.py


@pytest.fixture
def song(tmp_path):
    """Kick and Snare on mixer track 1, a muted channel, Bass on 2, a layer and automation."""
    found = FlpProject(build(names=("Kick", "Snare", "Muted", 'Ba/ss: "1"', "Layer")))

    def put(channel, event_id, data):
        k = found.find(event_id, *found.channel_block(channel))
        found.events[k] = (event_id, data)

    put(2, ev.CHANNEL_ENABLED, b"\0")
    for channel, track in enumerate((1, 1, 1, 2)):
        put(channel, ev.CHANNEL_TARGET, bytes([track, 0]))
    put(4, ev.CHANNEL_TYPE, bytes([ev.TYPE_LAYER]))
    automation.create(found, 0, [{"beat": 0, "value": 0}], "Volume")
    playlist.add(found, [{"pattern": 1, "track": 1, "start_beat": 0}])
    channels.append(
        found,
        "sampler",
        {
            ev.CHANNEL_NAME: found.encode("Last"),
            ev.CHANNEL_TARGET: b"\x01\0",
        },
    )
    path = tmp_path / "song.flp"
    found.save(path)
    return path


def enabled(copy: FlpProject) -> list[str]:
    return [c["name"] for c in copy.channels().values() if c["enabled"]]


def test_the_mix_is_the_project_as_it_is(song):
    made = render.variants(song, "mix", None)
    assert list(made) == ["song"]
    assert made["song"].to_bytes() == song.read_bytes()


def test_one_copy_per_pattern_in_pattern_mode(song):
    made = render.variants(song, "patterns", None)
    assert list(made) == ["song - 01 Drums"]
    copy = made["song - 01 Drums"]
    assert (copy.value(ev.SONG_MODE), copy.current_pattern) == (0, 1)
    with pytest.raises(ValueError, match="does not exist"):
        render.variants(song, "patterns", [2])


def test_channel_stems_leave_one_sound_on(song):
    made = render.variants(song, "channels", None)
    assert {name: enabled(copy) for name, copy in made.items()} == {
        "song - 00 Kick": ["Kick", "Layer", "Volume"],
        "song - 01 Snare": ["Snare", "Layer", "Volume"],
        "song - 03 Ba_ss_ _1_": ['Ba/ss: "1"', "Layer", "Volume"],
        "song - 06 Last": ["Layer", "Volume", "Last"],
    }
    assert list(render.variants(song, "channels", [1])) == ["song - 01 Snare"]
    for silent in (2, 4, 9):
        with pytest.raises(ValueError, match="Nothing plays"):
            render.variants(song, "channels", [silent])


def test_mixer_stems_group_by_track(song):
    made = render.variants(song, "mixer_tracks", None)
    assert [enabled(copy)[:2] for copy in made.values()] == [
        ["Kick", "Snare"],
        ['Ba/ss: "1"', "Layer"],
    ]
    assert list(made) == ["song - 01 Kick + Snare + Last", "song - 02 Ba_ss_ _1_"]


def test_free_names_do_not_overwrite(tmp_path):
    for name in ("a.wav", "a (2).wav"):
        (tmp_path / name).write_bytes(b"x")
    assert render._free(tmp_path, "a.wav").name == "a (3).wav"


class Renderer:
    """A render process that runs for some looks, showing these window classes."""

    def __init__(self, looks: int, classes: tuple = ()) -> None:
        self.looks, self.classes, self.killed, self.pid = looks, classes, False, 5

    def poll(self):
        self.looks -= 1
        return None if self.looks > 0 and not self.killed else 0

    def kill(self):
        self.killed = True


@pytest.mark.parametrize(
    ("classes", "timeout", "message"), [(("TMsgForm",), 60, "dialog"), ((), 0, "longer")]
)
def test_a_stuck_render_is_killed(monkeypatch, tmp_path, classes, timeout, message):
    process = Renderer(1000)
    monkeypatch.setattr(app, "find_fl_exe", lambda: tmp_path / "FL64.exe")
    monkeypatch.setattr(render.subprocess, "Popen", lambda *a, **k: process)
    monkeypatch.setattr(render.time, "sleep", lambda s: None)
    monkeypatch.setattr(
        app, "list_windows", lambda pids: [Window(1, 5, cls, "", True) for cls in classes]
    )
    with pytest.raises(RuntimeError, match=message):
        render.run_fl(tmp_path, ["wav"], tmp_path, timeout)
    assert process.killed


@pytest.fixture
def rendering(monkeypatch, fl):
    calls = []

    def run_fl(folder, formats, out, timeout):
        calls.append(sorted(p.name for p in folder.iterdir()))
        for job in folder.iterdir():
            (out / f"{job.stem}.wav").write_bytes(b"sound")

    monkeypatch.setattr(render, "run_fl", run_fl)
    monkeypatch.setattr(render, "command", fl.command)
    monkeypatch.setattr(render.time, "sleep", lambda s: None)
    monkeypatch.setattr(audio, "analyze", lambda path: {"peak_db": -3})

    def close():
        calls.append("close")
        fl.processes = {}

    def start(source):
        calls.append("start")
        fl.processes = {10: ""}

    monkeypatch.setattr(app, "close_fl", close)
    monkeypatch.setattr(app, "start_fl", start)
    return fl, calls


def test_render_needs_leave_to_close_fl(rendering):
    fl, calls = rendering
    with pytest.raises(ValueError, match="close_fl"):
        render.fl_render()
    fl.unsaved = True
    with pytest.raises(RuntimeError, match="unsaved"):
        render.fl_render(close_fl=True)
    assert calls == []


def test_render_does_not_interrupt_playback(rendering, monkeypatch):
    fl, calls = rendering
    fl.playing = float("inf")
    monkeypatch.setattr(render, "variants", lambda *a: pytest.fail("worked before waiting"))
    with pytest.raises(RuntimeError, match="listening"):
        render.fl_render(close_fl=True)
    assert calls == [] and "session.save" not in fl.sent


def test_render_closes_reopens_and_overwrites_nothing(rendering):
    fl, calls = rendering
    (fl.path.parent / "song.wav").write_bytes(b"keep")
    result = render.fl_render(close_fl=True)
    assert calls == ["close", ["song.flp"], "start"]
    assert (fl.path.parent / "song.wav").read_bytes() == b"keep"
    assert result["files"] == [{"path": str(fl.path.parent / "song (2).wav"), "peak_db": -3}]
    assert "reopen_problem" not in result


def test_fl_is_reopened_when_the_render_fails(rendering, monkeypatch):
    fl, calls = rendering

    def fail(*_):
        raise RuntimeError("dialog: missing sample")

    monkeypatch.setattr(render, "run_fl", fail)
    with pytest.raises(RuntimeError, match="missing sample"):
        render.fl_render(close_fl=True)
    assert calls == ["close", "start"]


def test_render_of_a_closed_fl_needs_the_path(rendering, tmp_path):
    fl, calls = rendering
    fl.processes = {}
    with pytest.raises(ValueError, match="project_path"):
        render.fl_render()
    result = render.fl_render(
        project_path=str(fl.path), folder=str(tmp_path / "out"), what="patterns", analyze=False
    )
    assert calls == [["song - 01 Drums.flp"]]
    assert result["files"] == [{"path": str(tmp_path / "out" / "song - 01 Drums.wav")}]


@pytest.mark.parametrize("bad", [{"only": [1]}, {"what": "patterns", "mode": "song"}])
def test_render_refuses_arguments_it_would_ignore(rendering, bad):
    with pytest.raises(ValueError):
        render.fl_render(close_fl=True, **bad)
    assert rendering[1] == []


def test_closing_with_save_keeps_a_backup_of_the_last_save(monkeypatch):
    done = []
    monkeypatch.setattr(app, "has_unsaved_changes", lambda: True)
    monkeypatch.setattr(app, "require_stopped", lambda: done.append("wait"))
    monkeypatch.setattr(project, "save_project", lambda: done.append("save"))
    monkeypatch.setattr(app, "close_fl", lambda unsaved: done.append("close"))
    projects.fl_close("save")
    assert done == ["wait", "save", "close"]
    done.clear()
    projects.fl_close("discard")
    assert done == ["close"]


def test_loading_waits_until_fl_takes_its_changed_mark_back(fl, monkeypatch):
    # Loaded at once, then marked as changed for two looks
    looks = iter([False, True, True, False])
    seen = []

    def unsaved():
        seen.append(next(looks))
        return seen[-1]

    monkeypatch.setattr(project, "SETTLE", 60)
    monkeypatch.setattr(app, "has_unsaved_changes", unsaved)
    project.wait_loaded(fl.path)
    assert seen == [False, True, True, False]


def titled(path, title="Never Out"):
    flp = FlpProject(build())
    flp.events.insert(1, (ev.TITLE, flp.encode(title)))
    flp.save(path)


def test_a_title_in_the_project_info_stands_for_the_file(fl):
    titled(fl.path)
    fl.title = "Never Out - FL Studio 2026"
    assert project.candidates(project.title_name()) == [fl.path]
    fl.title = "Another - FL Studio 2026"
    with pytest.raises(RuntimeError, match="where Another is saved"):
        project.candidates(project.title_name())
    fl.title = "FL Studio 2026"
    assert project.title_name() is None


def test_a_new_version_with_the_same_title_is_not_taken_for_the_old_one(fl, monkeypatch):
    newer = fl.path.with_name("song_2.flp")
    titled(fl.path)
    titled(newer)
    fl.title = "Never Out - FL Studio 2026"
    monkeypatch.setattr(project, "recent_projects", lambda: [fl.path, newer])
    assert project.locate() == fl.path
    saves = fl.sent.count("session.save")
    assert project.locate() == fl.path and fl.sent.count("session.save") == saves
    fl.saves_to, fl.undo = newer, "3/4"  # the composer worked on and saved a new version
    assert project.locate() == newer


def test_an_edit_right_after_loading_is_no_failed_load(fl, monkeypatch):
    monkeypatch.setattr(app, "has_unsaved_changes", lambda: "session.mark" in fl.sent)
    monkeypatch.setattr(project, "LOAD_TIMEOUT", 5)
    project.open_project(fl.path)
    assert len(fl.handed) == 1


# Several edits with one reload


def add_name(text):
    def change(found):
        k = found.find(ev.CHANNEL_NAME)
        found.events[k] = (ev.CHANNEL_NAME, found.encode(found.decode(found.events[k][1]) + text))
        return found.decode(found.events[k][1])

    return change


def test_edits_in_a_row_share_one_reload(fl):
    with project.one_reload():
        first = project.edit_open_project(add_name("1"))
        assert project.edit_open_project(add_name("2")) == first + "2"
        assert project.read_open_project().channels()[0]["name"] == first + "2"
        assert not fl.handed
    assert len(fl.handed) == 1
    assert FlpProject.load(fl.path).channels()[0]["name"] == first + "2"
    project.edit_open_project(add_name("3"))
    assert len(fl.handed) == 2


def test_an_edit_that_fails_half_way_leaves_the_others(fl):
    def broken(found):
        add_name("bad")(found)
        raise ValueError("no")

    with pytest.raises(ValueError, match="no"), project.one_reload():
        good = project.edit_open_project(add_name("1"))
        project.edit_open_project(broken)
    assert FlpProject.load(fl.path).channels()[0]["name"] == good


def test_fl_loads_the_edits_before_any_command(fl, monkeypatch):
    from fl_mcp.live import link

    monkeypatch.setattr(link, "_exchange", lambda request, timeout: {"result": len(fl.handed)})
    with project.one_reload():
        project.edit_open_project(add_name("1"))
        assert link.command("session.state") == 1
        project.edit_open_project(add_name("2"))
    assert len(fl.handed) == 2


def test_edits_fl_does_not_load_are_reported_even_if_a_tool_hides_it(fl, monkeypatch):
    original = fl.path.read_bytes()
    fl.loads = False
    with pytest.raises(RuntimeError, match="is restored"), project.one_reload():
        project.edit_open_project(add_name("1"))
        with pytest.raises(RuntimeError):
            project.link.before_command()
    assert fl.path.read_bytes() == original


def test_a_full_disk_is_no_error_of_the_next_tool(fl, monkeypatch):
    def full(*_):
        raise OSError("disk full")

    monkeypatch.setattr(project, "make_backup", full)
    with pytest.raises(RuntimeError, match="disk full"), project.one_reload():
        project.edit_open_project(add_name("1"))


def test_the_moment_without_a_file_while_fl_saves_is_no_error(fl, monkeypatch):
    looks = iter([True, False])  # there before the save, gone right after it
    stamp = project._stamp

    def look(path):
        if not next(looks, True):
            raise FileNotFoundError(path)
        return stamp(path)

    monkeypatch.setattr(project, "_stamp", look)
    monkeypatch.setattr(project, "SAVE_RESEND", 0)  # FL is writing: nothing to send again
    assert project.save_project() == fl.path
    assert fl.sent.count("session.save") == 1
