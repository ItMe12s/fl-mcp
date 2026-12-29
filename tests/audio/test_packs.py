import json

import pytest

from fl_mcp import audio
from tests.audio.conftest import RATE, needs_ffmpeg, samples, sine, write

pytestmark = needs_ffmpeg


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
