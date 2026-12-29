"""Finding installed plugins, presets and samples, in folders made up here."""

import struct
from contextlib import nullcontext

import pytest

from fl_mcp.live import app, library


@pytest.fixture
def installed(monkeypatch, tmp_path):
    """A user folder and an FL program folder with a few files."""
    user = tmp_path / "user" / "FL Studio"
    program = tmp_path / "program"
    monkeypatch.setenv("FL_MCP_SETTINGS_DIR", str(user / "Settings"))
    monkeypatch.setattr(app, "find_fl_exe", lambda: program / "FL64.exe")
    monkeypatch.setattr(app, "registry_versions", list)

    def add(*names):
        for name in names:
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x")

    database = "user/FL Studio/Presets/Plugin database"
    add(
        f"{database}/Installed/Effects/Fruity/Fruity Reeverb 2_x64.fst",
        f"{database}/Installed/Generators/VST/Sytrus.fst",
        f"{database}/Installed/Generators/VST3/Serum (x64).fst",
        f"{database}/Effects/Reverb/Fruity Reeverb 2.fst",
        f"{database}/Generators/Synth/Sytrus.fst",
        f"{database}/Generators/Synth/Sytrus Lite.fst",
        "program/Data/Patches/Channel presets/Bass/Warm Bass.fst",
        "user/FL Studio/Presets/Plugin presets/Generators/Sytrus/Warm Pad.fst",
        "program/Data/Patches/Packs/Drums/Kicks/Kick 1.wav",
        "program/Data/Patches/Packs/Drums/Snare.OGG",
        "program/Data/Patches/Packs/Drums/Tom.wv",
        "program/Data/Patches/Packs/Drums/notes.txt",
    )
    return tmp_path


def names(items) -> list[str]:
    return [item.name for item in items]


def flex_pack(path, *entries):
    """A FLEX pack with these entries in its index and nothing behind it."""
    data = bytes.fromhex("00000002") + struct.pack(">I", len(entries))
    for entry in entries:
        name = entry.encode() + b"\0"
        data += struct.pack(">I", len(name)) + name + bytes(16)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def test_each_plugin_is_listed_once_without_its_bit_mark(installed):
    found = library.find_plugins()
    assert names(found) == ["Fruity Reeverb 2", "Serum", "Sytrus", "Sytrus Lite"]
    assert found[0].folder == "effect/Fruity"
    assert names(library.find_plugins(kind="effect")) == ["Fruity Reeverb 2"]
    assert names(library.find_plugins("sytrus", "instrument")) == ["Sytrus", "Sytrus Lite"]


def test_presets_are_found_by_name_and_folder(installed):
    assert names(library.find_presets("warm")) == ["Warm Bass", "Warm Pad"]
    assert names(library.find_presets("SYTRUS warm")) == ["Warm Pad"]
    assert names(library.find_presets("warm pad")) == ["Warm Pad"]


def test_flex_presets_come_from_the_index_of_their_packs(installed):
    own = installed / "program/Data/Patches/Packs/FLEX/Packs/Essential Strings.flexpack"
    flex_pack(own, "Violins Sustain.flexpreset", "Violins Sustain.wav", "Warm Pad.flexpreset")
    users = installed / "user/FLEX/Packs"
    flex_pack(users / "Core Bass.flex2pack", "BAS Deep.flex2preset", "samples.index")
    (users / "Half.flexpack").write_bytes(b"\0\0\0\2\0")

    [found] = library.find_presets("violins sustain")
    assert (found.folder, found.name) == ("FLEX/Essential Strings", "Violins Sustain")
    assert library.resolve_instrument("FLEX/Essential Strings/Violins Sustain") == own / found.name
    assert library.resolve_instrument("bas deep").parent.name == "Core Bass.flex2pack"
    # A file preset of the same name stays loadable as before
    with pytest.raises(ValueError, match="FLEX/Essential Strings/Warm Pad, Sytrus/Warm Pad"):
        library.resolve_instrument("warm pad")
    assert library.resolve_instrument("Sytrus/Warm Pad").name == "Warm Pad.fst"


def test_effects_resolve_to_a_plugin_or_a_preset(installed):
    for effect in ("Fruity Reeverb 2", "Fruity Delay 3"):
        for name in ("Default", "Large " + effect[-1]):
            path = installed / f"program/Data/Patches/Plugin presets/Effects/{effect}/{name}.fst"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x")
    mine = installed / "user/FL Studio/Presets/Plugin presets/Effects/Fruity Delay 3/Slap.fst"
    mine.parent.mkdir(parents=True)
    mine.write_bytes(b"x")

    assert names(library.find_effect_presets("delay")) == ["Default", "Large 3", "Slap"]
    assert names(library.find_presets("large")) == []
    assert library.resolve_effect("fruity reeverb 2").name == "Fruity Reeverb 2_x64.fst"
    assert library.resolve_effect("slap") == mine
    # The whole name decides, though "Slap Back" has it too
    mine.with_name("Slap Back.fst").write_bytes(b"x")
    assert library.resolve_effect("Fruity Delay 3/Slap") == mine
    assert library.resolve_effect("delay default").parent.name == "Fruity Delay 3"
    assert library.resolve_effect(str(mine)) == mine
    with pytest.raises(ValueError, match="Fruity Delay 3/Default"):
        library.resolve_effect("Default")
    with pytest.raises(ValueError, match="No installed effect"):
        library.resolve_effect("Sytrus")
    preset = installed / "program/Data/Patches/Channel presets/Bass/Warm Bass.fst"
    with pytest.raises(ValueError, match="instrument preset"):
        library.resolve_effect(str(preset))


def test_samples_of_the_packs_or_below_one_folder(installed):
    assert names(library.find_samples()) == ["Kick 1.wav", "Snare.OGG", "Tom.wv"]
    assert names(library.find_samples("kicks drums")) == ["Kick 1.wav"]
    drums = installed / "program/Data/Patches/Packs/Drums/Kicks"
    assert names(library.find_samples(folder=str(drums))) == ["Kick 1.wav"]


def test_folders_of_the_browser_are_searched(installed, monkeypatch):
    mine = installed / "mine"
    mine.mkdir()
    (mine / "boom.flac").write_bytes(b"x")
    values = [f'"{mine}\\",3', "junk"]
    monkeypatch.setattr(app, "registry_versions", lambda: ["FL Studio 26"])
    monkeypatch.setattr(library.winreg, "OpenKey", lambda *_: nullcontext())
    monkeypatch.setattr(library.winreg, "QueryInfoKey", lambda _: (0, len(values), 0))
    monkeypatch.setattr(library.winreg, "EnumValue", lambda _, i: ("n", values[i], 1))
    assert names(library.find_samples("boom")) == ["boom.flac"]


@pytest.mark.parametrize(
    ("asked", "file"),
    [
        ("sytrus", "Sytrus.fst"),  # exact, though "Sytrus Lite" matches too
        ("warm pad", "Warm Pad.fst"),
        ("serum", "Serum (x64).fst"),
        ("Lite", "Sytrus Lite.fst"),  # the only match
    ],
)
def test_an_instrument_is_resolved_by_name(installed, asked, file):
    assert library.resolve_instrument(asked).name == file


@pytest.mark.parametrize(
    ("asked", "message"),
    [
        ("warm", "Warm Bass"),
        ("nothing like it", "No installed instrument"),
        ("Reeverb", "No installed instrument"),  # an effect is no instrument
        ("gone.fst", "No such preset"),
    ],
)
def test_an_unclear_name_is_refused(installed, asked, message):
    with pytest.raises(ValueError, match=message):
        library.resolve_instrument(asked)


def test_an_effect_preset_is_refused(tmp_path):
    path = tmp_path / "Effects" / "Reverb.fst"
    path.parent.mkdir()
    path.write_bytes(b"x")
    with pytest.raises(ValueError, match="effect"):
        library.resolve_instrument(str(path))
