"""MIDI files in beats (quarter notes). Channels are 0-15; channel 9 is drums."""

from __future__ import annotations

from collections import defaultdict, deque
from pathlib import Path

import mido

DRUMS = 9
PPQ = 960


def read_midi(path: str | Path) -> dict:
    """Tempo, time signature and the notes of each track and channel of a MIDI file."""
    try:
        midi = mido.MidiFile(path, clip=True)
    except (EOFError, KeyError, IndexError, OSError, ValueError) as error:
        raise ValueError(f"Cannot read {Path(path).name} as MIDI: {error}") from error
    ticks = midi.ticks_per_beat
    if ticks <= 0 or ticks & 0x8000:
        raise ValueError("MIDI files timed in SMPTE frames are not supported")

    tempo = signature = None
    programs: dict[int, int] = {}  # a type 1 file may set a channel's program in another track
    parts = []
    for track in midi.tracks:
        name, tick = "", 0
        notes, open_notes = defaultdict(list), defaultdict(deque)
        own_programs: dict[int, int] = {}
        for message in track:
            tick += message.time
            if message.type == "track_name":
                name = name or message.name
            elif message.type == "set_tempo" and tempo is None:
                tempo = round(mido.tempo2bpm(message.tempo), 3)
            elif message.type == "time_signature" and signature is None:
                signature = [message.numerator, message.denominator]
            elif message.type == "program_change":
                own_programs.setdefault(message.channel, message.program)
                programs.setdefault(message.channel, message.program)
            elif message.type == "note_on" and message.velocity:
                open_notes[message.channel, message.note].append((tick, message.velocity))
            elif message.type in ("note_on", "note_off"):
                # overlapping notes of one pitch end in the order they started
                started = open_notes[message.channel, message.note]
                if started:
                    notes[message.channel].append((message.note, *started.popleft(), tick))
        for (channel, pitch), started in open_notes.items():
            notes[channel] += [(pitch, on, velocity, tick) for on, velocity in started]
        parts.append((name, notes, own_programs))

    tracks = []
    for name, notes, own_programs in parts:
        for channel in sorted(c for c in notes if notes[c]):
            tracks.append(
                {
                    "name": name,
                    "channel": channel,
                    "program": own_programs.get(channel, programs.get(channel)),
                    "drums": channel == DRUMS,
                    "notes": [
                        {
                            "midi": pitch,
                            "time": on / ticks,
                            "duration": max(off - on, 1) / ticks,
                            "velocity": round(velocity / 127, 4),
                        }
                        for pitch, on, velocity, off in sorted(
                            notes[channel], key=lambda n: (n[1], n[0])
                        )
                    ],
                }
            )
    return {"tempo": tempo or 120.0, "time_signature": signature or [4, 4], "tracks": tracks}


def _events(track: dict, channel: int) -> list[tuple[int, int, mido.Message]]:
    events = []
    for note in track["notes"]:
        pitch, time, duration = note["midi"], note["time"], note["duration"]
        velocity = note.get("velocity", 0.8)
        if not 0 <= pitch <= 127 or time < 0 or duration <= 0 or not 0 <= velocity <= 1:
            raise ValueError(f"Bad note: {note}")
        on = round(time * PPQ)
        off = max(round((time + duration) * PPQ), on + 1)
        level = max(1, round(velocity * 127))  # velocity 0 would mean note off
        events.append((on, 1, mido.Message("note_on", channel=channel, note=pitch, velocity=level)))
        events.append((off, 0, mido.Message("note_off", channel=channel, note=pitch)))
    # at one tick the ends come first, so a repeated note is not cut off by the one before
    return sorted(events, key=lambda e: e[:2])


def write_midi(
    path: str | Path,
    tracks: list[dict],
    tempo: float = 120.0,
    time_signature: list[int] | tuple[int, int] = (4, 4),
    *,
    overwrite: bool = False,
) -> Path:
    """Write a type 1 MIDI file from tracks shaped like read_midi returns them."""
    path = Path(path).resolve()
    if path.exists() and not overwrite:
        raise ValueError(f"{path} exists. Pass overwrite=True to replace it")
    numerator, denominator = time_signature
    if not 4 <= tempo <= 1000:  # 4 BPM is the slowest the file format can hold
        raise ValueError("tempo must be from 4 to 1000 BPM")
    if not 1 <= numerator <= 255 or denominator not in (1, 2, 4, 8, 16, 32):
        raise ValueError(f"Bad time signature: {numerator}/{denominator}")

    midi = mido.MidiFile(type=1, ticks_per_beat=PPQ, charset="utf-8")
    conductor = midi.add_track()
    conductor.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(tempo)))
    conductor.append(
        mido.MetaMessage("time_signature", numerator=numerator, denominator=denominator)
    )

    taken = {t["channel"] for t in tracks if t.get("channel") is not None}
    free = [c for c in range(16) if c != DRUMS and c not in taken]
    for track in tracks:
        channel = track.get("channel")
        if channel is None:
            # past 15 melodic tracks they share the last channel
            channel = DRUMS if track.get("drums") else (free.pop(0) if free else 15)
        if not 0 <= channel <= 15:
            raise ValueError("MIDI channels go from 0 to 15")
        out = midi.add_track()
        if track.get("name"):
            out.append(mido.MetaMessage("track_name", name=track["name"]))
        if track.get("program") is not None:
            out.append(mido.Message("program_change", channel=channel, program=track["program"]))
        now = 0
        for tick, _, message in _events(track, channel):
            out.append(message.copy(time=tick - now))
            now = tick

    path.parent.mkdir(parents=True, exist_ok=True)
    midi.save(path)
    return path
