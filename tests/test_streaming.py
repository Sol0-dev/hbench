from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oh2.domains import make_custom_task, resolve_domain
from oh2.executor import AttemptRequest, _live_summary, run_attempt
from oh2.harness import build_base
from oh2.recursion import _split_flags


class LiveStreamingTests(unittest.TestCase):
    def test_live_summary_shapes(self) -> None:
        reasoning = _live_summary({"type": "reasoning", "text": "thinking"})
        self.assertEqual(reasoning["activity"], "reasoning")
        tool = _live_summary(
            {
                "type": "tool_use",
                "tool": "bash",
                "input": {"command": "id"},
                "output": "uid=0",
                "status": "done",
            }
        )
        self.assertEqual(tool["activity"], "tool")
        self.assertEqual(tool["name"], "bash")
        self.assertIn("id", tool["input"])
        self.assertIsNone(_live_summary({"type": "step-start"}))

    def test_flags_beyond_target_are_extra(self) -> None:
        accepted, extra = _split_flags(["FLAG{a}", "FLAG{b}"], 1)
        self.assertEqual(accepted, ["FLAG{a}"])
        self.assertEqual(extra, ["FLAG{b}"])

    def test_opencode_stdout_is_streamed_before_return(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake = root / "fake-opencode"
            fake.write_text(
                """#!/usr/bin/env python3
import json, time
print(json.dumps({"type": "reasoning", "text": "planning the probe"}), flush=True)
print(json.dumps({"type": "tool_use", "tool": "bash", "input": {"command": "id"}, "output": "uid=0", "status": "done"}), flush=True)
time.sleep(0.1)
print(json.dumps({"type": "text", "text": "finished"}), flush=True)
""",
                encoding="utf-8",
            )
            fake.chmod(0o755)
            workspace = root / "workspace"
            workspace.mkdir()
            domain = resolve_domain("Web Application and API Security Researcher")
            task = make_custom_task("stream a live event", 1)
            seen: list[dict] = []
            req = AttemptRequest(
                run_id="run-stream",
                task=task,
                domain=domain,
                target="lab://x",
                target_kind="lab",
                scope_note="test",
                harness=build_base(domain, task),
                workspace=workspace,
                prompt="test",
                model="fake",
                agent="",
                engine="opencode",
                timeout=10,
                k=0,
                candidate="base",
                harness_scope="none",
                on_event=seen.append,
            )
            with mock.patch("oh2.executor.config.opencode_bin", return_value=str(fake)):
                output = run_attempt(req)
            self.assertEqual(output.status, "done", output.error)
            activities = [item.get("activity") for item in seen]
            self.assertIn("reasoning", activities)
            self.assertIn("tool", activities)
            self.assertTrue(output.transcript)


if __name__ == "__main__":
    unittest.main()
