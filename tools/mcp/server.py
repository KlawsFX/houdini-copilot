"""Starts the Houdini tool server the AI talks to (stdio MCP).

Run with the repo's venv Python: it has the `mcp` package. The server reaches
the open Houdini over HTTP (HOUDINI_HOST, HOUDINI_PORT).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from houdini_copilot_mcp.__main__ import main  # noqa: E402

if __name__ == "__main__":
    main()
