"""Trimming, fading, leveling and encoding a file."""

from pathlib import Path

from fl_mcp.audio.ffmpeg import ENCODERS, _decode, _encode, _pcm_input, probe
from fl_mcp.audio.measure import _meter, analyze
from fl_mcp.audio.output import _check_target, _staged
from fl_mcp.audio.samples import SILENCE_DB, _amplitude, _fade, _trim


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
