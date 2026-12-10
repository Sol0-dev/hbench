#!/usr/bin/env python3
"""Executable entry point for Harness2 for OpenCode."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from oh2.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
