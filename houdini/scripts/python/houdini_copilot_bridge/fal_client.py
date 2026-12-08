"""A small client for fal.ai's queue API, and what its models cost.

No hou and no third-party packages: urllib only, and the HTTP call is a
function you can swap (`http`), which is how the tests run without a
network. Nothing here is sent anywhere unless the caller has a key.

fal's queue (docs: fal.ai/docs/model-apis/model-endpoints/queue):

    POST {queue}/{owner}/{app}/{path}                 submit, JSON body
    GET  {queue}/{owner}/{app}/requests/{id}/status   IN_QUEUE, IN_PROGRESS, COMPLETED
    GET  {queue}/{owner}/{app}/requests/{id}          the result, once COMPLETED
    PUT  {queue}/{owner}/{app}/requests/{id}/cancel

Every request carries `Authorization: Key <FAL_KEY>`. The status and result
URLs come back from the submit call and are used as given (the docs warn that
building them from the full model path answers 405).

The key goes only to fal's own hosts. A file fetched from a result URL is
fetched with no key at all.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

QUEUE = "https://queue.fal.run"
REST = "https://rest.fal.ai"

# ---- models --------------------------------------------------------------
# Read from fal's model pages on 2026-12-08. Prices are USD and are fal's to
# change: every figure the tools quote is called an estimate.
IMAGE_TEXT, IMAGE_EDIT = "fal-ai/nano-banana", "fal-ai/nano-banana/edit"
IMAGE_PRO_TEXT, IMAGE_PRO_EDIT = "fal-ai/nano-banana-pro", "fal-ai/nano-banana-pro/edit"
VIDEO = "minimax/h3/reference-to-video"

IMAGE_PRICE = {"fal-ai/nano-banana": 0.0398, "fal-ai/nano-banana/edit": 0.0398,
               "1K": 0.15, "2K": 0.15, "4K": 0.30}
VIDEO_PER_SECOND = {"480P": 0.05, "768P": 0.06, "2K": 0.13, "4K": 0.16}
VIDEO_FREE_IMAGES, VIDEO_EXTRA_IMAGE = 5, 0.08
VIDEO_SECONDS = (5, 15)          # the model's duration range
REFERENCE_SECONDS = (2, 15)      # a reference video must be this long

ASPECTS = {"21:9": 21 / 9, "16:9": 16 / 9, "3:2": 3 / 2, "4:3": 4 / 3, "5:4": 5 / 4,
           "1:1": 1.0, "4:5": 4 / 5, "3:4": 3 / 4, "2:3": 2 / 3, "9:16": 9 / 16}

Http = Callable[[str, str, dict, "bytes | None", float], "tuple[int, bytes]"]


class FalError(RuntimeError):
    """fal refused, failed, or could not be reached. The message says what to do."""


# ---- key -----------------------------------------------------------------

def resolve_key() -> str:
    """FAL_KEY from the environment, else the key stored for "fal" in
    Settings (providers.get_key). Empty when there is none."""
    key = os.environ.get("FAL_KEY", "").strip()
    if key:
        return key
    try:
        from houdini_copilot import providers
        return providers.get_key("fal").strip()
    except Exception:
        return ""


NO_KEY = ("No fal.ai key. Set the FAL_KEY environment variable (create a key at "
          "fal.ai/dashboard/keys) and restart Houdini, or store one under the "
          "provider id 'fal' in Copilot's settings.")


# ---- prices --------------------------------------------------------------

def aspect_for(width: float, height: float) -> str:
    """The aspect ratio fal accepts that is closest to width:height."""
    if not width or not height:
        return "16:9"
    ratio = width / height
    return min(ASPECTS, key=lambda name: abs(ASPECTS[name] - ratio))


def image_model(has_images: bool, resolution: str) -> tuple[str, str]:
    """(endpoint, resolution) for a still. 1K uses the cheaper Nano Banana;
    2K and 4K need Nano Banana Pro, the one with a resolution setting."""
    wanted = str(resolution or "1K").upper().replace("P", "")
    if wanted not in ("1K", "2K", "4K"):
        raise FalError(f"resolution must be 1K, 2K or 4K, not {resolution!r}")
    if wanted == "1K":
        return (IMAGE_EDIT if has_images else IMAGE_TEXT), "1K"
    return (IMAGE_PRO_EDIT if has_images else IMAGE_PRO_TEXT), wanted


def image_cost(endpoint: str, resolution: str) -> float:
    if endpoint.startswith("fal-ai/nano-banana-pro"):
        return IMAGE_PRICE[resolution]
    return IMAGE_PRICE["fal-ai/nano-banana"]


def video_resolution(value: str) -> str:
    key = str(value or "480p").strip().upper()
    if key not in VIDEO_PER_SECOND:
        raise FalError(f"resolution must be one of 480p, 768p, 2K, 4K, not {value!r}")
    return key


def video_seconds(layout_seconds: float) -> int:
    low, high = VIDEO_SECONDS
    return int(max(low, min(high, round(layout_seconds))))


def video_cost(resolution: str, seconds: int, images: int) -> float:
    extra = max(0, images - VIDEO_FREE_IMAGES) * VIDEO_EXTRA_IMAGE
    return round(VIDEO_PER_SECOND[video_resolution(resolution)] * seconds + extra, 4)


# ---- http ----------------------------------------------------------------

def urllib_http(method: str, url: str, headers: dict, body: "bytes | None",
                timeout: float) -> "tuple[int, bytes]":
    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except (urllib.error.URLError, OSError) as error:
        raise FalError(f"Could not reach fal.ai: {error}") from None


def data_uri(path: str) -> str:
    kind = mimetypes.guess_type(path)[0] or "application/octet-stream"
    with open(path, "rb") as handle:
        return f"data:{kind};base64," + base64.b64encode(handle.read()).decode("ascii")


class Fal:
    def __init__(self, key: str, http: "Http | None" = None, queue: str = QUEUE,
                 rest: str = REST, timeout: float = 60.0):
        if not key:
            raise FalError(NO_KEY)
        self.key, self.queue, self.rest = key, queue.rstrip("/"), rest.rstrip("/")
        self.http, self.timeout = http or urllib_http, timeout

    # -- plumbing
    def _own(self, url: str) -> bool:
        """Only fal's own hosts get the key."""
        return url.startswith(self.queue + "/") or url.startswith(self.rest + "/")

    def _call(self, method: str, url: str, payload: Any = None) -> Any:
        if not self._own(url):
            raise FalError(f"Refusing to send the fal key to {url}")
        headers = {"Authorization": "Key " + self.key, "Accept": "application/json"}
        body = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        status, raw = self.http(method, url, headers, body, self.timeout)
        text = raw.decode("utf-8", "replace") if raw else ""
        if status == 402 or "exhausted balance" in text.lower():
            raise FalError("fal.ai says the account has no balance left. Top up at fal.ai/dashboard/billing.")
        if status in (401, 403):
            raise FalError("fal.ai refused the key (HTTP %d). Check FAL_KEY." % status)
        if status == 429:
            raise FalError("fal.ai is rate limiting this key (HTTP 429). Try again shortly.")
        if status >= 400:
            raise FalError(f"fal.ai answered HTTP {status}: {text[:300]}")
        try:
            return json.loads(text) if text else {}
        except ValueError:
            raise FalError(f"fal.ai sent something that is not JSON: {text[:200]}") from None

    # -- files in
    def upload(self, path: str) -> str:
        """A URL fal can read for a local file: fal's own storage (initiate,
        then PUT the bytes). Small stills are cheaper sent inline; see
        `as_input`."""
        kind = mimetypes.guess_type(path)[0] or "application/octet-stream"
        name = os.path.basename(path)
        url = (self.rest + "/storage/upload/initiate?storage_type=fal-cdn-v3")
        grant = self._call("POST", url, {"content_type": kind, "file_name": name})
        upload_url, file_url = grant.get("upload_url"), grant.get("file_url")
        if not upload_url or not file_url:
            raise FalError("fal.ai gave no upload address for the file.")
        with open(path, "rb") as handle:
            body = handle.read()
        # The upload address is a signed one on fal's CDN: no key goes with it.
        status, raw = self.http("PUT", upload_url, {"Content-Type": kind}, body,
                                max(self.timeout, 300.0))
        if status >= 300:
            raise FalError(f"fal.ai storage refused the upload (HTTP {status}): "
                           f"{raw[:200].decode('utf-8', 'replace')}")
        return file_url

    def as_input(self, path: str, inline_limit: int = 4_000_000) -> str:
        """A still goes inline as a data URI when small (the documented way),
        anything bigger, and every video, goes through storage."""
        if not os.path.isfile(path):
            raise FalError(f"No such file: {path}")
        if os.path.getsize(path) <= inline_limit and (
                mimetypes.guess_type(path)[0] or "").startswith("image/"):
            return data_uri(path)
        return self.upload(path)

    # -- the queue
    def submit(self, endpoint: str, payload: dict) -> dict:
        reply = self._call("POST", f"{self.queue}/{endpoint}", payload)
        if not reply.get("request_id"):
            raise FalError(f"fal.ai did not accept the request: {str(reply)[:300]}")
        return {"endpoint": endpoint, "request_id": reply["request_id"],
                "status_url": reply.get("status_url", ""),
                "response_url": reply.get("response_url", ""),
                "cancel_url": reply.get("cancel_url", "")}

    def _urls(self, job: dict) -> "tuple[str, str]":
        app = "/".join(job["endpoint"].split("/")[:2])     # owner/app only
        base = f"{self.queue}/{app}/requests/{job['request_id']}"
        status = job.get("status_url") or base + "/status"
        result = job.get("response_url") or base
        return status, result

    def status(self, job: dict) -> dict:
        return self._call("GET", self._urls(job)[0])

    def result(self, job: dict) -> dict:
        return self._call("GET", self._urls(job)[1])

    def cancel(self, job: dict) -> None:
        url = job.get("cancel_url") or self._urls(job)[1] + "/cancel"
        try:
            self._call("PUT", url)
        except FalError:
            pass

    def wait(self, job: dict, seconds: float, poll: float = 2.0,
             sleep: "Callable[[float], None] | None" = None) -> "dict | None":
        """Poll until COMPLETED (returns the result) or `seconds` pass
        (returns None; the job goes on). A job that failed raises."""
        end = time.monotonic() + seconds
        while True:
            state = self.status(job)
            if state.get("status") == "COMPLETED":
                if state.get("error"):
                    raise FalError(f"fal.ai could not make it: {state['error']}")
                return self.result(job)
            if time.monotonic() >= end:
                return None
            (sleep or time.sleep)(poll)

    # -- files out
    def download(self, url: str, path: str) -> str:
        """Fetch a result file. No key is sent. Data URIs (sync_mode) are decoded."""
        if url.startswith("data:"):
            body = base64.b64decode(url.split(",", 1)[1])
        else:
            if not url.startswith(("https://", "http://")):
                raise FalError(f"Unexpected result address: {url[:80]}")
            status, body = self.http("GET", url, {}, None, max(self.timeout, 300.0))
            if status >= 300:
                raise FalError(f"Could not download the result (HTTP {status}).")
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(body)
        return path


def extension(content_type: str, url: str, default: str) -> str:
    kind = (content_type or "").split(";")[0].strip()
    ext = mimetypes.guess_extension(kind) if kind else None
    if ext in (".jpe",):
        ext = ".jpg"
    if not ext:
        ext = os.path.splitext(urllib.parse.urlparse(url).path)[1] or default
    return ext
