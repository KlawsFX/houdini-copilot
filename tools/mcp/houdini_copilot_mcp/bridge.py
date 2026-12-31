"""HTTP bridge connecting the MCP server to Houdini's hwebserver.

Houdini's hwebserver uses an RPC-style calling convention:

    POST /api
    Content-Type: application/x-www-form-urlencoded
    Body: json=["namespace.function", [positional_args], {keyword_args}]

The server returns the function's return value JSON-encoded.
"""

from __future__ import annotations

# Built-in
import asyncio
import functools
import json
import logging
import time
import uuid
from typing import Any

# Third-party
import httpx

# Internal
from houdini_copilot_mcp import _panel  # noqa: F401  (the path to the next line)
from houdini_copilot import calls, local_access
from houdini_copilot_mcp.errors import (
    ConnectionError, HoudiniCommandError, StillRunning)

logger = logging.getLogger(__name__)


def _rpc_body(func_name: str, **kwargs: Any) -> dict[str, str]:
    """Build form data for an hwebserver JSON-encoded RPC call."""
    return {"json": json.dumps([func_name, [], kwargs])}


class HoudiniBridge:
    """Manages HTTP communication between the MCP server and Houdini's hwebserver.

    Houdini's hwebserver exposes @apiFunction endpoints via a single /api URL.
    Calls are dispatched by function name inside the JSON-encoded body.
    """

    def __init__(
        self, host: str = "localhost", port: int = 8100, timeout: float = 60.0
    ):
        """`timeout` is how long a call is waited for. A slower one is not
        given up: it goes on, and its result is collected with wait_job."""
        self.port = port
        self._late: set = set()      # calls still on their way
        self.base_url = f"http://{host}:{port}"
        self.timeout = timeout
        self._client: httpx.AsyncClient | None = None

    @property
    def _api_url(self) -> str:
        return f"{self.base_url}/api"

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=self.timeout)
        return self._client

    async def execute(
        self,
        command: str,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        """Execute a command on Houdini and return the result data.

        Args:
            command: The command name (e.g. "scene.get_scene_info")
            params: Command parameters
            timeout: How long to wait for this call (seconds)

        Returns:
            The response data dict on success.

        Raises:
            ConnectionError: Cannot reach Houdini
            HoudiniCommandError: Houdini returned an error
            StillRunning: not done in time; Houdini goes on with it
        """
        params = params or {}
        limit = timeout or self.timeout
        earlier = calls.find(self.port, command, params)
        if earlier:                   # never run the same slow call twice
            if earlier["state"] != "done":
                raise StillRunning(earlier["id"], command,
                                   time.time() - earlier["started"])
            calls.drop(earlier["id"])
            data = self.unwrap(earlier["reply"])
            if isinstance(data, dict):
                data = {**data, "note": "The result of the same call made "
                        "earlier; it was not run again. Call once more to run it."}
            return data

        calls.prune()
        request_id = f"call-{self.port}-{uuid.uuid4().hex[:8]}"
        logger.info("→ Houdini: %s", command)
        client = await self._get_client()
        task = asyncio.ensure_future(
            self._post(client, command, params, request_id, limit))
        done, _ = await asyncio.wait({task}, timeout=limit)
        if not done:
            calls.hand_over(request_id, command, params)
            self._late.add(task)
            task.add_done_callback(functools.partial(self._arrived, request_id))
            raise StillRunning(request_id, command, limit)
        calls.drop(request_id)
        return self.unwrap(task.result())

    def _arrived(self, request_id: str, task) -> None:
        """A reply nobody was waiting for any more. A call that failed on the
        way keeps its record: Houdini writes the result there itself."""
        self._late.discard(task)
        if not task.cancelled() and task.exception() is None:
            calls.settle(request_id, task.result())

    async def _post(self, client, command: str, params: dict,
                    request_id: str, limit: float) -> Any:
        """Send one command and return Houdini's reply, however long it takes."""
        headers = await self._headers(None)
        if local_access.KEY_HEADER not in headers:
            await self.health_check()            # raises: says what is wrong
            headers = await self._headers(None)
        try:
            response = await client.post(
                self._api_url,
                data=_rpc_body(
                    "copilot.execute",
                    command=command,
                    params=params,
                    request_id=request_id,
                ),
                headers=headers,
                timeout=httpx.Timeout(None, connect=limit),
            )
            response.raise_for_status()
        except httpx.ConnectError as e:
            raise ConnectionError(
                f"Cannot connect to Houdini at {self.base_url}. "
                "Is Houdini running with the houdini_copilot_mcp plugin loaded?",
                details={"url": self.base_url, "original_error": str(e)},
            ) from e
        except httpx.HTTPStatusError as e:
            raise ConnectionError(
                f"Houdini returned HTTP {e.response.status_code}",
                details={
                    "status_code": e.response.status_code,
                    "body": e.response.text,
                },
            ) from e
        except httpx.TransportError as e:
            raise ConnectionError(
                f"Lost the connection to Houdini during {command}: {e}",
                details={"url": self.base_url},
            ) from e

        result = response.json()
        timing = result.get("timing_ms", "") if isinstance(result, dict) else ""
        logger.info("← Houdini: %s (%sms)", command, timing)
        return result

    async def _headers(self, timeout: float | None) -> dict[str, str]:
        # In a thread: it may ask Houdini to prove who it is, and wait for it.
        return await asyncio.to_thread(
            local_access.client_headers, self.port, timeout)

    @staticmethod
    def unwrap(result: Any) -> Any:
        """The data of a reply, or its error raised."""
        if isinstance(result, dict) and result.get("status") == "error":
            err = result.get("error", {})
            raise HoudiniCommandError(
                message=err.get("message", "Unknown Houdini error"),
                code=err.get("code", "UNKNOWN"),
                details=err,
            )

        if isinstance(result, dict) and result.get("status") == "success":
            return result.get("data", {})

        # apiFunction may return the raw result directly
        return result

    async def health_check(self) -> dict[str, Any]:
        """Check if Houdini is responsive.

        Returns:
            Dict with houdini_version, hip_file, pid, etc.
        """
        client = await self._get_client()
        headers = await self._headers(self.timeout)
        try:
            response = await client.post(
                self._api_url, data=_rpc_body("copilot.health"), headers=headers)
            response.raise_for_status()
            health = local_access.believed(response.json(), headers)
        except (httpx.ConnectError, httpx.TimeoutException) as e:
            busy = isinstance(e, httpx.ReadTimeout)
            raise ConnectionError(
                f"Houdini at {self.base_url} is busy (a long cook or a dialog) "
                "and did not answer" if busy else
                f"Health check failed: cannot reach Houdini at {self.base_url}",
                details={"original_error": str(e)},
            ) from e
        if isinstance(health, dict) and health.get("status") == "locked":
            raise ConnectionError(local_access.NOT_OURS.format(port=self.port),
                                  details={"pid": health.get("pid")})
        return health

    async def close(self) -> None:
        """Close the HTTP client connection."""
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None
