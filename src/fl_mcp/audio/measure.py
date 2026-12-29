"""Loudness, peaks, spectrum, stereo width, sync point and pictures of audio files."""

import math
import os
import re
from array import array
from concurrent.futures import ThreadPoolExecutor
from itertools import accumulate
from pathlib import Path

from fl_mcp.audio.ffmpeg import _ffmpeg, _input, probe
from fl_mcp.audio.samples import SILENCE_DB, _amplitude, _db

BANDS = {
    "sub": (20, 60),
    "bass": (60, 250),
    "low_mid": (250, 500),
    "mid": (500, 2000),
    "presence": (2000, 6000),
    "air": (6000, 20000),
}
WINDOW = "apad=whole_dur=0.4,"  # lets the meter read sounds shorter than its window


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
    """The loudness meter alone, a fraction of the cost of analyze()."""
    args = [*source, "-map", "0:a:0", "-af", f"{WINDOW}ebur128@full=peak=true"]
    log = _ffmpeg([*args, "-f", "null", "-"], data).stderr.decode("utf-8", "replace")
    return _ebur128(log.replace("\r", ""), "full")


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
    return _analyze(path, *probe(path)[:2])


def _analyze(path: str | Path, rate: int, channels: int, full: dict | None = None) -> dict:
    """analyze() of a probed file; full is its _meter(), if that has run already."""
    source, data = _input(path)
    phone = "highpass=f=350,highpass=f=350,lowpass=f=12000,lowpass=f=12000,"
    narrow_meter = ["-map", "0:a:0", "-af", f"{phone}{WINDOW}ebur128@phone", "-f", "null", "-"]
    graph = f"[0:a:0]asplit[bands][raw];[bands]{_band_graph()};[raw]anull[pcm]"
    # Side by side in separate processes: one ffmpeg running several graphs at once is as fast,
    # but drops lines of its log
    with ThreadPoolExecutor() as pool:
        metering = None if full else pool.submit(_meter, source, data)
        narrowing = pool.submit(_ffmpeg, [*source, *narrow_meter], data)
        args = [*source, "-filter_complex", graph, "-map", "[pcm]", "-f", "f32le", "-"]
        done = _ffmpeg(args, data)
    full = full or metering.result()
    log = done.stderr.decode("utf-8", "replace").replace("\r", "")
    samples = array("f", done.stdout)
    if not samples:
        raise ValueError(f"{Path(path).name} holds no audio")

    seconds = len(samples) / channels / rate
    power, peaks, hop = _envelope(samples, rate, channels)
    peak = max(peaks)
    # the sum of all squares from the milliseconds', of which the last may be shorter
    step = hop * channels
    energy = math.fsum(power) * step - power[-1] * (len(power) * step - len(samples))
    quiet = _amplitude(SILENCE_DB)
    loud = [i for i, p in enumerate(peaks) if p > quiet]
    head = loud[0] * hop / rate if loud else seconds
    tail = max(0.0, seconds - (loud[-1] + 1) * hop / rate) if loud else seconds

    narrow_log = narrowing.result().stderr.decode("utf-8", "replace").replace("\r", "")
    narrow = _ebur128(narrow_log, "phone")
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
        "rms_db": _db(math.sqrt(energy / len(samples))),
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
    source, data = _input(path)
    args = ["-v", "error", *source, "-filter_complex", graph, "-map", "[out]"]
    _ffmpeg([*args, "-frames:v", "1", "-update", "1", out], data)
    return out
