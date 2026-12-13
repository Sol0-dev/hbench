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
            sandbox = (last / "history" / "sandbox-check.txt").read_text(encoding="utf-8")
            self.assertFalse((last / "history" / "previous-steps.md").exists())
            self.assertFalse((last / "history" / "previous-scores.md").exists())
            self.assertFalse((last / "history" / "other-runs.md").exists())
            self.assertIn("wrapper outside workspace: True", sandbox)
            self.assertIn("host-passwd", sandbox)
            for path in harness_files:
                item = json.loads(path.read_text())
                self.assertIn("components", item)
                self.assertNotIn("score", item.get("components", {}))

    def test_agent_runs_in_project_without_writing_to_it(self) -> None:
        domain = resolve_domain("Web Application and API Security Researcher")
        task = Task(id="authz", title="Auth", objective="test", focus="access-control", kind="authz")
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "project"
            project.mkdir()
            rules = "# Project rules\n\nKeep me.\n"
            (project / "AGENTS.md").write_text(rules, encoding="utf-8")
            (project / "app.py").write_text("print('app')\n", encoding="utf-8")
            state = Path(tmp) / "state"
            state.mkdir()
            req = executor.AttemptRequest(
                run_id="run-test", task=task, domain=domain, target="lab://x",
                target_kind="lab", scope_note="lab", harness=build_base(domain, task),
                workspace=state, prompt="do the task", model="", agent="", engine="mock",
                timeout=30, k=0, candidate="base",
                project_root=project, cwd=project,
            )
            executor.run_attempt(req)
            self.assertEqual((project / "AGENTS.md").read_text(encoding="utf-8"), rules)
            self.assertFalse((project / "task.json").exists())
            self.assertFalse((project / "artifacts").exists())
            self.assertFalse((project / "opencode.json").exists())
            self.assertTrue((state / "task.json").is_file())
            agents = (state / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn(str(project), agents)
            self.assertIn(str(state), agents)

    def test_worker_denies_previous_benchmark_material(self) -> None:
        from oh2 import executor

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "project"
            state = Path(tmp) / "state"
            project.mkdir()
            state.mkdir()
            config = executor._worker_config(
                "system",
                allow_network=True,
                state_dir=state,
                project_dir=project,
            )
            rules = config["permissions"]
            denied = {(rule["action"], rule["resource"]) for rule in rules if rule["effect"] == "deny"}
            for name in ("findings.json", "artifacts", "history", ".hbench"):
                self.assertIn(("read", str(project / name)), denied)
            self.assertIn(("read", "**/findings.json"), denied)
            self.assertIn(("read", "**/hbench-ledger.jsonl"), denied)
            self.assertIn(("read", "findings.json"), denied)
            self.assertIn(("read", "artifacts/**"), denied)
            self.assertIn(("read", "history/**"), denied)
            state_allow = [
                index
                for index, rule in enumerate(rules)
                if rule["effect"] == "allow" and rule["resource"].startswith(str(state))
            ]
            self.assertTrue(state_allow)
            self.assertGreater(state_allow[-1], max(
                index for index, rule in enumerate(rules) if rule["effect"] == "deny"
            ))

    def test_adoption_repairs_an_oversized_agents_file(self) -> None:
        from oh2 import adopt

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            path = project / "AGENTS.md"
            path.write_text(
                "# User rules\n"
                + (adopt.PROJECT_START + "\nrepeat\n" + adopt.PROJECT_END + "\n") * 20_000
                + adopt.PROJECT_END * 20_000,
                encoding="utf-8",
            )
            adopt.apply_project_guidance(
                project_root=project,
                task_runs=[{"best_score": 90, "best_harness": {"systemprompt": "careful"}}],
            )
            text = path.read_text(encoding="utf-8")
            self.assertLess(len(text), 50_000)
            self.assertIn("# User rules", text)
            self.assertEqual(text.count(adopt.PROJECT_END), 1)


if __name__ == "__main__":
    unittest.main()
