#!/usr/bin/env python3
"""hbench MCP server entry point."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from oh2.mcp_server import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
