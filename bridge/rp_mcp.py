"""rp_mcp: RunPilot's MCP server over stdio. Run it as `python -B -I bridge/rp_mcp.py` from any folder."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))     # -I leaves the script's folder out

from runpilot import mcp_server  # noqa: E402

if __name__ == "__main__":
    sys.exit(mcp_server.main())
