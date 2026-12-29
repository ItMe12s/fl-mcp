"""Chord progressions and humanizing. Pure note math."""

import random
import re

PITCHES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
SCALES = {
    "major": (0, 2, 4, 5, 7, 9, 11),
    "minor": (0, 2, 3, 5, 7, 8, 10),
    "harmonic_minor": (0, 2, 3, 5, 7, 8, 11),
    "dorian": (0, 2, 3, 5, 7, 9, 10),
    "phrygian": (0, 1, 3, 5, 7, 8, 10),
    "lydian": (0, 2, 4, 6, 7, 9, 11),
    "mixolydian": (0, 2, 4, 5, 7, 9, 10),
    "locrian": (0, 1, 3, 5, 6, 8, 10),
}
DEGREES = ("i", "ii", "iii", "iv", "v", "vi", "vii")
VOICES = {"": 3, "7": 4, "9": 5}  # stacked thirds


def _root(key: str) -> int:
    match = re.fullmatch(r"([A-Ga-g])([#b]?)", key.strip())
    if not match:
        raise ValueError(f"Unknown key {key!r}, use C, F#, Bb and so on")
    return (PITCHES[match[1].upper()] + {"": 0, "#": 1, "b": -1}[match[2]]) % 12


def _chord(symbol: int | str) -> tuple[int, int]:
    """Scale degree from 0 and number of voices of "ii", "V7", "i9" or 1 to 7."""
    match = re.fullmatch(r"([1-7]|[iv]+)([79]?)", str(symbol).strip().lower())
    if match and match[1] in DEGREES:
        return DEGREES.index(match[1]), VOICES[match[2]]
    if match and match[1].isdigit():
        return int(match[1]) - 1, VOICES[match[2]]
    raise ValueError(f"Cannot read chord {symbol!r}, use 1-7 or numerals like ii, V7, i9")


def progression(
    key: str,
    scale: str,
    chords: list[int | str],
    octave: int = 4,
    beats: float = 4.0,
    start: float = 0.0,
    velocity: float = 0.8,
) -> list[dict]:
    """Diatonic chords one after another. The scale decides major or minor, not the letters."""
    if scale not in SCALES:
        raise ValueError(f"Unknown scale {scale!r}, use one of {', '.join(SCALES)}")
    if not chords or beats <= 0:
        raise ValueError("Give at least one chord and a positive length")
    steps = SCALES[scale]
    base = (octave + 1) * 12 + _root(key)
    notes = []
    for n, symbol in enumerate(chords):
        degree, voices = _chord(symbol)
        for third in range(voices):
            octaves, step = divmod(degree + 2 * third, 7)
            midi = base + steps[step] + 12 * octaves
            if not 0 <= midi <= 127:
                raise ValueError(f"Chord {symbol} leaves the MIDI range, change the octave")
            notes.append(
                {
                    "midi": midi,
                    "time": start + n * beats,
                    "duration": beats,
                    "velocity": velocity,
                }
            )
    return notes


def humanize(
    notes: list[dict],
    velocity: float = 0.06,
    timing: float = 0.02,
    swing: float = 0.0,
    grid: float = 0.25,
    seed: int | None = None,
) -> list[dict]:
    """Copies of the notes with random velocity and timing changes, and swing.

    Swing moves notes on every second grid step later, by half a step at 1.0. No note moves
    past the end it had, so a pattern keeps its length.
    """
    if velocity < 0 or timing < 0 or grid <= 0 or not 0 <= swing <= 1:
        raise ValueError("velocity and timing must be 0 or more, grid positive, swing 0 to 1")
    rng = random.Random(seed)
    out = []
    for note in notes:
        time = note["time"]
        step = round(time / grid)
        # Only notes that sit on the grid
        if swing and step % 2 and abs(time - step * grid) < grid / 8:
            time = (step + swing / 2) * grid
        time = max(0.0, time + rng.uniform(-timing, timing))
        level = min(1.0, max(0.05, note["velocity"] + rng.uniform(-velocity, velocity)))
        end = note["time"] + note["duration"]
        duration = min(note["duration"], max(end - time, 0.01)) if note["duration"] else 0
        out.append({**note, "time": time, "duration": duration, "velocity": level})
    return out
