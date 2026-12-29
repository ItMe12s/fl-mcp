import struct

import pytest

from fl_mcp import audio
from tests.audio.conftest import RATE, hit, needs_ffmpeg, sine, write

pytestmark = needs_ffmpeg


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
