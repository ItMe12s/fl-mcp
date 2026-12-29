"""Test signals for the audio tests."""

import math
import random
import shutil
import wave
from array import array
from pathlib import Path

import pytest

from fl_mcp.audio import ffmpeg

needs_ffmpeg = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg is not installed"
)
RATE = 48000


def write(path: Path, *channels: list[float], rate: int = RATE) -> Path:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(len(channels))
        out.setsampwidth(2)
        out.setframerate(rate)
        frames = zip(*channels, strict=True)
        ints = (max(-32768, min(32767, round(x * 32767))) for f in frames for x in f)
        out.writeframes(array("h", ints).tobytes())
    return path


def sine(seconds: float, hz: float = 1000, level: float = -20, rate: int = RATE) -> list[float]:
    amp = 10 ** (level / 20)
    return [amp * math.sin(2 * math.pi * hz * i / rate) for i in range(round(seconds * rate))]


def hit(seconds: float, at: float, level: float = 0.8, length: float = 0.08) -> list[float]:
    """Noise burst that decays, starting at `at`."""
    noise = random.Random(1)
    start = round(at * RATE)
    out = [0.0] * round(seconds * RATE)
    for i in range(min(round(length * RATE), len(out) - start)):
        out[start + i] = level * noise.uniform(-1, 1) * math.exp(-i / (length * RATE / 4))
    return out


def samples(path: Path) -> list[float]:
    return list(ffmpeg._decode(path)[0])
