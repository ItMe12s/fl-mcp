"""The assembled server: every tool registers, described in a text an AI can read."""

import ast
import asyncio
import inspect
import re
import threading
import time
from pathlib import Path

import pytest
from fastmcp import Client

from fl_mcp import core, server

TOOLS_DIR = Path(server.__file__).parent / "tools"
TOOLS = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}
LIMIT = 2500


def declared() -> list[tuple[str, ast.FunctionDef]]:
    """Every function marked @tool in the tools folder, with its module."""
    return [
        (".".join(path.relative_to(TOOLS_DIR).with_suffix("").parts), node)
        for path in TOOLS_DIR.rglob("*.py")
        for node in ast.parse(path.read_text(encoding="utf-8")).body
        if isinstance(node, ast.FunctionDef)
        # @tool or @tool(...)
        and "tool" in [getattr(getattr(m, "func", m), "id", "") for m in node.decorator_list]
    ]


def test_every_tool_registers_once():
    names = [node.name for _, node in declared()]
    assert len(names) == len(set(names))
    assert set(TOOLS) == set(names)


def test_no_public_fl_function_misses_the_decorator():
    plain = [
        node.name
        for path in TOOLS_DIR.rglob("*.py")
        for node in ast.parse(path.read_text(encoding="utf-8")).body
        if isinstance(node, ast.FunctionDef)
        and node.name.startswith("fl_")
        and node.name not in TOOLS
    ]
    assert plain == []


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_tool_text(name):
    tool = TOOLS[name]
    properties = tool.parameters.get("properties", {})
    assert tool.description
    assert [p for p, schema in properties.items() if not schema.get("description")] == []
    texts = [tool.description, *(schema.get("description", "") for schema in properties.values())]
    assert sum(map(len, texts)) <= LIMIT


@pytest.mark.parametrize(("module", "node"), declared(), ids=lambda x: getattr(x, "name", ""))
def test_every_documented_parameter_exists(module, node):
    function = getattr(__import__(f"fl_mcp.tools.{module}", fromlist=[module]), node.name)
    text = inspect.getdoc(function)
    section = text.partition("\nArgs:\n")[2]
    documented = re.findall(r"(?m)^    (\w+):", section)
    assert documented == [p for p in inspect.signature(function).parameters if p in documented]
    assert set(documented) == set(inspect.signature(function).parameters)


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_a_tool_that_reloads_the_project_says_so(name):
    node = next(node for _, node in declared() if node.name == name)
    calls = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
    if calls & {"edit_open_project", "_write", "_change"}:
        assert "reloads the project" in " ".join(TOOLS[name].description.split()).lower()


def test_readme_lists_every_tool():
    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    assert set(re.findall(r"`(fl_\w+)`", readme.partition("\n## Tools\n")[2])) == set(TOOLS)


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("fl_edit_clips", {"edits": [{"clip": "1@0", "start": 8}]}),
        ("fl_add_clips", {"clips": [{"track": 1, "start_beat": 0, "patern": 1}]}),
        ("fl_set_automation", {"channel": 1, "points": [{"beat": 0, "value": 1, "curve": 1}]}),
        ("fl_set_mixer_track", {"track": 1, "eq": [{"band": 0, "gain": 6}]}),
        ("fl_set_plugin", {"target": "channel:0", "parameters": [{"parameter": 0, "val": 1}]}),
    ],
)
def test_misspelled_fields_are_refused_not_dropped(name, arguments):
    async def call():
        async with Client(server.mcp) as client:
            return await client.call_tool(name, arguments, raise_on_error=False)

    result = asyncio.run(call())
    assert result.is_error and "Extra inputs" in result.content[0].text


def test_tools_run_one_at_a_time(monkeypatch):
    active, most = 0, 0

    def slow():
        """Work."""
        nonlocal active, most
        active += 1
        most = max(most, active)
        time.sleep(0.05)
        active -= 1

    registered = []
    monkeypatch.setattr(core.mcp, "add_tool", registered.append)
    core.tool(slow)
    threads = [threading.Thread(target=registered[0].fn) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert most == 1


def test_only_what_reads_is_labelled_read_only():
    for name, tool in TOOLS.items():
        reads = tool.annotations.read_only_hint
        assert not (reads and tool.annotations.destructive_hint)
        text = " ".join(tool.description.split()).lower()
        assert not (reads and "reloads the project" in text), name
    assert TOOLS["fl_status"].annotations.read_only_hint
    assert TOOLS["fl_delete"].annotations.destructive_hint


def test_dicts_stay_structured_without_a_schema():
    async def call():
        async with Client(server.mcp) as client:
            return await client.call_tool("fl_get_mixer", {"track": None})

    assert "tracks" in asyncio.run(call()).structured_content


def test_optional_parameters_are_described_without_null():
    track = TOOLS["fl_get_mixer"].parameters["properties"]["track"]
    assert track == {"type": "integer", "description": track["description"]}
    # Here null means something else than leaving it out
    assert "null" in str(TOOLS["fl_export_audio"].parameters["properties"]["trim_db"])


def test_another_server_is_kept_out(monkeypatch, tmp_path):
    monkeypatch.setattr(core, "LOCK_FILE", tmp_path / "lock")
    monkeypatch.setattr(core, "LOCK_TIMEOUT", 0.1)
    # A second handle counts as another process
    with (
        core._only_server(),
        pytest.raises(RuntimeError, match="Another AI client"),
        core._only_server(),
    ):
        pass
    with core._only_server():
        pass


def test_prompts_name_only_tools_that_exist():
    prompts = asyncio.run(server.mcp.list_prompts())
    assert len(prompts) == 4
    text = core.INSTRUCTIONS
    for prompt in prompts:
        text += asyncio.run(prompt.render({})).messages[0].content.text
    assert set(re.findall(r"fl_\w+", text)) <= set(TOOLS)
