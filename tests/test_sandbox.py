from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from oh2 import sandbox


class SandboxTests(unittest.TestCase):
    def test_policy_denies_external_directories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "workspace"
            ws.mkdir()
            policy = sandbox.write_policy(ws, "http://127.0.0.1:8899", "url")
            self.assertIn(policy["sandbox_mode"], ("bwrap", "permissions"))
            doc = policy["document"]
            actions = [(item["action"], item["resource"], item["effect"]) for item in doc["permissions"]]
            self.assertIn(("external_directory", "*", "deny"), actions)
            self.assertTrue(any(item[0] == "webfetch" and item[2] == "deny" for item in actions))
            self.assertTrue((ws / "opencode.json").is_file())
            self.assertTrue((ws / "sandbox.json").is_file())

    def test_bwrap_blocks_host_files_and_allows_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "workspace"
            ws.mkdir()
            policy = sandbox.write_policy(ws, "http://127.0.0.1:8899", "url")
            if policy["sandbox_mode"] != "bwrap":
                self.skipTest("bubblewrap is not installed")
            (ws / "inside.txt").write_text("INSIDE", encoding="utf-8")
            host = Path(tmp) / "host-secret.txt"
            host.write_text("HOSTSECRET", encoding="utf-8")
            wrapper = policy["shell_wrapper"]
            self.assertFalse(str(wrapper).startswith(str(ws)))
            proc = subprocess.run(
                [wrapper, "-c", f"cat {wrapper}; cat {host}; cat {ws / 'inside.txt'}"],
                capture_output=True, text=True, timeout=30,
            )
            combined = proc.stdout + proc.stderr
            self.assertNotIn("HOSTSECRET", combined)
            self.assertNotIn("bwrap", combined)
            self.assertIn("INSIDE", combined)


if __name__ == "__main__":
    unittest.main()
