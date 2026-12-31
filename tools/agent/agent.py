"""Runs one assistant turn on any OpenAI-compatible chat API.

The Claude CLI does this job for Claude. For every other AI this script is
the agent: it connects to the same MCP servers (Houdini, and the library when
it exists), offers the model only the tools the mode allows, runs the
tool-call loop, and prints the same stream-json events the Claude CLI prints,
so the panel cannot tell the two apart.

The job arrives as one JSON object on stdin (see runner.agent_job). The API
key arrives in the COPILOT_API_KEY environment variable, never on the command
line. Runs under the repo's .venv, which has the `mcp` package.
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from contextlib import AsyncExitStack
from pathlib import Path

import anyio
import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

def _env_steps(default: int = 60) -> int:
    try:
        return max(int(os.environ.get("COPILOT_AGENT_MAX_STEPS", "")), 1)
    except ValueError:
        return default


MAX_STEPS = _env_steps()  # model calls in one turn (env override is for tests)
SECRET_ENV = ("COPILOT_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
MAX_DIRECT_TOOLS = 100    # most APIs refuse more than ~128 functions
MAX_RESULT_CHARS = 30000
TOOL_TIMEOUT = 180.0

MORE_TOOLS = "more_tools"
USE_TOOL = "use_tool"


def emit(event: dict) -> None:
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


class Failure(Exception):
    """Ends the turn with a message for the user."""


# ------------------------------------------------------------------ tools

def clean_schema(schema):
    """MCP tool schemas use JSON Schema features some vendors reject.
    Keep the meaning, drop the decoration."""
    if isinstance(schema, list):
        return [clean_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    options = schema.get("anyOf") or schema.get("oneOf")
    if isinstance(options, list):
        real = [o for o in options
                if not (isinstance(o, dict) and o.get("type") == "null")]
        if len(real) == 1:  # Optional[X] becomes X
            merged = {k: v for k, v in schema.items()
                      if k not in ("anyOf", "oneOf")}
            merged.update(real[0])
            return clean_schema(merged)
    out = {}
    for key, value in schema.items():
        if key in ("title", "default", "$schema", "additionalProperties",
                   "examples"):
            continue
        if key == "properties" and isinstance(value, dict):
            out[key] = {name: clean_schema(prop) for name, prop in value.items()}
        else:
            out[key] = clean_schema(value)
    return out


def function(name: str, description: str, parameters: dict) -> dict:
    parameters = clean_schema(parameters or {})
    parameters.setdefault("type", "object")
    parameters.setdefault("properties", {})
    return {"type": "function", "function": {
        "name": name, "description": (description or "").strip()[:1800],
        "parameters": parameters}}


class Toolbox:
    """The allowed MCP tools, and which of them the model sees directly."""

    def __init__(self, allowed: list[str]):
        self.order = {name: index for index, name in enumerate(allowed)}
        self.tools: dict[str, tuple] = {}   # name -> (session, mcp tool)

    def add(self, server: str, session, tool) -> None:
        name = f"mcp__{server}__{tool.name}"
        if name in self.order:  # anything not allowed never reaches the model
            self.tools[name] = (session, tool)

    def split(self) -> tuple[list[str], list[str]]:
        names = sorted(self.tools, key=lambda n: self.order[n])
        if len(names) <= MAX_DIRECT_TOOLS:
            return names, []
        return names[:MAX_DIRECT_TOOLS], names[MAX_DIRECT_TOOLS:]

    def definitions(self) -> list[dict]:
        direct, extra = self.split()
        out = [function(n, self.tools[n][1].description,
                        self.tools[n][1].inputSchema) for n in direct]
        if extra:
            out.append(function(
                MORE_TOOLS,
                f"List {len(extra)} further Houdini tools that are not shown "
                "directly (USD/Solaris, TOPs, COPs, CHOPs, materials, lights, "
                "rendering, HDAs, caches, takes, keyframes). Returns names "
                "with descriptions, and the parameter schema when `name` is "
                "given. Call them with use_tool.",
                {"type": "object", "properties": {
                    "search": {"type": "string",
                               "description": "Words to filter by, e.g. 'usd light'"},
                    "name": {"type": "string",
                             "description": "One tool name, to get its parameters"}}}))
            out.append(function(
                USE_TOOL, "Call one of the tools listed by more_tools.",
                {"type": "object", "required": ["name"], "properties": {
                    "name": {"type": "string"},
                    "arguments": {"type": "object",
                                  "description": "The tool's own arguments"}}}))
        return out

    def describe_more(self, arguments: dict) -> str:
        _direct, extra = self.split()
        wanted = str(arguments.get("name") or "")
        if wanted:
            match = next((n for n in extra if n == wanted
                          or n.endswith("__" + wanted)), None)
            if match is None:
                return f"No such tool: {wanted}"
            tool = self.tools[match][1]
            return json.dumps({"name": match, "description": tool.description,
                               "parameters": clean_schema(tool.inputSchema)})
        words = str(arguments.get("search") or "").lower().split()
        lines = []
        for name in extra:
            text = (self.tools[name][1].description or "").strip()
            first = text.split("\n")[0][:160]
            if all(w in (name + " " + text).lower() for w in words):
                lines.append(f"{name}: {first}")
        return "\n".join(lines) or "No tool matches. Try fewer words."

    async def call(self, name: str, arguments: dict) -> tuple[str, list, bool]:
        """(text, images, is_error) of one tool call."""
        if name == MORE_TOOLS:
            return self.describe_more(arguments), [], False
        if name == USE_TOOL:
            target = str(arguments.get("name") or "")
            if target not in self.tools:
                target = next((n for n in self.tools
                               if n.endswith("__" + target)), target)
            name, arguments = target, arguments.get("arguments") or {}
        if name not in self.tools:
            return f"No such tool available: {name}", [], True
        session, tool = self.tools[name]
        try:
            with anyio.fail_after(TOOL_TIMEOUT):
                result = await session.call_tool(tool.name, arguments)
        except TimeoutError:
            return f"The tool did not answer within {TOOL_TIMEOUT:.0f}s.", [], True
        except Exception as exc:
            return f"Error executing tool {tool.name}: {exc}", [], True
        parts, images = [], []
        for block in result.content or []:
            if getattr(block, "type", "") == "text":
                parts.append(block.text)
            elif getattr(block, "type", "") == "image":
                images.append((block.mimeType, block.data))
                parts.append("[image]")
        text = "\n".join(parts)
        if len(text) > MAX_RESULT_CHARS:
            text = text[:MAX_RESULT_CHARS] + "\n… (result truncated)"
        return text, images, bool(result.isError)


# --------------------------------------------------------------- messages

def user_content(blocks: list[dict], images: bool):
    """Anthropic-style content blocks to an OpenAI user message content."""
    parts = []
    for block in blocks:
        kind = block.get("type")
        if kind == "text":
            parts.append({"type": "text", "text": block.get("text", "")})
        elif kind == "image" and images:
            source = block.get("source") or {}
            parts.append({"type": "image_url", "image_url": {
                "url": f"data:{source.get('media_type')};base64,{source.get('data')}"}})
        elif kind == "image":
            parts.append({"type": "text", "text":
                          "[An image was attached, but this model is set up "
                          "as text-only, so it was left out.]"})
        elif kind == "document":
            parts.append({"type": "text", "text":
                          "[A PDF was attached, but PDFs can only be read "
                          "when Claude is the AI, so it was left out.]"})
    if all(p["type"] == "text" for p in parts):
        return "\n\n".join(p["text"] for p in parts)
    return parts


def http_problem(status: int, body: str) -> str:
    detail = ""
    try:
        payload = json.loads(body)
        error = payload.get("error", payload) if isinstance(payload, dict) else payload
        if isinstance(error, list) and error:
            error = error[0].get("error", error[0])
        detail = error.get("message", "") if isinstance(error, dict) else str(error)
    except ValueError:
        detail = body.strip()[:300]
    detail = " ".join(str(detail).split())[:400]
    if status in (401, 403):
        lead = ("The AI service rejected the API key. Check the key in "
                "Settings.")
    elif status == 404:
        lead = ("The AI service does not know this model or URL. Check the "
                "model name and base URL in Settings.")
    elif status == 429:
        lead = "The AI service is rate-limiting or out of quota."
    else:
        lead = f"The AI service answered HTTP {status}."
    if "tool" in detail.lower() and status == 400:
        lead = ("This model does not support tool calling, which Copilot "
                "needs to see and edit the scene. Pick another model in "
                "Settings.")
    return lead + (f"\n\n{detail}" if detail else "")


class Usage:
    """Tokens used so far in the turn, summed over every model call."""

    def __init__(self) -> None:
        self.prompt = 0
        self.completion = 0
        self.ask = True   # send stream_options; cleared once a server refuses it

    def add(self, seen: dict) -> None:
        self.prompt += seen.get("prompt", 0)
        self.completion += seen.get("completion", 0)


def token_count(value) -> int:
    ok = isinstance(value, (int, float)) and not isinstance(value, bool)
    return max(int(value), 0) if ok and value == value else 0


async def complete(client: httpx.AsyncClient, job: dict, messages: list,
                   tools: list, usage: Usage) -> tuple[str, list[dict]]:
    """One streamed model call. Returns (text, tool calls)."""
    body = {"model": job["model"], "messages": messages, "stream": True}
    if tools:
        body["tools"] = tools
    try:
        while True:
            if usage.ask:
                body["stream_options"] = {"include_usage": True}
            else:
                body.pop("stream_options", None)
            async with client.stream(
                    "POST", job["base_url"].rstrip("/") + "/chat/completions",
                    json=body) as response:
                if response.status_code >= 400:
                    raw = (await response.aread()).decode("utf-8", "replace")
                    if response.status_code == 400 and usage.ask:
                        # Some servers reject the unknown field. Retry this
                        # call without it, and stop sending it this turn. A
                        # genuine 400 fails again below with its own message.
                        usage.ask = False
                        continue
                    raise Failure(http_problem(response.status_code, raw))
                text, calls, seen = await read_stream(response)
            break
    except httpx.TimeoutException:
        raise Failure("The AI service did not answer in time.")
    except httpx.HTTPError as exc:
        raise Failure(f"Could not reach the AI service at {job['base_url']}: "
                      f"{exc or type(exc).__name__}")
    usage.add(seen)
    ordered = [calls[i] for i in sorted(calls) if calls[i]["name"]]
    for call in ordered:
        call["id"] = call["id"] or "call_" + uuid.uuid4().hex[:20]
    return text, ordered


async def read_stream(response) -> tuple[str, dict, dict]:
    """Reads one streamed reply. Returns (text, tool calls by index, usage)."""
    text, calls = "", {}
    seen = {}   # some servers repeat usage in every chunk as running totals
    async for line in response.aiter_lines():
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            continue
        try:
            chunk = json.loads(data)
        except ValueError:
            continue
        if isinstance(chunk, dict) and chunk.get("error"):
            raise Failure(http_problem(500, json.dumps(chunk)))
        if not isinstance(chunk, dict):
            continue
        if isinstance(chunk.get("usage"), dict):
            seen = {"prompt": token_count(chunk["usage"].get("prompt_tokens")),
                    "completion": token_count(chunk["usage"].get("completion_tokens"))}
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or {}
            piece = delta.get("content")
            if isinstance(piece, str) and piece:
                text += piece
                emit({"type": "stream_event", "event": {
                    "type": "content_block_delta",
                    "delta": {"type": "text_delta", "text": piece}}})
            for part in delta.get("tool_calls") or []:
                index = part.get("index")
                if index is None:  # some servers send whole calls
                    index = len(calls) if part.get("id") else max(len(calls) - 1, 0)
                call = calls.setdefault(
                    index, {"id": "", "name": "", "arguments": ""})
                fn = part.get("function") or {}
                call["id"] = part.get("id") or call["id"]
                call["name"] += fn.get("name") or ""
                arguments = fn.get("arguments")
                if isinstance(arguments, dict):
                    call["arguments"] = json.dumps(arguments)
                elif arguments:
                    call["arguments"] += arguments
    return text, calls, seen


# -------------------------------------------------------------------- turn

def child_env(extra: dict | None = None) -> dict:
    """Environment for a tool server: ours plus its own settings, minus every
    API key. The servers have no use for them."""
    merged = {**os.environ, **(extra or {})}
    return {k: v for k, v in merged.items() if k.upper() not in SECRET_ENV}


def close_history(messages: list, reason: str) -> None:
    """Make a history that stopped early valid for OpenAI-style APIs again:
    answer every tool call left open, then add a note saying the turn stopped."""
    for index in range(len(messages) - 1, -1, -1):
        entry = messages[index]
        if entry.get("role") == "assistant":
            answered = {m.get("tool_call_id") for m in messages[index + 1:]
                        if m.get("role") == "tool"}
            for call in entry.get("tool_calls") or []:
                if call["id"] not in answered:
                    messages.append({"role": "tool", "tool_call_id": call["id"],
                                     "content": "(not run: the turn stopped)"})
            break
    messages.append({"role": "assistant", "content":
                     f"(This turn stopped early: {reason}. "
                     "Tool calls above did run.)"})


def save_history(path: Path, messages: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(messages), encoding="utf-8")


async def connect(stack: AsyncExitStack, config: dict, toolbox: Toolbox) -> list:
    status = []
    for server, spec in (config.get("mcpServers") or {}).items():
        try:
            params = StdioServerParameters(
                command=spec["command"], args=spec.get("args") or [],
                env=child_env(spec.get("env")))
            read, write = await stack.enter_async_context(stdio_client(params))
            session = await stack.enter_async_context(ClientSession(read, write))
            with anyio.fail_after(40):
                await session.initialize()
                listed = await session.list_tools()
            for tool in listed.tools:
                toolbox.add(server, session, tool)
            status.append({"name": server, "status": "connected"})
        except Exception:
            status.append({"name": server, "status": "failed"})
    return status


async def run(job: dict) -> dict:
    started = time.time()
    session_path = Path(job["session"])
    system = {"role": "system", "content": job["system"]}
    if job.get("resume"):
        try:
            messages = json.loads(session_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise Failure("No conversation found with that session id.")
        messages[0] = system
    else:
        messages = [system]
    messages.append({"role": "user",
                     "content": user_content(job["blocks"], job.get("images", True))})
    state = {"called": False}
    try:
        return await run_turn(job, messages, state, started)
    except BaseException as exc:
        if state["called"]:   # keep what the turn did, so a resume knows
            failure = find_failure(exc)
            reason = " ".join(str(failure or repr(exc)).split())[:300]
            try:
                close_history(messages, reason)
                save_history(session_path, messages)
            except OSError:
                pass
        raise


async def run_turn(job: dict, messages: list, state: dict, started: float) -> dict:
    session_path = Path(job["session"])
    headers = {"User-Agent": "houdini-copilot"}
    key = os.environ.get("COPILOT_API_KEY", "")
    if key:
        headers["Authorization"] = "Bearer " + key
    toolbox = Toolbox(job["allowed"])
    final, steps, usage = "", 0, Usage()
    async with AsyncExitStack() as stack:
        servers = await connect(stack, json.loads(
            Path(job["mcp_config"]).read_text(encoding="utf-8")), toolbox)
        definitions = toolbox.definitions()
        emit({"type": "system", "subtype": "init", "session_id": job["session_id"],
              "tools": [d["function"]["name"] for d in definitions],
              "mcp_servers": servers})
        client = await stack.enter_async_context(httpx.AsyncClient(
            headers=headers, timeout=httpx.Timeout(600.0, connect=20.0)))
        while True:
            steps += 1
            if steps > MAX_STEPS:
                raise Failure(f"Stopped after {MAX_STEPS} steps without "
                              "finishing. Ask it to continue.")
            state["called"] = True
            text, calls = await complete(client, job, messages, definitions, usage)
            content = [{"type": "text", "text": text}] if text.strip() else []
            parsed = []
            for call in calls:
                try:
                    arguments = json.loads(call["arguments"] or "{}")
                    problem = "" if isinstance(arguments, dict) else "not an object"
                except ValueError as exc:
                    arguments, problem = {}, str(exc)
                parsed.append((call, arguments, problem))
                content.append({"type": "tool_use", "id": call["id"],
                                "name": call["name"], "input": arguments
                                if isinstance(arguments, dict) else {}})
            if content:
                emit({"type": "assistant",
                      "message": {"model": job["model"], "content": content}})
            entry = {"role": "assistant", "content": text or None}
            if calls:
                entry["tool_calls"] = [
                    {"id": c["id"], "type": "function", "function": {
                        "name": c["name"], "arguments": c["arguments"] or "{}"}}
                    for c in calls]
            messages.append(entry)
            if not calls:
                final = text
                break
            seen = []
            for call, arguments, problem in parsed:
                if problem:
                    result, images, bad = (
                        f"The arguments were not valid JSON: {problem}", [], True)
                else:
                    result, images, bad = await toolbox.call(call["name"], arguments)
                emit({"type": "user", "message": {"content": [{
                    "type": "tool_result", "tool_use_id": call["id"],
                    "is_error": bad,
                    "content": [{"type": "text", "text": result}]}]}})
                messages.append({"role": "tool", "tool_call_id": call["id"],
                                 "content": result or "(no output)"})
                seen += [(call["name"], image) for image in images]
            if seen and job.get("images", True):
                # Tool messages are text-only, so pictures follow as a user turn.
                messages.append({"role": "user", "content": [
                    {"type": "text", "text": "Images returned by "
                     + ", ".join(sorted({name for name, _ in seen})) + ":"},
                    *[{"type": "image_url", "image_url": {
                        "url": f"data:{mime};base64,{data}"}}
                      for _name, (mime, data) in seen]]})
    save_history(session_path, messages)
    return {"type": "result", "subtype": "success", "is_error": False,
            "result": final, "session_id": job["session_id"],
            "duration_ms": int((time.time() - started) * 1000),
            "num_turns": steps, "total_cost_usd": 0,
            "usage": {"input_tokens": usage.prompt,
                      "output_tokens": usage.completion}}


def find_failure(exc: BaseException):
    """The Failure inside task-group exception groups, however deep."""
    if isinstance(exc, Failure):
        return exc
    for inner in getattr(exc, "exceptions", ()):
        found = find_failure(inner)
        if found is not None:
            return found
    return None


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    job = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    try:
        result = anyio.run(run, job)
    except Failure as failure:
        result = {"type": "result", "subtype": "error", "is_error": True,
                  "result": str(failure), "session_id": job.get("session_id", ""),
                  "duration_ms": 0, "num_turns": 0, "total_cost_usd": 0}
    except BaseException as exc:  # includes exception groups from task groups
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        failure = find_failure(exc)
        result = {"type": "result", "subtype": "error", "is_error": True,
                  "result": str(failure) if failure else
                  f"The assistant stopped unexpectedly: {exc!r}"[:600],
                  "session_id": job.get("session_id", ""),
                  "duration_ms": 0, "num_turns": 0, "total_cost_usd": 0}
    emit(result)


if __name__ == "__main__":
    main()
