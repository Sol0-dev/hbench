from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from oh2 import harness_source
from oh2.domains import make_custom_task, resolve_domain


class HarnessSourceTests(unittest.TestCase):
    def test_project_harness_is_copied_and_never_modified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            workspace = Path(tmp) / "rollout"
            workspace.mkdir()
            root.mkdir()
            (root / "AGENTS.md").write_text(
                "# Project rules\n\n## ROLE\nBe careful.\n\n## GUARDRAILS\nStay in scope.\n",
                encoding="utf-8",
            )
            skill = root / ".opencode" / "skills" / "demo" / "SKILL.md"
            skill.parent.mkdir(parents=True)
            skill.write_text("# Demo skill\n", encoding="utf-8")
            plugin = root / ".opencode" / "plugin" / "demo.ts"
            plugin.parent.mkdir(parents=True)
            plugin.write_text("export default {}\n", encoding="utf-8")
            docs = root / "docs" / "rag.md"
            docs.parent.mkdir(parents=True)
            docs.write_text("Retrieval notes\n", encoding="utf-8")
            (root / "opencode.json").write_text(
                json.dumps(
                    {
                        "mcp": {"servers": {"demo": {"type": "local", "command": ["echo"]}}},
                        "plugin": ["demo.ts"],
                    }
                ),
                encoding="utf-8",
            )
            before = (root / "AGENTS.md").read_text(encoding="utf-8")

            domain = resolve_domain("Web Application and API Security Researcher")
            task = make_custom_task("find a flag", 1)
            base = harness_source.build_project_base(root, domain, task, scope="project")
            self.assertIn("Project rules", base.components["systemprompt"])
            self.assertIn("Be careful", base.components["systemprompt"])

            info = harness_source.install(workspace, root, "project")
            self.assertTrue((workspace / ".opencode" / "skills" / "demo" / "SKILL.md").is_file())
            self.assertTrue((workspace / ".opencode" / "plugin" / "demo.ts").is_file())
            self.assertTrue((workspace / "docs" / "rag.md").is_file())
            self.assertIn("demo", info.skills)
            self.assertIn("demo.ts", info.plugins)
            self.assertEqual((root / "AGENTS.md").read_text(encoding="utf-8"), before)

            (workspace / "opencode.json").write_text(
                json.dumps(
                    {
                        "$schema": "https://opencode.ai/config.json",
                        "permissions": [{"action": "*", "resource": "*", "effect": "allow"}],
                        "mcp": {"servers": {}},
                    }
                ),
                encoding="utf-8",
            )
            merged = harness_source.merge_config(workspace, root, "project")
            self.assertEqual(merged["mcp_servers"], ["demo"])
            doc = json.loads((workspace / "opencode.json").read_text(encoding="utf-8"))
            self.assertEqual(doc["mcp"]["servers"]["demo"]["command"], ["echo"])
            self.assertEqual(doc["plugin"], ["demo.ts"])

    def test_scope_none_does_not_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            workspace = Path(tmp) / "rollout"
            workspace.mkdir()
            root.mkdir()
            (root / "AGENTS.md").write_text("# Rules\n", encoding="utf-8")
            info = harness_source.install(workspace, root, "none")
            self.assertEqual(info.copied, [])
            self.assertFalse((workspace / "AGENTS.md").exists())

    def test_huge_project_agents_text_is_capped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            workspace = Path(tmp) / "rollout"
            workspace.mkdir()
            root.mkdir()
            filler = "project rule line\n" * 400_000
            (root / "AGENTS.md").write_text("# Rules\n" + filler, encoding="utf-8")
            domain = resolve_domain("Web Application and API Security Researcher")
            task = make_custom_task("find a flag", 1)

            base = harness_source.build_project_base(root, domain, task, scope="project")
            prompt = base.components["systemprompt"]
            self.assertLess(len(prompt), harness_source.MAX_AGENTS_CHARS + 20_000)
            self.assertIn("truncated", prompt)

            harness_source.install(workspace, root, "project")
            saved = (workspace / "history" / "project-agents.md").read_text(encoding="utf-8")
            self.assertLessEqual(len(saved), harness_source.MAX_AGENTS_CHARS + 200)
            self.assertIn("truncated", saved)

    def test_doctor_finds_oversized_ancestor_agents(self) -> None:
        from oh2 import cli

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            nested = home / "code" / "project"
            nested.mkdir(parents=True)
            (home / "AGENTS.md").write_text("small\n", encoding="utf-8")
            (home / "code" / "AGENTS.md").write_text("x" * 120_000, encoding="utf-8")
            found = cli._oversized_instruction_files(nested, home=home)
            self.assertEqual(found, [home / "code" / "AGENTS.md"])


if __name__ == "__main__":
    unittest.main()
