"""Cutting click free loops."""

import math
from array import array
from pathlib import Path

from fl_mcp.audio.ffmpeg import _decode, _encode, _ffmpeg
from fl_mcp.audio.output import GAPLESS, _check_target, _staged
from fl_mcp.audio.samples import _fade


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
    args = ["-v", "error", "-i", path, "-f", "f32le", "-"]
    if path.suffix.lower() != ".ogg":
        return array("f", _ffmpeg(args).stdout)
    # ffmpeg drops the last 128 frames of a one page Vorbis file. The format says the last
    # page's granule position is the length, so decode everything and cut there.
    data = path.read_bytes()
    frames = int.from_bytes(data[data.rfind(b"OggS") + 6 :][:8], "little")
    skip = ["-flags2", "+skip_manual", "-c:a", "libvorbis"]
    return array("f", _ffmpeg([*skip, *args]).stdout)[: frames * channels]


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
    data, rate, channels = _decode(source, sample_rate)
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
