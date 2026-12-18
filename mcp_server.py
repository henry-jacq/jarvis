"""Compatibility shim: Claude Desktop configs that run mcp_server.py keep working.

Prefer `jarvis mcp` (command: .venv\\Scripts\\jarvis.exe, args: ["mcp"]).
"""

import os
import sys

# Claude Desktop runs this file directly, so make the repo importable first.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from jarvis.mcp.server import main  # noqa: E402

if __name__ == "__main__":
    main()
