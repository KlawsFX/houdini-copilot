"""Call Copilot's bridge inside a running Houdini, for manual checks.

    python tests/houdini_rpc.py health
    python tests/houdini_rpc.py <command> '<json params>'
    python tests/houdini_rpc.py py <file.py> [return_expression]
"""

from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "houdini", "scripts", "python"))
from houdini_copilot import local_access  # noqa: E402

PORT = int(os.environ.get("HOUDINI_COPILOT_PORT", "8100"))


def rpc(function: str, timeout: float = 150.0, **kwargs):
    body = urllib.parse.urlencode(
        {"json": json.dumps([function, [], kwargs])}).encode("utf-8")
    headers = local_access.client_headers(PORT, timeout)
    if local_access.KEY_HEADER not in headers:
        raise ConnectionError(local_access.NOT_OURS.format(port=PORT))
    request = urllib.request.Request(
        f"http://127.0.0.1:{PORT}/api", data=body, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded", **headers})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def execute(command: str, params: dict | None = None):
    return rpc("copilot.execute", command=command, params=params or {}, request_id="t")


if __name__ == "__main__":
    what = sys.argv[1]
    if what == "health":
        out = rpc("copilot.health", timeout=5)
    elif what == "py":
        params = {"code": open(sys.argv[2], encoding="utf-8").read()}
        if len(sys.argv) > 3:
            params["return_expression"] = sys.argv[3]
        out = execute("code.execute_python", params)
    else:
        out = execute(what, json.loads(sys.argv[2]) if len(sys.argv) > 2 else {})
    print(json.dumps(out, indent=1, default=str)[:6000])
