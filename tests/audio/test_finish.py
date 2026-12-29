import pytest

from fl_mcp import audio
from tests.audio.conftest import RATE, hit, needs_ffmpeg, sine, write

pytestmark = needs_ffmpeg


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
