"""Envelopes, LFOs, filter, echo and sample settings of a channel.

FL's API reaches none of these. The layouts were found by rendering changed projects with FL
26.2.3 and measuring the sound, of sampler channels and 3x Osc.
"""

import math
import struct

from fl_mcp.flp import events as ev
from fl_mcp.flp.events import FlpError
from fl_mcp.flp.project import FlpProject

FX_FLAGS = 70
CUTOFF, BOOST, FADE_OUT, FADE_IN, RESONANCE = 71, 74, 75, 76, 83
CUT = 132
ECHO = 209
SAMPLER = 215
ENVELOPE = 218  # one per target, in this order
GLIDE = 221

TARGETS = ("pan", "volume", "cutoff", "resonance", "pitch")
FILTERS = (
    "fast_lowpass",
    "lowpass",
    "bandpass",
    "highpass",
    "bandstop",
    "lowpass_x2",
    "svf_lowpass",
    "svf_lowpass_x2",
)
ARP = ("off", "up", "down", "up_down", "up_down_sticky", "random")
LFO_SHAPES = ("sine", "triangle", "pulse")
ECHO_BEAT = 192
KNOB = 128
PITCH_CENTS = 4800
ENVELOPE_SIZE = 68


def _to_ms(value: int) -> float:
    """FL's time knobs, measured from 0 to 64 s: attack, hold, decay, release, delay, LFO."""
    return 64.06 * (1000 ** (value / 65536) - 1)


def _from_ms(ms: float) -> int:
    if not 0 <= ms <= 64000:
        raise FlpError(f"Times must be from 0 to 64000 ms, got {ms}")
    return min(65536, max(100, round(65536 * math.log(ms / 64.06 + 1, 1000))))


class _Number:
    """A stored number, shown divided by `full` and limited to low..high."""

    def __init__(
        self,
        event: int,
        at: int,
        layout: str = "<i",
        full: float = 1,
        low: float = 0,
        high: float = 1,
        zero: int = 0,
    ) -> None:
        self.event, self.at, self.layout = event, at, layout
        self.full, self.low, self.high, self.zero = full, low, high, zero

    def show(self, raw: int):
        value = (raw - self.zero) / self.full
        return int(value) if self.full == 1 else round(value, 3)

    def store(self, value) -> int:
        if not self.low <= value <= self.high:
            raise FlpError(f"must be from {self.low:g} to {self.high:g}, got {value}")
        if self.full == 1 and value != int(value):
            raise FlpError(f"must be a whole number, got {value}")
        return round(value * self.full) + self.zero


class _Time(_Number):
    def show(self, raw: int) -> float:
        return round(_to_ms(raw), 1)

    def store(self, value) -> int:
        return _from_ms(value)


class _Choice(_Number):
    def __init__(self, event: int, at: int, names: tuple[str, ...]) -> None:
        super().__init__(event, at)
        self.names = names

    def show(self, raw: int):
        return self.names[raw] if 0 <= raw < len(self.names) else raw

    def store(self, value) -> int:
        if value not in self.names:
            raise FlpError(f"must be one of {', '.join(self.names)}, got {value!r}")
        return self.names.index(value)


class _Flag(_Number):
    """One bit of a stored number."""

    def __init__(self, event: int, at: int, layout: str, bit: int) -> None:
        super().__init__(event, at, layout)
        self.bit = bit


FIELDS: dict[str, _Number] = {
    "filter_type": _Choice(ev.CHANNEL_LEVELS, 20, FILTERS),
    "filter_cutoff": _Number(ev.CHANNEL_LEVELS, 12, full=256),
    "filter_resonance": _Number(ev.CHANNEL_LEVELS, 16, full=256),
    "reverse": _Flag(FX_FLAGS, 0, "<H", 2),
    "normalize": _Flag(SAMPLER, 80, "<B", 1),
    "boost": _Number(BOOST, 0, "<H", full=256),
    "fade_in": _Number(FADE_IN, 0, "<H", full=1024),
    "fade_out": _Number(FADE_OUT, 0, "<H", full=1024),
    "sample_cutoff": _Number(CUTOFF, 0, "<H", full=1024),
    "sample_resonance": _Number(RESONANCE, 0, "<H", full=1024),
    "stretch_pitch_cents": _Number(SAMPLER, 100, low=-1200, high=1200),
    "mono": _Flag(GLIDE, 8, "<B", 2),
    "glide": _Flag(GLIDE, 8, "<B", 1),
    "arp": _Choice(SAMPLER, 40, ARP),
    "arp_octaves": _Number(SAMPLER, 44, low=1, high=10),
    "cut": _Number(CUT, 0, "<H", high=99),
    "cut_by": _Number(CUT, 2, "<H", high=99),
    "echo": _Number(ECHO, 0, full=12800),
    "echo_beats": _Number(ECHO, 16, full=ECHO_BEAT, low=1 / 48, high=4),
    "echo_count": _Number(ECHO, 12, low=1, high=10),
}
ENVELOPE_FIELDS: dict[str, _Number] = {
    "delay_ms": _Time(ENVELOPE, 8),
    "attack_ms": _Time(ENVELOPE, 12),
    "hold_ms": _Time(ENVELOPE, 16),
    "decay_ms": _Time(ENVELOPE, 20),
    "sustain": _Number(ENVELOPE, 24, full=KNOB),
    "release_ms": _Time(ENVELOPE, 28),
    "amount": _Number(ENVELOPE, 32, full=KNOB, low=-1),
    "lfo_delay_ms": _Time(ENVELOPE, 36),
    "lfo_attack_ms": _Time(ENVELOPE, 40),
    "lfo_amount": _Number(ENVELOPE, 44, full=KNOB, low=-1),
    "lfo_period_ms": _Time(ENVELOPE, 48),
    "lfo_shape": _Choice(ENVELOPE, 52, LFO_SHAPES),
}
ENABLED = _Number(ENVELOPE, 4)
STRETCH_MULTIPLIER = _Number(SAMPLER, 104)
STRETCH_MODE = _Number(SAMPLER, 108)
FILTER_FIELDS = {"filter_type", "filter_cutoff", "filter_resonance"}
FILTER_AT, FILTER_SIZE = 12, 12  # cutoff, resonance and type in CHANNEL_LEVELS
FILTER_IN_COPY = 8  # from the end of a plugin's envelopes to its filter


def _envelope_fields(target: str) -> dict[str, _Number]:
    if target != "pitch":
        return ENVELOPE_FIELDS
    # Stored in cents, unlike the others
    fields = {name: f for name, f in ENVELOPE_FIELDS.items() if not name.endswith("amount")}
    return fields | {
        "amount_cents": _Number(ENVELOPE, 32, low=-PITCH_CENTS, high=PITCH_CENTS),
        "lfo_cents": _Number(ENVELOPE, 44, low=-PITCH_CENTS, high=PITCH_CENTS),
    }


def _raw(data: bytes, field: _Number) -> int:
    return struct.unpack_from(field.layout, data, field.at)[0]


def _put(data: bytearray, name: str, field: _Number, value) -> None:
    if isinstance(field, _Flag):
        if not isinstance(value, bool):
            raise FlpError(f"{name} must be true or false, got {value!r}")
        raw = _raw(data, field)
        raw = raw | field.bit if value else raw & ~field.bit
    else:
        try:
            raw = field.store(value)
        except FlpError as error:
            raise FlpError(f"{name} {error}") from None
    struct.pack_into(field.layout, data, field.at, raw)


def _find_copy(state: bytes) -> int | None:
    """Where a plugin's state holds its own five envelopes, which the filter follows.

    3x Osc, Fruity DX10, Slicer and Granulizer play from this copy and ignore the channel's
    events. Other plugins have no such copy, and no use for FL's envelopes.
    """
    size = ENVELOPE_SIZE
    times = [field.at for field in ENVELOPE_FIELDS.values() if isinstance(field, _Time)]

    def is_envelope(at: int) -> bool:
        return struct.unpack_from("<i", state, at + ENABLED.at)[0] in (-1, 0, 1) and all(
            100 <= struct.unpack_from("<i", state, at + t)[0] <= 65536 for t in times
        )

    # Close to the start in all of them, while a sampler plugin's state can hold megabytes
    state = state[:65536]
    for at in range(len(state) - size * len(TARGETS) - FILTER_IN_COPY - FILTER_SIZE + 1):
        if all(is_envelope(at + size * i) for i in range(len(TARGETS))):
            return at
    return None


class _Sound:
    """The settings of one channel, taken from where FL reads them."""

    def __init__(self, project: FlpProject, channel: int) -> None:
        block = project.channel_block(channel)
        kind = project.channel_type(channel)
        if kind == ev.TYPE_AUTOMATION:
            raise FlpError(f"Channel {channel} is an automation clip")
        self.project = project
        self.at: dict[int, int] = {}
        self.envelopes_at = []
        for k in range(*block):
            event_id = project.events[k][0]
            self.at.setdefault(event_id, k)
            if event_id == ENVELOPE:
                self.envelopes_at.append(k)
        if len(self.envelopes_at) != len(TARGETS) or any(
            field.event not in self.at for field in FIELDS.values()
        ):
            raise FlpError(f"Channel {channel} was saved by an FL Studio that is not known here")
        self.data = {
            event: bytearray(project.events[self.at[event]][1])
            for event in {field.event for field in FIELDS.values()}
        }
        self.envelopes = [bytearray(project.events[k][1]) for k in self.envelopes_at]

        self.has_envelopes = kind != ev.TYPE_INSTRUMENT
        self.copy_at = None
        if kind == ev.TYPE_INSTRUMENT and ev.PLUGIN_STATE in self.at:
            state = project.events[self.at[ev.PLUGIN_STATE]][1]
            self.copy_at = _find_copy(state)
            if self.copy_at is not None:
                self.has_envelopes = True
                end = self.copy_at + ENVELOPE_SIZE * len(TARGETS)
                self.envelopes = ev.split(state[self.copy_at : end], ENVELOPE_SIZE)
                start = end + FILTER_IN_COPY
                self.data[ev.CHANNEL_LEVELS][FILTER_AT : FILTER_AT + FILTER_SIZE] = state[
                    start : start + FILTER_SIZE
                ]

    def store(self) -> None:
        def put(k: int, data: bytes) -> None:
            self.project.events[k] = (self.project.events[k][0], bytes(data))

        for event, data in self.data.items():
            put(self.at[event], data)
        for k, data in zip(self.envelopes_at, self.envelopes, strict=True):
            put(k, data)
        if self.copy_at is not None:
            k = self.at[ev.PLUGIN_STATE]
            state = bytearray(self.project.events[k][1])
            end = self.copy_at + ENVELOPE_SIZE * len(TARGETS)
            state[self.copy_at : end] = b"".join(self.envelopes)
            start = end + FILTER_IN_COPY
            levels = self.data[ev.CHANNEL_LEVELS]
            state[start : start + FILTER_SIZE] = levels[FILTER_AT : FILTER_AT + FILTER_SIZE]
            put(k, state)


def read(project: FlpProject, channel: int) -> dict:
    """All settings. A plugin that ignores FL's envelopes and filter has none of these."""
    sound = _Sound(project, channel)
    out: dict = {}
    for name, field in FIELDS.items():
        if name in FILTER_FIELDS and not sound.has_envelopes:
            continue
        raw = _raw(sound.data[field.event], field)
        out[name] = bool(raw & field.bit) if isinstance(field, _Flag) else field.show(raw)
    # Kept as a power of two: 10000 is one octave
    out["stretch"] = round(2 ** (_raw(sound.data[SAMPLER], STRETCH_MULTIPLIER) / 10000), 4)
    if sound.has_envelopes:
        out["envelopes"] = {
            target: {"enabled": _raw(data, ENABLED) != 0}
            | {
                name: field.show(_raw(data, field))
                for name, field in _envelope_fields(target).items()
            }
            for target, data in zip(TARGETS, sound.envelopes, strict=True)
        }
    return out


def write(project: FlpProject, channel: int, settings: dict) -> None:
    """Change settings named as `read` shows them; an envelope that is set is switched on."""
    sound = _Sound(project, channel)
    settings = dict(settings)
    envelopes = settings.pop("envelopes", None) or {}
    if not sound.has_envelopes and (envelopes or FILTER_FIELDS & set(settings)):
        raise FlpError(
            f"The plugin of channel {channel} ignores FL's envelopes and filter. Set its own "
            "parameters with fl_set_plugin"
        )
    for target, changes in envelopes.items():
        if target not in TARGETS:
            raise FlpError(f"No envelope {target!r}; there are {', '.join(TARGETS)}")
        data = sound.envelopes[TARGETS.index(target)]
        fields = _envelope_fields(target)
        if any(not name.startswith("lfo_") for name in changes):
            # FL writes -1 for on
            struct.pack_into("<i", data, ENABLED.at, -1 if changes.get("enabled", True) else 0)
        for name, value in changes.items():
            if name == "enabled":
                continue
            if name not in fields:
                raise FlpError(f"No {target} envelope setting {name!r}; there are {[*fields]}")
            _put(data, name, fields[name], value)
    stretch = settings.pop("stretch", None)
    if stretch is not None:
        if not 0.1 <= stretch <= 10:
            raise FlpError(f"stretch must be from 0.1 to 10, got {stretch}")
        struct.pack_into(
            "<i", sound.data[SAMPLER], STRETCH_MULTIPLIER.at, round(math.log2(stretch) * 10000)
        )
    if stretch is not None or "stretch_pitch_cents" in settings:
        # Mode 0 resamples, which would change pitch with length and ignore the pitch setting
        struct.pack_into("<i", sound.data[SAMPLER], STRETCH_MODE.at, 1)
    for name, value in settings.items():
        if name not in FIELDS:
            raise FlpError(f"No sound setting {name!r}; there are {[*FIELDS, 'stretch']}")
        _put(sound.data[FIELDS[name].event], name, FIELDS[name], value)
    sound.store()
