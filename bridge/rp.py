"""rp: RunPilot's command line. Run it as `python -B -I bridge/rp.py <command>` from any folder."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from runpilot import cli  # noqa: E402

if __name__ == "__main__":
    sys.exit(cli.entry())
