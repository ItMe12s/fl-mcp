import json
import math
import random
import shutil
import struct
import wave
from array import array
from pathlib import Path

import pytest

from fl_studio_mcp import audio

pytestmark = pytest.mark.skipif(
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
    return list(audio._decode(path)[0])


def test_sine_is_measured_right(tmp_path):
    tone = sine(4)
    got = audio.analyze(write(tmp_path / "a.wav", tone, tone))
    # a 1 kHz sine on both channels reads its peak level in LUFS
    assert got["lufs"] == pytest.approx(-20, abs=0.5)
    assert got["lufs_short_term_max"] == pytest.approx(-20, abs=0.5)
    assert got["phone_lufs"] == pytest.approx(-20, abs=0.5)
    assert got["true_peak_db"] == pytest.approx(-20, abs=0.2)
    assert got["rms_db"] == pytest.approx(-23.01, abs=0.05)
    assert got["bands_db"]["mid"] == pytest.approx(-23, abs=0.5)
    assert got["bands_db"]["sub"] < -80 and got["bands_db"]["air"] < -60
    assert got["stereo_correlation"] == 1 and got["side_to_mid_db"] < -60
    assert got["seconds"] == 4 and got["clipped"] == 0 and not got["silent"]


def test_phone_loudness_is_not_the_full_one(tmp_path):
    got = audio.analyze(write(tmp_path / "bass.wav", sine(1.0, hz=50)))
    assert got["phone_lufs"] is None or got["phone_lufs"] < got["lufs"] - 30


def test_out_of_phase_and_clipping(tmp_path):
    tone = sine(1, level=6)  # over full scale, so the file clips flat
    got = audio.analyze(write(tmp_path / "a.wav", tone, [-x for x in tone]))
    assert got["stereo_correlation"] < -0.99 and got["side_to_mid_db"] > 40
    assert got["clipped"] > 10000


@pytest.mark.parametrize("at", [0.0, 0.7, 1.234])
def test_sync_is_the_start_of_the_hit(tmp_path, at):
    quiet = sine(2, 200, -45)
    mix = [a + b for a, b in zip(quiet, hit(2, at), strict=True)]
    got = audio.analyze(write(tmp_path / "a.wav", mix))
    assert got["sync_seconds"] == pytest.approx(at, abs=0.005)


def test_sync_takes_the_loud_hit_not_the_first(tmp_path):
    mix = [a + b for a, b in zip(hit(2, 0.2, 0.1), hit(2, 1.1, 0.9), strict=True)]
    got = audio.analyze(write(tmp_path / "a.wav", mix))
    assert got["sync_seconds"] == pytest.approx(1.1, abs=0.005)
    assert got["head_silence"] == pytest.approx(0.2, abs=0.002)
    assert got["tail_silence"] > 0.8


def test_very_short_and_silent(tmp_path):
    got = audio.analyze(write(tmp_path / "a.wav", sine(0.1)))
    assert got["lufs"] is None and got["phone_lufs"] is None
    assert got["lufs_momentary_max"] < -20 and got["rms_db"] == pytest.approx(-23, abs=0.1)
    assert got["stereo_correlation"] is None
    got = audio.analyze(write(tmp_path / "b.wav", [0.0] * RATE))
    assert got["silent"] and got["sync_seconds"] is None and got["peak_db"] is None
    assert got["lufs"] is None and got["true_peak_db"] is None


def test_picture_and_difference(tmp_path):
    low = write(tmp_path / "low.wav", sine(1, 100))
    high = write(tmp_path / "high.wav", sine(1, 4000, -30))
    png = audio.picture(low, tmp_path / "p" / "low.png").read_bytes()
    assert struct.unpack(">II", png[16:24]) == (1204, 700)
    got = audio.difference(audio.analyze(low), audio.analyze(high))
    assert got["band_difference_db"]["bass"] > 30 > -30 > got["band_difference_db"]["presence"]


@pytest.mark.parametrize("name", ["a.wav", "a.ogg"])
def test_export_hits_loudness_under_the_ceiling(tmp_path, name):
    silence = [0.0] * RATE
    peaky = [a + b for a, b in zip(sine(4, 300, -28), hit(4, 1, 0.7), strict=True)]
    source = write(tmp_path / "src.wav", silence + peaky + silence)
    original = source.read_bytes()
    got = audio.export(source, tmp_path / "out" / name, lufs=-13, fade_out=0.5)
    assert got["lufs"] == pytest.approx(-13, abs=0.3)
    assert got["true_peak_db"] <= -1
    assert got["seconds"] == pytest.approx(4, abs=0.01)
    assert got["trimmed_head"] == pytest.approx(1, abs=0.001)
    assert got["limited_db"] > 3 and "limiter" in got["warnings"][0]
    assert source.read_bytes() == original
    assert list((tmp_path / "out").iterdir()) == [tmp_path / "out" / name]


def test_export_peak_channels_and_refusals(tmp_path):
    source = write(tmp_path / "src.wav", sine(1, rate=44100), rate=44100)
    target = tmp_path / "out.flac"
    got = audio.export(source, target, peak_db=-6, channels=2, sample_rate=48000)
    assert got["true_peak_db"] == pytest.approx(-6, abs=0.2)
    assert got["channels"] == 2 and got["sample_rate"] == 48000 and got["warnings"] == []
    # mono copied to both sides keeps its level
    assert got["rms_db"] == pytest.approx(-9, abs=0.2)
    with pytest.raises(ValueError, match="exists"):
        audio.export(source, target)
    with pytest.raises(ValueError, match="source"):
        audio.export(source, source, overwrite=True)
    with pytest.raises(ValueError, match="not both"):
        audio.export(source, tmp_path / "b.wav", lufs=-13, peak_db=-1)


def test_loop_is_exact_and_seamless(tmp_path):
    tone = sine(2, 443.3, -6)  # no whole number of periods in the loop
    source = write(tmp_path / "src.wav", tone, tone)
    step = 2 * math.pi * 443.3 / RATE * 0.51
    for start in (0.0, 0.5, 0.9995):
        got = audio.loop(source, tmp_path / f"{start}.wav", 1.0005, start)
        assert got["frames"] == 48024 and len(samples(Path(got["path"]))) == 48024 * 2
        assert got["seam_jump_before"] > step * 1.2, start
        assert got["seam_jump_after"] < step * 1.2, (start, got)
        assert got["method"] in ("crossfade", "zero_crossing"), got
    got = audio.loop(source, tmp_path / "a.ogg", 1.0005, 0.25)
    written = audio._read_back(tmp_path / "a.ogg", 2)
    assert len(written) == 48024 * 2 and got["seam_jump_after"] < 0.06
    with pytest.raises(ValueError, match="inside the file"):
        audio.loop(source, tmp_path / "b.wav", 3)
    with pytest.raises(ValueError, match="one of"):
        audio.loop(source, tmp_path / "b.mp3", 1)


def test_loop_moves_to_a_zero_crossing(tmp_path):
    # the loop ends half a period off and starts on a crest, 2.5 ms from a zero crossing
    source = write(tmp_path / "src.wav", sine(2, 100, -6))
    got = audio.loop(source, tmp_path / "a.wav", 1.005, 0.5025)
    assert got["method"] == "zero_crossing" and abs(got["shift_ms"]) == pytest.approx(2.5, abs=0.1)
    assert got["seam_jump_before"] > 0.9 and got["seam_jump_after"] < 0.01


@pytest.mark.parametrize("rate", [44100, 48000])
def test_pack_map_matches_the_audio(tmp_path, rate):
    def burst(name, seconds):
        silence = [0.0] * 4800
        return str(write(tmp_path / name, silence + sine(seconds, 700, -6) + silence))

    items = [
        {"name": "coin", "files": [burst("c1.wav", 0.12), burst("c2.wav", 0.21)]},
        {"name": "jump", "files": [burst("j1.wav", 0.09)]},
        {"name": "hit", "files": [burst("h1.wav", 0.3)]},
    ]
    target = tmp_path / "pack.ogg"
    sounds = audio.pack(items, target, sample_rate=rate)
    assert sounds == json.loads(target.with_suffix(".json").read_text())
    assert sounds["coin"] == {"from": 0.0, "slot": 0.3, "takes": 2}
    data = samples(target)
    lengths = {"coin": [0.12, 0.21], "jump": [0.09], "hit": [0.3]}
    ends = []
    for name, entry in sounds.items():
        for i, seconds in enumerate(lengths[name]):
            at = entry["from"] + i * entry["slot"]
            assert round(at / 0.05) * 0.05 == pytest.approx(at)
            first = round(at * rate)
            last = first + round(seconds * RATE) * rate // RATE
            assert max(map(abs, data[first : first + rate // 200])) > 0.3, (name, i)
            assert max(map(abs, data[first - 1000 : first - 200]), default=0) < 0.02
            assert max(map(abs, data[last + 200 : last + round(0.05 * rate)]), default=0) < 0.02
        ends.append((entry["from"], last))
    for (_, last), (start, _) in zip(ends, ends[1:], strict=False):
        assert start * rate - last >= 0.1 * rate - 1
    with pytest.raises(ValueError, match="exists"):
        audio.pack(items, target)
    with pytest.raises(ValueError, match="own name"):
        audio.pack(items + items, tmp_path / "x.ogg")
