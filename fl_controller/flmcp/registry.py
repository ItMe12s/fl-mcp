"""Commands by name. Each module adds its own with @handler."""

import json
from pathlib import Path

# Next to device_FLStudioMCP.py. FL does not let scripts read the registry to find it.
FOLDER = Path(__file__).parent.parent
HANDLERS = {}
_last = None  # the command run last


def handler(action):
    """Register a function for an action. It gets the command's parameters as keywords,
    returns something JSON can hold, and raises ValueError for a request it refuses."""

    def register(fn):
        HANDLERS[action] = fn
        return fn

    return register


def run(text):
    """Run one command given as JSON and return its answer as JSON."""
    request = {}
    try:
        request = json.loads(text)
        fn = HANDLERS.get(request["action"])
        if fn is None:
            raise ValueError("unknown command. Reinstall the controller and restart FL Studio")
        return json.dumps({"id": request["id"], "result": fn(**request["params"])})
    except Exception as error:  # everything goes back to the server, FL must not see it
        kind = "" if isinstance(error, ValueError) else f"{type(error).__name__}: "
        return json.dumps({"id": request.get("id"), "error": f"{kind}{error}"})


def answer_pending():
    """Run the command in the command file and write its answer."""
    global _last
    try:
        text = (FOLDER / "mcp_command.json").read_text(encoding="utf-8")
    except FileNotFoundError:  # the server gave it up while FL was busy
        return
    if text == _last:  # the notes of several commands came at once, each has its own id
        return
    _last = text
    answer = run(text)
    # FL's Python cannot rename files, so the server retries until this parses
    (FOLDER / "mcp_response.json").write_text(answer, encoding="utf-8")
