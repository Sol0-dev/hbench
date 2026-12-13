from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from oh2 import dashboard, standards
from oh2.domains import Task
from oh2.store import RunStore


class DashboardTests(unittest.TestCase):
    def test_empty_dashboard_has_monitoring_and_live_server_shell(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RunStore(tmp)
            task = Task(id="recon", title="Recon", objective="test", focus="surface", kind="recon")
            store.create(run_id="run-empty", spec={"domain": "test", "k": 0}, tasks=[task], target={"raw": "lab://x"})
            path = dashboard.render(store, "run-empty")
            html = path.read_text(encoding="utf-8")
            self.assertIn("analyst workbench", html)
            self.assertIn("Run navigator", html)
            self.assertIn("Overview", html)
            self.assertIn("Tasks", html)
            self.assertIn("Per-k", html)
            self.assertIn("Updates", html)
            self.assertIn("Read-only", html)
            self.assertIn("Score per k", html)
            self.assertIn("Live activity", html)
            self.assertIn("Download activity JSON", html)
            self.assertIn("Findings per k", html)
            self.assertIn("Score composition", html)
            self.assertIn("Evidence and coverage", html)
            self.assertIn("Run facts", html)
            self.assertIn("Task by k", html)
            self.assertIn("Flags by k", html)
            self.assertIn("Download COT JSON", html)
            self.assertIn("export?run_id=", html)
            self.assertIn("Round table", html)
            self.assertIn("Harness changes by round", html)
            self.assertIn("Workspace guidance carried forward", html)
            self.assertIn("trendChart", html)
            self.assertIn("findingsChart", html)
            self.assertIn("probeChart", html)
            self.assertIn("efficiencyChart", html)
            self.assertIn("normalizeRun", html)
            self.assertIn("refreshData", html)
            self.assertIn("LIVE_DATA", html)
            self.assertNotIn("selectAllUpdates", html)
            self.assertNotIn("submitUpdates", html)
            self.assertNotIn("\u2014", html)
            self.assertNotIn("\u2013", html)
            data = json.loads((path.parent / "dashboard.json").read_text())
            self.assertEqual(data["currentRunId"], "run-empty")
            self.assertIn("web2025", data["catalogs"])
            self.assertIn("api2023", data["catalogs"])

    def test_export_run_builds_cot_and_events(self) -> None:
        from oh2.dashboard import export_run

        with tempfile.TemporaryDirectory() as tmp:
            store = RunStore(tmp)
            run_dir = store.dir("run-export")
            run_dir.mkdir(parents=True)
            workspace = Path(tmp) / "agent-one"
            workspace.mkdir()
            (workspace / "events.jsonl").write_text(
                json.dumps({"type": "reasoning", "text": "plan"}) + "\n",
                encoding="utf-8",
            )
            doc = {
                "run": {"id": "run-export"},
                "status": "complete",
                "overall": {"flags": ["FLAG{demo}"], "flag_count": 1},
                "tasks": [
                    {
                        "task_id": "demo",
                        "title": "Demo",
                        "flags": ["FLAG{demo}"],
                        "per_k": [{"k": 1, "flags": ["FLAG{demo}"], "flag_values": ["FLAG{demo}"], "extra_flags": []}],
                        "attempts": [
                            {
                                "k": 1,
                                "candidate": "k1",
                                "score": 90,
                                "achieved": True,
                                "reasoning": ["plan"],
                                "transcript": [{"type": "tool", "name": "bash", "input": "id"}],
                                "workspace": str(workspace),
                            }
                        ],
                    }
                ],
            }
            (run_dir / "results.json").write_text(json.dumps(doc), encoding="utf-8")
            cot = export_run(store, "run-export", "cot")
            self.assertEqual(cot["tasks"][0]["attempts"][0]["reasoning"], ["plan"])
            events = export_run(store, "run-export", "events")
            self.assertEqual(events["tasks"][0]["attempts"][0]["events"][0]["text"], "plan")
            full = export_run(store, "run-export", "full")
            self.assertEqual(full["overall"]["flags"], ["FLAG{demo}"])

    def test_delete_run_removes_work_state_only_inside_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RunStore(tmp)
            task = Task(id="recon", title="Recon", objective="test", focus="surface", kind="recon")
            store.create(run_id="run-del", spec={"domain": "test", "k": 0}, tasks=[task], target={"raw": "lab://x"})
            work = Path(tmp) / "work" / "agent-test"
            work.mkdir(parents=True)
            outside = Path(tmp) / "elsewhere"
            outside.mkdir()
            doc = store.load("run-del")
            doc["status"] = "complete"
            doc["tasks"] = [
                {
                    "task_id": "recon",
                    "attempts": [
                        {"k": 0, "workspace": str(work)},
                        {"k": 1, "workspace": str(outside)},
                    ],
                }
            ]
            store.save("run-del", doc)
            dashboard.delete_run(store, "run-del")
            self.assertFalse(work.exists())
            self.assertTrue(outside.exists())
            self.assertFalse((Path(tmp) / "run-del").exists())

    def test_standard_catalogs_are_not_constant(self) -> None:
        self.assertEqual(standards.standard_for_domain("web-api").id, "web2025")
        self.assertEqual(standards.standard_for_domain("ai-security").id, "llm2025")
        self.assertEqual(standards.standard_for_domain("ai-security", "llm2026").id, "llm2026")


if __name__ == "__main__":
    unittest.main()
