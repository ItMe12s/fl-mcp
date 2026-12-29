import mido
import pytest

from fl_studio_mcp.midi_file import read_midi, write_midi


def note(midi, time, duration=1.0, velocity=1.0):
    return {"midi": midi, "time": time, "duration": duration, "velocity": velocity}


def test_round_trip(tmp_path):
    tracks = [
        {
            "name": "Bässe",
            "program": 33,
            "notes": [note(40, 0, 0.5, 0.5), note(40, 0.5, 0.25), note(47, 0.5)],
        },
        {"name": "Drums", "drums": True, "notes": [note(36, 0, 0.25)]},
        {"name": "Lead", "channel": 0, "notes": [note(72, 1 / 3, 1 / 3)]},
    ]
    got = read_midi(write_midi(tmp_path / "a.mid", tracks, 140, (3, 4)))
    assert got["tempo"] == pytest.approx(140, abs=0.001) and got["time_signature"] == [3, 4]
    bass, drums, lead = got["tracks"]
    assert (bass["channel"], bass["program"], bass["drums"]) == (1, 33, False)
    assert [(n["midi"], n["time"], n["duration"]) for n in bass["notes"]] == [
        (40, 0, 0.5),
        (40, 0.5, 0.25),
        (47, 0.5, 1),
    ]
    assert bass["notes"][0]["velocity"] == pytest.approx(0.5, abs=0.004)
    assert (drums["channel"], drums["drums"], drums["program"]) == (9, True, None)
    assert lead["notes"] == [note(72, 1 / 3, 1 / 3)]
    with pytest.raises(ValueError, match="exists"):
        write_midi(tmp_path / "a.mid", tracks, 140)


def test_type_0_running_status_and_overlaps(tmp_path):
    midi = mido.MidiFile(type=0, ticks_per_beat=96)
    track = midi.add_track()
    track.append(mido.Message("program_change", channel=2, program=5))
    on = lambda note, time, channel=2, velocity=127: mido.Message(  # noqa: E731
        "note_on", channel=channel, note=note, velocity=velocity, time=time
    )
    track += [
        on(60, 0),
        on(60, 48),  # same pitch again while it sounds
        on(36, 0, channel=9),
        on(60, 48, velocity=0),  # velocity 0 ends the older one
        on(60, 96, velocity=0),
        on(64, 0),  # never ended: lasts to the end of the track
        mido.MetaMessage("end_of_track", time=96),
    ]
    midi.save(tmp_path / "a.mid")
    got = read_midi(tmp_path / "a.mid")
    assert got["tempo"] == 120 and got["time_signature"] == [4, 4]
    piano, drums = got["tracks"]
    assert (piano["channel"], piano["program"]) == (2, 5)
    assert [(n["midi"], n["time"], n["duration"]) for n in piano["notes"]] == [
        (60, 0, 1),
        (60, 0.5, 1.5),
        (64, 2, 1),
    ]
    assert drums["drums"] and drums["notes"][0]["duration"] == 2.5


def test_refusals(tmp_path):
    (tmp_path / "bad.mid").write_bytes(b"not midi")
    with pytest.raises(ValueError, match="bad.mid"):
        read_midi(tmp_path / "bad.mid")
    for bad in [note(128, 0), note(60, -1), note(60, 0, 0), note(60, 0, 1, 90)]:
        with pytest.raises(ValueError, match="Bad note"):
            write_midi(tmp_path / "a.mid", [{"notes": [bad]}])
    assert not (tmp_path / "a.mid").exists()
