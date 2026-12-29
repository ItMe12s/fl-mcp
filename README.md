# FL Studio MCP

An MCP server that lets an AI make music and sound effects in FL Studio on Windows, without touching
the mouse or keyboard: build a project, write notes, design sounds, arrange, mix, automate, render,
and measure the result.

- **60 tools**, each returning what FL reports afterwards, not what was asked for.
- **Works by ear**: renders the mix, stems or single patterns, then reports loudness, true peak,
  spectrum, phone speaker loudness and sync point.
- **Finishes files**: exports to a loudness target, cuts click free loops, packs one-shots for games.
- **Safe**: project file edits keep a backup, and nothing discards unsaved work unless told to.

Checked with FL Studio 26.2.3 on Windows 11.

## Install

You need FL Studio 2024 or later, [uv](https://docs.astral.sh/uv/),
[loopMIDI](https://www.tobias-erichsen.de/software/loopmidi.html) and, for the audio tools,
[FFmpeg](https://ffmpeg.org) on `PATH`.

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1
```

This installs the packages, copies the controller script into FL's settings folder and adds the server
to Claude Code if it is installed. For other MCP clients:

```json
{
  "mcpServers": {
    "fl-studio": {
      "command": "uv",
      "args": ["run", "--directory", "C:\\path\\to\\fl-studio-mcp", "fl-studio-mcp"]
    }
  }
}
```

Then once in FL Studio: create a port in loopMIDI and keep it running, open *Options > MIDI Settings*,
enable that port under *Input*, and set its controller type to **FL Studio MCP Controller**.

After an update, run `install.ps1` again and restart FL Studio and the MCP client.

| Variable | Use |
|---|---|
| `FL_STUDIO_MCP_MIDI_PORT` | Part of the MIDI port's name, if it does not contain "loopMIDI" |
| `FL_STUDIO_MCP_SETTINGS_DIR` | FL's `Settings` folder, if it is not found |

## How it works

FL's scripting API covers the transport, mixer, channels, plugins, steps and patterns. Those tools
change the running FL at once: the server writes a command file, wakes the controller script with a
MIDI note, and reads its answer.

The API cannot place clips, write notes into any channel, automate, edit envelopes or delete things.
Those tools save the project, edit its file, keep a copy in a `Backup` folder next to it (the last 10)
and reopen it. That takes about 2 seconds and clears FL's undo history; `fl_restore_backup` goes back
instead. Their descriptions say "Reloads the project".

## Limits

- Rendering needs FL closed: `fl_render` with `close_fl=true` closes it and opens the project again.
- FL renders at 44.1 kHz in the bit depth last chosen in its export window. `fl_export_audio` converts
  to 48 kHz.
- FL's envelopes and filter work on samplers, audio clips and the classic generators (3x Osc, Fruity
  DX10, Slicer, Granulizer). Other plugins have their own, see `fl_set_plugin`.
- A plugin's window beyond its automatable parameters, such as Slicex markers or Patcher wiring,
  cannot be reached.
- While FL shows a dialog it answers nothing else: `fl_answer_dialog` shows and answers it.
- Only open projects you trust. FL Studio before 2026.2 can run code hidden in a project file
  ([Image-Line's notice](https://support.image-line.com/action/knowledgebase?ans=1020)).

## Tools

### Projects and FL itself

| Tool | What it does |
|---|---|
| `fl_status` | Whether FL Studio runs and answers, the open project, unsaved changes, undo and dialogs. |
| `fl_start` | Start FL Studio if it is not running, and open a project in it. |
| `fl_close` | Close FL Studio. |
| `fl_new_project` | Create a project file and open it. |
| `fl_save_project` | Save the open project. |
| `fl_restore_backup` | List the open project's backups, or go back to one. |
| `fl_answer_dialog` | Look at the dialog FL Studio waits on, or answer it. |
| `fl_history` | Undo, redo, or save a named undo point before a series of live changes. |
| `fl_window` | Show or hide one of FL's windows, for the person watching. |

### Finding and adding sounds

| Tool | What it does |
|---|---|
| `fl_find` | Search what is installed: instruments, effects, instrument presets, audio samples. |
| `fl_add_channel` | Add a channel: an instrument, a sample, or a copy of another channel. |
| `fl_replace_sound` | Give a channel another sound. |

### Transport

| Tool | What it does |
|---|---|
| `fl_transport` | Read and control playback. |
| `fl_overview` | The whole project: transport, patterns, channels, changed playlist tracks, markers and used mixer tracks. |

### Channels and steps

| Tool | What it does |
|---|---|
| `fl_get_channels` | Channel rack channels. |
| `fl_set_channel` | Change a channel. |
| `fl_play_note` | Preview a channel's sound. |
| `fl_get_steps` | The current pattern's step sequencer row of a channel. |
| `fl_set_steps` | Write a channel's step row in the current pattern, replacing it. |
| `fl_quantize` | Snap a channel's notes in the current pattern to the grid. |

### Patterns

| Tool | What it does |
|---|---|
| `fl_set_pattern` | Change a pattern, start a new one, or copy one. |

### Notes and MIDI

| Tool | What it does |
|---|---|
| `fl_get_notes` | Read the notes of a channel in a pattern. |
| `fl_write_notes` | Write notes into a channel. |
| `fl_delete_notes` | Delete single notes. |
| `fl_write_chords` | Write a chord progression into a channel. |
| `fl_humanize` | Vary velocity and timing of a channel's notes, or add swing. |
| `fl_import_midi` | Look into a MIDI file, or write its tracks into channels. |
| `fl_export_midi` | Write a pattern's notes to a MIDI file, one track per channel. |

### Sound design

| Tool | What it does |
|---|---|
| `fl_get_sound` | Read a channel's envelopes and LFOs in use, filter, echo, arpeggiator and sample settings. |
| `fl_set_sound` | Shape a channel's sound. |
| `fl_move_effect` | Move or copy an effect with all its settings to another slot. |

### Mixer

| Tool | What it does |
|---|---|
| `fl_get_mixer` | Get one mixer track in full, or an overview of every track in use. |
| `fl_set_mixer_track` | Change a mixer track. |
| `fl_get_peaks` | Measure the peak level of mixer tracks while FL is playing. |
| `fl_set_effect` | Change an effect slot: its Mix knob, its on/off switch or its plugin window. |
| `fl_route_track` | Send one mixer track to another, or remove that route. |

### Plugins

| Tool | What it does |
|---|---|
| `fl_load_effect` | Load an effect into the next free slot of a mixer track. |
| `fl_list_plugins` | List every loaded instrument and effect with its target for the other plugin tools. |
| `fl_get_plugin` | Get a plugin's preset and its named parameters, values from 0 to 1. |
| `fl_set_plugin` | Set plugin parameters. |
| `fl_step_preset` | Switch a plugin to a later or earlier preset. |

### Clips, automation, arrangements

| Tool | What it does |
|---|---|
| `fl_get_clips` | List the clips on the playlist, the patterns and the arrangements. |
| `fl_add_clips` | Place clips on the playlist, a whole song in one call. |
| `fl_edit_clips` | Move, resize, trim or mute clips. |
| `fl_split_clip` | Cut a clip into parts, to rearrange, mute or delete some. |
| `fl_add_automation` | Automate a control of a channel, mixer track or plugin with a clip on the playlist. |
| `fl_get_automation` | Read automation clips with their points. |
| `fl_set_automation` | Replace the points of an automation clip. |
| `fl_set_arrangement` | Switch to an arrangement, rename it, or make a new one. |
| `fl_delete` | Delete clips, patterns, channels and mixer effects. |

### Playlist tracks and markers

| Tool | What it does |
|---|---|
| `fl_get_playlist` | Time markers in order (FL does not tell their positions), the track count, and the tracks that were named, colored, muted or soloed. |
| `fl_set_playlist_track` | Change a playlist track. |
| `fl_add_markers` | Add time markers, for song sections or video cues. |
| `fl_go_to_marker` | Move the playhead to a time marker, in song mode. |
| `fl_select_time` | Select a time range in the playlist, which song mode loops. |

### Rendering

| Tool | What it does |
|---|---|
| `fl_render` | Render the saved project to files and measure them. |

### Audio files

| Tool | What it does |
|---|---|
| `fl_analyze_audio` | Measure an audio file: loudness, peaks, clipping, spectrum, stereo, silence, sync point. |
| `fl_export_audio` | Make a finished file from a render: trim, fade, set the level, convert, measure again. |
| `fl_make_loop` | Cut a sample exact, click free loop out of an audio file. |
| `fl_pack_sounds` | Pack takes of one-shot sounds into one file for a game, with a JSON map beside it. |

## Development

```powershell
uv run ruff check .
uv run pytest -q
```

The tests need no FL Studio: tools run against the real controller code on FL's API stubs.
[AGENTS.md](AGENTS.md) has the layout and the rules for changes.

## Credits

Started from [karl-andres/fl-studio-mcp](https://github.com/karl-andres/fl-studio-mcp) and
[calvinw/fl-studio-mcp](https://github.com/calvinw/fl-studio-mcp). Built with
[FastMCP](https://github.com/jlowin/fastmcp), [mido](https://github.com/mido/mido) and the
[FL Studio API stubs](https://github.com/IL-Group/FL-Studio-API-Stubs). MIT, see [LICENSE](LICENSE).
