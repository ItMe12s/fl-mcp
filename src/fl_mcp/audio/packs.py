"""Packing one-shot sounds into one file with a map."""

import json
from array import array
from pathlib import Path

from fl_mcp.audio.ffmpeg import _decode, _encode, probe
from fl_mcp.audio.output import GAPLESS, _check_target, _staged
from fl_mcp.audio.samples import SILENCE_DB, _trim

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
