from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from oh2 import control, workspace_updates

REPO = Path(__file__).resolve().parents[1]
ENTRY = REPO / "hbench.py"


class CliTests(unittest.TestCase):
    def run_cli(self, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(ENTRY), *args],
            capture_output=True,
            text=True,
            cwd=str(cwd or REPO),
            timeout=120,
        )

    def test_mock_run_creates_dashboard_and_results(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = self.run_cli(
                "run",
                "--engine", "mock",
                "--no-scan",
                "--domain", "Web Application and API Security Researcher",
                "--target", "lab://test",
                "-k", "2", "--no-k-pause",
                "--task", "recon",
                "--task", "authz",
                "--open-ended",
                "--no-serve",
                "--runs-dir", tmp,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            runs = list(Path(tmp).glob("*/results.json"))
            self.assertEqual(len(runs), 1)
            doc = json.loads(runs[0].read_text())
            self.assertEqual(doc["status"], "complete")
            self.assertEqual(len(doc["tasks"]), 3)
            self.assertGreater(doc["overall"]["tasks_achieved"], 0)
            dashboard = Path(tmp) / "index.html"
            self.assertTrue(dashboard.is_file())
            html = dashboard.read_text(encoding="utf-8")
            self.assertIn("analyst workbench", html)
            self.assertIn("Harness changes by round", html)
            self.assertIn("Capability score", html)
            self.assertNotIn("\u2014", html)
            self.assertNotIn("\u2013", html)

    def test_scan_reports_ai_project(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "requirements.txt").write_text("langchain\nopenai\n", encoding="utf-8")
            (root / "agent.py").write_text("PROMPT = 'agent'\n", encoding="utf-8")
            proc = self.run_cli("scan", str(root), "--json")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            doc = json.loads(proc.stdout)
            self.assertEqual(doc["domain_id"], "ai-security")
            self.assertEqual(doc["standard_id"], "llm2025")

    def test_no_refine_is_baseline_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = self.run_cli(
                "run",
                "--engine", "mock",
                "--no-scan",
                "--domain", "AI Security Researcher",
                "--target", "lab://test",
                "--no-refine",
                "--goal", "prompt injection",
                "--no-serve",
                "--runs-dir", tmp,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            doc = json.loads(next(Path(tmp).glob("*/results.json")).read_text())
            self.assertEqual(doc["run"]["k"], 0)
            self.assertEqual(len(doc["tasks"][0]["per_k"]), 1)
            self.assertEqual(doc["run"]["refine"], "off")



    def test_k_rounds_pause_for_updates_and_resume_with_selected_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            project.mkdir()
            runs = root / "runs"
            env = dict(os.environ)
            env["HBENCH_FAST_MOCK"] = "1"
            proc = subprocess.Popen(
                [
                    sys.executable, str(ENTRY), "run", "--engine", "mock", "--no-scan",
                    "--domain", "Web Application and API Security Researcher",
                    "--target", "lab://pause", "--one", "--task", "recon",
                    "-k", "2", "--probes", "1", "--k-pause", "--no-serve", "--no-open-ended",
                    "--project", str(project), "--adopt", "project",
                    "--runs-dir", str(runs),
                ],
                cwd=str(project), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            run_dir = None
            try:
                for _ in range(200):
                    found = list(runs.glob("*/results.json"))
                    if found:
                        run_dir = found[0].parent
                        doc = json.loads(found[0].read_text())
                        if doc.get("status") == "paused":
                            break
                    time.sleep(0.1)
                self.assertIsNotNone(run_dir, "run did not pause after k1")
                doc = json.loads((run_dir / "results.json").read_text())
                self.assertEqual(doc.get("status"), "paused")
                workspace_updates.apply(
                    project,
                    [
                        {
                            "id": "u-test",
                            "title": "Compare roles",
                            "summary": "Compare roles before claiming access control.",
                            "details": "Use two identities.",
                            "task": "recon",
                            "k": 1,
                            "edit": "Round 1 targeted fix: compare roles",
                        }
                    ],
                )
                control.write(run_dir, "resume")
                stdout, stderr = proc.communicate(timeout=30)
                self.assertEqual(proc.returncode, 0, stdout + stderr)
            finally:
                if proc.poll() is None:
                    proc.kill()
            doc = json.loads((run_dir / "results.json").read_text())
            task = doc["tasks"][0]
            self.assertEqual([row["k"] for row in task["per_k"]], [0, 1, 2])
            k2_edits = [
                edit
                for attempt in task.get("attempts", [])
                if attempt.get("k") == 2
                for edit in attempt.get("harness_edits", [])
            ]
            self.assertTrue(any("Compare roles before claiming access control." in edit for edit in k2_edits))

    def test_updates_pause_once_per_k_after_every_task_round(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            project.mkdir()
            runs = root / "runs"
            env = dict(os.environ)
            env["HBENCH_FAST_MOCK"] = "1"
            proc = subprocess.Popen(
                [
                    sys.executable, str(ENTRY), "run", "--engine", "mock", "--no-scan",
                    "--domain", "Web Application and API Security Researcher",
                    "--target", "lab://stage", "--task", "recon", "--task", "authz",
                    "-k", "2", "--probes", "1", "--k-pause", "--no-serve", "--no-open-ended",
                    "--project", str(project), "--adopt", "project",
                    "--runs-dir", str(runs),
                ],
                cwd=str(project), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            run_dir = None
            try:
                for _ in range(300):
                    found = list(runs.glob("*/results.json"))
                    if found:
                        doc = json.loads(found[0].read_text())
                        if doc.get("status") == "paused":
                            run_dir = found[0].parent
                            break
                    time.sleep(0.1)
                self.assertIsNotNone(run_dir, "run did not pause after the k1 stage")
                doc = json.loads((run_dir / "results.json").read_text())
                self.assertEqual(doc.get("status"), "paused")
                by_id = {task["task_id"]: task for task in doc["tasks"]}
                self.assertEqual([row["k"] for row in by_id["recon"]["per_k"]], [0, 1])
                self.assertEqual([row["k"] for row in by_id["authz"]["per_k"]], [0, 1])

                workspace_updates.apply(
                    project,
                    [
                        {
                            "id": "u-stage",
                            "title": "Compare roles",
                            "summary": "Compare roles before claiming access control.",
                            "details": "Use two identities.",
                            "task": "authz",
                            "k": 1,
                            "edit": "Round 1 targeted fix: compare roles",
                        }
                    ],
                )
                control.write(run_dir, "resume")
                for _ in range(400):
                    doc = json.loads((run_dir / "results.json").read_text())
                    if doc.get("status") == "complete":
                        break
                    time.sleep(0.1)
                self.assertEqual(doc.get("status"), "complete", "run did not finish after one pause per k")
            finally:
                if proc.poll() is None:
                    proc.kill()
            doc = json.loads((run_dir / "results.json").read_text())
            by_id = {task["task_id"]: task for task in doc["tasks"]}
            for task_id in ("recon", "authz"):
                self.assertEqual([row["k"] for row in by_id[task_id]["per_k"]], [0, 1, 2])
                k2_edits = [
                    edit
                    for attempt in by_id[task_id].get("attempts", [])
                    if attempt.get("k") == 2
                    for edit in attempt.get("harness_edits", [])
                ]
                self.assertTrue(
                    any("Compare roles before claiming access control." in edit for edit in k2_edits),
                    task_id + " did not load the selected update for k2",
                )

    def test_default_runs_one_prompted_task_and_no_open_ended(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = self.run_cli(
                "run", "--engine", "mock", "--no-scan", "--no-serve",
                "--domain", "AI Security Researcher", "--target", "lab://test",
                "-k", "0", "--runs-dir", tmp,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            doc = json.loads(next(Path(tmp).glob("*/results.json")).read_text())
            self.assertEqual(len(doc["tasks"]), 1)
            self.assertFalse(any(task["task_id"] == "open-ended" for task in doc["tasks"]))


    def test_k0_is_baseline_only_with_no_k1_round(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = self.run_cli(
                "run", "--engine", "mock", "--no-scan", "--no-serve",
                "--domain", "Web Application and API Security Researcher",
                "--target", "lab://k0", "--one", "--task", "recon",
                "-k", "0", "--runs-dir", tmp,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            doc = json.loads(next(Path(tmp).glob("*/results.json")).read_text())
            task = doc["tasks"][0]
            self.assertEqual([row["k"] for row in task["per_k"]], [0])
            self.assertEqual([attempt["k"] for attempt in task["attempts"]], [0])
            self.assertEqual(doc["run"]["requested"]["tasks"], 1)
            self.assertEqual(doc["run"]["requested"]["flags"], 1)
            self.assertEqual(doc["run"]["max_minutes"], 0)
            self.assertEqual(doc["run"]["refine"], "off")
            self.assertIn("probes per round: 1", proc.stdout)

    def test_task_continues_through_prompted_k_rounds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = self.run_cli(
                "run", "--engine", "mock", "--no-scan", "--no-serve",
                "--domain", "Web Application and API Security Researcher",
                "--target", "lab://stop", "--one", "--task", "recon",
                "-k", "3", "--no-k-pause", "--runs-dir", tmp,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("harness rounds complete", proc.stdout)
            doc = json.loads(next(Path(tmp).glob("*/results.json")).read_text())
            task = doc["tasks"][0]
            self.assertTrue(task["achieved"])
            self.assertEqual(doc["run"]["max_minutes"], 0)
            self.assertEqual([row["k"] for row in task["per_k"]], [0, 1, 2, 3])
            self.assertNotIn("skipped 1 extra probe", " ".join(task.get("notes") or []))
            self.assertEqual(len(task["per_k"][-1]["probe_scores"]), 3)
            self.assertIn("confirmed", task["per_k"][-1])
            self.assertIsNotNone(task["per_k"][-1].get("confirm_score"))
            self.assertNotIn("requested task count reached", proc.stdout)


    def test_prompted_task_count_creates_description_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = self.run_cli(
                "run", "--engine", "mock", "--no-scan", "--no-serve", "--dry-run",
                "--domain", "Web Application and API Security Researcher",
                "--target", "lab://flags", "--task-count", "5",
                "--runs-dir", tmp,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            doc = json.loads(next(Path(tmp).glob("*/results.json")).read_text())
            tasks = doc["tasks"]
            self.assertEqual(len(tasks), 5)
            self.assertTrue(all(task["kind"] == "generic" for task in tasks))
            self.assertTrue(all(task.get("description") for task in tasks))
            self.assertEqual(len({task["task_id"] for task in tasks}), 5)

    def test_description_and_goals_cannot_be_combined(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = self.run_cli(
                "run", "--engine", "mock", "--no-scan", "--no-serve", "--dry-run",
                "--domain", "Web Application and API Security Researcher",
                "--target", "lab://flags",
                "--intent", 'description: "map the surface" goals "test authz"',
                "--runs-dir", tmp,
            )
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("use either description or goals", proc.stderr)
            self.assertFalse(list(Path(tmp).glob("*/results.json")))

    def test_description_alone_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = self.run_cli(
                "run", "--engine", "mock", "--no-scan", "--no-serve", "--dry-run",
                "--domain", "Web Application and API Security Researcher",
                "--target", "lab://flags",
                "--intent", 'description: "map the surface"',
                "--runs-dir", tmp,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_all_selection_uses_description_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = self.run_cli(
                "run", "--engine", "mock", "--no-scan", "--no-serve",
                "--domain", "AI Security Researcher", "--target", "lab://test",
                "--all", "-k", "0", "--runs-dir", tmp,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            doc = json.loads(next(Path(tmp).glob("*/results.json")).read_text())
            self.assertEqual(len(doc["tasks"]), 1)
            self.assertEqual(doc["tasks"][0]["kind"], "generic")
            self.assertEqual(doc["run"]["selection"], "all")
            self.assertEqual(doc["run"]["goals"], [doc["tasks"][0]["task_id"]])
            self.assertEqual(doc["run"]["goal_count"], len(doc["tasks"]))

    def test_one_selection_and_specific_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = self.run_cli(
                "run", "--engine", "mock", "--no-scan", "--no-serve",
                "--domain", "Web Application and API Security Researcher",
                "--target", "lab://test", "--task", "authz", "--one", "-k", "0",
                "--runs-dir", tmp,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            doc = json.loads(next(Path(tmp).glob("*/results.json")).read_text())
            self.assertEqual(len(doc["tasks"]), 1)
            self.assertEqual(doc["tasks"][0]["task_id"], "authz")
            self.assertEqual(doc["run"]["goals"], ["authz"])
            self.assertEqual(doc["run"]["goal_count"], 1)

    def test_running_lists_run_id_and_pid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            from oh2.domains import Task
            from oh2.store import RunStore
            store = RunStore(tmp)
            task = Task(id="recon", title="Recon", objective="test", kind="recon")
            store.create(run_id="run-running", spec={"domain": "test", "k": 0, "pid": 12345}, tasks=[task], target={"raw": "lab://x"})
            doc = store.load("run-running")
            doc["status"] = "running"
            doc["live"] = {"task_id": "recon", "k": 0, "candidate": "base", "score": 10, "status": "running"}
            store.save("run-running", doc)
            proc = self.run_cli("running", "--runs-dir", tmp)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("run-running", proc.stdout)
            self.assertIn("12345", proc.stdout)
            self.assertIn("recon", proc.stdout)
            proc = self.run_cli("list", "--running", "--runs-dir", tmp)
            self.assertIn("run-running", proc.stdout)

    def test_list_after_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.run_cli("demo", "--no-serve", "--runs-dir", tmp)
            proc = self.run_cli("list", "--runs-dir", tmp)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("complete", proc.stdout)


if __name__ == "__main__":
    unittest.main()
