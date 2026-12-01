"""A stand-in for an OpenAI-compatible AI service, for tests without a key.

GET  /v1/models            lists two models
POST /v1/chat/completions  streams a scripted reply chosen by the model name:
  fake-1      first asks for the get_scene_info tool, then answers in text
  fake-rogue  asks for delete_node (which Ask and Teach must refuse), then answers
  fake-plain  answers in text straight away
  fake-strict like fake-plain, but answers HTTP 400 when the request carries
              stream_options (some real servers do)
Each call ends with a usage chunk when stream_options.include_usage is set.

Requests must carry "Authorization: Bearer test-key". Everything received is
kept in Handler.calls.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY = "test-key"
ANSWER = "The scene is `untitled.hip`. Nothing is selected."
PROMPT_TOKENS = 120       # reported for every model call
COMPLETION_TOKENS = 30


class Handler(BaseHTTPRequestHandler):
    calls: list = []

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorised(self) -> bool:
        if self.headers.get("Authorization") == "Bearer " + KEY:
            return True
        self._send(401, {"error": {"message": "Incorrect key provided."}})
        return False

    def do_GET(self):
        if not self._authorised():
            return
        if self.path.rstrip("/") == "/v1/models":
            self._send(200, {"data": [{"id": "fake-1"}, {"id": "fake-plain"}]})
        else:
            self._send(404, {"error": {"message": "not found"}})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        if not self._authorised():
            return
        Handler.calls.append(body)
        if body.get("model") == "fake-strict" and "stream_options" in body:
            self._send(400, {"error": {"message":
                                       "Unknown parameter: 'stream_options'."}})
            return
        tools = [t["function"]["name"] for t in body.get("tools") or []]
        last = body["messages"][-1]
        answered = last["role"] == "tool" or (
            last["role"] == "user" and isinstance(last["content"], list)
            and len(body["messages"]) > 2 and body["messages"][-2]["role"] == "tool")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def chunk(delta: dict, finish=None) -> None:
            data = {"choices": [{"index": 0, "delta": delta,
                                 "finish_reason": finish}]}
            self.wfile.write(b"data: " + json.dumps(data).encode() + b"\n\n")
            self.wfile.flush()

        model = body.get("model")
        if model in ("fake-plain", "fake-strict") or answered:
            for word in ANSWER.split(" "):
                chunk({"content": word + " "})
            chunk({}, "stop")
        else:
            wanted = "delete_node" if model == "fake-rogue" else "get_scene_info"
            name = next((t for t in tools if t.endswith("__" + wanted)),
                        "mcp__houdini__" + wanted)
            arguments = '{"node_path": "/obj/geo1"}' if wanted == "delete_node" else "{}"
            chunk({"content": "Let me look. "})
            chunk({"tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                                   "function": {"name": name, "arguments": ""}}]})
            for piece in (arguments[:3], arguments[3:]):
                chunk({"tool_calls": [{"index": 0,
                                       "function": {"arguments": piece}}]})
            chunk({}, "tool_calls")
        if (body.get("stream_options") or {}).get("include_usage"):
            # Real servers send usage last, with an empty choices list.
            data = {"choices": [], "usage": {
                "prompt_tokens": PROMPT_TOKENS,
                "completion_tokens": COMPLETION_TOKENS,
                "total_tokens": PROMPT_TOKENS + COMPLETION_TOKENS}}
            self.wfile.write(b"data: " + json.dumps(data).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()

    def log_message(self, *_args):
        pass


def start() -> tuple[ThreadingHTTPServer, int]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]
