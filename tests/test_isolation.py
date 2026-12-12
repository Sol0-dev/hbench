from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from oh2 import executor, sandbox
from oh2.domains import resolve_domain, Task
from oh2.harness import build_base

REPO = Path(__file__).resolve().parents[1]
ENTRY = REPO / "hbench.py"


class IsolationTests(unittest.TestCase):
    def test_attempt_workspace_is_cleaned_before_rollout(self) -> None:
        domain = resolve_domain("Web Application and API Security Researcher")
        task = Task(id="authz", title="Auth", objective="test", focus="access-control", kind="authz")
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "workspace"
            workspace.mkdir()
            (workspace / "stale-findings.json").write_text('{"secret":"prior outcome"}', encoding="utf-8")
            (workspace / "attempt.json").write_text('{"score":99}', encoding="utf-8")
            req = executor.AttemptRequest(
                run_id="run-test", task=task, domain=domain, target="lab://x",
                target_kind="lab", scope_note="lab", harness=build_base(domain, task),
                workspace=workspace, prompt="do the task", model="", agent="", engine="mock",
                timeout=30, k=1, candidate="k1-test",
            )
            executor.run_attempt(req)
            self.assertFalse((workspace / "stale-findings.json").exists())
            self.assertFalse((workspace / "attempt.json").exists())
            task_doc = json.loads((workspace / "task.json").read_text())
            self.assertNotIn("min_score", task_doc)
            self.assertNotIn("min_findings", task_doc)
            self.assertNotIn("coverage_min", task_doc)

    def test_solver_context_has_no_prior_scores_or_findings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [
                    sys.executable, str(ENTRY), "run", "--engine", "mock", "--no-scan",
                    "--domain", "Web Application and API Security Researcher",
                    "--target", "lab://isolation", "--one", "--task", "authz",
                    "-k", "2", "--no-k-pause", "--no-serve", "--no-open-ended", "--runs-dir", tmp,
                ],
                cwd=str(REPO), capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            run_dir = next(Path(tmp).glob("*/results.json")).parent
            doc = json.loads((run_dir / "results.json").read_text())
            workspaces = [
                Path(attempt["workspace"])
                for task in doc["tasks"]
                for attempt in task.get("attempts", [])
            ]
            self.assertGreaterEqual(len(workspaces), 3)
            for workspace in workspaces:
                self.assertTrue(workspace.is_dir())
                self.assertTrue(workspace.name.startswith("agent-"))
                self.assertNotIn("authz", workspace.name)
                self.assertNotIn("/tasks/", str(workspace))
                agents = (workspace / "AGENTS.md").read_text(encoding="utf-8")
                self.assertNotIn("authz-001", agents)
                self.assertNotRegex(agents, r"(?i)\bscore\s+\d+")
                self.assertNotIn("Web Application and API Security Researcher", agents)
                self.assertNotIn("OWASP", agents)
                self.assertNotIn("benchmark", agents.lower())
                self.assertNotIn("Round ", agents)
                task_doc = json.loads((workspace / "task.json").read_text())
                self.assertEqual(set(task_doc), {"title", "objective"})
            task_dir = run_dir / "tasks" / "authz"
            harness_files = sorted((task_dir / "harness").glob("k*.json"))
            self.assertTrue(harness_files)
            last = workspaces[-1]
            steps = (last / "history" / "previous-steps.md").read_text(encoding="utf-8")
            sandbox = (last / "history" / "sandbox-check.txt").read_text(encoding="utf-8")
            self.assertIn("mock-check", steps)
            self.assertNotIn("findings.json", steps)
            self.assertNotIn("k0 base", steps.lower())
            self.assertFalse((last / "history" / "previous-scores.md").exists())
            self.assertFalse((last / "history" / "other-runs.md").exists())
            self.assertIn("wrapper outside workspace: True", sandbox)
            self.assertIn("host-passwd", sandbox)
            for path in harness_files:
                item = json.loads(path.read_text())
                self.assertIn("components", item)
                self.assertNotIn("score", item.get("components", {}))


if __name__ == "__main__":
    unittest.main()
