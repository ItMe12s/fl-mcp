import math
from pathlib import Path

import pytest

from fl_mcp import audio
from fl_mcp.audio import loops
from tests.audio.conftest import RATE, needs_ffmpeg, samples, sine, write

pytestmark = needs_ffmpeg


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
    written = loops._read_back(tmp_path / "a.ogg", 2)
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
