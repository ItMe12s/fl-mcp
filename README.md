# fl-mcp

An MCP server that lets an AI work in FL Studio on Windows, beside you or on its own. MCP (Model
Context Protocol) is how AI apps such as Claude use other programs: you ask in your own words, and
the AI calls the tools listed below. It can build a project, write notes, design sounds, arrange,
mix, automate, render, and measure the result. FL can stay behind other windows meanwhile.

**Composing together:** the AI can see what you are on and what you changed, and it does not reload
the project while the song plays. See [Working together](#working-together).

- **66 tools**. Those that change something report what FL says afterwards.
- **Many edits in one go**: `fl_batch` runs up to 50 tools in one call and reloads the project once.
- **Short answers**: tools leave out what is at its default and return only what they changed, so more
  of the AI's context is left for your song.
- **Works by ear**: renders the mix, stems or single patterns, then reports loudness, true peak,
  spectrum, phone speaker loudness and sync point.
- **Reaches FL's windows**: sees and operates windows, menus and plugins, for what has no tool:
  samples on FPC pads, Edison, Slicex, Patcher, plugin preset menus.
- **Finishes files**: exports to a loudness target, cuts click free loops, packs one-shots for games.
- **Keeps backups**: of the project, before a tool changes its file.

Tested with FL Studio 26.2.3 on Windows 11 only. It is written for FL Studio 2024 and later, but
older versions than 26.2.3 may lack something: tell me in an issue.

## Working together

- **It waits for you.** Before a tool reloads or closes the project, it gives a playing song 10
  seconds to end. If it still plays, the AI is told to ask you or try later.
- **It backs up your last save.** When a tool saves over unsaved work, the version you last saved
  goes to the `Backup` folder first.
- **It knows where you are.** `fl_status` tells it which channel, pattern, mixer track and window
  you are on, so "this channel" works.
- **It sees your edits.** `fl_changes` tells it what changed since it last looked.
- **It is told how to behave.** The server asks every AI to work in small steps, add rather than
  replace, and offer ideas before it decides matters of taste.

Your AI app may also offer these prompts:

| Prompt | What it does |
|---|---|
| `review_my_mix` | Listens to the mix and suggests three changes. Asks before rendering. |
| `suggest_a_part` | Three ideas for a new part, a bassline unless you name another. |
| `arrange_my_ideas` | Plans a song from your patterns. |
| `catch_up` | Tells you what you changed since it last looked. |

Limits of this:

- A reload clears FL's undo history. Use a backup to go back.
- `fl_changes` cannot see unsaved notes, clips and automation until you save. Nor does it compare EQ,
  routing, effect and plugin settings or envelopes.
- The AI's own edits show up in `fl_changes` too: FL does not record who made a change.
- The AI can still get things wrong, or not follow the guidance. Listen before you keep its work.

## Install

You need FL Studio 2024 or later, [Git](https://git-scm.com), [uv](https://docs.astral.sh/uv/),
[loopMIDI](https://www.tobias-erichsen.de/software/loopmidi.html) and [FFmpeg](https://ffmpeg.org)
on `PATH` (for the audio tools and the window pictures).

```powershell
git clone https://github.com/ItMe12s/fl-mcp.git
cd fl-mcp
powershell -ExecutionPolicy Bypass -File install.ps1
```

This installs the packages, copies the controller script into FL's settings folder and adds the server
to Claude Code if it is installed. For other MCP clients, add this to their configuration:

```json
{
  "mcpServers": {
    "fl-mcp": {
      "command": "uv",
      "args": ["run", "--no-sync", "--directory", "C:\\path\\to\\fl-mcp", "fl-mcp"]
    }
  }
}
```

`--no-sync` starts the server without changing installed packages, which another client may be using.

Then once in FL Studio: create a port in loopMIDI and keep it running, open *Options > MIDI Settings*,
enable that port under *Input*, and set its controller type to **FL Studio MCP Controller**. Restart
FL Studio and your AI app.

To update, close your AI apps, run `git pull` and `install.ps1` again, then restart FL Studio.

Several AI apps can be connected at once. They take turns: a call waits up to 30 seconds for the
other to finish, then fails.

| Variable | Use |
|---|---|
| `FL_MCP_MIDI_PORT` | Part of the MIDI port's name, if it does not contain "loopMIDI" |
| `FL_MCP_SETTINGS_DIR` | FL's `Settings` folder, if it is not found |
| `FL_MCP_EXE` | Full path of `FL64.exe`, if it is not found |

## How it works

FL's scripting API covers the transport, mixer, channels, plugins, steps and patterns. Those tools
change the running FL at once: the server writes a command file, wakes the controller script with a
MIDI note, and reads its answer.

The API cannot place clips, write notes into any channel, automate, edit envelopes or delete things.
Those tools save the project, edit its file, keep a copy in a `Backup` folder next to it (the last 10)
and reopen it. That takes about a second and clears FL's undo history; `fl_restore_backup` goes back
instead. Their descriptions say "Reloads the project".

For the rest, `fl_look` returns a picture of one window, and `fl_click` and `fl_press` send clicks and
keys to it. FL needs no focus for that. A click or drag uses your mouse pointer for up to a second or
so and puts it back: moving the mouse just then can spoil the action.

Tools that only read, and tools that can lose something, are labelled as such, so your AI app can
decide when to ask you.

## Limits

- Tools that reload the project need it saved as a file, one running FL Studio, no open dialog and
  no recording. A trial FL Studio cannot reopen saved projects.
- Rendering needs FL closed: `fl_render` with `close_fl=true` closes it and opens the project again.
  It needs saved changes first.
- FL renders at 44.1 kHz in the bit depth last chosen in its export window. `fl_export_audio` converts
  to 48 kHz unless told another rate.
- FL's envelopes and filter work on samplers, audio clips and the classic generators (3x Osc, Fruity
  DX10, Slicer, Granulizer). Other plugins have their own, see `fl_set_plugin`.
- The window tools go by what the AI sees in a picture. They are slower and less exact than the others,
  and small or crowded controls can take a second try. A minimized FL is brought back first.
- While FL shows a dialog, answer that first: `fl_look` shows it, `fl_answer_dialog` or `fl_click`
  answers it.
- Only open projects you trust. FL Studio before 2026.2 can run code hidden in a project file
  ([Image-Line's notice](https://support.image-line.com/action/knowledgebase?ans=1020)).

## Tools

### Projects and FL itself

| Tool | What it does |
|---|---|
| `fl_status` | Whether FL Studio runs and answers, the open project, unsaved changes, undo and dialogs. |
| `fl_changes` | What is different in the project since the last call of this tool. |
| `fl_start` | Start FL Studio if it is not running, and open a project in it. |
| `fl_close` | Close FL Studio. Refuses while there are unsaved changes, unless told what to do. |
| `fl_new_project` | Create a project file and open it. Refuses while the open project has unsaved changes. |
| `fl_save_project` | Save the open project. |
| `fl_restore_backup` | List the open project's backups, or go back to one. Reloads the project. |
| `fl_batch` | Run several tools in order, in one call. |
| `fl_history` | Undo, redo, or save a named undo point before a series of live changes. |

### Finding and adding sounds

| Tool | What it does |
|---|---|
| `fl_find` | Search what is installed: instruments, effects, their presets, audio samples. |
| `fl_add_channel` | Add a channel: an instrument, a sample, a copy of another channel, or a layer. |
| `fl_replace_sound` | Give a channel another sound. Notes, name, color, volume, pan and mixer track stay. |

### Transport and overview

| Tool | What it does |
|---|---|
| `fl_transport` | Read and control playback. Returns the state now; with no arguments only that. |
| `fl_overview` | The whole project: transport, patterns, channels, changed playlist tracks, markers and used mixer tracks. |

### Channels and steps

| Tool | What it does |
|---|---|
| `fl_get_channels` | Channel rack channels. |
| `fl_set_channel` | Change a channel. Returns what was set. |
| `fl_play_note` | Play a note on a channel now. It is only recorded while FL records and plays. |
| `fl_get_steps` | The current pattern's step sequencer row of a channel. |
| `fl_set_steps` | Write a channel's step row in the current pattern, replacing it. |
| `fl_quantize` | Snap a channel's notes in the current pattern to the grid. |

### Patterns

| Tool | What it does |
|---|---|
| `fl_set_pattern` | Change a pattern, start a new one, or copy one. Returns what was set. |

### Notes and MIDI

| Tool | What it does |
|---|---|
| `fl_get_notes` | Read a channel's notes in a pattern. Fails while there are unsaved changes. |
| `fl_write_notes` | Write notes into a channel. Send all of a channel's notes at once. Reloads the project. |
| `fl_delete_notes` | Delete single notes. Reloads the project. |
| `fl_write_chords` | Write a chord progression into a channel. Reloads the project. |
| `fl_humanize` | Vary velocity and timing of a channel's notes, or add swing. Reloads the project. |
| `fl_import_midi` | Look into a MIDI file, or write its tracks into channels. Reloads the project. |
| `fl_export_midi` | Write a pattern's notes to a MIDI file, one track per channel. |

### Sound design

| Tool | What it does |
|---|---|
| `fl_get_sound` | Read a channel's envelopes and LFOs in use, filter, echo, arpeggiator and sample settings. |
| `fl_set_sound` | Shape a channel's sound. Reloads the project. Returns those set. |
| `fl_move_effect` | Move or copy an effect with all its settings to another slot. Reloads the project. |

### Mixer

| Tool | What it does |
|---|---|
| `fl_get_mixer` | Get one mixer track in full, or an overview of every track in use. |
| `fl_set_mixer_track` | Change a mixer track. Omitted fields stay. Returns what was set. |
| `fl_get_peaks` | Measure the peak level of mixer tracks while FL is playing. |
| `fl_set_effect` | Change an effect slot: its Mix knob, its on/off switch or its plugin window. |
| `fl_route_track` | Send one mixer track to another, or remove that route. |

### Plugins

| Tool | What it does |
|---|---|
| `fl_load_effect` | Load an effect into the next free slot of a mixer track. FL opens its window. |
| `fl_list_plugins` | List every loaded instrument and effect with its target for the other plugin tools. |
| `fl_get_plugin` | Get a plugin's preset and its named parameters, values from 0 to 1. |
| `fl_set_plugin` | Set plugin parameters. Nothing is written if one of them is refused. |
| `fl_step_preset` | Switch a plugin to a later or earlier preset. |

### Clips, automation, arrangements

| Tool | What it does |
|---|---|
| `fl_get_clips` | List the playlist's clips, patterns and arrangements. Fails while there are unsaved changes. |
| `fl_add_clips` | Place clips on the playlist, a whole song in one call. Reloads the project. |
| `fl_edit_clips` | Move, resize, trim or mute clips. Reloads the project. Returns their names now. |
| `fl_split_clip` | Cut a clip into parts, to rearrange, mute or delete some. Reloads the project. |
| `fl_add_automation` | Automate a control of a channel, mixer track or plugin with a clip on the playlist. |
| `fl_get_automation` | Read automation clips, points as [beat, value, tension, shape]. Fails while there are unsaved changes. |
| `fl_set_automation` | Replace the points of an automation clip. Reloads the project. The clip keeps its length. |
| `fl_set_arrangement` | Switch to an arrangement, rename it, or make a new one. Reloads the project. |
| `fl_delete` | Delete clips, patterns, channels, mixer effects and time markers. Reloads the project. |

### Playlist tracks and markers

| Tool | What it does |
|---|---|
| `fl_get_playlist` | Time markers in order (FL does not tell their positions), the track count, and the tracks that were named, colored, muted or soloed. |
| `fl_set_playlist_track` | Change a playlist track. Returns what was set. |
| `fl_edit_markers` | Rename, move or delete time markers, and add or change time signatures. |
| `fl_set_group` | Group channels in the channel rack, or group playlist tracks. Reloads the project. |
| `fl_add_markers` | Add time markers, for song sections or video cues. |
| `fl_go_to_marker` | Move the playhead to a time marker, in song mode. |
| `fl_select_time` | Select a time range in the playlist, which song mode loops. No arguments clears it. |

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

### FL's windows

| Tool | What it does |
|---|---|
| `fl_look` | Get a picture of one of FL Studio's windows, opening it if needed. |
| `fl_click` | Click, drag or turn the wheel in a window. |
| `fl_press` | Press keys or type text in FL Studio. Returns a picture of the result. |
| `fl_answer_dialog` | Answer the dialog FL Studio waits on, see it with fl_look. |

## Development

```powershell
uv run ruff check .
uv run pytest -q
```

The tests need no FL Studio: tools run against the real controller code on FL's API stubs. A few are
skipped without FFmpeg or FL's demo projects.
[AGENTS.md](AGENTS.md) has the layout and the rules for changes.

## Credits

This started from [karl-andres/fl-studio-mcp](https://github.com/karl-andres/fl-studio-mcp), the
original project, and [calvinw/fl-studio-mcp](https://github.com/calvinw/fl-studio-mcp). Built with
[FastMCP](https://github.com/jlowin/fastmcp), [mido](https://github.com/mido/mido) and the
[FL Studio API stubs](https://github.com/IL-Group/FL-Studio-API-Stubs).

MIT License, Copyright (c) 2026 imes. [LICENSE](LICENSE) keeps the notices of the original projects.
