from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from oh2 import dashboard
from oh2.domains import Task
from oh2.store import RunStore


class DeleteTests(unittest.TestCase):
    def test_delete_one_and_completed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RunStore(tmp)
            task = Task(id="recon", title="Recon", objective="test", focus="surface", kind="recon")
            for run_id in ("run-a", "run-b"):
                store.create(run_id=run_id, spec={"domain": "test", "k": 0}, tasks=[task], target={"raw": "lab://x"})
                doc = store.load(run_id)
                doc["status"] = "complete"
                store.save(run_id, doc)
            result = dashboard.delete_run(store, "run-a")
            self.assertEqual(result["deleted"], "run-a")
            self.assertFalse((Path(tmp) / "run-a").exists())
            self.assertTrue((Path(tmp) / "run-b").exists())
            result = dashboard.delete_completed(store)
            self.assertIn("run-b", result["deleted"])
            self.assertFalse((Path(tmp) / "run-b").exists())
            self.assertTrue((Path(tmp) / "index.html").is_file())

    def test_delete_specific_runs_and_reject_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RunStore(tmp)
            task = Task(id="recon", title="Recon", objective="test", focus="surface", kind="recon")
            for run_id in ("run-a", "run-b", "run-c"):
                store.create(run_id=run_id, spec={"domain": "test", "k": 0}, tasks=[task], target={"raw": "lab://x"})
            doc = store.load("run-a")
            doc["status"] = "complete"
            store.save("run-a", doc)
            doc = store.load("run-b")
            doc["status"] = "complete"
            store.save("run-b", doc)
            result = dashboard.delete_runs(store, ["run-a", "run-b"])
            self.assertEqual(sorted(result["deleted"]), ["run-a", "run-b"])
            self.assertTrue((Path(tmp) / "run-c").exists())
            with self.assertRaises(RuntimeError):
                dashboard.delete_runs(store, ["run-c"])

    def test_delete_all_skips_active_unless_forced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RunStore(tmp)
            task = Task(id="recon", title="Recon", objective="test", focus="surface", kind="recon")
            for run_id in ("run-a", "run-b"):
                store.create(run_id=run_id, spec={"domain": "test", "k": 0}, tasks=[task], target={"raw": "lab://x"})
            doc = store.load("run-a")
            doc["status"] = "complete"
            store.save("run-a", doc)
            result = dashboard.delete_all(store)
            self.assertEqual(result["deleted"], ["run-a"])
            self.assertTrue((Path(tmp) / "run-b").exists())
            result = dashboard.delete_all(store, force=True)
            self.assertEqual(result["deleted"], ["run-b"])

    def test_delete_rejects_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RunStore(tmp)
            with self.assertRaises(ValueError):
                dashboard.delete_run(store, "../outside")


if __name__ == "__main__":
    unittest.main()
