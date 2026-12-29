import struct
import subprocess

import pytest

from fl_mcp import audio
from tests.audio.conftest import RATE, needs_ffmpeg, samples, sine, write

pytestmark = needs_ffmpeg


def chunk(name: bytes, data: bytes) -> bytes:
    return name + struct.pack("<I", len(data)) + data + b"\0" * (len(data) % 2)


def ogg_crc(page: bytes) -> bytes:
    crc = 0
    for byte in page:
        crc ^= byte << 24
        for _ in range(8):
            crc = (crc << 1 ^ (0x04C11DB7 if crc & 0x80000000 else 0)) & 0xFFFFFFFF
    return struct.pack("<I", crc)


def stray_page(ogg: bytes) -> bytes:
    """A second, empty stream starting before the last page, as in many of FL's stock samples."""
    last = ogg.rfind(b"OggS")
    head = b"OggS\0\x02" + bytes(8) + b"\xff" * 4 + bytes(4)
    page = head + ogg_crc(head + bytes(4) + b"\x01\0") + b"\x01\0"
    return ogg[:last] + page + ogg[last:]


@pytest.mark.parametrize(("tag", "stray"), [(0x674F, False), (0x6750, True)])
def test_ogg_in_a_wav_is_read(tmp_path, tag, stray):
    tone = write(tmp_path / "tone.wav", sine(2))
    ogg = tmp_path / "tone.ogg"
    args = ["ffmpeg", "-v", "error", "-i", str(tone), "-c:a", "libvorbis", str(ogg)]
    subprocess.run(args, check=True, stdin=subprocess.DEVNULL)
    data = ogg.read_bytes()
    # the byte rate is a nominal one: a length taken from it is far off
    fmt = struct.pack("<HHIIHH", tag, 1, RATE, 4000, 1, 16)
    if tag == 0x6750:  # these keep a copy of the first pages here
        fmt += data[:4200]
    body = chunk(b"fmt ", fmt) + chunk(b"data", stray_page(data) if stray else data)
    path = tmp_path / "stock.wav"
    path.write_bytes(chunk(b"RIFF", b"WAVE" + body))

    assert audio.seconds(path) == pytest.approx(2)
    assert len(samples(path)) == pytest.approx(2 * RATE, abs=128)  # mono
    assert audio.analyze(path)["true_peak_db"] == pytest.approx(-20, abs=0.5)
    assert audio.picture(path, tmp_path / "a.png").stat().st_size
    out = audio.export(path, tmp_path / "out.wav", trim_db=None)
    assert out["seconds"] == pytest.approx(2, abs=0.01)
