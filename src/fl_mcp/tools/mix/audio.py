"""Tools that measure and convert audio files. None of them needs FL Studio."""

from __future__ import annotations

import tempfile
from pathlib import Path

from fl_mcp import audio
from fl_mcp.core import tool


@tool(reads=True)
def fl_analyze_audio(path: str, reference: str | None = None, picture: bool = False) -> dict:
    """Measure an audio file: loudness, peaks, clipping, spectrum, stereo, silence, sync point.

    lufs is integrated (null under 0.4 s: use lufs_momentary_max), phone_lufs is through a
    350 Hz-12 kHz phone speaker band, sync_seconds is where the loudest attack starts.

    Args:
        path: Audio file.
        reference: Audio file to compare with; adds loudness and per-band differences after
            matching loudness (positive: path has more).
        picture: Also draw waveform and spectrogram to a PNG and return its path.
    """
    result = audio.analyze(path)
    if reference:
        other = audio.analyze(reference)
        result["compare"] = audio.difference(result, other) | {"reference": other}
    if picture:
        folder = Path(tempfile.mkdtemp(prefix="fl-picture-"))
        result["picture"] = str(audio.picture(path, folder / f"{Path(path).stem}.png"))
    return result


@tool(destroys=True)
def fl_export_audio(
    source: str,
    target: str,
    lufs: float | None = None,
    peak_db: float | None = None,
    ceiling_db: float = -1.0,
    trim_db: float | None = -60.0,
    fade_in: float = 0.0,
    fade_out: float = 0.0,
    sample_rate: int = 48000,
    channels: int | None = None,
    overwrite: bool = False,
) -> dict:
    """Make a finished file from a render: trim, fade, set the level, convert, measure again.

    Args:
        source: Audio file; it is not changed.
        target: Output .wav (24 bit), .ogg, .mp3 or .flac.
        lufs: Target loudness, -60 to 0 (video -13, song edit -9). Not with peak_db.
        peak_db: Target true peak, -60 to 0, without limiting. Not with lufs.
        ceiling_db: True peak limit, -20 to 0 dBTP; a limiter acts only when it is exceeded.
        trim_db: Cut ends quieter than this (dBFS); null keeps them.
        fade_in: Seconds.
        fade_out: Seconds.
        sample_rate: Hz, 8000 to 192000.
        channels: 1 or 2; null keeps the source's, at most 2.
        overwrite: Replace an existing target.
    """
    return audio.export(
        source,
        target,
        lufs=lufs,
        peak_db=peak_db,
        ceiling_db=ceiling_db,
        trim_db=trim_db,
        fade_in=fade_in,
        fade_out=fade_out,
        sample_rate=sample_rate,
        channels=channels,
        overwrite=overwrite,
    )


@tool(destroys=True)
def fl_make_loop(
    source: str,
    target: str,
    seconds: float,
    start_seconds: float = 0.0,
    sample_rate: int | None = None,
    overwrite: bool = False,
) -> dict:
    """Cut a sample exact, click free loop out of an audio file.

    For music give bars * beats per bar * 60 / tempo seconds, and render a little past the
    loop's end so there is audio to crossfade with.

    Args:
        source: Audio file; it is not changed.
        target: Output .wav, .ogg or .flac.
        seconds: Loop length.
        start_seconds: Where the loop starts in the source.
        sample_rate: Hz; null keeps the source's.
        overwrite: Replace an existing target.
    """
    return audio.loop(
        source, target, seconds, start_seconds, sample_rate=sample_rate, overwrite=overwrite
    )


@tool(destroys=True)
def fl_pack_sounds(
    items: list[dict],
    target: str,
    sample_rate: int = 48000,
    channels: int | None = None,
    trim_db: float | None = -60.0,
    overwrite: bool = False,
) -> dict:
    """Pack takes of one-shot sounds into one file for a game, with a JSON map beside it.

    Take i of a name starts at from + i * slot seconds, all on a 0.05 s grid, with at least
    0.06 s of silence after each take and 0.1 s between names.

    Args:
        items: [{"name": "coin", "files": ["coin1.wav", "coin2.wav"]}, ...].
        target: Output .ogg, .wav or .flac; the map takes the same name with .json.
        sample_rate: Hz, from 8000, a multiple of 20.
        channels: 1 or 2; null is stereo if any file is.
        trim_db: Cut ends of each take quieter than this (dBFS); null keeps them.
        overwrite: Replace existing files.
    """
    sounds = audio.pack(
        items,
        target,
        sample_rate=sample_rate,
        channels=channels,
        trim_db=trim_db,
        overwrite=overwrite,
    )
    written = Path(target).resolve()
    return {"path": str(written), "map_path": str(written.with_suffix(".json")), "sounds": sounds}
