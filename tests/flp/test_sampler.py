"""Envelopes, LFOs, filter and sample settings: what is written is what is read."""

import struct

import pytest

from fl_mcp.flp import FlpError, FlpProject, automation, sampler
from fl_mcp.flp import events as ev
from tests.flp.test_flp import REAL_FILES, needs_fl
from tests.flp_builder import build, project, reload

TIMES = [name for name, field in sampler.ENVELOPE_FIELDS.items() if name.endswith("_ms")]
TIMED = [0, 0.3, 1, 7.5, 100, 463, 1000, 4321, 30000, 63999, 64000]


def written(settings: dict) -> dict:
    found = project()
    sampler.write(found, 0, settings)
    return sampler.read(reload(found), 0)


def limits(field: sampler._Number) -> list:
    if isinstance(field, sampler._Flag):
        return [True, False]
    if isinstance(field, sampler._Choice):
        return list(field.names)
    return [field.low, field.high, (field.low + field.high) / 2]


def tolerance(field: sampler._Number) -> float:
    return 0 if field.full == 1 else 0.5 / field.full + 0.0005


@pytest.mark.parametrize("name", list(sampler.FIELDS))
def test_every_setting_round_trips(name):
    field = sampler.FIELDS[name]
    for value in limits(field):
        if field.full == 1 and isinstance(value, float):
            value = int(value)
        found = written({name: value})[name]
        if isinstance(value, str | bool):
            assert found == value
        else:
            assert found == pytest.approx(value, abs=tolerance(field))


@pytest.mark.parametrize("target", sampler.TARGETS)
def test_every_envelope_setting_round_trips_on_its_own_target(target):
    before = sampler.read(project(), 0)["envelopes"]
    for name, field in sampler._envelope_fields(target).items():
        values = TIMED if name in TIMES else limits(field)
        for value in values:
            after = written({"envelopes": {target: {name: value}}})["envelopes"]
            if name in TIMES:
                # The shortest time FL stores is 0.7 ms; above that the knob is within 0.1%
                assert after[target][name] == pytest.approx(value, abs=0.7, rel=0.001)
            elif isinstance(value, str):
                assert after[target][name] == value
            else:
                assert after[target][name] == pytest.approx(value, abs=tolerance(field))
            assert {t: e for t, e in after.items() if t != target} == {
                t: e for t, e in before.items() if t != target
            }


def test_a_shape_setting_switches_the_envelope_on_and_an_lfo_setting_does_not():
    def enabled(changes):
        return written({"envelopes": {"pan": changes}})["envelopes"]["pan"]["enabled"]

    assert enabled({"attack_ms": 5}) is True
    assert enabled({"lfo_amount": 0.5}) is False
    assert enabled({"attack_ms": 5, "enabled": False}) is False
    assert enabled({"enabled": True}) is True


@pytest.mark.parametrize("stretch", [0.1, 0.5, 1, 2, 10])
def test_stretch_round_trips_and_leaves_resampling_mode(stretch):
    found = project()
    sampler.write(found, 0, {"stretch": stretch, "stretch_pitch_cents": -100})
    out = sampler.read(found, 0)
    assert out["stretch"] == pytest.approx(stretch, rel=0.001)
    assert out["stretch_pitch_cents"] == -100
    k = found.find(sampler.SAMPLER, *found.channel_block(0))
    assert struct.unpack_from("<i", found.events[k][1], 108) == (1,)


def test_a_flag_leaves_the_other_bits():
    found = project()
    sampler.write(found, 0, {"mono": True, "glide": True})
    sampler.write(found, 0, {"mono": False})
    out = sampler.read(found, 0)
    assert (out["mono"], out["glide"]) == (False, True)


def test_writing_what_was_read_reads_the_same():
    found = project()
    sampler.write(found, 0, {"echo": 0.5, "envelopes": {"volume": {"attack_ms": 20}}})
    out = sampler.read(found, 0)
    out.pop("stretch")  # setting these switches the stretch mode on purpose
    out.pop("stretch_pitch_cents")
    sampler.write(found, 0, out)
    again = sampler.read(found, 0)
    for target, envelope in out["envelopes"].items():
        # FL's time knobs are finer than the 0.1 ms that is shown
        for name, value in envelope.items():
            expected = value if isinstance(value, str) else pytest.approx(value, rel=0.001)
            assert again["envelopes"][target][name] == expected
    assert {k: again[k] for k in out if k != "envelopes"} == {
        k: v for k, v in out.items() if k != "envelopes"
    }


@pytest.mark.parametrize(
    "settings",
    [
        {"nope": 1},
        {"envelopes": {"volum": {"attack_ms": 1}}},
        {"envelopes": {"volume": {"atack_ms": 1}}},
        {"envelopes": {"volume": {"attack_ms": -1}}},
        {"envelopes": {"volume": {"attack_ms": 64001}}},
        {"envelopes": {"volume": {"attack_ms": float("nan")}}},
        {"envelopes": {"volume": {"sustain": 1.01}}},
        {"envelopes": {"volume": {"amount": -1.01}}},
        {"envelopes": {"volume": {"lfo_shape": "saw"}}},
        {"filter_type": "allpass"},
        {"filter_cutoff": 1.5},
        {"echo_count": 11},
        {"echo_beats": 0},
        {"arp_octaves": 0},
        {"stretch": 0.05},
        {"stretch": 11},
        {"stretch_pitch_cents": 1201},
    ],
)
def test_a_bad_first_setting_changes_nothing(settings):
    found = project()
    with pytest.raises(FlpError):
        sampler.write(found, 0, settings)
    # Envelopes are switched on and the stretch mode is set before the value is checked. That is
    # in memory only: test_file_tools checks that the tool then saves nothing
    if "envelopes" not in settings and "stretch_pitch_cents" not in settings:
        assert found.to_bytes() == build()


def test_an_automation_clip_and_a_missing_channel_are_refused():
    found = project()
    made = automation.create(found, 0, [{"beat": 0, "value": 0}], "a")
    with pytest.raises(FlpError, match="automation"):
        sampler.read(found, made)


def test_a_missing_channel_is_refused():
    with pytest.raises(FlpError, match="No channel 9"):
        sampler.read(project(), 9)


def instrument(state: bytes):
    """The test channel turned into a plugin with this state."""
    found = project()
    found.events[found.find(ev.CHANNEL_TYPE)] = (ev.CHANNEL_TYPE, bytes([ev.TYPE_INSTRUMENT]))
    k = found.find(sampler.ENVELOPE)
    found.events.insert(k, (ev.PLUGIN_STATE, state))
    return found


def test_a_plugin_without_its_own_envelopes_refuses_them():
    found = instrument(bytes(500))
    data = found.to_bytes()
    assert "envelopes" not in sampler.read(found, 0)
    assert "filter_type" not in sampler.read(found, 0)
    for settings in ({"filter_cutoff": 0.5}, {"envelopes": {"volume": {"attack_ms": 1}}}):
        with pytest.raises(FlpError, match="ignores"):
            sampler.write(found, 0, settings)
    assert found.to_bytes() == data


def test_a_classic_generator_is_changed_in_the_channel_and_in_its_state():
    plain = project()
    envelopes = [d for i, d in plain.events if i == sampler.ENVELOPE]
    levels = next(d for i, d in plain.events if i == ev.CHANNEL_LEVELS)
    state = b"head" + b"".join(envelopes) + bytes(8) + levels[12:24] + b"tail"
    found = instrument(state)
    sampler.write(found, 0, {"filter_cutoff": 0.25, "envelopes": {"volume": {"sustain": 0.5}}})
    found = reload(found)

    out = sampler.read(found, 0)
    assert (out["filter_cutoff"], out["envelopes"]["volume"]["sustain"]) == (0.25, 0.5)
    events = [d for i, d in found.events if i == sampler.ENVELOPE]
    mine = next(d for i, d in found.events if i == ev.CHANNEL_LEVELS)
    new = found.events[found.find(ev.PLUGIN_STATE)][1]
    assert events[1] != envelopes[1]
    assert new == b"head" + b"".join(events) + bytes(8) + mine[12:24] + b"tail"
    # volume is the second envelope: enabled (FL writes -1) and sustain, and the filter cutoff
    expected = bytearray(state)
    struct.pack_into("<i", expected, 4 + 68 + 4, -1)
    struct.pack_into("<i", expected, 4 + 68 + 24, 64)
    struct.pack_into("<i", expected, 4 + 5 * 68 + 8, 64)
    assert new == bytes(expected)


def test_pitch_amounts_are_cents():
    out = written({"envelopes": {"pitch": {"amount_cents": -4800, "lfo_cents": 4800}}})
    assert (out["envelopes"]["pitch"]["amount_cents"], out["envelopes"]["pitch"]["lfo_cents"]) == (
        -4800,
        4800,
    )
    assert "amount" not in out["envelopes"]["pitch"]
    for bad in ({"amount_cents": 4801}, {"lfo_cents": -4801}, {"amount": 0.5}):
        with pytest.raises(FlpError):
            written({"envelopes": {"pitch": bad}})


@needs_fl
def test_the_copy_is_found_in_the_demo_songs():
    """3x Osc states of 460 bytes hold it at 96, shorter ones have none."""
    osc, others = set(), set()
    for path in REAL_FILES:
        found = FlpProject.load(path)
        for start, end in found.channel_blocks().values():
            block = dict(found.events[start:end])
            state = block.get(ev.PLUGIN_STATE, b"")
            # Larger states belong to sample players and take seconds each to search
            plugin = block.get(ev.CHANNEL_TYPE) == bytes([ev.TYPE_INSTRUMENT])
            if not plugin or not 0 < len(state) < 5000:
                continue
            name = found.decode(block.get(ev.PLUGIN_ID, b"")).lower()
            at = sampler._find_copy(state)
            if name == "3x osc":
                osc.add((len(state) == 460, at))
            elif at is not None:
                others.add(name)
    assert osc == {(True, 96), (False, None)}
    assert others <= {"fruity dx10", "fruity slicer", "fruity granulizer", "fruit kick"}


def test_the_longest_time_stays_on_the_knob():
    assert sampler._from_ms(64000) <= 65536


def test_a_switch_refuses_a_string():
    with pytest.raises(FlpError):
        sampler.write(project(), 0, {"mono": "false"})


def test_a_count_refuses_a_fraction():
    with pytest.raises(FlpError):
        sampler.write(project(), 0, {"echo_count": 2.5})
