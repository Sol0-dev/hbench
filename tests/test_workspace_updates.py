from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from oh2 import dashboard, workspace_updates
from oh2.domains import Task
from oh2.store import RunStore


class WorkspaceUpdateTests(unittest.TestCase):
    def test_apply_and_remove_selected_updates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            updates = [
                {
                    "id": "u-1",
                    "title": "Keep raw evidence",
                    "summary": "Save the request and response before writing a finding.",
                    "details": "This makes the finding reproducible.",
                    "task": "authz",
                    "k": 1,
                    "edit": "Round 1 targeted fix: keep raw evidence",
                },
                {
                    "id": "u-2",
                    "title": "Use a role matrix",
                    "summary": "Compare anonymous, user A, user B, and admin.",
                    "details": "Record each denied and allowed response.",
                    "task": "authz",
                    "k": 2,
                    "edit": "Round 2 exploration: use a role matrix",
                },
            ]
            result = workspace_updates.apply(root, updates)
            self.assertEqual(len(result["updates"]), 2)
            stored = json.loads((root / ".opencode" / "agent-harness" / "selected-updates.json").read_text())
            self.assertEqual(len(stored["updates"]), 2)
            agents = (root / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("SELECTED WORKSPACE UPDATES", agents)
            self.assertIn("Keep raw evidence", agents)
            self.assertIn("Use a role matrix", agents)
            self.assertNotIn("Round 1", agents)

            result = workspace_updates.remove(root, "u-1")
            self.assertEqual([item["id"] for item in result["updates"]], ["u-2"])
            agents = (root / "AGENTS.md").read_text(encoding="utf-8")
            self.assertNotIn("Keep raw evidence", agents)
            self.assertIn("Use a role matrix", agents)
            removed = json.loads((root / ".opencode" / "agent-harness" / "removed-updates.json").read_text())
            self.assertEqual(removed["removed"][0]["id"], "u-1")


    def test_dashboard_api_applies_and_removes_updates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            project.mkdir()
            store = RunStore(root / "runs")
            task = Task(id="recon", title="Recon", objective="test", focus="surface", kind="recon")
            store.create(
                run_id="run-1",
                spec={"domain": "test", "k": 0, "project": str(project)},
                tasks=[task],
                target={"raw": "lab://x"},
            )
            result = dashboard.workspace_update(
                store,
                {
                    "run_id": "run-1",
                    "action": "select",
                    "updates": [
                        {
                            "id": "u-1",
                            "title": "Save raw evidence",
                            "summary": "Keep the request and response.",
                            "details": "Makes the finding reproducible.",
                            "task": "recon",
                            "k": 1,
                            "edit": "Round 1 targeted fix: save raw evidence",
                        }
                    ],
                },
            )
            self.assertEqual(len(result["workspace_updates"]["updates"]), 1)
            self.assertIn("Save raw evidence", (project / "AGENTS.md").read_text(encoding="utf-8"))
            payload = json.loads((root / "runs" / "dashboard.json").read_text(encoding="utf-8"))
            run = next(item for item in payload["runs"] if item["id"] == "run-1")
            self.assertEqual(len(run["workspace_updates"]["updates"]), 1)
            result = dashboard.workspace_update(
                store,
                {"run_id": "run-1", "action": "remove", "update_id": "u-1"},
            )
            self.assertEqual(result["workspace_updates"]["updates"], [])
            self.assertNotIn("Save raw evidence", (project / "AGENTS.md").read_text(encoding="utf-8"))

    def test_submitted_updates_merge_and_cannot_duplicate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = {
                "id": "u-keep",
                "title": "Keep evidence",
                "summary": "Keep raw evidence.",
                "task": "recon",
                "k": 1,
                "edit": "Keep raw evidence.",
            }
            workspace_updates.apply(root, [first])
            workspace_updates.apply(root, [first])
            doc = workspace_updates.load(root)
            self.assertEqual([item["id"] for item in doc["updates"]], ["u-keep"])

            second = {
                "id": "u-new",
                "title": "Compare roles",
                "summary": "Compare two roles.",
                "task": "authz",
                "k": 2,
                "edit": "Compare two roles.",
            }
            workspace_updates.apply(root, [second])
            doc = workspace_updates.load(root)
            self.assertEqual([item["id"] for item in doc["updates"]], ["u-keep", "u-new"])
            agents = (root / "AGENTS.md").read_text(encoding="utf-8")
            self.assertEqual(agents.count("Keep raw evidence."), 1)
            self.assertEqual(agents.count("Compare two roles."), 1)

    def test_existing_agents_text_is_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "AGENTS.md").write_text("# User notes\n\nKeep this line.\n", encoding="utf-8")
            workspace_updates.apply(root, [])
            agents = (root / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("Keep this line.", agents)
            self.assertIn("project:start selected-updates", agents)


if __name__ == "__main__":
    unittest.main()
