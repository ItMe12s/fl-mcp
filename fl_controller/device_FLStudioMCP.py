# name=FL Studio MCP Controller
# supportedDevices=FL Studio MCP
"""Runs inside FL Studio and answers the commands of the MCP server.

The server writes a command file and sends MIDI note 127, see flmcp/registry.py.
"""

import importlib
import pkgutil
import sys

import ui

# FL keeps imported modules when it reloads this script, so an update would not be seen
for _name in [name for name in sys.modules if name.split(".")[0] == "flmcp"]:
    del sys.modules[_name]

import flmcp  # noqa: E402
from flmcp.registry import FOLDER, HANDLERS, answer_pending  # noqa: E402

for _module in pkgutil.iter_modules(flmcp.__path__):
    importlib.import_module(f"flmcp.{_module.name}")  # adds its commands to HANDLERS

TRIGGER_NOTE = 127


def OnInit():
    print(f"FL Studio MCP Controller: {len(HANDLERS)} commands, files in {FOLDER}")


def OnMidiMsg(event):
    if event.midiId == 0x90 and event.data1 == TRIGGER_NOTE and event.data2 > 0:
        event.handled = True
        try:
            answer_pending()
        except OSError as error:
            print(f"Cannot write the answer: {error}")
            ui.setHintMsg("MCP: FL Studio blocked the answer file, see View > Script output")
