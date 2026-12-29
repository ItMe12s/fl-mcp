"""Running ffmpeg and ffprobe, decoding and encoding."""

import json
import re
import shutil
import subprocess
from array import array
from pathlib import Path

ENCODERS = {
    ".wav": ["-c:a", "pcm_s24le"],
    ".flac": ["-c:a", "flac", "-sample_fmt", "s32", "-bits_per_raw_sample", "24"],
    ".ogg": ["-c:a", "libvorbis", "-q:a", "6"],
    ".mp3": ["-c:a", "libmp3lame", "-b:a", "320k"],
}


def _run(program: str, args: list[str], data: bytes | None = None) -> subprocess.CompletedProcess:
    exe = shutil.which(program)
    if not exe:
        raise RuntimeError(f"{program} is not on PATH. Run `winget install Gyan.FFmpeg`")
    # a child that inherits the MCP server's stdin hangs, so it gets the data or nothing
    stdin = {"stdin": subprocess.DEVNULL} if data is None else {"input": data}
    done = subprocess.run([exe, *args], capture_output=True, **stdin)
    if done.returncode:
        error = done.stderr.decode("utf-8", "replace").strip().splitlines()[-4:]
        raise RuntimeError(f"{program} failed: " + " | ".join(error))
    return done


def _ffmpeg(args: list, data: bytes | None = None) -> subprocess.CompletedProcess:
    return _run("ffmpeg", ["-hide_banner", "-nostats", "-y", *map(str, args)], data)


def _wrapped_ogg(path: Path) -> bytes | None:
    """The Ogg Vorbis stream of a WAV file that holds one, as most of FL's stock samples do.

    ffmpeg has no decoder for the WAV around it, but reads the stream itself. Many of them start
    a second, empty stream before the end, which stops ffmpeg: only the first one's pages count.
    """
    with path.open("rb") as file:
        found = re.match(rb"RIFF.{4}WAVE.*?fmt .{4}[OP]g.*?data.{4}(?=OggS)", file.read(8192), re.S)
        if not found:
            return None
        file.seek(found.end())
        data = file.read()
    pages, start = [], 0
    while data[start : start + 4] == b"OggS":
        body = start + 27 + data[start + 26]
        end = body + sum(data[start + 27 : body])
        if data[start + 14 : start + 18] == data[14:18]:  # the serial number
            pages.append(data[start:end])
        start = end
    return b"".join(pages)


def _input(path: str | Path) -> tuple[list, bytes | None]:
    """ffmpeg's arguments to read a file, and what it needs on stdin for that."""
    path = Path(path).resolve()
    ogg = _wrapped_ogg(path)
    return ["-i", "-" if ogg else path], ogg


def make_png(pixels: bytes, width: int, height: int, filters: str) -> bytes:
    """A PNG of raw pixels, four bytes each with blue first."""
    return _ffmpeg(
        [
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr0",
            "-s",
            f"{width}x{height}",
            "-i",
            "-",
            "-vf",
            filters,
            "-f",
            "image2pipe",
            "-c:v",
            "png",
            "-",
        ],
        pixels,
    ).stdout


def probe(path: str | Path) -> tuple[int, int, str]:
    """Sample rate and channel count of the first audio stream, and the file's length."""
    path = Path(path).resolve()
    if not path.is_file():
        raise ValueError(f"No such file: {path}")
    out = _run(
        "ffprobe",
        ["-v", "error", "-select_streams", "a:0"]
        + ["-show_entries", "stream=sample_rate,channels:format=duration"]
        + ["-of", "json", str(path)],
    ).stdout
    found = json.loads(out)
    if not found.get("streams"):
        raise ValueError(f"{path.name} holds no audio")
    stream = found["streams"][0]
    rate, length = int(stream["sample_rate"]), found["format"].get("duration")
    if ogg := _wrapped_ogg(path):
        # the WAV header's length can be half or many times the real one: the last Ogg page
        # says how many frames there are
        length = int.from_bytes(ogg[ogg.rfind(b"OggS") + 6 :][:8], "little") / rate
    return rate, int(stream["channels"]), length


def seconds(path: str | Path) -> float:
    """Length of an audio file."""
    return float(probe(path)[2])


def _decode(path: str | Path, rate: int | None = None, channels: int | None = None):
    """Interleaved float samples, sample rate and channel count, stereo at most unless asked."""
    native_rate, native_channels, _ = probe(path)
    rate, channels = rate or native_rate, channels or min(native_channels, 2)
    filters = [f"aresample={rate}"]
    # ffmpeg's own upmix of mono would drop it by 3 dB
    if channels != native_channels and native_channels == 1:
        filters.append("pan=stereo|c0=c0|c1=c0")
    source, data = _input(path)
    args = ["-v", "error", *source, "-map", "0:a:0", "-af", ",".join(filters)]
    raw = _ffmpeg([*args, "-ac", channels, "-f", "f32le", "-"], data).stdout
    if not raw:
        raise ValueError(f"{Path(path).name} holds no audio")
    return array("f", raw), rate, channels


def _pcm_input(rate: int, channels: int) -> list:
    return ["-f", "f32le", "-ar", rate, "-ac", channels, "-i", "-"]


def _encode(samples: array, rate: int, channels: int, out: Path, filters: str = "") -> None:
    args = ["-v", "error", *_pcm_input(rate, channels)]
    if filters:
        args += ["-af", filters]
    encoder = ENCODERS[out.suffix.lower()]
    _ffmpeg([*args, "-ar", rate, *encoder, out], samples.tobytes())
