"""Tools under test reach the real controller code, which runs on FL's API stubs."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "fl_controller"))


@pytest.fixture(autouse=True)
def bridge(monkeypatch):
    """Answers commands in this process instead of over MIDI. Returns the actions sent so far.

    The stubs (package fl-studio-api-stubs) return fixed values: a test that needs state
    monkeypatches the functions it uses, for example mixer.getTrackVolume.
    """
    import device_FLStudioMCP  # noqa: F401 - registers every handler
    from flmcp import registry

    from fl_studio_mcp import link

    sent = []

    def exchange(request, timeout):
        sent.append(request["action"])
        answer = json.loads(registry.run(json.dumps(request)))
        assert answer.pop("id") == request["id"]
        return answer

    monkeypatch.setattr(link, "_exchange", exchange)
    return sent
