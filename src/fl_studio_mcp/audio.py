"""Measuring and converting audio with ffmpeg. Pure functions on files; levels are in dBFS."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import uuid
from array import array
from contextlib import contextmanager
from itertools import accumulate
from pathlib import Path

BANDS = {
    "sub": (20, 60),
    "bass": (60, 250),
    "low_mid": (250, 500),
    "mid": (500, 2000),
    "presence": (2000, 6000),
    "air": (6000, 20000),
}
ENCODERS = {
    ".wav": ["-c:a", "pcm_s24le"],
    ".flac": ["-c:a", "flac", "-sample_fmt", "s32", "-bits_per_raw_sample", "24"],
    ".ogg": ["-c:a", "libvorbis", "-q:a", "6"],
    ".mp3": ["-c:a", "libmp3lame", "-b:a", "320k"],
}
# MP3 pads both ends with silence, which breaks loop seams and sprite offsets
GAPLESS = (".wav", ".flac", ".ogg")
SILENCE_DB = -60.0


def _amplitude(db: float) -> float:
    return 10 ** (db / 20)


def _db(amplitude: float) -> float | None:
    return round(20 * math.log10(amplitude), 2) if amplitude > 0 else None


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


def make_png(pixels: bytes, width: int, height: int, filters: str) -> bytes:
    """A PNG of raw pixels, four bytes each with blue first."""
    return _ffmpeg(["-f", "rawvideo", "-pix_fmt", "bgr0", "-s", f"{width}x{height}", "-i", "-",
                    "-vf", filters, "-f", "image2pipe", "-c:v", "png", "-"], pixels).stdout


def probe(path: str | Path) -> tuple[int, int]:
    """Sample rate and channel count of the first audio stream."""
    path = Path(path).resolve()
    if not path.is_file():
        raise ValueError(f"No such file: {path}")
    out = _run(
        "ffprobe",
        ["-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate,channels"]
        + ["-of", "json", str(path)],
    ).stdout
    streams = json.loads(out).get("streams")
    if not streams:
        raise ValueError(f"{path.name} holds no audio")
    return int(streams[0]["sample_rate"]), int(streams[0]["channels"])


def seconds(path: str | Path) -> float:
    """Length of an audio file."""
    probe(path)
    args = ["-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0"]
    return float(_run("ffprobe", [*args, str(Path(path).resolve())]).stdout)


def _decode(path: str | Path, rate: int | None = None, channels: int | None = None):
    """Interleaved float samples, sample rate and channel count."""
    native_rate, native_channels = probe(path)
    rate, channels = rate or native_rate, channels or native_channels
    filters = [f"aresample={rate}"]
    # ffmpeg's own upmix of mono would drop it by 3 dB
    if channels != native_channels and native_channels == 1:
        filters.append("pan=stereo|c0=c0|c1=c0")
    args = ["-v", "error", "-i", Path(path).resolve(), "-map", "0:a:0", "-af", ",".join(filters)]
    raw = _ffmpeg([*args, "-ac", channels, "-f", "f32le", "-"]).stdout
    if not raw:
        raise ValueError(f"{Path(path).name} holds no audio")
    return array("f", raw), rate, channels


def _pcm_input(rate: int, channels: int) -> list:
    return ["-f", "f32le", "-ar", rate, "-ac", channels, "-i", "-"]


def _ebur128(log: str, name: str) -> dict:
    """What one named ebur128 filter printed: loudness per 100 ms and the summary."""
    frames = re.findall(rf"\[ebur128@{name} @ [^\]]*\] t:.*?M:\s*(\S+)\s+S:\s*(\S+)", log)
    # The filters finish in any order, so the last summary may be another one's
    found = re.search(rf"\[ebur128@{name} @ [^\]]*\] Summary:(.*?)(?=\n\[|\Z)", log, re.DOTALL)
    summary = found[1] if found else ""

    def value(label: str) -> float | None:
        found = re.search(rf"\b{label}:\s*(-?[\d.]+)", summary)
        return float(found[1]) if found else None

    def loudest(column: int) -> float | None:
        # -120.7 is what the meter prints until its window has filled
        levels = [float(f[column]) for f in frames]
        return max((v for v in levels if v > -70), default=None)

    integrated = value("I")
    return {
        "lufs": integrated if integrated is not None and integrated > -70 else None,
        "range": value("LRA"),
        "true_peak": value("Peak"),
        "momentary": loudest(0),
        "short_term": loudest(1),
    }


def _meter(source: list, data: bytes | None = None) -> dict:
    """The loudness meter alone, a third of the cost of analyze()."""
    args = [*source, "-map", "0:a:0", "-af", "apad=whole_dur=0.4,ebur128@full=peak=true"]
    log = _ffmpeg([*args, "-f", "null", "-"], data).stderr.decode("utf-8", "replace")
    found = _ebur128(log.replace("\r", ""), "full")
    return found


def _envelope(samples: array, rate: int, channels: int):
    """Power and peak of every millisecond."""
    hop = max(1, round(rate / 1000))
    step = hop * channels
    power, peaks = [], []
    for i in range(0, len(samples), step):
        part = samples[i : i + step]
        power.append(math.sumprod(part, part) / len(part))
        peaks.append(max(max(part), -min(part)))
    return power, peaks, hop


def _attack_start(power: list[float]) -> int:
    """Millisecond where the loudest attack starts: the first rise within 3 dB of the biggest."""
    total = [0.0, *accumulate(power)]
    count = len(power)

    def rms(a: int, b: int) -> float:
        inside = total[min(b, count)] - total[max(a, 0)] if b > 0 else 0.0
        return math.sqrt(max(0.0, inside) / (b - a))

    rise = [rms(i, i + 10) - rms(i - 30, i) for i in range(count)]
    threshold = 0.7 * max(rise)
    i = next(i for i, r in enumerate(rise) if r >= threshold)
    while i + 1 < count and rise[i + 1] >= rise[i]:
        i += 1
    floor = rms(i - 30, i)
    level = floor + 0.25 * (math.sqrt(max(power[i : i + 20])) - floor)
    while i < count - 1 and math.sqrt(power[i]) <= level:
        i += 1
    while i > 0 and math.sqrt(power[i - 1]) > level:
        i -= 1
    return i


def _clipped(samples: array, peaks: list[float], hop: int, channels: int) -> int:
    """Samples over full scale, or in a flat top: 3 or more equal ones at the file's peak."""
    peak = max(peaks)
    if peak < _amplitude(-1):
        return 0
    limit = peak * 0.9999
    hot = [h for h, p in enumerate(peaks) if p >= limit or p > 1]
    step = hop * channels
    count = 0
    for channel in range(channels):
        run, previous, last = 0, None, -2
        for h in hot:
            if h != last + 1:
                count += run if run >= 3 else 0
                run, previous = 0, None
            last = h
            for x in samples[h * step + channel : (h + 1) * step : channels]:
                if x == previous and abs(x) >= limit:
                    run += 1
                else:
                    count += run if run >= 3 else 0
                    run = 1 if abs(x) >= limit else 0
                    # over full scale counts alone; a flat one is counted with its run
                    if abs(x) > 1 and abs(x) < limit:
                        count += 1
                previous = x
        count += run if run >= 3 else 0
    return count


def _band_graph() -> str:
    splits = " ".join(str(low) for low, _ in list(BANDS.values())[1:])
    names = [*BANDS, "above"]
    outputs = "".join(f"[{n}]" for n in names)
    # volumedetect's mean is the RMS; astats costs twice as much as all the filtering
    ends = ";".join(f"[{n}]volumedetect@{n},anullsink" for n in BANDS)
    return (
        f"aresample=48000,highpass=f=20,acrossover=split={splits} 20000:order=8th{outputs};"
        f"{ends};[above]anullsink"
    )


def analyze(path: str | Path) -> dict:
    """Loudness, peaks, spectrum, stereo width, silence and sync point of an audio file."""
    rate, channels = probe(path)
    meter = "apad=whole_dur=0.4,"  # lets the meter read sounds shorter than its window
    phone = "highpass=f=350,highpass=f=350,lowpass=f=12000,lowpass=f=12000,"
    graph = (
        "[0:a:0]asplit=4[full][phone][bands][raw];"
        f"[full]{meter}ebur128@full=peak=true,anullsink;"
        f"[phone]{phone}{meter}ebur128@phone,anullsink;"
        f"[bands]{_band_graph()};[raw]anull[pcm]"
    )
    args = ["-i", Path(path).resolve(), "-filter_complex", graph, "-map", "[pcm]"]
    done = _ffmpeg([*args, "-f", "f32le", "-"])
    log = done.stderr.decode("utf-8", "replace").replace("\r", "")
    samples = array("f", done.stdout)
    if not samples:
        raise ValueError(f"{Path(path).name} holds no audio")

    seconds = len(samples) / channels / rate
    power, peaks, hop = _envelope(samples, rate, channels)
    peak = max(peaks)
    quiet = _amplitude(SILENCE_DB)
    loud = [i for i, p in enumerate(peaks) if p > quiet]
    head = loud[0] * hop / rate if loud else seconds
    tail = max(0.0, seconds - (loud[-1] + 1) * hop / rate) if loud else seconds

    full, narrow = _ebur128(log, "full"), _ebur128(log, "phone")
    long_enough = seconds >= 0.4
    bands = {}
    for name in BANDS:
        found = re.search(rf"\[volumedetect@{name} @ [^\]]*\] mean_volume: (\S+) dB", log)
        bands[name] = float(found[1]) if found else -91.0  # -91 is its floor: silence

    correlation = side_mid = None
    if channels == 2 and loud:
        left, right = samples[0::2], samples[1::2]
        ll, rr = math.sumprod(left, left), math.sumprod(right, right)
        lr = math.sumprod(left, right)
        if ll and rr:
            correlation = round(lr / math.sqrt(ll * rr), 3)
        mid, side = ll + rr + 2 * lr, ll + rr - 2 * lr
        # both are differences of large sums: below this they are rounding noise
        floor = (ll + rr) * 1e-9
        side_mid = round(10 * math.log10(max(side, floor) / max(mid, floor)), 1)

    return {
        "seconds": round(seconds, 4),
        "sample_rate": rate,
        "channels": channels,
        "lufs": full["lufs"] if long_enough else None,
        "lufs_short_term_max": full["short_term"],
        "lufs_momentary_max": full["momentary"],
        "loudness_range": full["range"] if long_enough and full["lufs"] is not None else None,
        "true_peak_db": full["true_peak"],
        "peak_db": _db(peak),
        "rms_db": _db(math.sqrt(math.sumprod(samples, samples) / len(samples))),
        "clipped": _clipped(samples, peaks, hop, channels),
        "phone_lufs": narrow["lufs"] if long_enough else None,
        "phone_momentary_max": narrow["momentary"],
        "bands_db": bands,
        "stereo_correlation": correlation,
        "side_to_mid_db": side_mid,
        "head_silence": round(head, 3),
        "tail_silence": round(tail, 3),
        "sync_seconds": round(_attack_start(power) * hop / rate, 3) if loud else None,
        "silent": not loud,
    }


def difference(measured: dict, reference: dict) -> dict:
    """How two analyze() results differ once their loudness is matched."""
    key = "lufs" if None not in (measured["lufs"], reference["lufs"]) else "lufs_momentary_max"
    ours, theirs = measured[key], reference[key]
    if ours is None or theirs is None:
        raise ValueError("Cannot compare: one of the files is silent")
    bands = {
        name: round((level - ours) - (reference["bands_db"][name] - theirs), 1)
        for name, level in measured["bands_db"].items()
    }
    return {"loudness_difference_lu": round(ours - theirs, 1), "band_difference_db": bands}


def picture(path: str | Path, out_png: str | Path) -> Path:
    """Waveform over a log-frequency spectrogram, 1204x700, on one time axis."""
    probe(path)
    out = Path(out_png).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    # fontconfig has no configuration on Windows, so drawtext needs the file
    font = (Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/arial.ttf").as_posix()
    font = font.replace(":", "\\:")
    marks = [(6, "0 dBFS"), (56, "-6"), (106, "-inf"), (156, "-6"), (206, "0 dBFS")]
    axis = ",".join(
        f"drawbox=x=142:y={y}:w=920:h=1:color=gray@0.5:t=fill,"
        f"drawtext=fontfile='{font}':text='{text}':fontcolor=white:fontsize=13:x=134-tw:y={y}-th/2"
        for y, text in marks
    )
    graph = (
        "[0:a:0]asplit[w][s];"
        "[w]showwavespic=s=920x200:colors=0x4fc3f7:filter=peak:draw=full,format=rgb24,"
        f"pad=1204:212:142:6:black,{axis},setpts=0[top];"
        # the legend margins change with the label widths, so the size is forced
        "[s]showspectrumpic=s=920x360:legend=1:fscale=log:drange=90,scale=1204:488,setpts=0[spectrum];"
        "[top][spectrum]vstack[out]"
    )
    args = ["-v", "error", "-i", Path(path).resolve(), "-filter_complex", graph, "-map", "[out]"]
    _ffmpeg([*args, "-frames:v", "1", "-update", "1", out])
    return out


def _check_target(target: str | Path, sources: list, overwrite: bool, formats) -> Path:
    target = Path(target).resolve()
    if target.suffix.lower() not in formats:
        raise ValueError(f"{target.name}: use one of {', '.join(formats)}")
    if target.exists():
        if any(Path(s).exists() and target.samefile(s) for s in sources):
            raise ValueError("The target is the source file: choose another name")
        if not overwrite:
            raise ValueError(f"{target} exists. Pass overwrite=True to replace it")
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


@contextmanager
def _staged(target: Path):
    """A temporary file beside the target that replaces it only if everything worked."""
    temp = target.with_name(f".{uuid.uuid4().hex}{target.suffix}")
    try:
        yield temp
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def _encode(samples: array, rate: int, channels: int, out: Path, filters: str = "") -> None:
    args = ["-v", "error", *_pcm_input(rate, channels)]
    if filters:
        args += ["-af", filters]
    encoder = ENCODERS[out.suffix.lower()]
    _ffmpeg([*args, "-ar", rate, *encoder, out], samples.tobytes())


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


def export(
    source: str | Path,
    target: str | Path,
    *,
    trim_db: float | None = SILENCE_DB,
    fade_in: float = 0.0,
    fade_out: float = 0.0,
    lufs: float | None = None,
    peak_db: float | None = None,
    ceiling_db: float = -1.0,
    sample_rate: int = 48000,
    channels: int | None = None,
    overwrite: bool = False,
) -> dict:
    """Trim, fade, level and encode a file, then measure what was written."""
    if lufs is not None and peak_db is not None:
        raise ValueError("Give lufs or peak_db, not both")
    if lufs is not None and not -60 <= lufs <= 0:
        raise ValueError("lufs must be from -60 to 0")
    if peak_db is not None and not -60 <= peak_db <= 0:
        raise ValueError("peak_db must be from -60 to 0")
    if not -20 <= ceiling_db <= 0:
        raise ValueError("ceiling_db must be from -20 to 0")
    if channels not in (None, 1, 2):
        raise ValueError("channels must be 1 or 2")
    if not 8000 <= sample_rate <= 192000:
        raise ValueError("sample_rate must be from 8000 to 192000")
    if fade_in < 0 or fade_out < 0:
        raise ValueError("Fades cannot be negative")
    target = _check_target(target, [source], overwrite, tuple(ENCODERS))
    channels = channels or min(probe(source)[1], 2)

    samples, rate, channels = _decode(source, sample_rate, channels)
    total = len(samples) // channels
    start, end = (0, total) if trim_db is None else _trim(samples, channels, trim_db, source)
    samples = samples[start * channels : end * channels]
    _fade(samples, channels, round(fade_in * rate), out=False)
    _fade(samples, channels, round(fade_out * rate), out=True)

    warnings = []
    short = len(samples) / channels / rate < 0.4
    before = _meter(_pcm_input(rate, channels), samples.tobytes())

    def loudness(meter: dict) -> float | None:
        return meter["momentary"] if short or meter["lufs"] is None else meter["lufs"]

    if before["true_peak"] is None or (lufs is not None and loudness(before) is None):
        raise ValueError("The audio is silent: there is no level to set")

    gain = 0.0
    if lufs is not None:
        gain = lufs - loudness(before)
        if short:
            warnings.append("Under 0.4 s: matched the loudness of a 0.4 s window, not integrated")
    elif peak_db is not None:
        gain = peak_db - before["true_peak"]

    with _staged(target) as temp:
        margin, previous = 0.0, None
        for _ in range(8):
            filters = f"volume={gain:.3f}dB"
            # the limiter sees samples, so it runs oversampled to catch the peaks between them
            limited = peak_db is None and before["true_peak"] + gain > ceiling_db - margin
            if limited:
                limit = _amplitude(ceiling_db - margin)
                filters += (
                    f",aresample=192000,alimiter=limit={limit:.6f}:level=false:latency=true"
                    f":attack=5:release=50,aresample={rate}"
                )
            _encode(samples, rate, channels, temp, filters)
            meter = _meter(["-i", temp])
            over, miss, got = 0.0, 0.0, loudness(meter)
            if peak_db is not None:
                miss = peak_db - meter["true_peak"]
            else:
                over = meter["true_peak"] - ceiling_db
                if lufs is not None and got is not None:
                    miss = lufs - got
            if over <= 0 and abs(miss) <= 0.15:
                break
            if over > 0:
                margin += over + 0.1
            if abs(miss) > 0.15:
                # limiting makes loudness rise slower than gain: follow the slope seen so far
                slope = 1.0
                if previous and abs(gain - previous[0]) > 0.05 and got is not None:
                    slope = min(1.0, max(0.25, (got - previous[1]) / (gain - previous[0])))
                previous = None if got is None else (gain, got)
                gain += miss / slope
        if peak_db is None and meter["true_peak"] > ceiling_db:
            raise RuntimeError(f"Could not keep the peaks under {ceiling_db} dBTP")
        result = analyze(temp)

    depth = before["true_peak"] + gain - ceiling_db if limited else 0.0
    if depth > 3:
        warnings.append(
            f"The limiter takes {depth:.1f} dB off the loudest peaks: audible. "
            "Lower the target or tame the peaks in the mix"
        )
    if lufs is not None and abs(miss) > 0.3:
        warnings.append(f"Reached {got} LUFS instead of {lufs}: the ceiling is in the way")
    return {
        "path": str(target),
        "gain_db": round(gain, 2),
        "limited_db": round(max(depth, 0.0), 1),
        "trimmed_head": round(start / rate, 4),
        "trimmed_tail": round((total - end) / rate, 4),
        "warnings": warnings,
        **result,
    }


def _jump(samples: array, channels: int) -> float:
    """Step from the last frame back to the first."""
    return max(abs(samples[c] - samples[len(samples) - channels + c]) for c in range(channels))


def _usual_step(samples: array, channels: int, span: int) -> float:
    """Largest step between neighbouring frames near both ends."""
    size = min(span * channels, len(samples))
    return max(
        abs(part[i] - part[i - channels])
        for part in (samples[:size], samples[-size:])
        for i in range(channels, len(part))
    )


def _read_back(path: Path, channels: int) -> array:
    """What a game's decoder gets from a file this module wrote."""
    if path.suffix.lower() != ".ogg":
        return _decode(path)[0]
    # ffmpeg drops the last 128 frames of a one page Vorbis file. The format says the last
    # page's granule position is the length, so decode everything and cut there.
    data = path.read_bytes()
    frames = int.from_bytes(data[data.rfind(b"OggS") + 6 :][:8], "little")
    args = ["-v", "error", "-flags2", "+skip_manual", "-c:a", "libvorbis", "-i", path]
    return array("f", _ffmpeg([*args, "-f", "f32le", "-"]).stdout)[: frames * channels]


def loop(
    source: str | Path,
    target: str | Path,
    seconds: float,
    start_seconds: float = 0.0,
    *,
    sample_rate: int | None = None,
    overwrite: bool = False,
) -> dict:
    """Cut a loop of exactly round(seconds * rate) frames without a click at the seam."""
    target = _check_target(target, [source], overwrite, GAPLESS)
    data, rate, channels = _decode(source, sample_rate, min(probe(source)[1], 2))
    total = len(data) // channels
    frames, start = round(seconds * rate), round(start_seconds * rate)
    if frames < 2 or start < 0 or start + frames > total:
        raise ValueError(
            f"The loop must lie inside the file, which is {total / rate:.3f} s long: "
            f"asked for {seconds} s from {start_seconds} s"
        )

    def cut(first: int) -> array:
        return data[first * channels : (first + frames) * channels]

    out = cut(start)
    before = _jump(out, channels)
    usual = _usual_step(out, channels, rate // 500)
    method, shift = "none", 0
    if before > max(usual, 0.001):
        # the sample next to a crossing is one step away from zero, never closer
        near = min(1.1 * max(usual, 0.001), 0.02 * max(max(out), -min(out)))
        reach = rate // 200

        def loudest_end(d: int) -> float:
            a, b = (start + d) * channels, (start + d + frames - 1) * channels
            return max(abs(x) for x in data[a : a + channels] + data[b : b + channels])

        moves = range(max(-reach, -start), min(reach, total - frames - start) + 1)
        best = min(moves, key=lambda d: (loudest_end(d), abs(d)))
        fade = min(rate // 100, frames // 2)
        if loudest_end(best) <= near:
            method, shift = "zero_crossing", best
            out = cut(start + best)
        elif start + frames + fade <= total:
            # what follows the loop fades out under its head, so the end runs on into it
            method = "crossfade"
            for i in range(fade):
                angle = i / fade * math.pi / 2
                rise, fall = math.sin(angle), math.cos(angle)
                for c in range(channels):
                    after = data[(start + frames + i) * channels + c]
                    out[i * channels + c] = out[i * channels + c] * rise + after * fall
        elif start >= fade:
            # what precedes the loop fades in over its tail, so the end runs into the start
            method = "crossfade"
            for i in range(fade):
                angle = (i + 1) / fade * math.pi / 2
                for c in range(channels):
                    j = (frames - fade + i) * channels + c
                    lead = data[(start - fade + i) * channels + c]
                    out[j] = out[j] * math.cos(angle) + lead * math.sin(angle)
        else:
            method = "fade"
            _fade(out, channels, rate // 500, out=False)
            _fade(out, channels, rate // 500, out=True)

    warnings = []
    if max(max(out), -min(out)) > 1:
        warnings.append("The loop goes over full scale and is clipped: lower the source level")
    if method == "fade":
        warnings.append("No audio around the loop to crossfade: faded both ends to silence")
    with _staged(target) as temp:
        _encode(out, rate, channels, temp)
        written = _read_back(temp, channels)
        if len(written) != len(out):
            raise RuntimeError(f"Encoded {len(written) // channels} frames instead of {frames}")
    return {
        "path": str(target),
        "seconds": frames / rate,
        "frames": frames,
        "sample_rate": rate,
        "method": method,
        "shift_ms": round(shift / rate * 1000, 2),
        "seam_jump_before": round(before, 4),
        "seam_jump_after": round(_jump(written, channels), 4),
        "usual_step": round(usual, 4),
        "warnings": warnings,
    }


TAKE_GAP, NAME_GAP = 0.06, 0.1  # least seconds of silence after a take, and before a name


def pack(
    items: list[dict],
    target: str | Path,
    *,
    sample_rate: int = 48000,
    channels: int | None = None,
    trim_db: float | None = SILENCE_DB,
    overwrite: bool = False,
) -> dict:
    """Put takes of one-shots into one file on a 0.05 s grid and write their map beside it.

    Returns {name: {"from": seconds, "slot": seconds, "takes": count}}: take i of a name
    starts at from + i * slot.
    """
    names = [item["name"] for item in items]
    if not items or len(set(names)) != len(names):
        raise ValueError("Give at least one item, each with its own name")
    if any(not item["name"] or not item["files"] for item in items):
        raise ValueError("Every item needs a name and at least one file")
    if sample_rate < 8000 or sample_rate % 20:
        raise ValueError("sample_rate must hold 0.05 s in whole samples, like 44100 or 48000")
    if channels not in (None, 1, 2):
        raise ValueError("channels must be 1 or 2")
    sources = [f for item in items for f in item["files"]]
    target = _check_target(target, sources, overwrite, GAPLESS)
    table = target.with_suffix(".json")
    if table.exists() and not overwrite:
        raise ValueError(f"{table} exists. Pass overwrite=True to replace it")
    channels = channels or min(max(probe(f)[1] for f in sources), 2)

    unit = sample_rate // 20
    placed, sounds, cursor, end = [], {}, 0, 0
    for item in items:
        takes = []
        for file in item["files"]:
            samples = _decode(file, sample_rate, channels)[0]
            if trim_db is not None:
                first, last = _trim(samples, channels, trim_db, file)
                samples = samples[first * channels : last * channels]
            takes.append(samples)
        longest = max(len(t) for t in takes) // channels
        slot = -(-(longest + round(TAKE_GAP * sample_rate)) // unit)
        placed += [((cursor + i * slot) * unit, take) for i, take in enumerate(takes)]
        sounds[item["name"]] = {
            "from": cursor * 5 / 100,
            "slot": slot * 5 / 100,
            "takes": len(takes),
        }
        heard = (cursor + (len(takes) - 1) * slot) * unit + len(takes[-1]) // channels
        end = (cursor + len(takes) * slot) * unit
        clear = -(-(heard + round(NAME_GAP * sample_rate)) // unit)
        cursor = max(cursor + len(takes) * slot, clear)

    data = array("f", bytes(4 * end * channels))
    for frame, take in placed:
        data[frame * channels : frame * channels + len(take)] = take
    with _staged(target) as temp:
        _encode(data, sample_rate, channels, temp)
    table.write_text(json.dumps(sounds, indent=2), encoding="utf-8")
    return sounds
