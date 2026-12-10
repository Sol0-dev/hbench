from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ENTRY = REPO / "hbench.py"
MCP = REPO / "hbench_mcp.py"


class McpTests(unittest.TestCase):
    def test_mcp_lists_tools_and_reads_a_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs"
            proc = subprocess.run(
                [
                    sys.executable, str(ENTRY), "run", "--engine", "mock", "--no-scan",
                    "--domain", "Web Application and API Security Researcher",
                    "--target", "lab://mcp", "--one", "--task", "authz", "-k", "1",
                    "--no-serve", "--no-open-ended", "--runs-dir", str(runs),
                ],
                cwd=str(REPO), capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            env = dict(os.environ)
            env["HBENCH_RUNS_DIR"] = str(runs)
            mcp = subprocess.Popen(
                [sys.executable, str(MCP)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )
            try:
                def send(request: dict) -> dict:
                    mcp.stdin.write(json.dumps(request) + "\n")
                    mcp.stdin.flush()
                    return json.loads(mcp.stdout.readline())

                init = send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
                self.assertEqual(init["result"]["serverInfo"]["name"], "hbench")
                tools = send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
                names = {tool["name"] for tool in tools["result"]["tools"]}
                self.assertIn("hbench_runs", names)
                self.assertIn("hbench_reasoning", names)
                result = send({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "hbench_runs", "arguments": {}}})
                payload = json.loads(result["result"]["content"][0]["text"])
                self.assertEqual(len(payload["runs"]), 1)
                self.assertEqual(payload["runs"][0]["status"], "complete")
                reasoning = send({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "hbench_reasoning", "arguments": {}}})
                payload = json.loads(reasoning["result"]["content"][0]["text"])
                self.assertTrue(payload["attempts"])
            finally:
                mcp.terminate()
                mcp.wait(timeout=10)
                for stream in (mcp.stdin, mcp.stdout, mcp.stderr):
                    try:
                        stream.close()
                    except Exception:
                        pass


if __name__ == "__main__":
    unittest.main()
