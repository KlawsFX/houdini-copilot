"""Which AI answers: the provider presets, the user's choice and their keys.

Two kinds of engine exist. "cli" is the Claude Code CLI, signed in with a
Claude account or given an Anthropic API key. "openai" is any service that
speaks the OpenAI chat-completions API with tool calls, which covers most
other vendors and local model servers; tools/agent/agent.py drives those.

Pure Python (no Qt, no hou) so it can be tested outside Houdini.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass

from . import runner

CLI = "cli"
OPENAI = "openai"

DEFAULT = "claude"
RECOMMENDATION = (
    "For the best results use Claude. Copilot's building, checking and "
    "teaching behaviour is developed and tested on Claude; other AIs work, "
    "but expect weaker results on larger builds.")

# id, label, kind, base_url, needs_key, local, note
PROVIDERS = (
    {"id": "claude", "label": "Claude  (your Claude account)", "kind": CLI,
     "base_url": "", "needs_key": False, "local": False,
     "note": "Uses the Claude Code sign-in on this computer. No API key. "
             "Sign in once with `claude auth login` in a terminal."},
    {"id": "claude_api", "label": "Claude  (Anthropic API key)", "kind": CLI,
     "base_url": "", "needs_key": True, "local": False,
     "note": "Claude, billed to your Anthropic API key instead of a Claude "
             "account. Still runs through the Claude Code CLI."},
    {"id": "openai", "label": "OpenAI", "kind": OPENAI,
     "base_url": "https://api.openai.com/v1", "needs_key": True, "local": False,
     "note": ""},
    {"id": "gemini", "label": "Google Gemini", "kind": OPENAI,
     "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
     "needs_key": True, "local": False, "note": ""},
    {"id": "openrouter", "label": "OpenRouter  (many models, one key)",
     "kind": OPENAI, "base_url": "https://openrouter.ai/api/v1",
     "needs_key": True, "local": False, "note": ""},
    {"id": "mistral", "label": "Mistral", "kind": OPENAI,
     "base_url": "https://api.mistral.ai/v1", "needs_key": True, "local": False,
     "note": ""},
    {"id": "deepseek", "label": "DeepSeek", "kind": OPENAI,
     "base_url": "https://api.deepseek.com/v1", "needs_key": True,
     "local": False, "note": ""},
    {"id": "xai", "label": "xAI Grok", "kind": OPENAI,
     "base_url": "https://api.x.ai/v1", "needs_key": True, "local": False,
     "note": ""},
    {"id": "groq", "label": "Groq", "kind": OPENAI,
     "base_url": "https://api.groq.com/openai/v1", "needs_key": True,
     "local": False, "note": ""},
    {"id": "ollama", "label": "Ollama  (local)", "kind": OPENAI,
     "base_url": "http://localhost:11434/v1", "needs_key": False, "local": True,
     "note": "Runs on this computer, nothing leaves it. Pick a model that "
             "supports tool calling."},
    {"id": "lmstudio", "label": "LM Studio  (local)", "kind": OPENAI,
     "base_url": "http://localhost:1234/v1", "needs_key": False, "local": True,
     "note": "Runs on this computer, nothing leaves it. Pick a model that "
             "supports tool calling."},
    {"id": "custom", "label": "Other  (OpenAI-compatible URL)", "kind": OPENAI,
     "base_url": "", "needs_key": False, "local": False,
     "note": "Any server that speaks the OpenAI chat-completions API with "
             "tool calls. Enter its base URL, ending in /v1 for most servers."},
)
BY_ID = {p["id"]: p for p in PROVIDERS}


def config_path():
    return runner.WORK_DIR / "ai.json"


def keys_path():
    return runner.WORK_DIR / "keys.json"


# ------------------------------------------------------------ key storage

def _dpapi(data: bytes, protect: bool) -> bytes:
    """Encrypt or decrypt for the current Windows user (DPAPI)."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD),
                    ("data", ctypes.POINTER(ctypes.c_char))]

    buffer = ctypes.create_string_buffer(data, len(data))
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    result = Blob()
    crypt32 = ctypes.windll.crypt32
    call = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not call(ctypes.byref(source), None, None, None, None, 0,
                ctypes.byref(result)):
        raise OSError("Windows could not " + ("protect" if protect else "read")
                      + " the stored key")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.windll.kernel32.LocalFree(result.data)


def _seal(key: str) -> str:
    raw = key.encode("utf-8")
    if sys.platform == "win32":
        return "dpapi:" + base64.b64encode(_dpapi(raw, True)).decode("ascii")
    return "plain:" + base64.b64encode(raw).decode("ascii")


def _unseal(stored: str) -> str:
    scheme, _, body = stored.partition(":")
    raw = base64.b64decode(body.encode("ascii"))
    if scheme == "dpapi":
        raw = _dpapi(raw, False)
    return raw.decode("utf-8")


def _read_json(path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path, data: dict, private: bool = False) -> None:
    """Write atomically (temp file in the same folder, then replace). With
    private=True the file is created owner-only (0o600) from the start."""
    runner.WORK_DIR.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=1)
    if not private:
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
        return
    tmp = path.with_name(path.name + ".%d.tmp" % os.getpid())
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def get_key(provider_id: str) -> str:
    stored = _read_json(keys_path()).get(provider_id, "")
    if not stored:
        return ""
    try:
        return _unseal(stored)
    except (OSError, ValueError):
        return ""  # written by another user or machine: ask again


def set_key(provider_id: str, key: str) -> None:
    keys = _read_json(keys_path())
    key = key.strip()
    if key:
        keys[provider_id] = _seal(key)
    else:
        keys.pop(provider_id, None)
    _write_json(keys_path(), keys, private=sys.platform != "win32")


def key_storage_note() -> str:
    if sys.platform == "win32":
        return ("Keys are stored encrypted for your Windows account on this "
                "computer and are never shown again.")
    return "Keys are stored in a file only your user account can read."


# --------------------------------------------------------------- settings

def load() -> dict:
    """{"provider": id, "providers": {id: {model, base_url, images, models}}}"""
    config = _read_json(config_path())
    if config.get("provider") not in BY_ID:
        config["provider"] = DEFAULT
    if not isinstance(config.get("providers"), dict):
        config["providers"] = {}
    # Build: always show the plan and wait for an OK before changing the scene.
    config["approve_builds"] = bool(config.get("approve_builds", False))
    return config


def save(config: dict) -> None:
    _write_json(config_path(), config)


def options(config: dict, provider_id: str) -> dict:
    """One provider's saved options, with the preset's defaults filled in."""
    preset = BY_ID[provider_id]
    saved = config["providers"].get(provider_id) or {}
    return {
        "model": str(saved.get("model") or ""),
        "base_url": str(saved.get("base_url") or preset["base_url"]).rstrip("/"),
        # Local models are mostly text-only; cloud ones mostly see images.
        "images": bool(saved.get("images", not preset["local"])),
        "models": [str(m) for m in saved.get("models") or []],
    }


@dataclass
class Engine:
    id: str
    label: str
    kind: str
    base_url: str = ""
    model: str = ""
    key: str = ""
    images: bool = True
    needs_key: bool = False

    @property
    def is_claude(self) -> bool:
        return self.kind == CLI

    def problem(self) -> str:
        """Why this engine cannot run yet, as text for the user, or ""."""
        if self.needs_key and not self.key:
            return (f"No API key is saved for {self.short_label}. "
                    "Open Settings and add one.")
        if self.kind == OPENAI:
            if not self.base_url:
                return "No server URL is set. Open Settings and add one."
            if not self.model:
                return (f"No model is chosen for {self.short_label}. "
                        "Open Settings and pick one.")
        return ""

    @property
    def short_label(self) -> str:
        return self.label.split("  (")[0]


def active(config: dict | None = None) -> Engine:
    config = load() if config is None else config
    preset = BY_ID[config["provider"]]
    chosen = options(config, preset["id"])
    return Engine(
        id=preset["id"], label=preset["label"], kind=preset["kind"],
        base_url=chosen["base_url"], model=chosen["model"],
        key=get_key(preset["id"]) if preset["kind"] == OPENAI
        or preset["needs_key"] else "",
        images=chosen["images"], needs_key=preset["needs_key"])


# ------------------------------------------------------------- reachability

def _explain(error: Exception) -> str:
    if isinstance(error, urllib.error.HTTPError):
        if error.code in (401, 403):
            return f"The server rejected the API key (HTTP {error.code})."
        if error.code == 404:
            return "Nothing answers at that URL (HTTP 404). Check the base URL."
        return f"The server answered HTTP {error.code}."
    if isinstance(error, urllib.error.URLError):
        return f"Could not reach the server: {error.reason}"
    return f"Could not read the model list: {error}"


def list_models(base_url: str, key: str = "", timeout: float = 12.0) -> list[str]:
    """Model ids the server offers. Raises RuntimeError with a readable
    message when the server cannot be reached or refuses."""
    base_url = base_url.strip().rstrip("/")
    if not base_url.lower().startswith(("http://", "https://")):
        raise RuntimeError("The base URL must start with http:// or https://")
    headers = {"Accept": "application/json", "User-Agent": "houdini-copilot"}
    if key:
        headers["Authorization"] = "Bearer " + key
    request = urllib.request.Request(base_url + "/models", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise RuntimeError(_explain(exc)) from None
    rows = payload.get("data") if isinstance(payload, dict) else payload
    names = []
    for row in rows or []:
        name = row.get("id") or row.get("name") if isinstance(row, dict) else row
        if isinstance(name, str) and name:
            # Gemini's compatibility endpoint prefixes ids with "models/".
            names.append(name[7:] if name.startswith("models/") else name)
    return sorted(set(names), key=str.lower)
