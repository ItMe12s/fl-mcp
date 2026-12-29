"""Levels, trimming and fading of decoded samples."""

import math
from array import array
from pathlib import Path

SILENCE_DB = -60.0


def _amplitude(db: float) -> float:
    return 10 ** (db / 20)


def _db(amplitude: float) -> float | None:
    return round(20 * math.log10(amplitude), 2) if amplitude > 0 else None


def _trim(samples: array, channels: int, threshold_db: float, name) -> tuple[int, int]:
    """First and last-plus-one frame louder than the threshold."""
    limit = _amplitude(threshold_db)
    first = next((i for i, x in enumerate(samples) if abs(x) > limit), None)
    if first is None:
        raise ValueError(f"Nothing in {Path(name).name} is louder than {threshold_db} dBFS")
    last = next(i for i in range(len(samples) - 1, -1, -1) if abs(samples[i]) > limit)
    return first // channels, last // channels + 1


def _fade(samples: array, channels: int, frames: int, *, out: bool) -> None:
    total = len(samples) // channels
    frames = min(frames, total)
    for i in range(frames):
        frame = total - 1 - i if out else i
        for c in range(channels):
            samples[frame * channels + c] *= i / frames
