"""Run storage and aggregate metrics."""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .domains import Task


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def slug(text: str, limit: int = 28) -> str:
    value = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return (value[:limit].strip("-") or "run")


def new_run_id(domain: str, target: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{slug(domain, 18)}-{slug(target, 16)}"


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def task_placeholder(task: Task) -> dict:
    return {
        "task_id": task.id,
        "title": task.title,
        "objective": task.objective,
        "min_score": task.min_score,
        "attempts": [],
        "per_k": [],
        "best_score": 0,
        "achieved": False,
        "best_k": 0,
        "time_to_achieve_s": None,
        "cumulative_s": 0.0,
        "finding_ids": [],
        "new_total": 0,
        "owasp": {},
        "harness_history": [],
        "status": "pending",
        "notes": [],
    }


def aggregate(tasks: list[dict]) -> dict:
    done = [t for t in tasks if t.get("status") == "complete"]
    total = len(tasks)
    achieved = sum(1 for t in done if t.get("achieved"))
    scores = [int(t.get("best_score", 0)) for t in done]
    max_k = max((len(t.get("per_k", [])) for t in tasks), default=0)
    per_k = []
    for k in range(max_k):
        rows = [t["per_k"][k] for t in tasks if len(t.get("per_k", [])) > k]
        if not rows:
            continue
        per_k.append(
            {
                "k": k,
                "score": round(sum(int(r.get("score", 0)) for r in rows) / len(rows), 1),
                "achieved": sum(1 for r in rows if r.get("achieved")),
                "total": len(rows),
                "time_s": round(sum(float(r.get("time_s", 0.0)) for r in rows), 1),
                "improved": sum(int(r.get("improved", 0)) for r in rows),
                "new": sum(int(r.get("new", 0)) for r in rows),
                "refined": sum(int(r.get("refined", 0)) for r in rows),
            }
        )
    owasp: dict[str, int] = {}
    for task in tasks:
        for code, count in (task.get("owasp") or {}).items():
            owasp[code] = owasp.get(code, 0) + int(count)
    return {
        "tasks_total": total,
        "tasks_complete": len(done),
        "tasks_achieved": achieved,
        "avg_score": round(sum(scores) / len(scores), 1) if scores else 0,
        "best_score": max(scores) if scores else 0,
        "time_s": round(sum(float(t.get("cumulative_s", 0.0)) for t in tasks), 1),
        "new_total": sum(int(t.get("new_total", 0)) for t in tasks),
        "refined_total": sum(int(r.get("refined", 0)) for r in per_k),
        "improved_total": sum(int(r.get("improved", 0)) for r in per_k),
        "owasp": dict(sorted(owasp.items())),
        "per_k": per_k,
    }


class RunStore:
    def __init__(self, root: str | Path | None = None):
        self.root = Path(root).expanduser() if root else config.runs_dir()
        self.root.mkdir(parents=True, exist_ok=True)

    def dir(self, run_id: str) -> Path:
        return self.root / run_id

    def create(
        self,
        *,
        run_id: str,
        spec: dict,
        tasks: list[Task],
        target: dict,
    ) -> dict:
        run_dir = self.dir(run_id)
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "tasks").mkdir(exist_ok=True)
        spec = dict(spec)
        spec["id"] = run_id
        spec["created_at"] = now_iso()
        doc = {
            "schema": config.SCHEMA,
            "version": config.VERSION,
            "run": spec,
            "target": target,
            "status": "preparing",
            "created_at": spec["created_at"],
            "updated_at": spec["created_at"],
            "finished_at": "",
            "tasks": [task_placeholder(task) for task in tasks],
            "overall": aggregate([task_placeholder(task) for task in tasks]),
            "events": [],
            "live": {},
        }
        atomic_write(run_dir / "run.json", json.dumps({**doc, "run": spec, "target": target}, indent=2) + "\n")
        self.save(run_id, doc)
        return doc

    def load(self, run_id: str) -> dict:
        path = self.dir(run_id) / "results.json"
        if not path.is_file():
            raise FileNotFoundError(f"no run results at {path}")
        return json.loads(path.read_text(encoding="utf-8"))

    def save(self, run_id: str, doc: dict) -> None:
        doc = dict(doc)
        doc["updated_at"] = now_iso()
        doc["overall"] = aggregate(doc.get("tasks", []))
        atomic_write(self.dir(run_id) / "results.json", json.dumps(doc, indent=2) + "\n")

    def list(self) -> list[dict]:
        runs = []
        for result in sorted(self.root.glob("*/results.json")):
            try:
                doc = json.loads(result.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            run = doc.get("run", {})
            run["status"] = doc.get("status", "unknown")
            run["overall"] = doc.get("overall", {})
            run["created_at"] = doc.get("created_at", "")
            run["finished_at"] = doc.get("finished_at", "")
            run["target"] = doc.get("target", {})
            run["live"] = doc.get("live", {})
            runs.append(run)
        return sorted(runs, key=lambda r: r.get("created_at", ""), reverse=True)

    def upsert_task(self, run_id: str, task_run: dict) -> dict:
        doc = self.load(run_id)
        found = False
        for index, item in enumerate(doc["tasks"]):
            if item["task_id"] == task_run["task_id"]:
                doc["tasks"][index] = task_run
                found = True
                break
        if not found:
            doc["tasks"].append(task_run)
        self.save(run_id, doc)
        return doc

    def event(self, run_id: str, event: dict) -> None:
        event = {"at": now_iso(), **event}
        path = self.dir(run_id) / "events.jsonl"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event) + "\n")
        try:
            doc = self.load(run_id)
        except FileNotFoundError:
            return
        doc.setdefault("events", []).append(event)
        doc["events"] = doc["events"][-300:]
        self.save(run_id, doc)
