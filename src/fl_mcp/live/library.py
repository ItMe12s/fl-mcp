"""What is installed: plugins, presets and samples."""

from __future__ import annotations

import contextlib
import itertools
import os
import re
import struct
import winreg
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from fl_mcp.live import app
from fl_mcp.live.link import settings_dir

AUDIO_TYPES = (".wav", ".mp3", ".ogg", ".flac", ".wv")
FLEX_PACKS = (".flexpack", ".flex2pack")
PRESET_FOLDERS = {"instrument": {"generators", "channel presets"}, "effect": {"effects"}}


@dataclass(frozen=True)
class Item:
    name: str
    folder: str  # where it is filed: a plugin's format, a preset's plugin and category
    path: Path


def presets_dir() -> Path:
    return settings_dir().parent / "Presets"


def patches_dir() -> Path:
    return app.find_fl_exe().parent / "Data" / "Patches"


def _pick(items: Iterator[Item], query: str) -> list[Item]:
    """Those with every word of the query in name or folder, the best matching names first."""
    words = query.lower().split()
    wanted = query.lower().strip()
    found = [i for i in items if all(word in f"{i.folder}/{i.name}".lower() for word in words)]
    return sorted(
        found,
        key=lambda i: (
            i.name.lower() != wanted,
            not i.name.lower().startswith(wanted),
            i.name.lower(),
        ),
    )


def _fst(base: Path) -> Iterator[tuple[str, str, Path]]:
    """Name, folder below base and path of every .fst below base, in the order of their paths."""
    found = [
        (directory, file)
        for directory, _, files in os.walk(base)
        for file in files
        if file.lower().endswith(".fst")
    ]
    # not sorted(base.rglob()): with thousands of presets the Path work took most of a search
    found.sort(key=lambda f: os.path.normcase(os.path.join(*f)).split(os.sep))
    for directory, file in found:
        place = os.path.relpath(directory, base).replace(os.sep, "/")
        yield os.path.splitext(file)[0], place, Path(directory, file)


def find_plugins(query: str = "", kind: str | None = None) -> list[Item]:
    """Plugins in FL's Plugin database; kind is "effect" or "instrument".

    Loading the .fst the database keeps per plugin loads the plugin itself.
    """

    def items() -> Iterator[Item]:
        seen = set()
        root = presets_dir() / "Plugin database"
        for folder, folder_kind in (("Effects", "effect"), ("Generators", "instrument")):
            if kind not in (None, folder_kind):
                continue
            # "Installed" lists every plugin by format, the other folders mostly repeat them
            for base in (root / "Installed" / folder, root / folder):
                for stem, place, path in _fst(base):
                    # The Plugin Manager marks 64-bit builds: "Fruity Reeverb 2_x64"
                    name = re.sub(r"[ _]?\(?x64\)?$", "", stem, flags=re.IGNORECASE)
                    if (folder_kind, name.lower()) not in seen:
                        seen.add((folder_kind, name.lower()))
                        yield Item(name.strip(), f"{folder_kind}/{place}".removesuffix("/."), path)

    return _pick(items(), query)


def _flex() -> Iterator[Item]:
    """FLEX's presets. The path of one is its pack's file and below that the preset's name."""
    for home in (patches_dir() / "Packs", settings_dir().parent.parent):
        for pack in sorted((home / "FLEX" / "Packs").glob("*.flex*pack")):
            # Only the index at its start: packs are hundreds of MB. One that is still
            # downloading gives what its index has so far
            with contextlib.suppress(struct.error), pack.open("rb") as file:
                _version, entries = struct.unpack(">II", file.read(8))
                for _ in range(entries):
                    name = file.read(*struct.unpack(">I", file.read(4))).decode("ascii", "replace")
                    file.read(16)  # offset and size
                    if found := re.fullmatch(r"(.+)\.flex2?preset\0", name):
                        yield Item(found[1], f"FLEX/{pack.stem}", pack / found[1])


def _files(*folders: str) -> Iterator[Item]:
    """The .fst files below these folders of FL's and the user's presets."""
    for root in (presets_dir(), patches_dir()):
        for folder in folders:
            yield from (Item(*found) for found in _fst(root / folder))


def find_presets(query: str = "") -> list[Item]:
    """Presets of instruments and channels."""
    files = _files("Channel presets", "Plugin presets/Generators")
    return _pick(itertools.chain(_flex(), files), query)


def find_effect_presets(query: str = "") -> list[Item]:
    """Presets of effects, filed by the effect's name."""
    return _pick(_files("Plugin presets/Effects"), query)


def _browser_folders() -> Iterator[Path]:
    """Folders the user added to FL's browser."""
    for version in app.registry_versions():
        try:
            key = rf"Software\Image-Line\{version}\Search paths"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
                values = [
                    winreg.EnumValue(handle, i)[1] for i in range(winreg.QueryInfoKey(handle)[1])
                ]
        except OSError:
            continue
        for value in values:  # each looks like "C:\Folder\",number
            found = re.match(r'"([^"]+)"', str(value))
            if found:
                yield Path(found.group(1))


def find_samples(query: str = "", folder: str | None = None) -> list[Item]:
    """Audio files in FL's packs and the browser's folders, or below one folder."""
    roots = [Path(folder)] if folder else [*_browser_folders(), patches_dir() / "Packs"]

    def items() -> Iterator[Item]:
        for root in dict.fromkeys(roots):
            for directory, _, files in os.walk(root):
                place = Path(root.name, os.path.relpath(directory, root)).as_posix()
                for name in files:
                    if name.lower().endswith(AUDIO_TYPES):
                        yield Item(name, place, Path(directory, name))

    return _pick(items(), query)


def _resolve(name: str, kind: str, presets: Callable[[str], list[Item]]) -> Path:
    """The .fst for a preset file, a plugin's name or a preset's name or "folder/name".

    For a FLEX preset the path is the one _flex gives it.
    """
    other = "effect" if kind == "instrument" else "instrument"
    if name.lower().endswith(".fst"):
        path = Path(name).resolve()
        if not path.is_file():
            raise ValueError(f"No such preset: {path}")
        # FL would load it where such plugins belong, not where it was asked for
        if PRESET_FOLDERS[other] & {part.lower() for part in path.parts}:
            tool = "fl_add_channel" if other == "instrument" else "fl_load_effect"
            raise ValueError(f"That is an {other} preset. Use {tool} for {other}s.")
        return path
    wanted = name.lower().strip()
    plugins = find_plugins(name, kind)
    found = plugins + presets(name)
    if not found:
        raise ValueError(f"No installed {kind} or {kind} preset matches {name!r}")
    # Many plugins have a preset of the same name, so a plugin's own name wins
    for item in plugins:
        if item.name.lower() == wanted:
            return item.path
    choice = (
        [item for item in found if f"{item.folder}/{item.name}".lower() == wanted][:1]
        or [item for item in found if item.name.lower() == wanted]
        or found
    )
    if len(choice) > 1:
        names = ", ".join(f"{item.folder}/{item.name}" for item in choice[:15])
        raise ValueError(f"{name!r} matches several, use one of: {names}")
    return choice[0].path


def resolve_instrument(name: str) -> Path:
    return _resolve(name, "instrument", find_presets)


def resolve_effect(name: str) -> Path:
    return _resolve(name, "effect", find_effect_presets)
