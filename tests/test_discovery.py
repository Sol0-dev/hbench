from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from oh2.discovery import scan_project


class DiscoveryTests(unittest.TestCase):
    def test_web_project_changes_domain_standard_and_goals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "requirements.txt").write_text("fastapi\nuvicorn\n", encoding="utf-8")
            (root / "openapi.yaml").write_text(
                "openapi: 3.0.0\npaths:\n  /api/orders/{id}:\n    get: {}\n  /api/login:\n    post: {}\n",
                encoding="utf-8",
            )
            (root / "docker-compose.yml").write_text(
                "services:\n  api:\n    build: .\n  db:\n    image: postgres\n",
                encoding="utf-8",
            )
            (root / "main.py").write_text(
                'from fastapi import FastAPI\napp = FastAPI()\n@app.get("/api/orders/{id}")\ndef order(id): return {}\n',
                encoding="utf-8",
            )
            profile = scan_project(root)
            self.assertEqual(profile.domain_id, "web-api")
            self.assertEqual(profile.standard_id, "web2025")
            self.assertIn("FastAPI", profile.frameworks)
            self.assertTrue(any("/api/orders" in goal for goal in profile.suggested_goals))
            self.assertEqual(profile.compose_file, "docker-compose.yml")
            self.assertGreater(profile.files_scanned, 0)

    def test_ai_project_changes_judge_basis(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "requirements.txt").write_text("langchain\nopenai\n", encoding="utf-8")
            (root / "agent.py").write_text(
                'from langchain.agents import AgentExecutor\nPROMPT = "agent with file tools"\n',
                encoding="utf-8",
            )
            profile = scan_project(root)
            self.assertEqual(profile.domain_id, "ai-security")
            self.assertEqual(profile.standard_id, "llm2025")
            self.assertTrue(any("prompt injection" in goal.lower() for goal in profile.suggested_goals))

    def test_frontend_project_is_not_web_security(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "package.json").write_text(
                '{"dependencies":{"react":"18","react-dom":"18","vite":"5"}}',
                encoding="utf-8",
            )
            (root / "src" / "components").mkdir(parents=True)
            (root / "src" / "App.tsx").write_text("export default function App(){return <div/>}\n", encoding="utf-8")
            (root / "src" / "components" / "Button.tsx").write_text("export const Button=()=> <button/>\n", encoding="utf-8")
            (root / "index.css").write_text("body{margin:0}\n", encoding="utf-8")
            profile = scan_project(root)
            self.assertEqual(profile.domain_id, "frontend")
            self.assertEqual(profile.standard_id, "general")
            self.assertTrue(any("component" in goal for goal in profile.suggested_goals))

    def test_finance_and_legal_projects_get_general_judge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ledger.csv").write_text("date,amount\n2026-01-01,10\n", encoding="utf-8")
            (root / "budget.md").write_text("# Budget\n", encoding="utf-8")
            (root / "invoices").mkdir()
            (root / "invoices" / "a.txt").write_text("invoice\n", encoding="utf-8")
            profile = scan_project(root)
            self.assertEqual(profile.domain_id, "finance")
            self.assertEqual(profile.standard_id, "general")
            self.assertTrue(any("reconcile" in goal for goal in profile.suggested_goals))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "contract.md").write_text("# Contract\nClause 1.\n", encoding="utf-8")
            (root / "policy.md").write_text("# Policy\n", encoding="utf-8")
            profile = scan_project(root)
            self.assertEqual(profile.domain_id, "legal")
            self.assertEqual(profile.standard_id, "general")

    def test_ctf_project_uses_flag_goals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "flag.txt").write_text("flag{test}\n", encoding="utf-8")
            (root / "challenge.yml").write_text("name: test\n", encoding="utf-8")
            profile = scan_project(root)
            self.assertEqual(profile.domain_id, "ctf")
            self.assertTrue(any("flag" in goal.lower() for goal in profile.suggested_goals))


if __name__ == "__main__":
    unittest.main()
