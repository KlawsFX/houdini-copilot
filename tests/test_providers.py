"""Other AIs: provider settings, key storage and the OpenAI-compatible agent.

No Houdini, no sign-in and no real key: the AI service and Houdini are both
local stand-ins.  Run:  .venv/Scripts/python.exe -m unittest discover tests
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "houdini" / "scripts" / "python"))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("HOUDINI_COPILOT_HOME", tempfile.mkdtemp())
os.environ["HOUDINI_COPILOT_LIBRARY"] = str(
    Path(tempfile.gettempdir()) / "copilot-no-library" / "library.db")

import fake_houdini  # noqa: E402
import fake_openai  # noqa: E402
from houdini_copilot import policy, providers, runner  # noqa: E402


class ProviderSettingsTests(unittest.TestCase):
    def setUp(self):
        for path in (providers.config_path(), providers.keys_path()):
            path.unlink(missing_ok=True)

    def test_claude_account_is_the_default_and_needs_nothing(self):
        engine = providers.active()
        self.assertEqual((engine.id, engine.kind), ("claude", providers.CLI))
        self.assertTrue(engine.is_claude)
        self.assertEqual(engine.problem(), "")

    def test_keys_are_not_stored_in_plain_text(self):
        providers.set_key("openai", "sk-secret-value-123")
        self.assertEqual(providers.get_key("openai"), "sk-secret-value-123")
        raw = providers.keys_path().read_text(encoding="utf-8")
        self.assertNotIn("sk-secret-value-123", raw)
        self.assertNotIn("sk-secret", providers.config_path().read_text("utf-8")
                         if providers.config_path().exists() else "")
        providers.set_key("openai", "")
        self.assertEqual(providers.get_key("openai"), "")

    def test_engine_reports_what_is_missing(self):
        config = providers.load()
        config["provider"] = "openai"
        self.assertIn("No API key", providers.active(config).problem())
        providers.set_key("openai", "k")
        self.assertIn("No model", providers.active(config).problem())
        config["providers"]["openai"] = {"model": "some-model"}
        engine = providers.active(config)
        self.assertEqual(engine.problem(), "")
        self.assertEqual(engine.base_url, "https://api.openai.com/v1")
        config["provider"] = "ollama"
        local = providers.active(config)
        self.assertFalse(local.needs_key)
        self.assertFalse(local.images)

    def test_unknown_provider_falls_back_to_claude(self):
        providers.save({"provider": "nope"})
        self.assertEqual(providers.active().id, "claude")

    def test_keys_never_leak_in_from_the_environment(self):
        env = runner.clean_env({"PATH": "x", "ANTHROPIC_API_KEY": "a",
                                "COPILOT_API_KEY": "b"})
        self.assertEqual(env, {"PATH": "x"})

    def test_everyday_tools_fit_any_function_limit(self):
        everyday, specialist = policy.ordered_tools(policy.BUILD)
        self.assertLess(len(everyday), 100)
        # Every tool Build may run, hidden ones too (the agent has its own
        # way to the tools past the first hundred), but not the server's
        # more_tools / use_tool, which would be a second way to the same.
        self.assertEqual(
            set(everyday + specialist),
            {f"mcp__houdini__{name}" for name in
             set(policy.ALL_TOOLS) - policy.FILE_OPS - policy.PROXIES})
        hidden = [f"mcp__houdini__{name}" for name in sorted(policy.HIDDEN)]
        self.assertEqual(specialist[-len(hidden):], hidden)
        for name in ("build_network", "verify_network", "set_parameter",
                     "create_wrangle", "search_help"):
            self.assertIn(f"mcp__houdini__{name}", everyday)


def load_agent():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "hc_agent", ROOT / "tools" / "agent" / "agent.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AgentHelperTests(unittest.TestCase):
    def setUp(self):
        try:
            self.agent = load_agent()
        except ImportError:
            self.skipTest("the mcp package is not installed here")

    def test_tool_servers_never_get_an_api_key(self):
        secrets = {"COPILOT_API_KEY": "a", "ANTHROPIC_API_KEY": "b",
                   "ANTHROPIC_AUTH_TOKEN": "c"}
        with unittest.mock.patch.dict(os.environ, {**secrets, "KEEP_ME": "1"}):
            env = self.agent.child_env({"EXTRA": "2", "anthropic_api_key": "d"})
        self.assertEqual(env["KEEP_ME"], "1")
        self.assertEqual(env["EXTRA"], "2")
        self.assertFalse({k.upper() for k in env} & set(secrets))

    def test_close_history_answers_open_tool_calls_and_adds_a_note(self):
        call = lambda i: {"id": i, "type": "function",
                          "function": {"name": "x", "arguments": "{}"}}
        messages = [{"role": "system", "content": "s"},
                    {"role": "user", "content": "u"},
                    {"role": "assistant", "content": None,
                     "tool_calls": [call("a"), call("b")]},
                    {"role": "tool", "tool_call_id": "a", "content": "done"}]
        self.agent.close_history(messages, "boom")
        self.assertEqual([m["role"] for m in messages[3:]],
                         ["tool", "tool", "assistant"])
        self.assertEqual(messages[4]["tool_call_id"], "b")
        self.assertEqual(messages[4]["content"], "(not run: the turn stopped)")
        self.assertIn("boom", messages[-1]["content"])


class KeyFileTests(unittest.TestCase):
    def test_key_file_is_written_whole_and_leaves_no_temp_file(self):
        providers.keys_path().unlink(missing_ok=True)
        with unittest.mock.patch.object(providers.sys, "platform", "linux"):
            providers.set_key("openai", "sk-abc")
            self.assertEqual(providers.get_key("openai"), "sk-abc")
        self.assertEqual(list(providers.keys_path().parent.glob("keys.json*.tmp")), [])
        if os.name != "nt":
            self.assertEqual(providers.keys_path().stat().st_mode & 0o777, 0o600)
        providers.keys_path().unlink(missing_ok=True)


class AgentTests(unittest.TestCase):
    """The real agent and the real Houdini MCP server against local fakes."""

    @classmethod
    def setUpClass(cls):
        cls.houdini, cls.houdini_port = fake_houdini.start()
        cls.ai, cls.ai_port = fake_openai.start()
        cls.base_url = f"http://127.0.0.1:{cls.ai_port}/v1"

    @classmethod
    def tearDownClass(cls):
        cls.houdini.shutdown()
        cls.ai.shutdown()

    def setUp(self):
        if runner.find_agent_command() is None:
            self.skipTest("no .venv with the mcp package")
        fake_openai.Handler.calls.clear()
        fake_houdini.Handler.calls.clear()

    def turn(self, mode, model, session=None, resume=False, key=fake_openai.KEY,
             text="What is in the scene?", extra_env=None):
        session = session or str(uuid.uuid4())
        config = runner.write_mcp_config(self.houdini_port, runner.find_mcp_command())
        job = runner.agent_job(mode, config, session, resume, model, self.base_url,
                               "", [{"type": "text", "text": text}])
        env = runner.clean_env(dict(os.environ))
        env[runner.API_KEY_ENV] = key
        env.update(extra_env or {})
        done = subprocess.run(runner.find_agent_command(), input=job, env=env,
                              capture_output=True, timeout=120)
        parser = runner.StreamParser()
        events = parser.feed(done.stdout) + parser.flush()
        self.assertTrue(events, done.stderr.decode("utf-8", "replace")[-800:])
        return session, events

    def test_tool_loop_speaks_the_panel_protocol(self):
        self.first_turn()

    def first_turn(self):
        session, events = self.turn(policy.ASK, "fake-1")
        kinds = [e["kind"] for e in events]
        self.assertEqual(kinds[0], "init")
        self.assertTrue(events[0]["mcp_ok"])
        self.assertIn("text_delta", kinds)
        start = next(e for e in events if e["kind"] == "tool_start")
        end = next(e for e in events if e["kind"] == "tool_end")
        self.assertEqual(start["name"], "get_scene_info")
        self.assertFalse(end["is_error"], end["text"])
        result = events[-1]
        self.assertEqual(result["kind"], "result")
        self.assertFalse(result["is_error"], result["text"])
        self.assertIn("untitled.hip", result["text"])
        self.assertEqual(fake_houdini.Handler.calls, ["scene.get_scene_info"])
        first = fake_openai.Handler.calls[0]
        self.assertEqual(first["messages"][0]["role"], "system")
        self.assertIn("Houdini Copilot", first["messages"][0]["content"])
        return session

    def test_ask_offers_read_only_tools_and_refuses_the_rest(self):
        _session, events = self.turn(policy.ASK, "fake-rogue")
        offered = {t["function"]["name"] for t in fake_openai.Handler.calls[0]["tools"]}
        everyday, specialist = policy.ordered_tools(policy.ASK)
        # tools/agent shows the first hundred and reaches the rest by proxy.
        names = everyday + runner.knowledge_tools() + specialist
        self.assertEqual(offered, set(names[:100]) | (
            {"more_tools", "use_tool"} if len(names) > 100 else set()))
        self.assertEqual(
            {name.split("__")[-1] for name in everyday + specialist},
            policy.READ_ONLY - policy.PROXIES)
        end = next(e for e in events if e["kind"] == "tool_end")
        self.assertTrue(end["is_error"])
        self.assertIn("No such tool", end["text"])
        self.assertEqual(fake_houdini.Handler.calls, [])  # nothing was deleted

    def test_build_keeps_under_the_function_limit_but_reaches_every_tool(self):
        self.turn(policy.BUILD, "fake-plain")
        offered = [t["function"]["name"] for t in fake_openai.Handler.calls[0]["tools"]]
        self.assertLessEqual(len(offered), 128)
        self.assertIn("mcp__houdini__build_network", offered)
        self.assertIn("more_tools", offered)
        self.assertIn("use_tool", offered)
        self.assertNotIn("mcp__houdini__save_scene", offered)
        for tool in fake_openai.Handler.calls[0]["tools"]:
            self.assertRegex(tool["function"]["name"], r"^[A-Za-z0-9_-]{1,64}$")

    def test_conversation_resumes_and_a_lost_one_is_reported(self):
        session = self.first_turn()
        fake_openai.Handler.calls.clear()
        self.turn(policy.ASK, "fake-plain", session=session, resume=True,
                  text="And now?")
        roles = [m["role"] for m in fake_openai.Handler.calls[0]["messages"]]
        self.assertEqual(roles, ["system", "user", "assistant", "tool",
                                 "assistant", "user"])
        _s, events = self.turn(policy.ASK, "fake-plain", resume=True)
        self.assertTrue(events[-1]["is_error"] and events[-1]["lost_session"])

    def saved(self, session):
        path = runner.SESSIONS_DIR / f"{session}.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def assert_well_formed(self, messages):
        open_ids = set()
        for m in messages:
            if open_ids:
                self.assertEqual(m["role"], "tool", messages)
                open_ids.discard(m["tool_call_id"])
            elif m["role"] == "tool":
                self.fail("tool message without a call: %r" % (messages,))
            open_ids |= {c["id"] for c in m.get("tool_calls") or []}
        self.assertEqual(open_ids, set())

    def test_a_turn_that_hits_the_step_limit_is_still_remembered(self):
        session, events = self.turn(policy.ASK, "fake-1",
                                    extra_env={"COPILOT_AGENT_MAX_STEPS": "1"})
        self.assertTrue(events[-1]["is_error"])
        messages = self.saved(session)
        self.assertEqual([m["role"] for m in messages],
                         ["system", "user", "assistant", "tool", "assistant"])
        self.assertIn("stopped early", messages[-1]["content"])
        self.assertIn("Stopped after 1 steps", messages[-1]["content"])
        self.assert_well_formed(messages)
        fake_openai.Handler.calls.clear()
        self.turn(policy.ASK, "fake-plain", session=session, resume=True, text="Go on")
        sent = fake_openai.Handler.calls[0]["messages"]
        self.assertEqual(len(sent), len(messages) + 1)
        self.assert_well_formed(sent)

    def test_a_failed_resumed_turn_keeps_the_earlier_conversation(self):
        session = self.first_turn()
        before = self.saved(session)
        _s, events = self.turn(policy.ASK, "fake-plain", session=session,
                               resume=True, key="wrong", text="And now?")
        self.assertTrue(events[-1]["is_error"])
        after = self.saved(session)
        self.assertEqual(after[:len(before)], before)
        self.assertEqual([m["role"] for m in after[len(before):]], ["user", "assistant"])
        self.assertIn("stopped early", after[-1]["content"])
        self.assert_well_formed(after)

    def test_usage_is_summed_over_every_model_call(self):
        _session, events = self.turn(policy.ASK, "fake-1")
        result = events[-1]
        self.assertEqual(len(fake_openai.Handler.calls), 2)  # tool call + answer
        for call in fake_openai.Handler.calls:
            self.assertEqual(call["stream_options"], {"include_usage": True})
        self.assertEqual(result["tokens_in"], 2 * fake_openai.PROMPT_TOKENS)
        self.assertEqual(result["tokens_out"], 2 * fake_openai.COMPLETION_TOKENS)

    def test_a_server_that_refuses_stream_options_still_answers(self):
        _session, events = self.turn(policy.ASK, "fake-strict")
        result = events[-1]
        self.assertFalse(result["is_error"], result["text"])
        self.assertIn("untitled.hip", result["text"])
        self.assertEqual((result["tokens_in"], result["tokens_out"]), (0, 0))
        sent = ["stream_options" in c for c in fake_openai.Handler.calls]
        self.assertEqual(sent, [True, False])  # one retry, without the field

    def test_a_rejected_key_is_explained(self):
        _session, events = self.turn(policy.ASK, "fake-1", key="wrong")
        result = events[-1]
        self.assertTrue(result["is_error"])
        self.assertIn("rejected the API key", result["text"])
        self.assertFalse(result["auth_error"])  # not the Claude sign-in hint

    def test_model_list_and_its_errors(self):
        self.assertEqual(providers.list_models(self.base_url, fake_openai.KEY),
                         ["fake-1", "fake-plain"])
        with self.assertRaisesRegex(RuntimeError, "rejected the API key"):
            providers.list_models(self.base_url, "wrong")
        with self.assertRaisesRegex(RuntimeError, "http"):
            providers.list_models("localhost:1/v1")


if __name__ == "__main__":
    unittest.main()
