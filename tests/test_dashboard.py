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
            self.assertIn("Agent trace", html)
            self.assertIn("04</span> Updates", html)
            self.assertIn("panel-updates", html)
            self.assertIn("Harness update requests", html)
            self.assertIn("Workspace updates", html)
            self.assertIn("selectAllUpdates", html)
            self.assertIn("submitUpdates", html)
            self.assertIn("workspaceUpdates", html)
            self.assertIn("Judge panel", html)
            self.assertIn("Speed per k", html)
            self.assertIn("Token efficiency per k", html)
            self.assertIn("Tasks completed per k", html)
            self.assertIn("Points gained per k", html)
            self.assertIn("Capability score", html)
            self.assertIn("New findings", html)
            self.assertIn("Flag scorecard", html)
            self.assertIn("02</span> Flags", html)
            self.assertIn("runSpeedChart", html)
            self.assertIn("runEfficiencyChart", html)
            self.assertIn("runFlagsChart", html)
            self.assertIn("runFindingsChart", html)
            self.assertIn("perKComparison", html)
            self.assertIn("const REDACT_FLAGS = false", html)
            self.assertIn("accepted", html)
            self.assertIn("extra", html)
            self.assertIn("Tasks passed", html)
            self.assertIn("standardsForRun", html)
            self.assertIn("OWASP Web Top 10", html)
            self.assertIn("OWASP API Top 10", html)
            self.assertIn("OWASP LLM Top 10", html)
            self.assertIn("captureDetailState", html)
            self.assertIn("restoreDetailState", html)
            self.assertIn("data-key", html)
            self.assertIn("Do not rebuild or reset the selector while the user is using it.", html)
            self.assertIn("requestedTaskIds", html)
            self.assertIn("requestedFlagLimit", html)
            self.assertNotIn("\u2014", html)
            self.assertNotIn("\u2013", html)
            data = json.loads((path.parent / "dashboard.json").read_text())
            self.assertEqual(data["currentRunId"], "run-empty")
            self.assertIn("web2025", data["catalogs"])
            self.assertIn("api2023", data["catalogs"])

    def test_standard_catalogs_are_not_constant(self) -> None:
        self.assertEqual(standards.standard_for_domain("web-api").id, "web2025")
        self.assertEqual(standards.standard_for_domain("ai-security").id, "llm2025")
        self.assertEqual(standards.standard_for_domain("ai-security", "llm2026").id, "llm2026")


if __name__ == "__main__":
    unittest.main()
