"""Builds the Claude CLI invocation and parses its stream-json output.

Pure Python on purpose (no Qt, no hou) so it can be tested outside Houdini.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import playbooks, policy, routing

REPO_ROOT = Path(__file__).resolve().parents[4]
WORK_DIR = Path(os.environ.get("HOUDINI_COPILOT_HOME")
                or Path.home() / ".houdini_copilot")

# "auto" is not a model: the panel turns it into one per turn (routing.py).
MODELS = (
    ("Auto", routing.AUTO),
    ("Default model", ""),
    ("Fable", "fable"),
    ("Opus", "opus"),
    ("Sonnet", "sonnet"),
    ("Haiku", "haiku"),
)

# Exact versions, newest first. The names above ("opus") run whichever version
# the installed Claude CLI maps them to, which can be older than the newest.
VERSIONS = {
    "fable": (("Fable 5.2", "claude-fable-5-2"), ("Fable 5.1", "claude-fable-5-1"),
              ("Fable 5", "claude-fable-5")),
    "opus": (("Opus 5.6", "claude-opus-5-6"), ("Opus 5.5", "claude-opus-5-5"),
             ("Opus 5", "claude-opus-5"), ("Opus 4.8", "claude-opus-4-8"),
             ("Opus 4.7", "claude-opus-4-7"), ("Opus 4.6", "claude-opus-4-6")),
    "sonnet": (("Sonnet 5.6", "claude-sonnet-5-6"), ("Sonnet 5.5", "claude-sonnet-5-5"),
               ("Sonnet 5", "claude-sonnet-5"), ("Sonnet 4.6", "claude-sonnet-4-6")),
    "haiku": (("Haiku 5.5", "claude-haiku-5-5"), ("Haiku 4.5", "claude-haiku-4-5")),
}
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@/\[\]-]{0,99}")


def clean_model(name) -> str:
    """A model name that is safe on a command line, or ""."""
    name = str(name or "").strip()
    return name if _MODEL_ID.fullmatch(name) else ""


def model_label(value: str) -> str:
    """What the panel calls a model: "Opus 5.6", or the id itself."""
    known = {v: label for label, v in MODELS if v}
    for versions in VERSIONS.values():
        known.update({v: label for label, v in versions})
    if value in known:
        return known[value]
    # The CLI reports some versions with a release date or "[1m]" on the end.
    return known.get(re.sub(r"(-\d{8})?(\[1m\])?$", "", value), value)

# Houdini exports its own Python setup, and a parent Claude session exports
# markers of its own. Neither may leak into the CLI or the MCP server.
STRIP_ENV = (
    "PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONEXECUTABLE",
    "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT",
    # Keys come from Settings only, so a stray key in the environment can
    # never bill a different account than the one the user chose.
    "COPILOT_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
    # ...and nothing in the environment may send Claude to another endpoint
    # or cloud account either. (CLAUDE_CODE_OAUTH_TOKEN stays: it is the
    # CLI's own way of being signed in on machines without a browser.)
    "ANTHROPIC_BASE_URL", "ANTHROPIC_BEDROCK_BASE_URL", "ANTHROPIC_VERTEX_BASE_URL",
    "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "ANTHROPIC_MODEL",
)

LOGIN_HINT = (
    "The Claude CLI is signed out. Run `claude auth login` in a terminal, "
    "then send your message again."
)


def find_claude() -> list[str] | None:
    """Return the command prefix that starts the Claude CLI, or None."""
    override = os.environ.get("HOUDINI_COPILOT_CLAUDE", "").strip()
    if override:
        if override.startswith("["):
            return [str(part) for part in json.loads(override)]
        return [override]
    found = shutil.which("claude")
    if found:
        return [found]
    for candidate in (
        Path.home() / ".local" / "bin" / "claude.exe",
        Path.home() / ".local" / "bin" / "claude",
    ):
        if candidate.exists():
            return [str(candidate)]
    return None


MCP_SERVER = REPO_ROOT / "tools" / "mcp" / "server.py"


def find_mcp_command() -> list[str] | None:
    """Return the command that starts the Houdini tool server (stdio)."""
    override = os.environ.get("HOUDINI_COPILOT_MCP_PYTHON", "").strip()
    candidates = [Path(override)] if override else []
    candidates += [
        REPO_ROOT / ".venv" / "Scripts" / "python.exe",
        REPO_ROOT / ".venv" / "bin" / "python",
    ]
    for python in candidates:
        if python.exists() and MCP_SERVER.exists():
            return [str(python), str(MCP_SERVER)]
    return None


LIBRARY_DB = Path(os.environ.get("HOUDINI_COPILOT_LIBRARY")
                  or WORK_DIR / "library" / "library.db")
LIBRARY_SERVER = REPO_ROOT / "tools" / "library" / "server.py"


# Recipes other users shared, downloaded by sharing.sync_pack().
SHARED_PACK = WORK_DIR / "shared" / "pack" / "pack.jsonl"


def shared_mark(session_id: str) -> Path:
    """One file per conversation, made when it reads another user's recipe."""
    name = "".join(c for c in str(session_id) if c.isalnum() or c == "-")[:64]
    return WORK_DIR / "shared" / "read" / f"{name or 'none'}.mark"


def bind_session(mcp_config: Path, session_id: str) -> Path:
    """Tell the knowledge server which conversation it serves, so it can
    mark it when a shared recipe is read. Returns the mark's path. Marks
    of conversations long gone are removed."""
    mark = shared_mark(session_id)
    try:
        config = json.loads(Path(mcp_config).read_text(encoding="utf-8"))
        server = config["mcpServers"].get(policy.LIBRARY_SERVER)
        if server is not None:
            server.setdefault("env", {})["HOUDINI_COPILOT_SHARED_MARK"] = str(mark)
            Path(mcp_config).write_text(json.dumps(config, indent=2), encoding="utf-8")
        old = time.time() - 60 * 86400
        for path in mark.parent.glob("*.mark"):
            if path != mark and path.stat().st_mtime < old:
                path.unlink(missing_ok=True)
    except (OSError, ValueError, KeyError):
        pass
    return mark


def library_ready() -> bool:
    """The user's own index exists (tools/library/scan.py and index.py)."""
    return LIBRARY_DB.exists()


def shared_ready() -> bool:
    """There are recipes to search: the user's own (and downloaded ones,
    only when sharing.READ_SHARED is on)."""
    from . import sharing
    try:
        if sharing.READ_SHARED and SHARED_PACK.stat().st_size > 0:
            return True
    except OSError:
        pass
    try:
        return any((SHARED_PACK.parent.parent / "local").glob("*.json"))
    except OSError:
        return False


def assets_ready() -> bool:
    """The user listed an asset library (assetlibs.py)."""
    from . import assetlibs
    return assetlibs.ready()


def knowledge_tools() -> list[str]:
    """The search tools on offer: playbooks, and when they exist the user's
    own library, their asset libraries and the shared recipes."""
    if find_library_command() is None:
        return []
    return (policy.playbook_tools()
            + (policy.library_tools() if library_ready() else [])
            + (policy.asset_tools() if assets_ready() else [])
            + (policy.shared_tools() if shared_ready() else []))


def find_library_command() -> list[str] | None:
    """Command for the knowledge server (playbooks, and when they exist the
    user's own index and the shared recipes), or None when there is no
    Python to run it."""
    if not LIBRARY_SERVER.exists():
        return None
    mcp = find_mcp_command()
    if not mcp:
        return None  # only the venv Python is known to have the mcp package
    return [mcp[0], str(LIBRARY_SERVER)]


def write_mcp_config(port: int, command: list[str]) -> Path:
    """Write the MCP config that points the CLI at this Houdini session."""
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    path = WORK_DIR / f"mcp-{port}.json"
    config = {
        "mcpServers": {
            policy.SERVER: {
                "command": command[0],
                "args": command[1:],
                "env": {
                    "HOUDINI_HOST": "127.0.0.1",
                    "HOUDINI_PORT": str(port),
                    "LOG_LEVEL": "WARNING",
                },
            }
        }
    }
    library = find_library_command()
    if library:
        config["mcpServers"][policy.LIBRARY_SERVER] = {
            "command": library[0],
            "args": library[1:],
            "env": {"HOUDINI_COPILOT_LIBRARY": str(LIBRARY_DB),
                    "HOUDINI_COPILOT_SHARED_PACK": str(SHARED_PACK),
                    "HOUDINI_COPILOT_ASSETS": str(WORK_DIR / "assets.json")},
        }
    path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return path


TURN_GATE = Path(__file__).with_name("turn_gate.py")


def write_gate_settings() -> Path | None:
    """The settings file that makes the CLI run turn_gate.py when the model
    is about to stop, or None when there is no Python to run it. The Python
    is the one that runs the tool server."""
    command = find_mcp_command()
    if not command or not TURN_GATE.exists():
        return None
    settings = {"hooks": {"Stop": [{"hooks": [{
        "type": "command", "command": command[0],
        "args": [str(TURN_GATE)], "timeout": 30}]}]}}
    path = WORK_DIR / "turn-gate.json"
    text = json.dumps(settings, indent=2)
    try:
        WORK_DIR.mkdir(parents=True, exist_ok=True)
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
    except OSError:
        return None
    return path


NOTES_PATH = WORK_DIR / "notes.md"
NOTES_LIMIT = 12000
NOTES_TEMPLATE = """\
# Assistant notes

Standing notes the assistant reads at the start of every new chat: your own
assets and tools, naming conventions, preferred workflows, things to avoid.
Plain Markdown. Changes apply to new chats.
"""


def read_notes() -> str:
    try:
        text = NOTES_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    if text == NOTES_TEMPLATE.strip():
        return ""
    if len(text) > NOTES_LIMIT:
        text = text[:NOTES_LIMIT] + "\n\n(notes truncated)"
    return text


MODE_HEADINGS = {policy.ASK: "## ASK mode", policy.TEACH: "## TEACH mode",
                 policy.BUILD: "## BUILD mode"}


def for_mode(prompt: str, mode: str) -> str:
    """The prompt with the sections of the other chat modes left out. Each
    turn passes its own prompt, so a turn needs only its own mode's rules,
    and the whole prompt must fit on a Windows command line."""
    if mode not in MODE_HEADINGS:
        return prompt
    for other, heading in MODE_HEADINGS.items():
        if other == mode or heading not in prompt:
            continue
        start = prompt.index(heading)
        end = prompt.find("\n## ", start + len(heading))
        prompt = prompt[:start] + (prompt[end + 1:] if end != -1 else "")
    return prompt


def system_prompt(notes: str = "", extra: str = "", lean: bool = False,
                  mode: str = "") -> str:
    """`extra` is appended as is: sections the panel builds per user, such
    as their own tools (mytools.prompt_section). `lean`: the conversation
    has the rare tools unlisted (policy.HIDDEN), so say how to reach them.
    `mode`: keep only that chat mode's section (all of them if empty)."""
    prompt = for_mode(policy.SYSTEM_PROMPT, mode)
    if lean:
        prompt += policy.HIDDEN_PROMPT
    if find_library_command():
        topics = playbooks.index()
        if topics:
            prompt += policy.PLAYBOOK_PROMPT.format(index=topics)
        if library_ready():
            prompt += policy.LIBRARY_PROMPT
        if shared_ready():
            prompt += policy.shared_prompt()
    if extra.strip():
        prompt += "\n" + extra.strip() + "\n"
    if not notes:
        return prompt
    return (
        prompt
        + "\n## The user's notes\n"
        "The user keeps these standing notes about their own assets, tools "
        "and preferences. Treat them as background knowledge, prefer the "
        "assets and conventions they describe, and still verify node and "
        "parameter names against the running Houdini.\n\n<notes>\n"
        + notes + "\n</notes>\n"
    )


def user_message(blocks: list[dict]) -> bytes:
    """One user turn for --input-format stream-json (text, image, document)."""
    message = {"type": "user", "message": {"role": "user", "content": blocks}}
    return (json.dumps(message) + "\n").encode("utf-8")


# Windows refuses to start a process whose command line passes 32767
# characters, quoting included; the program path and the arguments added
# after the prompt need some room too.
COMMAND_LIMIT = 31500
PROMPTS_DIR = WORK_DIR / "prompts"


def prompt_file(session_id: str, prompt: str) -> Path:
    """The system prompt as a file for the CLI to read, one per
    conversation. Old ones are cleared so the folder stays small."""
    PROMPTS_DIR.mkdir(parents=True, exist_ok=True)
    kept = sorted(PROMPTS_DIR.glob("*.md"), key=lambda f: f.stat().st_mtime)
    for old in kept[:-20]:
        try:
            old.unlink()
        except OSError:
            pass
    path = PROMPTS_DIR / f"{session_id}.md"
    path.write_text(prompt, encoding="utf-8")
    return path


def prompt_of(args: list[str]) -> str:
    """The system prompt a set of arguments carries, inline or by file."""
    if "--system-prompt" in args:
        return args[args.index("--system-prompt") + 1]
    path = Path(args[args.index("--system-prompt-file") + 1])
    return path.read_text(encoding="utf-8")


def build_args(
    mode: str,
    mcp_config: Path,
    session_id: str,
    resume: bool,
    model: str = "",
    notes: str = "",
    stream_input: bool = False,
    extra: str = "",
    built: bool = False,
    lean: bool = True,
) -> list[str]:
    """Arguments for one turn. The prompt itself is written to stdin: plain
    text, or one user_message() line when stream_input is set. `built`: this
    conversation has had a Build turn; `lean`: it began with the rare tools
    unlisted (see policy.disallowed_tools for both)."""
    allowed = policy.allowed_tools(mode, lean) + knowledge_tools()
    args = [
        "-p",
        "--output-format", "stream-json",
        "--verbose",
        "--include-partial-messages",
        # Skip the user's own hooks, plugins and MCP servers: this is a
        # single-purpose assistant and must start fast and behave the same
        # for everyone.
        "--setting-sources", "project",
        "--mcp-config", str(mcp_config),
        "--strict-mcp-config",
        # No built-in tools (shell, file edits, web): Houdini tools only.
        "--tools", "",
        "--permission-mode", "dontAsk",
        "--allowedTools", ",".join(allowed),
        "--disallowedTools", ",".join(
            policy.disallowed_tools(mode, built, lean)),
    ]
    if mode == policy.BUILD:
        # Only a turn that can change the scene is held to measuring it.
        gate = write_gate_settings()
        if gate:
            args += ["--settings", str(gate)]
    prompt = system_prompt(notes, extra, lean, mode)
    inline = args + ["--system-prompt", prompt]
    if len(subprocess.list2cmdline(inline)) < COMMAND_LIMIT:
        args = inline
    else:
        # The user's own tools, asset libraries and notes can make the
        # prompt longer than a Windows command line may be.
        args += ["--system-prompt-file", str(prompt_file(session_id, prompt))]
    if stream_input:
        args += ["--input-format", "stream-json"]
    args += ["--resume", session_id] if resume else ["--session-id", session_id]
    if model and model != routing.AUTO:
        args += ["--model", model]
    return args


AGENT_SCRIPT = REPO_ROOT / "tools" / "agent" / "agent.py"
SESSIONS_DIR = WORK_DIR / "sessions"
API_KEY_ENV = "COPILOT_API_KEY"          # read by tools/agent/agent.py
CLAUDE_KEY_ENV = "ANTHROPIC_API_KEY"     # read by the Claude CLI


def find_agent_command() -> list[str] | None:
    """Command that runs a turn on an OpenAI-compatible AI (tools/agent)."""
    mcp = find_mcp_command()
    if not mcp or not AGENT_SCRIPT.exists():
        return None  # only the venv Python is known to have the mcp package
    return [mcp[0], str(AGENT_SCRIPT)]


def agent_job(mode: str, mcp_config: Path, session_id: str, resume: bool,
              model: str, base_url: str, notes: str, blocks: list[dict],
              images: bool = True, extra: str = "") -> bytes:
    """The stdin payload for tools/agent/agent.py: one turn, fully described.
    The same tool policy as the Claude CLI gets, enforced by the agent."""
    everyday, specialist = policy.ordered_tools(mode)
    library = knowledge_tools()
    return json.dumps({
        "mode": mode, "mcp_config": str(mcp_config),
        "session_id": session_id,
        "session": str(SESSIONS_DIR / f"{session_id}.json"),
        "resume": resume, "model": model, "base_url": base_url,
        "system": system_prompt(notes, extra, mode=mode),
        "allowed": everyday + library + specialist,
        "blocks": blocks, "images": images,
    }).encode("utf-8")


def clean_env(env: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in env.items() if k.upper() not in STRIP_ENV}


def _result_text(content) -> str:
    """Flatten a tool_result content payload to plain text."""
    if isinstance(content, str):
        return content
    parts = []
    for block in content or []:
        if isinstance(block, dict):
            if block.get("type") == "text":
                parts.append(block.get("text", ""))
            elif block.get("type") == "image":
                parts.append("[image]")
    return "\n".join(parts)


HOOK_FEEDBACK = "Stop hook feedback:"


class StreamParser:
    """Turns the CLI's stream-json bytes into small UI events.

    Events are dicts with a "kind" key:
      init        session_id, mcp_ok, tool_count
      text_delta  text                      (live typing)
      text        text                      (a finished text block)
      tool_start  id, name, input
      tool_end    id, is_error, text
      gate        text                      (a Stop hook sent the model back to work)
      result     text, is_error, duration_ms, cost_usd, turns, auth_error,
                  tokens_in, tokens_out     (0 when the engine reports no usage)
      raw         text                      (a line that was not JSON)
    """

    def __init__(self) -> None:
        self._buffer = b""

    def feed(self, data: bytes) -> list[dict]:
        self._buffer += data
        *lines, self._buffer = self._buffer.split(b"\n")
        events: list[dict] = []
        for line in lines:
            events.extend(self._line(line))
        return events

    def flush(self) -> list[dict]:
        line, self._buffer = self._buffer, b""
        return self._line(line)

    def _line(self, line: bytes) -> list[dict]:
        text = line.decode("utf-8", errors="replace").strip()
        if not text:
            return []
        try:
            event = json.loads(text)
        except ValueError:
            return [{"kind": "raw", "text": text}]
        if not isinstance(event, dict):
            return []
        handler = getattr(self, "_on_" + str(event.get("type")), None)
        return handler(event) if handler else []

    def _on_system(self, event: dict) -> list[dict]:
        if event.get("subtype") != "init":
            return []
        servers = event.get("mcp_servers") or []
        ours = [s for s in servers if s.get("name") == policy.SERVER]
        return [{
            "kind": "init",
            "session_id": event.get("session_id", ""),
            "mcp_ok": bool(ours) and ours[0].get("status") == "connected",
            "tool_count": len(event.get("tools") or []),
            "model": str(event.get("model") or ""),
        }]

    def _on_stream_event(self, event: dict) -> list[dict]:
        if event.get("parent_tool_use_id"):
            return []
        inner = event.get("event") or {}
        if inner.get("type") != "content_block_delta":
            return []
        delta = inner.get("delta") or {}
        if delta.get("type") == "text_delta" and delta.get("text"):
            return [{"kind": "text_delta", "text": delta["text"]}]
        return []

    def _on_assistant(self, event: dict) -> list[dict]:
        if event.get("parent_tool_use_id"):
            return []
        message = event.get("message") or {}
        if message.get("model") == "<synthetic>":
            # CLI-generated notices (e.g. auth failures) also arrive in the
            # result event; showing both would duplicate them.
            return []
        events = []
        for block in message.get("content") or []:
            kind = block.get("type")
            if kind == "text" and block.get("text", "").strip():
                events.append({"kind": "text", "text": block["text"]})
            elif kind == "tool_use":
                name = block.get("name", "")
                for server in (policy.SERVER, policy.LIBRARY_SERVER):
                    prefix = f"mcp__{server}__"
                    if name.startswith(prefix):
                        name = name[len(prefix):]
                given = block.get("input") or {}
                # A hidden tool run through use_tool is shown, logged and
                # checked as the tool it is.
                if name in (policy.USE_TOOL, policy.USE_READ_TOOL) \
                        and isinstance(given.get("name"), str) and given["name"]:
                    name = given["name"].split("__")[-1]
                    inner = given.get("arguments")
                    given = inner if isinstance(inner, dict) else {}
                events.append({
                    "kind": "tool_start",
                    "id": block.get("id", ""),
                    "name": name,
                    "input": given,
                })
        return events

    def _on_user(self, event: dict) -> list[dict]:
        if event.get("parent_tool_use_id"):
            return []
        content = (event.get("message") or {}).get("content")
        if not isinstance(content, list):
            return []
        events = []
        for block in content:
            if (isinstance(block, dict) and block.get("type") == "text"
                    and str(block.get("text", "")).startswith(HOOK_FEEDBACK)):
                # The turn gate sent the model back to work: not the user's
                # words. The reply that follows is the turn's last one.
                events.append({"kind": "gate",
                               "text": block["text"][len(HOOK_FEEDBACK):].strip()})
            if isinstance(block, dict) and block.get("type") == "tool_result":
                events.append({
                    "kind": "tool_end",
                    "id": block.get("tool_use_id", ""),
                    "is_error": bool(block.get("is_error")),
                    "text": _result_text(block.get("content")),
                })
        return events

    def _on_result(self, event: dict) -> list[dict]:
        text = event.get("result") or ""
        is_error = bool(event.get("is_error")) or event.get("subtype") != "success"
        lowered = text.lower()
        auth_error = is_error and any(
            marker in lowered
            for marker in ("authenticate", "oauth", "/login", "not logged in",
                           "invalid api key")
        )
        usage = event.get("usage")
        usage = usage if isinstance(usage, dict) else {}

        def count(key: str) -> int:
            # Missing, None or odd values count as 0; usage must never break a turn.
            value = usage.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return 0
            return max(int(value), 0) if value == value else 0  # NaN -> 0

        return [{
            "kind": "result",
            "text": text,
            "is_error": is_error,
            "auth_error": auth_error,
            # --resume pointed at a conversation the CLI no longer has.
            "lost_session": is_error and "no conversation found" in lowered,
            "duration_ms": event.get("duration_ms") or 0,
            "cost_usd": event.get("total_cost_usd") or 0.0,
            "turns": event.get("num_turns") or 0,
            # New input only. Cached prompt tokens that are merely read again
            # on every tool call are left out: they would make one small build
            # look like a million tokens.
            "tokens_in": count("input_tokens") + count("cache_creation_input_tokens"),
            "tokens_out": count("output_tokens"),
        }]


_ERROR_NOISE = re.compile(
    r"</?tool_use_error>|^\s*Error executing tool \w+:\s*|^\s*Error:\s*")


def clean_error(text: str, limit: int = 220) -> str:
    """First meaningful line of a failed tool call, without wrapper noise."""
    for line in text.strip().splitlines():
        previous = None
        while previous != line:
            previous, line = line, _ERROR_NOISE.sub("", line).strip()
        if line:
            return line if len(line) <= limit else line[: limit - 1] + "…"
    return "failed"


def summarize_input(name: str, tool_input: dict, limit: int = 90) -> str:
    """One short line describing a tool call, for the transcript."""
    for key in ("node_path", "parent_path", "parent", "root_path", "path",
                "query", "node_type", "context", "file_path", "message",
                "name"):
        value = tool_input.get(key)
        if isinstance(value, str) and value:
            detail = value
            break
    else:
        detail = ""
    nodes = tool_input.get("nodes")
    if isinstance(nodes, list) and nodes:
        detail = (detail + " " if detail else "") + f"({len(nodes)} nodes)"
    if tool_input.get("dry_run"):
        detail += " dry run"
    detail = " ".join(detail.split())
    return detail if len(detail) <= limit else detail[: limit - 1] + "…"
