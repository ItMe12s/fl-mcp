"""Playback, song position, tempo, time signature and metronome."""

import general
import midi
import mixer
import transport
import ui

from flmcp.registry import handler


def _tempo():
    # Plain BPM on some FL versions, BPM*1000 on others: plain BPM tops out at 522
    raw = mixer.getCurrentTempo(0)
    return raw / 1000 if raw >= 10000 else float(raw)


@handler("transport.state")
def state():
    ppq = general.getRecPPQ()
    return {
        "playing": bool(transport.isPlaying()),
        "recording": bool(transport.isRecording()),
        "mode": "song" if transport.getLoopMode() == 1 else "pattern",
        # getSongPos, not arrangement.currentTime: that reads 0 unless the playlist is focused
        "position_beats": transport.getSongPos(2) / ppq,
        "position_seconds": transport.getSongPos(0) / 1000,
        "position_text": transport.getSongPosHint(),
        "song_length_beats": transport.getSongLength(2) / ppq,
        "song_length_seconds": transport.getSongLength(0) / 1000,
        "tempo": _tempo(),
        # FL has no way to read the denominator
        "beats_per_bar": general.getRecPPB() // ppq,
        "metronome": bool(ui.isMetronomeEnabled()),
    }


@handler("transport.set")
def set_transport(
    control=None,  # not "action": command() takes that name
    mode=None,
    position_beats=None,
    speed=None,
    tempo=None,
    numerator=None,
    denominator=None,
    metronome=None,
):
    # setLoopMode, record, start and the metronome command only toggle
    if mode is not None and (mode == "song") != (transport.getLoopMode() == 1):
        transport.setLoopMode()
    if tempo is not None:
        # A REC event is the only scriptable way to set the tempo
        flags = midi.REC_Control | midi.REC_UpdateControl
        general.processRECEvent(midi.REC_Tempo, round(tempo * 1000), flags)
    if numerator is not None:
        general.setNumerator(numerator)
        general.setDenominator(denominator)
    if metronome is not None and metronome != bool(ui.isMetronomeEnabled()):
        transport.globalTransport(midi.FPT_Metronome, 1)
    if speed is not None:
        transport.setPlaybackSpeed(speed)
    if position_beats is not None:
        # Mode 2 is absolute ticks. Only the fraction mode takes a float
        transport.setSongPos(round(position_beats * general.getRecPPQ()), 2)
    if control == "stop":
        transport.stop()
    elif control == "record":
        transport.record()
    elif control is not None and bool(transport.isPlaying()) != (control == "play"):
        transport.start()  # toggles between play and pause
