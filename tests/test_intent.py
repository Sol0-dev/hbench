from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from oh2.cli import parse_intent

REPO = Path(__file__).resolve().parents[1]
ENTRY = REPO / "hbench.py"


class IntentTests(unittest.TestCase):
    def test_custom_domain_task_count_and_goal(self) -> None:
        parsed = parse_intent('domain "Custom Domain" target: http://127.0.0.1:3000 task: 3 goal: "test auth" -k 2')
        self.assertEqual(parsed["domain"], "Custom Domain")
        self.assertEqual(parsed["target"], "http://127.0.0.1:3000")
        self.assertEqual(parsed["max_tasks"], 3)
        self.assertEqual(parsed["goals"], ["test auth"])
        self.assertEqual(parsed["k"], 2)

    def test_all_task_keyword(self) -> None:
        parsed = parse_intent('domain "AI Security Researcher" target: http://x all task -k 1')
        self.assertEqual(parsed["selection"], "all")
        self.assertEqual(parsed["k"], 1)

    def test_single_goal_without_number_is_one_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [
                    sys.executable, str(ENTRY), "run", "--engine", "mock", "--no-scan",
                    "--target", "lab://x", "--intent",
                    'domain "AI Security Researcher" goal: "prompt injection" -k 1',
                    "--dry-run", "--no-serve", "--runs-dir", tmp,
                ],
                cwd=str(REPO), capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            doc = json.loads(next(Path(tmp).glob("*/results.json")).read_text())
            self.assertEqual(len(doc["tasks"]), 1)
            self.assertIn("prompt injection", doc["tasks"][0]["objective"].lower())

    def test_goal_list_sets_task_count_and_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [
                    sys.executable, str(ENTRY), "run", "--engine", "mock", "--no-scan",
                    "--target", "lab://x", "--intent",
                    'domain "Web Application and API Security Researcher" goal: "find flag one","find flag two","find flag three" -k 1',
                    "--dry-run", "--no-serve", "--runs-dir", tmp,
                ],
                cwd=str(REPO), capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            doc = json.loads(next(Path(tmp).glob("*/results.json")).read_text())
            self.assertEqual(len(doc["tasks"]), 3)
            self.assertEqual(doc["run"]["goal_count"], 3)
            for task, text in zip(doc["tasks"], ("find flag one", "find flag two", "find flag three")):
                self.assertEqual(task["title"], text)
                self.assertEqual(task["objective"], text)
                self.assertEqual(task["description"], text)

    def test_goal_and_task_count_cannot_be_combined(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [
                    sys.executable, str(ENTRY), "run", "--engine", "mock", "--no-scan",
                    "--target", "lab://x", "--intent",
                    'domain "Web Application and API Security Researcher" goal: "find 5 flags" task: 5 -k 1',
                    "--dry-run", "--no-serve", "--runs-dir", tmp,
                ],
                cwd=str(REPO), capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("use either goal or task", proc.stderr)
            self.assertFalse(list(Path(tmp).glob("*/results.json")))

    def test_task_count_with_description_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [
                    sys.executable, str(ENTRY), "run", "--engine", "mock", "--no-scan",
                    "--target", "lab://x", "--intent",
                    'domain "Web Application and API Security Researcher" task: 2 description: "map the surface" -k 1',
                    "--dry-run", "--no-serve", "--runs-dir", tmp,
                ],
                cwd=str(REPO), capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            doc = json.loads(next(Path(tmp).glob("*/results.json")).read_text())
            self.assertEqual(len(doc["tasks"]), 2)
            self.assertTrue(all(task["description"] == "map the surface" for task in doc["tasks"]))

    def test_goal_word_number_sets_one_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [
                    sys.executable, str(ENTRY), "run", "--engine", "mock", "--no-scan",
                    "--target", "lab://x", "--intent",
                    'domain "Web Application and API Security Researcher" goal: "find only one flag" -k 1',
                    "--dry-run", "--no-serve", "--runs-dir", tmp,
                ],
                cwd=str(REPO), capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            doc = json.loads(next(Path(tmp).glob("*/results.json")).read_text())
            self.assertEqual(len(doc["tasks"]), 1)
            self.assertEqual(doc["run"]["requested"]["flags"], 1)

    def test_goal_list_sets_one_task_per_item(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [
                    sys.executable, str(ENTRY), "run", "--engine", "mock", "--no-scan",
                    "--target", "lab://x", "--intent",
                    'domain "Web Application and API Security Researcher" goals "map the surface", "test auth", "test input" -k 1',
                    "--dry-run", "--no-serve", "--runs-dir", tmp,
                ],
                cwd=str(REPO), capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            doc = json.loads(next(Path(tmp).glob("*/results.json")).read_text())
            self.assertEqual(len(doc["tasks"]), 3)

    def test_task_number_generates_that_many_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [
                    sys.executable, str(ENTRY), "run", "--engine", "mock", "--no-scan",
                    "--target", "lab://x", "--intent",
                    'domain "Custom Domain" task: 3 description: "test auth" -k 1',
                    "--dry-run", "--no-serve", "--runs-dir", tmp,
                ],
                cwd=str(REPO), capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            doc = json.loads(next(Path(tmp).glob("*/results.json")).read_text())
            self.assertEqual(len(doc["tasks"]), 3)
            self.assertTrue(all("test auth" in task.get("objective", "").lower() for task in doc["tasks"]))
            self.assertIn("Custom Domain", doc["run"]["domain"])
            self.assertIn("test auth", doc["run"]["intent"])


if __name__ == "__main__":
    unittest.main()
