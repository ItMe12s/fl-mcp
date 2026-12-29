"""What the composer did since the last look."""

from fl_mcp.core import tool
from fl_mcp.live import changes


@tool(reads=True)
def fl_changes() -> dict:
    """What is different in the project since the last call of this tool. Your own edits show
    up too, as FL does not record who made a change.

    Notes, clips and automation come from the project file, which is not saved for this:
    notes_and_clips tells how current they are. EQ, routing, effect and plugin settings and
    envelopes are not compared.
    """
    return changes.since_last_look()
