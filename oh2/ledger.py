"""Local benchmark ledger for the hbench MCP.

The benchmark writes every step, tool action, judge result, and reasoning
summary to hbench-ledger.jsonl inside the run directory. The hbench MCP server
reads that ledger. No third party MCP is used or modified.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from . import config


class HBenchLedger:
    def __init__(self, run_dir: Path, run_id: str):
        self.run_dir = Path(run_dir)
        self.run_id = f"run_hbench_{run_id}"
        self.ledger_path = self.run_dir / "hbench-ledger.jsonl"
        self.step = 0

    def status(self) -> dict:
        return {
            "server": "hbench",
            "mode": "local",
            "run_id": self.run_id,
            "ledger": str(self.ledger_path),
            "mcp": str(config.REPO_DIR / "hbench_mcp.py"),
        }

    def emit(
        self,
        kind: str,
        message: str,
        *,
        status: str = "done",
        reasoning: str | None = None,
        tool: dict | None = None,
        data: dict | None = None,
        evidence: dict | None = None,
    ) -> dict:
        self.step += 1
        event = {
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "run_id": self.run_id,
            "step": self.step,
            "kind": kind,
            "status": status,
            "message": message,
            "harness": "opencode",
        }
        if reasoning:
            event["reasoning"] = {"summary": reasoning[:4000]}
        if tool:
            event["tool"] = tool
        if data:
            event["data"] = data
        if evidence:
            event["evidence"] = evidence
        try:
            with self.ledger_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        except OSError:
            pass
        return event

    def close(self) -> None:
        return None
