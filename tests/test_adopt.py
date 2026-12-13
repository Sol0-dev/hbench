from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ENTRY = REPO / "hbench.py"


class AdoptTests(unittest.TestCase):
    def run_project(self, project: Path, config: Path, runs: Path, domain: str, task: str, target: str) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["XDG_CONFIG_HOME"] = str(config)
        return subprocess.run(
            [
                sys.executable, str(ENTRY), "run", "--engine", "mock", "--no-scan",
                "--domain", domain, "--target", target, "--one", "--task", task,
                "-k", "1", "--adopt", "project", "--no-serve", "--no-open-ended",
                "--project", str(project), "--runs-dir", str(runs),
            ],
            cwd=str(project), env=env, capture_output=True, text=True, timeout=120,
        )

    def test_project_adoption_is_local_sanitized_and_preserves_user_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "config"
            for name in ("alpha", "beta"):
                (root / name).mkdir()
                (root / name / "AGENTS.md").write_text("# User notes\n\nKeep this line.\n", encoding="utf-8")
            proc_a = self.run_project(root / "alpha", config, root / "runs-a", "Web Application and API Security Researcher", "authz", "lab://alpha")
            proc_b = self.run_project(root / "beta", config, root / "runs-b", "AI Security Researcher", "prompt-injection", "lab://beta")
            self.assertEqual(proc_a.returncode, 0, proc_a.stdout + proc_a.stderr)
            self.assertEqual(proc_b.returncode, 0, proc_b.stdout + proc_b.stderr)

            for name in ("alpha", "beta"):
                agents = (root / name / "AGENTS.md").read_text(encoding="utf-8")
                self.assertIn("Keep this line.", agents)
                self.assertIn("project:start agent-guidance", agents)
                self.assertIn("PROJECT GUIDANCE", agents)
                for word in (
                    "HARNESS2", "hbench", "benchmark", "Web Application and API Security Researcher",
                    "AI Security Researcher", "OWASP", "Round ", "score", "flag{",
                ):
                    self.assertNotIn(word, agents)
                self.assertFalse((root / name / ".opencode" / "harness2").exists())

            self.assertFalse((config / "opencode" / "AGENTS.md").exists())
            self.assertFalse((config / "opencode" / "opencode.json").exists())
            self.assertFalse((config / "opencode" / "harness2").exists())

            doc = json.loads(next((root / "runs-a").glob("*/results.json")).read_text())
            self.assertEqual(doc["adoption"]["scope"], "project")
            self.assertTrue(doc["adoption"]["paths"])


    def test_no_adopt_does_not_touch_the_project(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            project.mkdir()
            proc = subprocess.run(
                [
                    sys.executable, str(ENTRY), "run", "--engine", "mock", "--no-scan",
                    "--domain", "Web Application and API Security Researcher",
                    "--target", "lab://none", "--one", "--task", "authz",
                    "-k", "0", "--adopt", "none", "--no-serve", "--no-open-ended",
                    "--project", str(project), "--runs-dir", str(root / "runs"),
                ],
                cwd=str(project), capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertFalse((project / "AGENTS.md").exists())
            self.assertFalse((project / ".opencode").exists())

    def test_flags_stay_out_of_the_project_workspace(self) -> None:
        from oh2 import adopt, standards
        from oh2.domains import resolve_domain

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            project.mkdir()
            domain = resolve_domain("CTF and Offensive Security Researcher")
            task_runs = [
                {
                    "task_id": "flag",
                    "title": "Flag",
                    "best_score": 90,
                    "best_harness": {"systemprompt": "test"},
                    "best_assets": {},
                    "harness_history": [{"edits": ["capture the flag step"]}],
                    "attempts": [
                        {"k": 2, "candidate": "composed", "judge": {"flag": "flag{adopted_only}"}},
                    ],
                }
            ]
            result = adopt.apply(
                run_id="run-flags",
                domain=domain,
                standard=standards.WEB_2025,
                task_runs=task_runs,
                scope="project",
                project_root=project,
                config_home=root / "config",
                flags="all",
            )
            self.assertEqual(result["flags"][0]["flag"], "flag{adopted_only}")
            agents = (project / "AGENTS.md").read_text(encoding="utf-8")
            self.assertNotIn("flag{adopted_only}", agents)
            self.assertFalse((project / ".opencode" / "harness2").exists())

    def test_project_adoption_installs_generic_opencode_guidance_only(self) -> None:
        from oh2 import adopt, standards
        from oh2.domains import resolve_domain

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            config = root / "config"
            project.mkdir()
            domain = resolve_domain("Web Application and API Security Researcher")
            task_runs = [
                {
                    "best_score": 90,
                    "best_harness": {"systemprompt": "test", "memory": "- lesson"},
                    "best_assets": {
                        "sub_agents/reviewer/AGENT.md": "Review the evidence.",
                        "scripts/check.py": "print('ok')\n",
                        "plugin/note.ts": "export default {}\n",
                        "mcp/tools.py": "print('mcp')\n",
                    },
                    "harness_history": [{"edits": ["lesson"]}],
                }
            ]
            result = adopt.apply(
                run_id="run-assets",
                domain=domain,
                standard=standards.WEB_2025,
                task_runs=task_runs,
                scope="both",
                project_root=project,
                config_home=config,
            )
            self.assertTrue((project / ".opencode" / "agents" / "evidence-reviewer.md").is_file())
            self.assertTrue((project / ".opencode" / "agents" / "reviewer.md").is_file())
            self.assertTrue((project / ".opencode" / "skills" / "security-evidence" / "SKILL.md").is_file())
            self.assertTrue((project / ".opencode" / "plugin" / "note.ts").is_file())
            self.assertTrue((project / "scripts" / "check.py").is_file())
            self.assertFalse((project / "mcp" / "tools.py").exists())
            self.assertFalse((project / ".opencode" / "harness2").exists())
            self.assertFalse((project / "opencode.json").exists())
            self.assertFalse((config / "opencode" / "agents").exists())
            self.assertFalse((config / "opencode" / "opencode.json").exists())
            self.assertEqual(result["scope"], "project")
            self.assertIn("global adoption is disabled", result["note"])
            agents = (project / "AGENTS.md").read_text(encoding="utf-8")
            for heading in (
                "## ROLE, SCOPE, AND WORKING STYLE",
                "## GUARDRAILS",
                "## WORKING MEMORY",
                "## TOOL GUIDANCE",
                "## SUBAGENTS",
                "## SKILLS AND METHOD",
                "## SCRIPTS",
                "## PLUGINS",
                "## STRATEGY",
            ):
                self.assertIn(heading, agents)
            self.assertIn("project:start agent-guidance", (project / "scripts" / "check.py").read_text(encoding="utf-8"))
            self.assertIn("project:start agent-guidance", (project / ".opencode" / "plugin" / "note.ts").read_text(encoding="utf-8"))


    def test_adoption_removes_websearch_even_without_mcp(self) -> None:
        from oh2 import adopt

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            (project / "opencode.json").write_text(
                json.dumps(
                    {
                        "permissions": [
                            {"action": "shell", "resource": "git status *", "effect": "allow"}
                        ]
                    }
                ),
                encoding="utf-8",
            )
            adopt.apply_project_guidance(
                project_root=project,
                task_runs=[{"best_score": 90, "best_harness": {"systemprompt": "careful"}, "best_assets": {}}],
            )
            config = project / ".opencode" / "opencode.jsonc"
            self.assertTrue(config.is_file())
            text = config.read_text(encoding="utf-8")
            self.assertIn('"action": "websearch"', text)
            self.assertIn('"effect": "deny"', text)
            self.assertIn("git status *", text)
            self.assertIn("managed by hbench agent adoption", text)

    def test_adoption_writes_mcp_config_and_tool(self) -> None:
        from oh2 import adopt, standards
        from oh2.domains import resolve_domain

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "project"
            project.mkdir()
            task_runs = [
                {
                    "best_score": 80,
                    "best_harness": {"systemprompt": "careful"},
                    "best_assets": {
                        "mcp/demo.json": json.dumps({"type": "local", "command": ["echo"]}),
                        "tool/scan.ts": "export default {}\n",
                    },
                }
            ]
            result = adopt.apply(
                run_id="run-mcp",
                domain=resolve_domain("API Security Research"),
                standard=standards.WEB_2025,
                task_runs=task_runs,
                scope="project",
                project_root=project,
                config_home=root / "config",
            )
            config = project / ".opencode" / "opencode.jsonc"
            self.assertTrue(config.is_file())
            self.assertIn("managed by hbench agent adoption", config.read_text(encoding="utf-8"))
            self.assertIn("demo", config.read_text(encoding="utf-8"))
            self.assertTrue((project / ".opencode" / "tool" / "scan.ts").is_file())
            self.assertIn(str(config), result["paths"])
            self.assertGreaterEqual(len(result["paths"]), 5)
            self.assertTrue(result["assets"])

            config.write_text('{"mcp":{"servers":{"user":{}}}}\n', encoding="utf-8")
            adopt.apply_project_guidance(project_root=project, task_runs=task_runs)
            self.assertEqual(config.read_text(encoding="utf-8"), '{"mcp":{"servers":{"user":{}}}}\n')

    def test_adoption_writes_generic_script_and_keeps_user_assets(self) -> None:
        from oh2 import adopt

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            user_script = project / "scripts" / "check_findings.py"
            user_script.parent.mkdir(parents=True)
            user_script.write_text("print('user owned')\n", encoding="utf-8")
            user_plugin = project / ".opencode" / "plugin" / "note.ts"
            user_plugin.parent.mkdir(parents=True)
            user_plugin.write_text("export const user = true;\n", encoding="utf-8")
            adopt.apply_project_guidance(
                project_root=project,
                task_runs=[
                    {
                        "best_score": 90,
                        "best_harness": {"systemprompt": "careful"},
                        "best_assets": {
                            "scripts/check_findings.py": "print('adopted')\n",
                            "plugin/note.ts": "export default {}\n",
                        },
                    }
                ],
            )
            self.assertEqual(user_script.read_text(encoding="utf-8"), "print('user owned')\n")
            self.assertEqual(user_plugin.read_text(encoding="utf-8"), "export const user = true;\n")
            self.assertFalse((project / ".opencode" / "agent-harness" / "harness.json").read_text(encoding="utf-8").find("score") >= 0)

    def test_adoption_layout_covers_every_component(self) -> None:
        from oh2 import adopt

        expected = {
            "systemprompt", "guardrails", "memory", "tool_guidance",
            "subagents", "skills", "scripts", "plugins", "strategy",
        }
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            result = adopt.apply_project_guidance(
                project_root=project,
                task_runs=[
                    {
                        "best_score": 90,
                        "best_harness": {"systemprompt": "careful"},
                        "best_assets": {
                            "sub_agents/reviewer/AGENT.md": "---\nmode: subagent\n---\nReview.\n",
                            "skills/route-audit/SKILL.md": "---\nname: route-audit\n---\nAudit.\n",
                            "scripts/check.py": "print('ok')\n",
                            "plugin/guard.ts": "export default {}\n",
                            "mcp/demo.json": '{"type":"local","command":["echo"]}',
                        },
                    }
                ],
            )
            layout = result["layout"]
            self.assertEqual(set(layout), expected)
            self.assertTrue(any(".opencode/agents/" in item for item in layout["subagents"]))
            self.assertTrue(any(".opencode/skills/" in item for item in layout["skills"]))
            self.assertTrue(any(item.endswith("scripts/check.py") for item in layout["scripts"]))
            self.assertTrue(any(".opencode/plugin/" in item for item in layout["plugins"]))
            self.assertTrue(any(".opencode/opencode.jsonc" in item for item in layout["tool_guidance"]))
            for name in expected:
                self.assertTrue(layout[name], name)

    def test_adoption_writes_generic_script_when_assets_are_empty(self) -> None:
        from oh2 import adopt

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            adopt.apply_project_guidance(
                project_root=project,
                task_runs=[{"best_score": 90, "best_harness": {"systemprompt": "careful"}, "best_assets": {}}],
            )
            script = project / "scripts" / "check_findings.py"
            self.assertTrue(script.is_file())
            self.assertIn("project:start agent-guidance", script.read_text(encoding="utf-8"))

    def test_project_lessons_persist_without_benchmark_metadata(self) -> None:
        from oh2 import adopt

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            task_runs = [
                {
                    "best_score": 91,
                    "best_harness": {
                        "systemprompt": "careful security researcher",
                        "memory": (
                            "- Round 2 targeted fix: Compare anonymous and authenticated requests.\n"
                            "- Target lab://secret and flag{hidden} must not appear.\n"
                            "- Authorization: Bearer REDACT_ME and MESH_TOKEN=REDACT_ME."
                        ),
                        "subagents": "- evidence reviewer",
                        "skills": "- map the surface first",
                        "scripts": "- check findings before reporting",
                        "plugins": "",
                    },
                    "harness_history": [{"edits": ["Round 2 targeted fix: keep raw evidence"]}],
                }
            ]
            adopt.apply_project_guidance(project_root=project, task_runs=task_runs)
            lessons = (project / ".opencode" / "agent-harness" / "lessons.md").read_text(encoding="utf-8")
            self.assertIn("Compare anonymous and authenticated requests.", lessons)
            self.assertIn("keep raw evidence", lessons)
            self.assertNotIn("lab://secret", lessons)
            self.assertNotIn("flag{hidden}", lessons)
            self.assertNotIn("Round 2", lessons)
            self.assertNotIn("REDACT_ME", lessons)
            self.assertNotIn("REDACT_ME", lessons)
            loaded = adopt.load_project_lessons(project)
            self.assertIn("Compare anonymous and authenticated requests.", loaded)
            harness = json.loads((project / ".opencode" / "agent-harness" / "harness.json").read_text())
            self.assertEqual(harness["managed"], "agent-harness")
            self.assertNotIn("score", harness)
            self.assertNotIn("run_id", harness)
            self.assertNotIn("domain", harness)
            self.assertIn("subagents", harness["components"])

    def test_existing_unmanaged_opencode_file_is_not_overwritten(self) -> None:
        from oh2 import adopt
        from oh2.domains import resolve_domain

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            target = project / ".opencode" / "agents" / "evidence-reviewer.md"
            target.parent.mkdir(parents=True)
            target.write_text("user owned\n", encoding="utf-8")
            adopt.apply_project_guidance(
                project_root=project,
                task_runs=[{"best_score": 90, "best_harness": {"systemprompt": "test"}}],
            )
            self.assertEqual(target.read_text(encoding="utf-8"), "user owned\n")

    def test_project_guidance_is_idempotent(self) -> None:
        from oh2 import adopt

        task_runs = [
            {"best_score": 90, "best_harness": {"systemprompt": "careful researcher"}},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            path = project / "AGENTS.md"
            path.write_text("# User rules\n\nKeep this text.\n", encoding="utf-8")
            adopt.apply_project_guidance(project_root=project, task_runs=task_runs)
            first = path.read_text(encoding="utf-8")
            for _ in range(5):
                adopt.apply_project_guidance(project_root=project, task_runs=task_runs)
            last = path.read_text(encoding="utf-8")
            self.assertEqual(first, last)
            self.assertEqual(last.count(adopt.PROJECT_START), 1)
            self.assertEqual(last.count(adopt.PROJECT_END), 1)
            self.assertIn("Keep this text.", last)

    def test_project_guidance_repairs_stray_markers(self) -> None:
        from oh2 import adopt

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            path = project / "AGENTS.md"
            body = (
                "# User rules\n\n"
                + (adopt.PROJECT_START + "\nold block\n" + adopt.PROJECT_END + "\n") * 50
                + adopt.PROJECT_END * 50
                + adopt.PROJECT_START
                + "\nunterminated block\n" * 10
            )
            path.write_text(body, encoding="utf-8")
            adopt.apply_project_guidance(
                project_root=project,
                task_runs=[{"best_score": 90, "best_harness": {"systemprompt": "careful"}}],
            )
            text = path.read_text(encoding="utf-8")
            self.assertIn("# User rules", text)
            self.assertNotIn("unterminated block", text)
            self.assertEqual(text.count(adopt.PROJECT_START), 1)
            self.assertEqual(text.count(adopt.PROJECT_END), 1)
            self.assertLess(len(text), 2_000)


if __name__ == "__main__":
    unittest.main()
