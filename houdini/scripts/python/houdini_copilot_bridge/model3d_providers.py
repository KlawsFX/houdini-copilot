"""Clients for the AI 3D generators: Meshy, Tripo, Hyper3D Rodin, Tencent
Hunyuan3D. Each one submits a text or image job, reports its state and gives
the URL of a GLB. Nothing here needs Houdini.

HTTP goes through one injectable client (UrllibClient by default) so tests
talk to a local fake server. Keys come from environment variables first, then
from the Copilot key store (Settings), so no key lives in code or in a hip.

Endpoints are from each provider's public docs (checked 2026-12):
  Meshy   POST /openapi/v2/text-to-3d, /openapi/v1/image-to-3d  (Bearer)
  Tripo   POST /v3/generation/text-to-model, /image-to-model, /v3/files
          GET /v3/tasks/{id}                                    (Bearer)
  Rodin   POST /api/v2/rodin (multipart), /api/v2/status, /api/v2/download
  Hunyuan Tencent Cloud API 3.0, hunyuan SubmitHunyuanTo3DProJob and
          QueryHunyuanTo3DProJob, TC3-HMAC-SHA256 signed
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import mimetypes
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

MAX_DOWNLOAD = 400 * 1024 * 1024
MAX_IMAGE = 8 * 1024 * 1024
ORDER = ("meshy", "tripo", "rodin", "hunyuan")
LABELS = {"meshy": "Meshy", "tripo": "Tripo", "rodin": "Hyper3D Rodin",
          "hunyuan": "Tencent Hunyuan3D"}
KEY_VARS = {
    "meshy": ("MESHY_API_KEY",),
    "tripo": ("TRIPO_API_KEY",),
    "rodin": ("RODIN_API_KEY", "HYPER3D_API_KEY"),
    "hunyuan": ("HUNYUAN_SECRET_ID", "TENCENT_SECRET_ID", "TENCENTCLOUD_SECRET_ID"),
}
SECRET_VARS = ("HUNYUAN_SECRET_KEY", "TENCENT_SECRET_KEY", "TENCENTCLOUD_SECRET_KEY")
# What a model costs, as the provider states it. Prices change: the reply says so.
COST = {
    "meshy": "about 30 Meshy credits for a textured model (see meshy.ai/pricing)",
    "tripo": "about 0.10 to 0.30 USD per model (see tripo3d.ai/pricing)",
    "rodin": "from 0.5 Rodin credit for Gen-2.5, more on higher tiers (see hyper3d.ai/pricing)",
    "hunyuan": "Tencent Cloud credits or pay as you go (see the Hunyuan 3D billing page)",
}
BASES = {
    "meshy": "https://api.meshy.ai",
    "tripo": "https://openapi.tripo3d.ai",
    "rodin": "https://api.hyper3d.com",
    "hunyuan": "https://hunyuan.intl.tencentcloudapi.com",
}
STATES = ("queued", "running", "done", "failed")


class ProviderError(Exception):
    """A failure to report to the user in plain words."""


###### Keys

def _stored(provider: str) -> str:
    try:
        from houdini_copilot import providers      # the key store of Settings
        return providers.get_key(provider) or ""
    except Exception:
        return ""


def get_key(provider: str) -> str:
    """The key (Hunyuan: 'id:secret') or '' when none is set."""
    for name in KEY_VARS[provider]:
        value = os.environ.get(name, "").strip()
        if value:
            if provider == "hunyuan":
                secret = next((os.environ[v].strip() for v in SECRET_VARS
                               if os.environ.get(v, "").strip()), "")
                return f"{value}:{secret}" if secret else ""
            return value
    return _stored(provider)


def available() -> list[str]:
    return [p for p in ORDER if get_key(p)]


def missing_key_note(provider: str) -> str:
    if provider == "hunyuan":
        return ("No Hunyuan3D key. Set HUNYUAN_SECRET_ID and HUNYUAN_SECRET_KEY "
                "(or TENCENT_SECRET_ID and TENCENT_SECRET_KEY), then restart Houdini.")
    return (f"No {LABELS[provider]} key. Set {KEY_VARS[provider][0]} in the "
            "environment, then restart Houdini.")


###### HTTP

def _safe_url(url: str) -> None:
    parts = urllib.parse.urlparse(url)
    local = parts.hostname in ("127.0.0.1", "localhost", "::1")
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        raise ProviderError("The provider gave a download address that is not https; "
                            "it was not fetched.")


def _multipart(fields: dict, files: list) -> tuple[bytes, str]:
    """files: [(field, filename, bytes, mime)]."""
    boundary = uuid.uuid4().hex
    out = []
    for name, value in fields.items():
        out.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"'
                   f"\r\n\r\n{value}\r\n".encode())
    for name, filename, data, mime in files:
        out.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
                    f'filename="{filename}"\r\nContent-Type: {mime}\r\n\r\n').encode()
                   + data + b"\r\n")
    out.append(f"--{boundary}--\r\n".encode())
    return b"".join(out), f"multipart/form-data; boundary={boundary}"


class UrllibClient:
    """The real HTTP client. request() returns (status, parsed JSON or text)."""

    def request(self, method: str, url: str, headers: dict | None = None,
                json_body=None, raw: bytes | None = None, fields: dict | None = None,
                files: list | None = None, timeout: float = 60.0) -> tuple[int, object]:
        headers = dict(headers or {})
        data = raw
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            headers.setdefault("Content-Type", "application/json")
        elif files is not None or fields is not None:
            data, headers["Content-Type"] = _multipart(fields or {}, files or [])
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as reply:
                status, body = reply.status, reply.read()
        except urllib.error.HTTPError as error:
            status, body = error.code, error.read()
        except (urllib.error.URLError, OSError) as error:
            raise ProviderError(f"Could not reach {urllib.parse.urlparse(url).netloc}: "
                                f"{getattr(error, 'reason', error)}") from None
        try:
            return status, json.loads(body.decode("utf-8"))
        except ValueError:
            return status, body.decode("utf-8", "replace")[:500]

    def download(self, url: str, dest, timeout: float = 300.0) -> int:
        _safe_url(url)
        total = 0
        try:
            with urllib.request.urlopen(urllib.request.Request(url), timeout=timeout) as reply:
                with open(dest, "wb") as handle:
                    while True:
                        chunk = reply.read(1 << 20)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > MAX_DOWNLOAD:
                            raise ProviderError("The model file is over 400 MB; stopped.")
                        handle.write(chunk)
        except (urllib.error.URLError, OSError) as error:
            raise ProviderError(f"Download failed: {getattr(error, 'reason', error)}") from None
        return total


CLIENT = UrllibClient()


def _check(status: int, body, provider: str) -> dict:
    if status in (401, 403):
        raise ProviderError(f"{LABELS[provider]} rejected the key (HTTP {status}).")
    if status == 402 or (isinstance(body, dict) and status == 400
                         and "credit" in json.dumps(body).lower()):
        raise ProviderError(f"{LABELS[provider]} says the account is out of credits.")
    if status == 429:
        raise ProviderError(f"{LABELS[provider]} is rate limiting; try again shortly.")
    if status >= 400 or not isinstance(body, dict):
        text = json.dumps(body)[:300] if isinstance(body, dict) else str(body)[:300]
        raise ProviderError(f"{LABELS[provider]} answered HTTP {status}: {text}")
    return body


def _image(path: str) -> tuple[bytes, str, str]:
    p = Path(path)
    if not p.is_file():
        raise ProviderError(f"Image not found: {path}")
    if p.stat().st_size > MAX_IMAGE:
        raise ProviderError("The image is over 8 MB; use a smaller one.")
    mime = mimetypes.guess_type(p.name)[0] or "image/png"
    if mime not in ("image/png", "image/jpeg", "image/webp"):
        raise ProviderError("Use a png, jpg or webp image.")
    return p.read_bytes(), p.name, mime


def _glb(urls) -> str:
    """The first .glb among {name/format: url} pairs or a list of url strings."""
    items = urls.items() if isinstance(urls, dict) else [(u, u) for u in urls]
    for name, url in items:
        if isinstance(url, str) and (str(name).lower() in ("glb", "model", "pbr_model")
                                     or urllib.parse.urlparse(url).path.lower().endswith(".glb")):
            return url
    return ""


###### Providers

class Meshy:
    id = "meshy"

    def __init__(self, key: str, client=None, base: str | None = None):
        self.key, self.client, self.base = key, client or CLIENT, base or BASES["meshy"]
        self.headers = {"Authorization": "Bearer " + key}

    def submit(self, prompt: str, image_path: str = "") -> str:
        if image_path:
            data, _, mime = _image(image_path)
            uri = f"data:{mime};base64," + base64.b64encode(data).decode("ascii")
            body = {"image_url": uri, "should_texture": True, "enable_pbr": True,
                    "target_formats": ["glb"]}
            if prompt:
                body["texture_prompt"] = prompt[:800]
            kind, path = "image", "/openapi/v1/image-to-3d"
        else:
            body = {"prompt": prompt[:800], "should_texture": True, "enable_pbr": True,
                    "target_formats": ["glb"]}
            kind, path = "text", "/openapi/v2/text-to-3d"
        status, reply = self.client.request("POST", self.base + path, self.headers, json_body=body)
        reply = _check(status, reply, self.id)
        task = reply.get("result") or reply.get("id")
        if not task:
            raise ProviderError("Meshy did not return a task id.")
        return f"{kind}:{task}"

    def status(self, handle: str) -> dict:
        kind, _, task = handle.partition(":")
        path = ("/openapi/v1/image-to-3d/" if kind == "image" else "/openapi/v2/text-to-3d/") + task
        status, reply = self.client.request("GET", self.base + path, self.headers)
        reply = _check(status, reply, self.id)
        raw = str(reply.get("status", "")).upper()
        state = {"SUCCEEDED": "done", "FAILED": "failed", "CANCELED": "failed",
                 "IN_PROGRESS": "running"}.get(raw, "queued")
        urls = reply.get("model_urls") or (reply.get("output") or {}).get("model_urls") or {}
        error = (reply.get("task_error") or {}).get("message", "") if state == "failed" else ""
        return {"state": state, "progress": int(reply.get("progress") or 0),
                "model_url": _glb(urls) if state == "done" else "", "error": error}


class Tripo:
    id = "tripo"
    MODEL = "v3.1-20260211"

    def __init__(self, key: str, client=None, base: str | None = None):
        self.key, self.client, self.base = key, client or CLIENT, base or BASES["tripo"]
        self.headers = {"Authorization": "Bearer " + key}

    def submit(self, prompt: str, image_path: str = "") -> str:
        body = {"model": self.MODEL, "texture": True, "pbr": True}
        if image_path:
            data, name, mime = _image(image_path)
            status, reply = self.client.request(
                "POST", self.base + "/v3/files", self.headers, fields={},
                files=[("file", name, data, mime)])
            reply = _check(status, reply, self.id)
            token = (reply.get("data") or reply).get("file_token")
            if not token:
                raise ProviderError("Tripo did not accept the image upload.")
            body["input"] = token
            path = "/v3/generation/image-to-model"
        else:
            body["prompt"] = prompt[:1024]
            path = "/v3/generation/text-to-model"
        status, reply = self.client.request("POST", self.base + path, self.headers, json_body=body)
        reply = _check(status, reply, self.id)
        task = (reply.get("data") or {}).get("task_id")
        if reply.get("code", 0) != 0 or not task:
            raise ProviderError(f"Tripo refused the job: {json.dumps(reply)[:300]}")
        return task

    def status(self, handle: str) -> dict:
        status, reply = self.client.request("GET", f"{self.base}/v3/tasks/{handle}", self.headers)
        reply = _check(status, reply, self.id)
        data = reply.get("data") if isinstance(reply.get("data"), dict) else reply
        raw = str(data.get("status", "")).lower()
        state = {"success": "done", "failed": "failed", "cancelled": "failed", "banned": "failed",
                 "expired": "failed", "running": "running"}.get(raw, "queued")
        out = data.get("output") or {}
        url = out.get("pbr_model") or out.get("model_url") or out.get("model") or ""
        return {"state": state, "progress": int(data.get("progress") or 0),
                "model_url": url if state == "done" else "",
                "error": str(data.get("error_message", "")) if state == "failed" else ""}


class Rodin:
    id = "rodin"

    def __init__(self, key: str, client=None, base: str | None = None):
        self.key, self.client, self.base = key, client or CLIENT, base or BASES["rodin"]
        self.headers = {"Authorization": "Bearer " + key}

    def submit(self, prompt: str, image_path: str = "") -> str:
        fields = {"tier": os.environ.get("RODIN_TIER", "Gen-2.5-Medium"),
                  "geometry_file_format": "glb", "quality": "medium"}
        if prompt:
            fields["prompt"] = prompt
        files = []
        if image_path:
            data, name, mime = _image(image_path)
            files.append(("images", name, data, mime))
        status, reply = self.client.request("POST", self.base + "/api/v2/rodin", self.headers,
                                            fields=fields, files=files)
        reply = _check(status, reply, self.id)
        task, key = reply.get("uuid"), (reply.get("jobs") or {}).get("subscription_key")
        if reply.get("error") or not task or not key:
            raise ProviderError(f"Rodin refused the job: {json.dumps(reply)[:300]}")
        return f"{task}|{key}"

    def status(self, handle: str) -> dict:
        task, _, key = handle.partition("|")
        status, reply = self.client.request("POST", self.base + "/api/v2/status", self.headers,
                                            json_body={"subscription_key": key})
        reply = _check(status, reply, self.id)
        states = [str(j.get("status", "")).lower() for j in reply.get("jobs") or []]
        if any(s == "failed" for s in states):
            return {"state": "failed", "progress": 0, "model_url": "", "error": "Rodin job failed"}
        if states and all(s == "done" for s in states):
            status, reply = self.client.request("POST", self.base + "/api/v2/download",
                                                self.headers, json_body={"task_uuid": task})
            reply = _check(status, reply, self.id)
            urls = {i.get("name", ""): i.get("url", "") for i in reply.get("list") or []}
            url = _glb(urls)
            if not url:
                return {"state": "failed", "progress": 100, "model_url": "",
                        "error": "Rodin returned no GLB file"}
            return {"state": "done", "progress": 100, "model_url": url, "error": ""}
        running = any(s == "generating" for s in states)
        return {"state": "running" if running else "queued", "progress": 0,
                "model_url": "", "error": ""}


class Hunyuan:
    """Tencent Cloud API 3.0 (TC3-HMAC-SHA256). `key` is 'secret_id:secret_key'."""
    id = "hunyuan"
    VERSION = "2023-09-01"
    SERVICE = "hunyuan"

    def __init__(self, key: str, client=None, base: str | None = None):
        self.secret_id, _, self.secret_key = key.partition(":")
        self.client = client or CLIENT
        self.base = base or os.environ.get("HUNYUAN_API_URL") or BASES["hunyuan"]
        self.region = os.environ.get("HUNYUAN_REGION", "ap-singapore")

    def sign(self, action: str, payload: str, timestamp: int) -> dict:
        host = urllib.parse.urlparse(self.base).netloc
        date = datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d")
        ctype = "application/json; charset=utf-8"
        canonical = (f"POST\n/\n\ncontent-type:{ctype}\nhost:{host}\n"
                     f"x-tc-action:{action.lower()}\n\ncontent-type;host;x-tc-action\n"
                     + hashlib.sha256(payload.encode()).hexdigest())
        scope = f"{date}/{self.SERVICE}/tc3_request"
        to_sign = (f"TC3-HMAC-SHA256\n{timestamp}\n{scope}\n"
                   + hashlib.sha256(canonical.encode()).hexdigest())

        def mac(key: bytes, text: str) -> bytes:
            return hmac.new(key, text.encode(), hashlib.sha256).digest()

        secret = mac(mac(mac(("TC3" + self.secret_key).encode(), date), self.SERVICE), "tc3_request")
        signature = hmac.new(secret, to_sign.encode(), hashlib.sha256).hexdigest()
        return {"Content-Type": ctype, "Host": host, "X-TC-Action": action,
                "X-TC-Version": self.VERSION, "X-TC-Region": self.region,
                "X-TC-Timestamp": str(timestamp),
                "Authorization": (f"TC3-HMAC-SHA256 Credential={self.secret_id}/{scope}, "
                                  f"SignedHeaders=content-type;host;x-tc-action, "
                                  f"Signature={signature}")}

    def call(self, action: str, params: dict) -> dict:
        payload = json.dumps(params)
        status, reply = self.client.request(
            "POST", self.base + "/", self.sign(action, payload, int(time.time())), raw=payload.encode())
        reply = _check(status, reply, self.id)
        body = reply.get("Response") or {}
        if body.get("Error"):
            error = body["Error"]
            raise ProviderError(f"Hunyuan3D: {error.get('Code', '')} {error.get('Message', '')}".strip())
        return body

    def submit(self, prompt: str, image_path: str = "") -> str:
        params = {"EnablePBR": True}
        if image_path:
            data, _, _ = _image(image_path)
            params["ImageBase64"] = base64.b64encode(data).decode("ascii")
        else:
            params["Prompt"] = prompt[:1024]
        job = self.call("SubmitHunyuanTo3DProJob", params).get("JobId")
        if not job:
            raise ProviderError("Hunyuan3D did not return a job id.")
        return job

    def status(self, handle: str) -> dict:
        body = self.call("QueryHunyuanTo3DProJob", {"JobId": handle})
        raw = str(body.get("Status", "")).upper()
        state = {"DONE": "done", "FAIL": "failed", "RUN": "running"}.get(raw, "queued")
        url = ""
        if state == "done":
            files = body.get("ResultFile3Ds") or []
            url = _glb({str(f.get("Type", "")): f.get("Url", "") for f in files}) \
                or next((f.get("Url", "") for f in files if f.get("Url")), "")
        return {"state": state, "progress": 100 if state == "done" else 0, "model_url": url,
                "error": f"{body.get('ErrorCode', '')} {body.get('ErrorMessage', '')}".strip()
                if state == "failed" else ""}


CLASSES = {"meshy": Meshy, "tripo": Tripo, "rodin": Rodin, "hunyuan": Hunyuan}


def make(provider: str, client=None, base: str | None = None):
    """A provider client with its key, or ProviderError with what to set."""
    if provider not in CLASSES:
        raise ProviderError(f"Unknown provider '{provider}'. Use auto, "
                            + ", ".join(ORDER) + ".")
    key = get_key(provider)
    if not key:
        raise ProviderError(missing_key_note(provider))
    return CLASSES[provider](key, client=client, base=base)


def choose(provider: str) -> str:
    """'auto' becomes the first provider that has a key."""
    if provider in ("", "auto"):
        have = available()
        if not have:
            raise ProviderError(
                "No 3D generator key is set. Set one of MESHY_API_KEY, TRIPO_API_KEY, "
                "RODIN_API_KEY or HUNYUAN_SECRET_ID with HUNYUAN_SECRET_KEY, then "
                "restart Houdini.")
        return have[0]
    return provider
