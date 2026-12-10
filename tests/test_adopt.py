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
                "-k", "1", "--adopt", "both", "--no-serve", "--no-open-ended",
                "--runs-dir", str(runs),
            ],
            cwd=str(project), env=env, capture_output=True, text=True, timeout=120,
        )

    def test_adoption_writes_project_and_global_for_different_directories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "config"
            for name in ("alpha", "beta"):
                (root / name).mkdir()
            proc_a = self.run_project(root / "alpha", config, root / "runs-a", "Web Application and API Security Researcher", "authz", "lab://alpha")
            proc_b = self.run_project(root / "beta", config, root / "runs-b", "AI Security Researcher", "prompt-injection", "lab://beta")
            self.assertEqual(proc_a.returncode, 0, proc_a.stdout + proc_a.stderr)
            self.assertEqual(proc_b.returncode, 0, proc_b.stdout + proc_b.stderr)

            alpha_agents = (root / "alpha" / "AGENTS.md").read_text(encoding="utf-8")
            beta_agents = (root / "beta" / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("HARNESS2 ADOPTED HARNESS", alpha_agents)
            self.assertIn("HARNESS2 ADOPTED HARNESS", beta_agents)
            self.assertIn("Web Application and API Security Researcher", alpha_agents)
            self.assertIn("AI Security Researcher", beta_agents)

            alpha_dirs = list((root / "alpha" / ".opencode" / "harness2").glob("*/harness.json"))
            beta_dirs = list((root / "beta" / ".opencode" / "harness2").glob("*/harness.json"))
            self.assertTrue(alpha_dirs)
            self.assertTrue(beta_dirs)
            self.assertNotEqual(alpha_dirs[0].parent, beta_dirs[0].parent)

            self.assertFalse((config / "opencode" / "AGENTS.md").exists())
            global_config = json.loads((config / "opencode" / "opencode.json").read_text())
            self.assertTrue(global_config["instructions"])
            global_harness = Path(global_config["instructions"][-1]).read_text(encoding="utf-8")
            self.assertIn("AI Security Researcher", global_harness)
            self.assertTrue(list((config / "opencode" / "harness2").glob("*/harness.json")))

            doc = json.loads(next((root / "runs-a").glob("*/results.json")).read_text())
            self.assertEqual(doc["adoption"]["scope"], "both")
            self.assertTrue(doc["adoption"]["paths"])


    def test_flags_are_only_written_after_adoption(self) -> None:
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
            self.assertIn("flag{adopted_only}", (project / "AGENTS.md").read_text(encoding="utf-8"))
            flags_file = list((project / ".opencode" / "harness2").glob("*/FLAGS.md"))
            self.assertTrue(flags_file)
            self.assertIn("flag{adopted_only}", flags_file[0].read_text(encoding="utf-8"))

    def test_adoption_installs_subagents_plugins_scripts_and_mcp(self) -> None:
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
            self.assertTrue((project / ".opencode" / "agents" / "reviewer.md").is_file())
            self.assertTrue((project / ".opencode" / "plugin" / "note.ts").is_file())
            self.assertTrue((config / "opencode" / "agents" / "reviewer.md").is_file())
            self.assertTrue((config / "opencode" / "plugin" / "note.ts").is_file())
            project_config = json.loads((project / "opencode.json").read_text())
            self.assertIn("hbench_tools", project_config["mcp"]["servers"])
            global_config = json.loads((config / "opencode" / "opencode.json").read_text())
            self.assertIn("hbench_tools", global_config["mcp"]["servers"])
            self.assertTrue(global_config["instructions"])
            self.assertFalse((config / "opencode" / "AGENTS.md").exists())
            self.assertTrue(result["assets"])


if __name__ == "__main__":
    unittest.main()
