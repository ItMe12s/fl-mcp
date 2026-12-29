"""Patterns, numbered from 1."""

import midi
import patterns

from flmcp.colors import hex_color, rgb
from flmcp.registry import handler


def _check(pattern):
    # FL silently creates or selects unexpected patterns for other numbers
    if not 1 <= pattern <= patterns.patternMax():
        raise ValueError(f"Pattern {pattern} is out of range 1..{patterns.patternMax()}")


@handler("patterns.get")
def get(pattern=None):
    current = patterns.patternNumber()
    index = current if pattern is None else pattern
    _check(index)
    return {
        "index": index,
        "name": patterns.getPatternName(index),
        "color": hex_color(patterns.getPatternColor(index)),
        # An empty pattern reports the project's default length, not 0
        "length_steps": patterns.getPatternLength(index),
        "current": index == current,
    }


@handler("patterns.list")
def list_patterns():
    current = patterns.patternNumber()
    return [
        get(i)
        for i in range(1, patterns.patternMax() + 1)
        if i == current or not patterns.isPatternDefault(i)
    ]


@handler("patterns.set")
def set_pattern(pattern=None, name=None, color=None, length_steps=None, select=True):
    """Returns the pattern's number."""
    if pattern is not None:
        _check(pattern)
    color = None if color is None else rgb(color)
    previous = patterns.patternNumber()
    if pattern is None:
        # Patterns are virtual: a new one is an unused one. Without the flag FL asks for a name
        patterns.findFirstNextEmptyPat(midi.FFNEP_DontPromptName)
        pattern = patterns.patternNumber()
    if name is not None:
        patterns.setPatternName(pattern, name)
    if color is not None:
        patterns.setPatternColor(pattern, color)
    if length_steps is not None:
        patterns.setPatternLength(pattern, length_steps)
    if select:
        patterns.jumpToPattern(pattern)
    elif patterns.patternNumber() != previous:
        patterns.jumpToPattern(previous)
    return pattern


@handler("patterns.clone")
def clone(pattern):
    """Closes the piano roll, which is FL's own protection."""
    _check(pattern)
    patterns.clonePattern(pattern)
