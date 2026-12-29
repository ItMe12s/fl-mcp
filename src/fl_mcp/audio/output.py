"""Writing a target file without harming a source or leaving a half written one."""

import os
import uuid
from contextlib import contextmanager
from pathlib import Path

# MP3 pads both ends with silence, which breaks loop seams and sprite offsets
GAPLESS = (".wav", ".flac", ".ogg")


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
