"""Playlist tracks (numbered from 1), time markers and the time selection."""

import arrangement
import general
import playlist

from flmcp.colors import hex_color, rgb
from flmcp.registry import handler
from flmcp.session import select_time, time_selection


def _check(track):
    if not 1 <= track <= playlist.trackCount():
        raise ValueError(f"Playlist track {track} is out of range 1..{playlist.trackCount()}")


def _track(i):
    return {
        "track": i,
        "name": playlist.getTrackName(i),
        "color": hex_color(playlist.getTrackColor(i)),
        "mute": bool(playlist.isTrackMuted(i)),
        "solo": bool(playlist.isTrackSolo(i)),
    }


@handler("playlist.tracks")
def tracks(track=None):
    if track is not None:
        _check(track)
        return _track(track)
    every = [_track(i) for i in range(1, playlist.trackCount() + 1)]
    # FL does not tell its stock colour, and a solo mutes all the others:
    # what most tracks have counts as unchanged
    colors = [t["color"] for t in every]
    color = max(set(colors), key=colors.count, default=None)
    others_muted = sum(t["mute"] for t in every) > len(every) / 2
    return {
        "count": len(every),
        "unlisted_muted": others_muted,
        "tracks": [
            t
            for t in every
            if t["name"] != f"Track {t['track']}"
            or t["color"] != color
            or t["solo"]
            or t["mute"] != others_muted
        ],
    }


@handler("playlist.set")
def set_track(track, name=None, color=None, mute=None, solo=None):
    _check(track)
    color = None if color is None else rgb(color)
    if name is not None:
        playlist.setTrackName(track, name)
    if color is not None:
        playlist.setTrackColor(track, color)
    # Both calls toggle
    if solo is not None and solo != bool(playlist.isTrackSolo(track)):
        playlist.soloTrack(track)
    if mute is not None and mute != bool(playlist.isTrackMuted(track)):
        playlist.muteTrack(track)


@handler("playlist.markers")
def markers():
    found = []
    # There is no marker count: the names end with ""
    while len(found) < 500 and (name := arrangement.getMarkerName(len(found))):
        found.append({"index": len(found), "name": name})
    return found


@handler("playlist.all")
def tracks_and_markers():
    return {**tracks(), "markers": markers()}


@handler("playlist.add_marker")
def add_marker(name, beat):
    # A toggle: it removes a marker that is already at this time
    arrangement.addAutoTimeMarker(round(beat * general.getRecPPQ()), name)


@handler("playlist.next_marker")
def next_marker():
    arrangement.jumpToMarker(1, False)


@handler("playlist.select")
def select(start_beat=None, end_beat=None):
    """FL only takes a selection, and tells it, while the playlist is focused."""
    if start_beat is None:
        select_time(-1, -1)
    else:
        ppq = general.getRecPPQ()
        select_time(round(start_beat * ppq), round(end_beat * ppq))


@handler("playlist.selection")
def selection():
    start, end = time_selection()
    if not end > start >= 0:
        return {"start_beat": None, "end_beat": None}
    ppq = general.getRecPPQ()
    return {"start_beat": start / ppq, "end_beat": end / ppq}
