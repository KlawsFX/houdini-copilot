"""What the model is sent on every call must stay small.

The tool definitions and server instructions are part of every model call of
a conversation, and every tool result stays in it until it ends. These tests
keep them lean. They run without Houdini.

    .venv/Scripts/python.exe -m unittest tests.test_tokens -v
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "mcp"))
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
# As the other test files: never this machine's own Copilot folder or library.
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())
os.environ["HOUDINI_COPILOT_LIBRARY"] = str(
    Path(tempfile.gettempdir()) / "copilot-no-library" / "library.db")

from mcp.types import ImageContent, TextContent  # noqa: E402

from houdini_copilot_mcp import tools as _tools_registered  # noqa: E402,F401
from houdini_copilot_mcp import server  # noqa: E402
from houdini_copilot_mcp.tools import more, parts, result_with_image, takes  # noqa: E402
from houdini_copilot import policy, runner  # noqa: E402

# How many tools the model is shown, the characters of their definitions and
# of the instructions. Raise a budget only with a reason: every tool and every
# character is paid on every model call. A new tool for a rare job goes in
# policy.HIDDEN instead.
SHOWN_IN_BUILD = 116
SHOWN_IN_ASK = 56
TOOLS_BUDGET = 48000
INSTRUCTIONS_BUDGET = 5000

LISTED = asyncio.run(server.mcp.list_tools())


def keys(schema):
    """Every key of a schema, except the names of its properties."""
    if isinstance(schema, list):
        for item in schema:
            yield from keys(item)
    elif isinstance(schema, dict):
        for key, value in schema.items():
            yield key
            if key == "properties":
                for prop in value.values():
                    yield from keys(prop)
            elif key != "default":
                yield from keys(value)


def shown(mode: str) -> list:
    """The tool definitions the model is sent in a mode."""
    names = {name.split("__")[-1] for name in policy.allowed_tools(mode)}
    return [tool for tool in LISTED if tool.name in names]


class Definitions(unittest.TestCase):
    def test_the_tool_definitions_stay_within_their_budget(self):
        for mode, count, budget in ((policy.BUILD, SHOWN_IN_BUILD, TOOLS_BUDGET),
                                    (policy.ASK, SHOWN_IN_ASK, TOOLS_BUDGET // 2)):
            tools = shown(mode)
            size = sum(len(tool.description or "")
                       + len(json.dumps(tool.inputSchema, separators=(",", ":")))
                       for tool in tools)
            self.assertLessEqual(len(tools), count, mode)
            self.assertLessEqual(size, budget, mode)

    def test_the_server_instructions_stay_within_their_budget(self):
        self.assertLessEqual(len(server.mcp.instructions), INSTRUCTIONS_BUDGET)
        self.assertNotIn("{layout_guidance}", server.mcp.instructions)

    def test_schemas_carry_nothing_pydantic_adds_for_people(self):
        for tool in LISTED:
            self.assertNotIn("title", set(keys(tool.inputSchema)), tool.name)
            # An optional parameter is listed by its type, not as "X or null".
            self.assertNotIn('"null"', json.dumps(tool.inputSchema), tool.name)

    def test_a_slimmed_schema_keeps_its_parameters(self):
        card = {tool.name: tool for tool in LISTED}["get_node_card"]
        self.assertEqual(sorted(card.inputSchema["properties"]),
                         ["context", "include_help", "node_type", "parm_filter"])
        self.assertEqual(card.inputSchema["required"], ["node_type"])
        self.assertEqual(card.inputSchema["properties"]["context"],
                         {"type": "string", "default": "Sop"})
        self.assertEqual(card.inputSchema["properties"]["parm_filter"],
                         {"type": "string"})

    def test_a_property_named_title_survives(self):
        slim = server.slim_schema({
            "title": "Args", "type": "object",
            "properties": {"title": {"title": "Title", "type": "string"}}})
        self.assertEqual(slim, {"type": "object",
                                "properties": {"title": {"type": "string"}}})

    def test_descriptions_are_not_indented(self):
        for tool in LISTED:
            self.assertNotIn("\n    Args:", tool.description or "", tool.name)
            self.assertNotIn("ctx:", tool.description or "", tool.name)

    def test_no_tool_has_an_output_schema(self):
        # A tool with one answers twice: as text and as structured content,
        # which the Claude CLI appends as more text.
        self.assertEqual([t.name for t in LISTED if t.outputSchema], [])


class Results(unittest.TestCase):
    def setUp(self):
        self.server = server.CopilotMCP("test")

    def call(self, name):
        return asyncio.run(self.server.call_tool(name, {}))

    def test_a_result_is_one_line_of_json_sent_once(self):
        @self.server.tool()
        async def sample(count: int = 2) -> dict:
            return {"nodes": [{"path": "/obj/geo1", "errors": []}], "n": count}

        content = self.call("sample")
        self.assertIsInstance(content, list)   # a tuple would carry a second copy
        self.assertEqual(
            [block.text for block in content],
            ['{"nodes":[{"path":"/obj/geo1","errors":[]}],"n":2}'])

    def test_a_tool_that_is_not_async_is_compact_too(self):
        @self.server.tool()
        def plain() -> list:
            return [1, 2, {"a": "é"}]

        self.assertEqual(self.call("plain")[0].text, '[1,2,{"a":"é"}]')

    def test_text_is_sent_as_it_is(self):
        @self.server.tool()
        def words() -> str:
            return "two  spaces\nand a line"

        self.assertEqual(self.call("words")[0].text, "two  spaces\nand a line")

    def test_a_screenshot_is_an_image_and_never_text(self):
        picture = "QUJD" * 50

        @self.server.tool()
        async def shot() -> list[TextContent | ImageContent]:
            return result_with_image({"success": True, "image_base64": picture,
                                      "mime_type": "image/jpeg"})

        content = self.call("shot")
        self.assertIsInstance(content, list)
        self.assertEqual([block.type for block in content], ["text", "image"])
        self.assertEqual(content[0].text, '{"success":true}')
        self.assertEqual(content[1].data, picture)

    def test_the_real_screenshot_tools_return_content_blocks(self):
        manager = server.mcp._tool_manager
        for name in ("capture_screenshot", "capture_network_editor"):
            self.assertIsNone(manager.get_tool(name).fn_metadata.output_schema, name)


class FakeBridge:
    def __init__(self):
        self.calls = []

    async def execute(self, command, params=None):
        self.calls.append((command, params))
        return {"takes": ["Main"], "count": 1}


class Hidden(unittest.TestCase):
    """Tools for rare jobs are not shown to the model, and stay reachable."""

    def setUp(self):
        self.bridge = FakeBridge()
        self._get_bridge = takes._get_bridge
        takes._get_bridge = parts._get_bridge = lambda ctx: self.bridge

    def tearDown(self):
        takes._get_bridge = parts._get_bridge = self._get_bridge

    def call(self, name, arguments):
        return asyncio.run(server.mcp.call_tool(name, arguments))

    def test_the_hidden_set_is_made_of_real_tools(self):
        self.assertEqual(policy.HIDDEN - set(policy.ALL_TOOLS), set())
        self.assertEqual(policy.PROXIES - set(policy.ALL_TOOLS), set())
        self.assertEqual(policy.HIDDEN & policy.PROXIES, set())
        self.assertEqual(more.HIDDEN, policy.HIDDEN)
        self.assertEqual(more.READABLE, policy.HIDDEN & policy.READ_ONLY)

    def test_no_file_operation_can_be_reached_through_them(self):
        self.assertEqual(policy.HIDDEN & policy.FILE_OPS, set())
        for name in sorted(policy.FILE_OPS) + ["execute_python", "delete_node"]:
            for proxy in ("use_tool", "use_read_tool"):
                with self.assertRaises(Exception) as caught:
                    self.call(proxy, {"name": name, "arguments": {}})
                self.assertIn("not one of the tools", str(caught.exception))
        self.assertEqual(self.bridge.calls, [])

    def test_a_hidden_tool_is_shown_in_no_mode(self):
        hidden = {f"mcp__houdini__{name}" for name in policy.HIDDEN}
        for mode in policy.CHAT_MODES:
            self.assertEqual(hidden & set(policy.allowed_tools(mode)), set())
            for built in (False, True):
                self.assertEqual(
                    hidden - set(policy.disallowed_tools(mode, built)), set())

    def test_read_only_modes_cannot_change_the_scene_through_them(self):
        self.assertNotIn("use_tool", policy.READ_ONLY)
        for mode in (policy.ASK, policy.TEACH):
            allowed = policy.allowed_tools(mode)
            self.assertNotIn("mcp__houdini__use_tool", allowed)
            self.assertIn("mcp__houdini__use_read_tool", allowed)
            self.assertIn("mcp__houdini__more_tools", allowed)
        # use_read_tool is all a read-only mode has, and it runs no tool
        # that changes the scene.
        with self.assertRaises(Exception) as caught:
            self.call("use_read_tool", {"name": "create_take",
                                        "arguments": {"name": "x"}})
        self.assertIn("use_tool", str(caught.exception))
        self.assertEqual(self.bridge.calls, [])

    def test_a_hidden_tool_runs_through_them(self):
        for proxy, name in (("use_read_tool", "list_takes"),
                            ("use_tool", "mcp__houdini__list_takes"),
                            ("use_tool", "create_take")):
            self.bridge.calls.clear()
            arguments = {"name": "wide"} if name == "create_take" else {}
            content = self.call(proxy, {"name": name, "arguments": arguments})
            self.assertEqual(content[0].text, '{"takes":["Main"],"count":1}')
            self.assertEqual(len(self.bridge.calls), 1)
            self.assertTrue(self.bridge.calls[0][0].startswith("takes."))

    def test_the_parts_tools_run_through_them(self):
        for proxy, name, args in (
                ("use_read_tool", "check_parts_spec", {"geo_path": "/obj/a"}),
                ("use_read_tool", "check_parts_assembly", {"geo_path": "/obj/a"}),
                ("use_tool", "build_part_standins",
                 {"geo_path": "/obj/a", "spec": {"sections": {}}})):
            self.bridge.calls.clear()
            self.call(proxy, {"name": name, "arguments": args})
            self.assertEqual(self.bridge.calls[0][0], f"parts.{name}")
        with self.assertRaises(Exception) as caught:
            self.call("use_read_tool", {"name": "build_part_standins",
                                        "arguments": {"geo_path": "/obj/a", "spec": {}}})
        self.assertIn("use_tool", str(caught.exception))

    def test_wrong_arguments_come_back_as_an_error(self):
        with self.assertRaises(Exception):
            self.call("use_tool", {"name": "create_take", "arguments": {}})
        self.assertEqual(self.bridge.calls, [])

    def test_more_tools_lists_exactly_the_hidden_tools(self):
        lines = self.call("more_tools", {})[0].text.splitlines()
        names = {line.split(":")[0].replace(" [read]", "") for line in lines}
        self.assertEqual(names, set(policy.HIDDEN))
        readable = {line.split(" [read]")[0] for line in lines if " [read]:" in line}
        self.assertEqual(readable, policy.HIDDEN & policy.READ_ONLY)
        few = self.call("more_tools", {"search": "take"})[0].text
        self.assertIn("create_take", few)
        self.assertNotIn("cook_top_node", few)

    def test_more_tools_gives_one_tools_arguments(self):
        text = self.call("more_tools", {"name": "mcp__houdini__create_take"})[0].text
        card = json.loads(text)
        self.assertEqual(card["call_with"], "use_tool")
        self.assertIn("name", card["arguments"])
        self.assertEqual(
            json.loads(self.call("more_tools", {"name": "list_takes"})[0].text)
            ["call_with"], "use_read_tool")

    def test_the_prompt_names_the_way_to_them(self):
        for name in sorted(policy.PROXIES):
            self.assertIn(f"`mcp__houdini__{name}`", policy.HIDDEN_PROMPT)
        self.assertIn(policy.HIDDEN_PROMPT, runner.system_prompt(lean=True))
        self.assertNotIn("more_tools", runner.system_prompt())

    def test_a_chat_begun_before_they_were_hidden_keeps_them(self):
        # Taking tools away mid-conversation is announced to the model as
        # "Denied by a permission rule: mcp__houdini__* (65)". It read that
        # as every Houdini tool being denied and refused to build.
        hidden = {f"mcp__houdini__{name}" for name in policy.HIDDEN}
        writes = {f"mcp__houdini__{name}"
                  for name in policy.HIDDEN - policy.READ_ONLY}

        def lists(mode, built, lean):
            args = runner.build_args(mode, Path("m.json"), "sid", True,
                                     built=built, lean=lean)
            return (set(args[args.index("--allowedTools") + 1].split(",")),
                    set(args[args.index("--disallowedTools") + 1].split(",")),
                    args[args.index("--system-prompt") + 1])

        allowed, denied, prompt = lists(policy.BUILD, True, False)
        self.assertEqual(hidden & denied, set())
        self.assertEqual(hidden - allowed, set())
        self.assertNotIn(policy.HIDDEN_PROMPT, prompt)
        # Still read-only in Ask: listed, but only the readers may be called.
        allowed, denied, _prompt = lists(policy.ASK, True, False)
        self.assertEqual(hidden & denied, set())
        self.assertEqual(writes & allowed, set())
        allowed, denied, _prompt = lists(policy.ASK, False, False)
        self.assertEqual(hidden & denied, writes)
        # A new chat never lists them, in its first turn or any later one.
        for mode in policy.CHAT_MODES:
            for built in (False, True):
                allowed, denied, prompt = lists(mode, built, True)
                self.assertEqual(hidden - denied, set())
                self.assertEqual(hidden & allowed, set())
                self.assertIn(policy.HIDDEN_PROMPT, prompt)

    def test_other_ai_services_are_not_told_about_them(self):
        job = json.loads(runner.agent_job(
            policy.BUILD, Path("m.json"), "sid", False, "model", "http://x",
            "", [{"type": "text", "text": "hi"}]))
        self.assertNotIn("more_tools", job["system"])
        self.assertEqual([n for n in job["allowed"]
                          if n.split("__")[-1] in policy.PROXIES], [])


if __name__ == "__main__":
    unittest.main()
