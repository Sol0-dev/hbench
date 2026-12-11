from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from oh2 import control, dashboard
from oh2.domains import Task
from oh2.store import RunStore


class ControlTests(unittest.TestCase):
    def test_control_file_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            control.write(root, "pause")
            self.assertEqual(control.read(root)["action"], "pause")
            control.write(root, "resume")
            self.assertEqual(control.read(root)["action"], "resume")
            control.clear(root)
            self.assertEqual(control.read(root), {})

    def test_stop_all_runs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RunStore(tmp)
            task = Task(id="recon", title="Recon", objective="test", focus="surface", kind="recon")
            store.create(run_id="run-a", spec={"domain": "test", "k": 0, "pid": 0}, tasks=[task], target={"raw": "lab://x"})
            doc = store.load("run-a")
            doc["status"] = "running"
            store.save("run-a", doc)
            result = dashboard.stop_all_runs(store)
            self.assertEqual(result["stopped"], ["run-a"])
            self.assertEqual(store.load("run-a")["status"], "stopped")

    def test_web_control_actions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RunStore(tmp)
            task = Task(id="recon", title="Recon", objective="test", focus="surface", kind="recon")
            store.create(run_id="run-a", spec={"domain": "test", "k": 0, "pid": 0}, tasks=[task], target={"raw": "lab://x"})
            doc = store.load("run-a")
            doc["status"] = "running"
            store.save("run-a", doc)
            result = dashboard.control_run(store, "run-a", "pause")
            self.assertEqual(result["status"], "pausing")
            self.assertEqual(control.read(Path(tmp) / "run-a")["action"], "pause")
            result = dashboard.control_run(store, "run-a", "resume")
            self.assertEqual(result["status"], "resuming")
            result = dashboard.control_run(store, "run-a", "stop")
            self.assertEqual(result["status"], "stopping")
            result = dashboard.control_run(store, "run-a", "complete")
            self.assertEqual(result["status"], "complete")
            self.assertEqual(control.read(Path(tmp) / "run-a")["action"], "complete")
            with self.assertRaises(ValueError):
                dashboard.control_run(store, "run-a", "invalid")


if __name__ == "__main__":
    unittest.main()
