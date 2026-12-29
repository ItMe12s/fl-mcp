"""What is installed: plugins, presets and samples."""

from __future__ import annotations

import os
import re
import winreg
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from fl_studio_mcp import app
from fl_studio_mcp.link import settings_dir

AUDIO_TYPES = (".wav", ".mp3", ".ogg", ".flac")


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
    return sorted(found, key=lambda i: (
        i.name.lower() != wanted, not i.name.lower().startswith(wanted), i.name.lower()
    ))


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
                for path in sorted(base.rglob("*.fst")):
                    # The Plugin Manager marks 64-bit builds: "Fruity Reeverb 2_x64"
                    name = re.sub(r"[ _]?\(?x64\)?$", "", path.stem, flags=re.IGNORECASE)
                    if (folder_kind, name.lower()) not in seen:
                        seen.add((folder_kind, name.lower()))
                        place = path.relative_to(base).parent.as_posix()
                        yield Item(name.strip(), f"{folder_kind}/{place}".removesuffix("/."), path)

    return _pick(items(), query)


def _presets(query: str, *folders: str) -> list[Item]:
    """The .fst files below these folders of FL's and the user's presets."""

    def items() -> Iterator[Item]:
        for root in (presets_dir(), patches_dir()):
            for base in (root / folder for folder in folders):
                for path in sorted(base.rglob("*.fst")):
                    yield Item(path.stem, path.relative_to(base).parent.as_posix(), path)

    return _pick(items(), query)


def find_presets(query: str = "") -> list[Item]:
    """Presets of instruments and channels."""
    return _presets(query, "Channel presets", "Plugin presets/Generators")


def find_effect_presets(query: str = "") -> list[Item]:
    """Presets of effects, filed by the effect's name."""
    return _presets(query, "Plugin presets/Effects")


def _browser_folders() -> Iterator[Path]:
    """Folders the user added to FL's browser."""
    for version in app.registry_versions():
        try:
            key = rf"Software\Image-Line\{version}\Search paths"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
                values = [winreg.EnumValue(handle, i)[1]
                          for i in range(winreg.QueryInfoKey(handle)[1])]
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


def resolve_instrument(name: str) -> Path:
    """The .fst for a preset file, an instrument's name or a preset's name."""
    if name.lower().endswith(".fst"):
        path = Path(name).resolve()
        if not path.is_file():
            raise ValueError(f"No such preset: {path}")
        # An effect preset would land in a mixer slot instead
        if any(part.lower() == "effects" for part in path.parts):
            raise ValueError("That is an effect preset. Use fl_load_effect for effects.")
        return path
    found = find_plugins(name, "instrument") + find_presets(name)
    exact = [item for item in found if item.name.lower() == name.lower().strip()]
    if not exact and len(found) != 1:
        names = ", ".join(item.name for item in found[:8]) or "nothing similar"
        raise ValueError(f"No instrument or preset is exactly {name!r}. Found: {names}")
    return (exact or found)[0].path


def resolve_effect(name: str) -> Path:
    """The .fst for a preset file, an effect's name or an effect preset's name."""
    if name.lower().endswith(".fst"):
        path = Path(name).resolve()
        if not path.is_file():
            raise ValueError(f"No such preset: {path}")
        parts = {part.lower() for part in path.parts}
        if parts & {"generators", "channel presets"}:
            raise ValueError("That is an instrument preset. Use fl_add_channel for instruments.")
        return path
    plugins = find_plugins(name, "effect")
    found = plugins + find_effect_presets(name)
    wanted = name.lower().strip()
    exact = [item for item in found if item.name.lower() == wanted]
    if not found:
        raise ValueError(f"No installed effect or effect preset matches {name!r}")
    # Many effects have a preset of the same name, so only a plugin's own name wins outright
    choice = exact or found
    if len(choice) > 1 and not (exact and exact[0] in plugins):
        names = ", ".join(f"{item.folder}/{item.name}" for item in choice[:15])
        raise ValueError(f"{name!r} matches several, add the effect's name or use one of: {names}")
    return choice[0].path
