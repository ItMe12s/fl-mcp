"""Sound design: envelopes, LFOs, filter and sample settings; moving effects."""

from fl_mcp.core import tool
from fl_mcp.flp import FlpProject, mixer, sampler
from fl_mcp.live.link import command
from fl_mcp.live.project import edit_open_project, read_open_project


def _report(project: FlpProject, channel: int) -> dict:
    sound = sampler.read(project, channel)
    # An LFO works without its envelope
    if "envelopes" in sound:
        sound["envelopes"] = {
            name: envelope
            for name, envelope in sound["envelopes"].items()
            if envelope["enabled"] or envelope.get("lfo_amount") or envelope.get("lfo_cents")
        }
    return {"channel": channel, **sound}


@tool(reads=True)
def fl_get_sound(channel: int) -> dict:
    """Read a channel's envelopes and LFOs in use, filter, echo, arpeggiator and sample settings.
    Fails while there are unsaved changes. A plugin's own sound is in fl_get_plugin.

    Args:
        channel: Channel index.
    """
    return _report(read_open_project(), channel)


@tool
def fl_set_sound(channel: int, settings: dict) -> dict:
    """Shape a channel's sound. Reloads the project. Returns those set.

    Envelopes and filter work on samplers, audio clips and FL's classic generators (3x Osc, Fruity
    DX10, Slicer, Granulizer); other plugins have their own in fl_set_plugin.

    Args:
        channel: Channel index.
        settings: Any of these, named as in fl_get_sound:
            envelopes: {"volume" | "pitch" | "cutoff" | "resonance" | "pan": {...}} with
            delay_ms, attack_ms, hold_ms, decay_ms, release_ms (0-64000), sustain (0-1), amount
            (-1 to 1, how far it moves filter or pan), lfo_amount (-1 to 1); for pitch these two
            are amount_cents and lfo_cents (-4800 to 4800). Also
            lfo_period_ms, lfo_delay_ms, lfo_attack_ms, lfo_shape (sine, triangle, pulse),
            enabled. Setting one without lfo_ turns that envelope on;
            times left out keep FL's defaults, as attack and hold of 463 ms.
            filter_type (fast_lowpass, lowpass, bandpass, highpass, bandstop, lowpass_x2,
            svf_lowpass, svf_lowpass_x2), filter_cutoff, filter_resonance (0-1).
            echo (0-1, 0 is off), echo_beats (1/48 to 4), echo_count (1-10).
            arp (off, up, down, up_down, up_down_sticky, random), arp_octaves (1-10).
            mono, glide (true or false).
            cut, cut_by (group 0-99, 0 is none): a note ends the sound of every channel whose
            cut_by is its cut. An open hat with cut_by 1 is ended by a closed hat with cut 1.
            For samples: reverse, normalize (true or false), boost, fade_in,
            fade_out, sample_cutoff, sample_resonance (0-1), stretch (length factor
            0.1 to 10, pitch stays), stretch_pitch_cents (-1200 to 1200, length stays).
    """
    if not settings:
        raise ValueError("Nothing to set")

    def change(project: FlpProject) -> dict:
        sampler.write(project, channel, settings)
        now = sampler.read(project, channel)
        out = {"channel": channel}
        out |= {name: now[name] for name in settings if name != "envelopes"}
        for target, given in (settings.get("envelopes") or {}).items():
            names = list(given)
            # Setting anything but the LFO turns the envelope on
            if "enabled" not in names and any(not n.startswith("lfo_") for n in names):
                names.insert(0, "enabled")
            envelope = now["envelopes"][target]
            out.setdefault("envelopes", {})[target] = {n: envelope[n] for n in names}
        return out

    return edit_open_project(change)


@tool
def fl_move_effect(
    track: int, slot: int, to_track: int, to_slot: int | None = None, copy: bool = False
) -> dict:
    """Move or copy an effect with all its settings to another slot. Reloads the project.

    A Fruity Limiter's sidechain is lost if its source is not routed to to_track.

    Args:
        track: Mixer track it is on (0 = master).
        slot: Its slot, 0-9.
        to_track: Mixer track to put it on.
        to_slot: An empty slot (default: the first empty one).
        copy: Keep the original too.
    """
    if to_slot is None:
        used = {effect["slot"] for effect in command("mixer.track", track=to_track)["effects"]}
        to_slot = next((free for free in range(10) if free not in used), None)
        if to_slot is None:
            raise ValueError(f"Mixer track {to_track} has no empty slot")
    edit_open_project(
        lambda p: mixer.copy_effect(p, (track, slot), (to_track, to_slot), move=not copy)
    )
    effects = command("mixer.track", track=to_track)["effects"]
    name = next((effect["name"] for effect in effects if effect["slot"] == to_slot), None)
    return {"track": to_track, "slot": to_slot, "name": name}
