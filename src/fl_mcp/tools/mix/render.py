"""Rendering: the mix, stems, and patterns as single files."""

import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Literal

from fl_mcp import audio
from fl_mcp.core import tool
from fl_mcp.flp import FlpProject
from fl_mcp.flp import events as ev
from fl_mcp.live import app, project
from fl_mcp.live.link import command

Format = Literal["wav", "mp3", "ogg", "flac", "mid"]


def run_fl(folder: Path, formats: list[str], out: Path, timeout: float) -> None:
    """Let FL render every project in a folder in one go. FL must not be open."""
    process = subprocess.Popen(
        [str(app.find_fl_exe()), "/R", f"/E{','.join(formats)}", f"/F{folder}", f"/O{out}"],
        **dict.fromkeys(("stdin", "stdout", "stderr"), subprocess.DEVNULL),
    )
    deadline = time.monotonic() + timeout
    seen: list[str] = []
    try:
        while process.poll() is None:
            time.sleep(0.5)
            # The window with the progress is normal, only message boxes block
            boxes = [
                w.title or w.cls
                for w in app.list_windows({process.pid})
                if w.cls in app.DIALOG_CLASSES
            ]
            if boxes and boxes == seen:
                raise RuntimeError(f"The render stopped on a dialog: {', '.join(boxes)}")
            seen = boxes
            if time.monotonic() >= deadline:
                raise RuntimeError(f"The render took longer than {timeout:g} s")
    finally:
        if process.poll() is None:
            process.kill()  # our own render process, not the user's FL


def _solo(project_file: FlpProject, wanted: set[int]) -> None:
    """Switch off every other channel that makes sound; mixer and automation stay."""
    blocks = project_file.channel_blocks()
    for index, channel in project_file.channels().items():
        if index in wanted or channel["type"] in (ev.TYPE_AUTOMATION, ev.TYPE_LAYER):
            continue
        k = project_file.find(ev.CHANNEL_ENABLED, *blocks[index])
        if k is None:
            raise RuntimeError(f"Channel {index} cannot be switched off")
        project_file.events[k] = (ev.CHANNEL_ENABLED, b"\0")


def variants(source: Path, what: str, only: list[int] | None) -> dict[str, FlpProject]:
    """File name to the changed copy of the project to render for it."""
    base = FlpProject.load(source)
    if what == "mix":
        return {source.stem: base}
    made: dict[str, FlpProject] = {}

    def fresh(number: int, name: str) -> FlpProject:
        safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(". ")
        copy = FlpProject.load(source)
        made[f"{source.stem} - {number:02d} {safe}"] = copy
        return copy

    if what == "patterns":
        known = base.patterns()
        chosen = [*known] if only is None else only
        for number in chosen:
            if number not in known:
                raise ValueError(f"Pattern {number} does not exist; there are {[*known]}")
            copy = fresh(number, known[number])
            copy.set_value(ev.SONG_MODE, 0)
            copy.set_value(ev.CURRENT_PATTERN, number)
        return made
    known = {
        index: channel
        for index, channel in base.channels().items()
        if channel["enabled"] and channel["type"] not in (ev.TYPE_AUTOMATION, ev.TYPE_LAYER)
    }
    groups: dict[int, set[int]] = {}
    for index, channel in known.items():
        group = channel["mixer_track"] if what == "mixer_tracks" else index
        groups.setdefault(group, set()).add(index)
    for group in sorted(groups) if only is None else only:
        if group not in groups:
            raise ValueError(f"Nothing plays there: {group}. There are {sorted(groups)}")
        names = " + ".join(known[index]["name"] for index in sorted(groups[group]))
        _solo(fresh(group, names[:60]), groups[group])
    return made


def _free(folder: Path, name: str) -> Path:
    path = folder / name
    number = 2
    while path.exists():
        path = folder / f"{Path(name).stem} ({number}){Path(name).suffix}"
        number += 1
    return path


def _reopen(source: Path) -> str | None:
    """Start FL with the project again. Returns what went wrong, if anything."""
    try:
        app.start_fl(source)
        project.remember(source)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            time.sleep(0.5)
            try:
                command("session.state", timeout=1)
                if project.is_called(source, project.title_name() or ""):
                    return None
            except RuntimeError:
                continue
    except (RuntimeError, OSError) as error:
        return str(error)
    return "FL does not show the project. A trial FL Studio cannot reopen saved projects"


@tool
def fl_render(
    folder: str | None = None,
    formats: list[Format] | None = None,
    what: Literal["mix", "mixer_tracks", "channels", "patterns"] = "mix",
    only: list[int] | None = None,
    mode: Literal["song", "pattern"] | None = None,
    close_fl: bool = False,
    project_path: str | None = None,
    analyze: bool = True,
    timeout: float = 600,
) -> dict:
    """Render the saved project to files and measure them.

    FL cannot render from outside while it is open: close_fl closes it and opens the project
    again afterwards. A sidechained Fruity Limiter can ignore its source in the first 2 seconds of
    a render: that is FL, not the project.

    Args:
        folder: Where to put the files (default: the project's folder). Nothing is overwritten.
        formats: Default ["wav"]: 44.1 kHz, bit depth as last chosen in FL's export window.
            "mid" gives the song as MIDI.
        what: "mix", or one file for each: "mixer_tracks" and "channels" are stems (with their
            effects and the master's), "patterns" plays each pattern alone, good for making many
            sound effects in one project.
        only: Only these mixer tracks, channels or patterns.
        mode: What the mix or stems play (default: as saved in the project).
        close_fl: Allow closing and reopening a running FL. Needs saved changes and waits while
            the song plays.
        project_path: The .flp to render while FL is closed.
        analyze: Measure WAV files as fl_analyze_audio does.
        timeout: Seconds to wait for all files.
    """
    if what == "mix" and only is not None:
        raise ValueError('only needs what to be "mixer_tracks", "channels" or "patterns"')
    if what == "patterns" and mode is not None:
        raise ValueError("Patterns are always played alone: leave mode out")
    was_open = bool(app.fl_processes())
    if was_open and not close_fl:
        raise ValueError("FL Studio is open. Call again with close_fl=true")
    if was_open and project_path:
        raise ValueError("FL is open: its own project is rendered, leave project_path out")
    if was_open:
        app.require_stopped()
        app.require_saved()
        source = project.locate()
    elif project_path:
        source = Path(project_path).resolve()
    else:
        raise ValueError("FL is closed: give project_path")
    if source.suffix.lower() != ".flp" or not source.is_file():
        raise ValueError(f"Not an existing .flp file: {source}")
    target = Path(folder).resolve() if folder else source.parent
    target.mkdir(parents=True, exist_ok=True)

    result: dict = {"project": str(source)}
    with tempfile.TemporaryDirectory(prefix="fl-render-", ignore_cleanup_errors=True) as temp:
        jobs, out = Path(temp, "jobs"), Path(temp, "out")
        jobs.mkdir()
        out.mkdir()
        for name, copy in variants(source, what, only).items():
            if mode:
                copy.set_value(ev.SONG_MODE, mode == "song")
            copy.save(jobs / f"{name}.flp")
        if was_open:
            app.close_fl()
        try:
            run_fl(jobs, list(formats or ["wav"]), out, timeout)
        finally:
            if was_open and (problem := _reopen(source)):
                result["reopen_problem"] = problem
        made = sorted(out.iterdir())
        files = [Path(shutil.move(file, _free(target, file.name))) for file in made]
    if not files:
        raise RuntimeError(f"FL wrote no files. {result.get('reopen_problem', '')}".strip())
    result["files"] = [
        {"path": str(file), **(audio.analyze(file) if analyze and file.suffix == ".wav" else {})}
        for file in files
    ]
    return result
