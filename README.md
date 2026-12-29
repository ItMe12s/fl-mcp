# fl-mcp

An MCP server that lets an AI use FL Studio on Windows:
write notes, design sounds, arrange, mix, automate, render and measure the result.

## Disclaimer

This will not make music for you. It gives an AI hands in FL Studio and not taste.
Expect to prompt a lot, and to need real music making experience, or an agent skill of your own that brings it.
Listen before you keep anything.

## History

This started as a fork of [karl-andres/fl-studio-mcp](https://github.com/karl-andres/fl-studio-mcp).
I needed to move a project from Serum (VST3) to free plugins and mix it for small speakers, and the original could not do that.
I was too lazy to do it by hand, got carried away, and now there is this.

## Install

You need FL Studio 2024 or later, Git, [uv](https://docs.astral.sh/uv/),
[loopMIDI](https://www.tobias-erichsen.de/software/loopmidi.html) and FFmpeg on `PATH`.
Only FL Studio 26.2.3 on Windows 11 is tested.

```powershell
git clone https://github.com/ItMe12s/fl-mcp.git
cd fl-mcp
powershell -ExecutionPolicy Bypass -File install.ps1
```

This also adds the server to Claude Code if you have it.
For other MCP clients:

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

Then, once:

1. Create a port in loopMIDI and keep it running.
2. In FL Studio, open Options > MIDI Settings, enable that port under Input and set its controller type to FL Studio MCP Controller.
3. Restart FL Studio and your AI app.

To update, close your AI apps, run `git pull` and `install.ps1` again, then restart FL Studio.

If something is not found, set `FL_MCP_MIDI_PORT` (part of the port's name), `FL_MCP_SETTINGS_DIR` (FL's `Settings` folder) or `FL_MCP_EXE` (path of `FL64.exe`).

## Good to know

- What FL's scripting API cannot do is done in the project file: the tool saves, edits and reopens it.
  That clears FL's undo history, so the last 10 versions are kept in a `Backup` folder next to it.
- Those tools need a saved project, one running FL Studio, no open dialog and no recording.
  They do not work in the trial, which cannot reopen saved projects.
- A playing song gets 10 seconds to end before a reload.
  After that the tool fails instead.
- Rendering closes FL and opens it again.
- Clicking in FL's windows borrows your mouse pointer for about a second.
- Only open projects you trust.
  FL Studio before 2026.2 can run code hidden in a project file.

## Tools

| Area | Tool | What it does |
|---|---|---|
| Projects | `fl_status` | FL and project state |
| | `fl_changes` | What you changed |
| | `fl_start` | Start FL |
| | `fl_close` | Close FL |
| | `fl_new_project` | New project |
| | `fl_save_project` | Save |
| | `fl_restore_backup` | List or restore backups |
| | `fl_batch` | Many tools, one call |
| | `fl_history` | Undo, redo |
| Transport | `fl_transport` | Playback |
| | `fl_overview` | Whole project |
| Sounds | `fl_find` | Search plugins, presets (also FLEX's), samples |
| | `fl_add_channel` | Add instrument or sample |
| | `fl_replace_sound` | Swap sound, keep notes |
| | `fl_get_sound` | Read envelopes, filter, etc. |
| | `fl_set_sound` | Set envelopes, filter, etc. |
| Channels | `fl_get_channels` | List channels |
| | `fl_set_channel` | Edit channel |
| | `fl_play_note` | Play a note |
| | `fl_get_steps` | Read steps |
| | `fl_set_steps` | Write steps |
| | `fl_quantize` | Snap to grid |
| Patterns and notes | `fl_set_pattern` | Edit, add or copy pattern |
| | `fl_get_notes` | Read notes |
| | `fl_write_notes` | Write notes |
| | `fl_delete_notes` | Delete notes |
| | `fl_write_chords` | Write chords |
| | `fl_humanize` | Vary timing and velocity, swing |
| | `fl_import_midi` | Import MIDI |
| | `fl_export_midi` | Export MIDI |
| Mixer | `fl_get_mixer` | Read tracks |
| | `fl_set_mixer_track` | Edit track |
| | `fl_add_mixer_tracks` | Add tracks |
| | `fl_get_peaks` | Measure peaks |
| | `fl_set_effect` | Effect mix, on/off, sidechain, window |
| | `fl_move_effect` | Move or copy effect |
| | `fl_route_track` | Route tracks |
| Plugins | `fl_load_effect` | Add effect |
| | `fl_list_plugins` | List plugins |
| | `fl_get_plugin` | Read parameters |
| | `fl_set_plugin` | Set parameters |
| | `fl_step_preset` | Next or previous preset |
| Clips and automation | `fl_get_clips` | List clips |
| | `fl_add_clips` | Place clips |
| | `fl_edit_clips` | Move, resize, trim, mute |
| | `fl_split_clip` | Cut clip |
| | `fl_add_automation` | Add automation |
| | `fl_get_automation` | Read automation |
| | `fl_set_automation` | Edit automation |
| | `fl_set_arrangement` | Switch, rename or add arrangement |
| | `fl_delete` | Delete clips, patterns, channels, etc. |
| Playlist | `fl_get_playlist` | Read tracks and markers |
| | `fl_set_playlist_track` | Edit track |
| | `fl_set_group` | Group channels or tracks |
| | `fl_add_markers` | Add markers |
| | `fl_edit_markers` | Edit markers, time signatures |
| | `fl_go_to_marker` | Jump to marker |
| | `fl_select_time` | Select loop range |
| Audio | `fl_render` | Render and measure |
| | `fl_analyze_audio` | Measure a file |
| | `fl_export_audio` | Trim, fade, level, convert |
| | `fl_make_loop` | Cut a clean loop |
| | `fl_pack_sounds` | Pack one-shots for games |
| FL's windows | `fl_look` | Screenshot a window |
| | `fl_click` | Click, drag, scroll |
| | `fl_press` | Press keys, type |
| | `fl_answer_dialog` | Answer a dialog |

There are also four prompts: `review_my_mix`, `suggest_a_part`, `arrange_my_ideas` and `catch_up`.

## Development

```powershell
uv run ruff format .
uv run ruff check .
uv run pytest -q
```

The tests do not need FL Studio.
[AGENTS.md](AGENTS.md) has the layout and the rules.

## License

MIT, see [LICENSE](LICENSE).
It includes the notices of Karl Andres and calvinw, whose projects this builds on.
