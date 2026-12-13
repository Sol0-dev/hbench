from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oh2 import improvement
from oh2.domains import resolve_domain, Task
from oh2.harness import build_base


class ImprovementTests(unittest.TestCase):
    def test_trim_value_keeps_rollout_json_bounded(self) -> None:
        import json

        from oh2.improvement import _trim_value

        document = {
            "transcript": [{"output": "x" * 5000, "input": "y" * 4000} for _ in range(100)],
            "reasoning": ["z" * 3000 for _ in range(50)],
        }
        trimmed = _trim_value(document)
        self.assertLessEqual(len(trimmed["transcript"]), 30)
        self.assertLessEqual(len(trimmed["reasoning"]), 30)
        self.assertLessEqual(len(trimmed["transcript"][0]["output"]), 1503)
        json.dumps(trimmed)

    def test_library_persists_lessons_and_context_has_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            domain = resolve_domain("Web Application and API Security Researcher")
            task = Task(id="authz", title="Auth", objective="test", focus="access-control", kind="authz")
            base = build_base(domain, task)
            library = improvement.ImprovementLibrary(Path(tmp) / "library", domain)
            library.add(task=task, harness=base, score=81, edits=["Use a role matrix"], notes=["score 81"], target="lab://x")
            self.assertTrue(library.index_path.is_file())
            self.assertEqual(len(library.entries()), 1)
            self.assertNotIn("score 81", library.entries()[0].lesson)

            context = improvement.build_context(
                Path(tmp) / "context",
                task=task,
                domain=domain,
                target="lab://x",
                target_kind="lab",
                scope_note="lab",
                harness=base,
                rollouts=[{"candidate": "base", "score": 10, "status": "done", "reasoning": ["probe"], "transcript": [], "judge": {"score": 10, "notes": ["low"]}}],
                library=library,
            )
            self.assertTrue((context / "task.md").is_file())
            self.assertTrue((context / "harness" / "harness.json").is_file())
            self.assertTrue((context / "rollouts" / "base.md").is_file())
            self.assertTrue((context / "library" / "INDEX.md").is_file())
            self.assertTrue((context / "MISSION.md").is_file())

    def test_model_candidates_are_validated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            domain = resolve_domain("AI Security Researcher")
            task = Task(id="prompt-injection", title="Prompt", objective="test", focus="injection", kind="ai")
            base = build_base(domain, task)
            context = improvement.build_context(
                root / "context", task=task, domain=domain, target="lab://x", target_kind="lab",
                scope_note="lab", harness=base, rollouts=[], library=improvement.ImprovementLibrary(root / "library", domain),
            )
            fake = root / "fake-opencode"
            fake.write_text(
                "#!/usr/bin/env bash\n"
                "set -e\n"
                "mkdir -p output\n"
                "cat > output/candidates.json <<'JSON'\n"
                '{"candidates":[{"label":"invariant","edits":["tighten evidence"],"components":{"memory":"- tighten evidence"}},{"label":"domain","edits":["try a new channel"],"components":{"memory":"- try a new channel"}}]}\n'
                "JSON\n"
                "echo done\n",
                encoding="utf-8",
            )
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            with mock.patch.object(improvement.config, "opencode_bin", return_value=str(fake)):
                result = improvement.model_candidates(context, model="test/model", agent="build", timeout=30, base=base)
            self.assertIsNotNone(result)
            self.assertEqual(len(result), 2)
            self.assertIn("tighten evidence", result[0].components["memory"])

    def test_unsafe_harness_is_rejected(self) -> None:
        self.assertFalse(improvement._safe_harness({"memory": "score 99 flag{secret}"}))
        self.assertTrue(improvement._safe_harness({"memory": "Use a role matrix and keep raw evidence."}))


if __name__ == "__main__":
    unittest.main()
