"""Chord progressions and humanizing."""

import pytest

from fl_mcp.music.harmony import humanize, progression


def chords(notes: list[dict]) -> list[list[int]]:
    times = sorted({n["time"] for n in notes})
    return [[n["midi"] for n in notes if n["time"] == time] for time in times]


@pytest.mark.parametrize(
    ("key", "scale", "symbols", "expected"),
    [
        ("C", "major", [1, "ii", "V7"], [[60, 64, 67], [62, 65, 69], [67, 71, 74, 77]]),
        ("A", "minor", ["i", "VI"], [[69, 72, 76], [77, 81, 84]]),
        ("A", "harmonic_minor", [5], [[76, 80, 83]]),
        ("F#", "dorian", ["IV"], [[71, 75, 78]]),
        ("Bb", "major", ["i9"], [[70, 74, 77, 81, 84]]),
        ("c", "locrian", ["vii"], [[70, 73, 77]]),
    ],
)
def test_chords_follow_the_scale(key, scale, symbols, expected):
    assert chords(progression(key, scale, symbols)) == expected


def test_timing_and_octave():
    notes = progression("C", "major", [1, 4], octave=2, beats=2, start=8, velocity=0.5)
    assert chords(notes)[0] == [36, 40, 43]
    assert sorted({(n["time"], n["duration"], n["velocity"]) for n in notes}) == [
        (8, 2, 0.5),
        (10, 2, 0.5),
    ]


@pytest.mark.parametrize(
    ("args", "options"),
    [
        (("H", "major", [1]), {}),
        (("C", "blues", [1]), {}),
        (("C", "major", []), {}),
        (("C", "major", [8]), {}),
        (("C", "major", [0]), {}),
        (("C", "major", ["iiii"]), {}),
        (("C", "major", ["x"]), {}),
        (("C", "major", [1]), {"beats": 0}),
        (("C", "major", [1]), {"octave": 10}),
    ],
)
def test_bad_progressions_are_refused(args, options):
    with pytest.raises(ValueError):
        progression(*args, **options)


def grid_notes():
    return [
        {"midi": 60, "time": i * 0.25, "duration": 0.25, "velocity": 0.8, "slide": i == 0}
        for i in range(16)
    ]


def test_humanize_stays_in_bounds_and_keeps_the_length():
    source = grid_notes()
    out = humanize(source, velocity=0.5, timing=0.05, seed=3)
    assert source == grid_notes()
    assert out == humanize(source, velocity=0.5, timing=0.05, seed=3) != source
    for old, new in zip(source, out, strict=True):
        assert abs(new["time"] - old["time"]) <= 0.05 and new["time"] >= 0
        assert 0.05 <= new["velocity"] <= 1
        assert new["time"] + new["duration"] <= old["time"] + old["duration"] + 1e-9
        assert (new["midi"], new["slide"]) == (60, old["slide"])


def test_swing_moves_only_every_second_grid_step():
    source = grid_notes()
    source[3]["time"] += 0.1  # off the grid: left where it is
    out = humanize(source, velocity=0, timing=0, swing=1.0)
    moved = {
        i: n["time"] - source[i]["time"]
        for i, n in enumerate(out)
        if n["time"] != source[i]["time"]
    }
    assert moved == {i: pytest.approx(0.125) for i in (1, 5, 7, 9, 11, 13, 15)}
    assert out[15]["time"] + out[15]["duration"] == pytest.approx(4)


def test_a_step_stays_a_step():
    step = {"midi": 60, "time": 1.0, "duration": 0, "velocity": 0.8}
    assert humanize([step], timing=0.1, seed=1)[0]["duration"] == 0


@pytest.mark.parametrize("options", [{"velocity": -1}, {"timing": -1}, {"grid": 0}, {"swing": 1.5}])
def test_bad_humanize_settings_are_refused(options):
    with pytest.raises(ValueError):
        humanize(grid_notes(), **options)
