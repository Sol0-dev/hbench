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


METHOD_RE = re.compile(r"(?i)\b(?:GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\s+([^\s,;]+)")
URL_RE = re.compile(r"https?://[^\s,;)]+", re.I)
FLAG_RE = re.compile(r"(?i)\b(flag|ctf)\{([^}\s]{3,})\}")


def intent_goal(intent: str) -> str:
    """Return the quoted goal hint from a free form request, if any."""
    matches = re.findall(r"\bgoals?\s*(?::|=)?\s*[\"']([^\"']+)[\"']", intent or "", re.I)
    return matches[0].strip() if matches else ""


def finding_flags(finding: dict) -> set[str]:
    blob = " ".join(str(value) for value in finding.values())
    flags: set[str] = set()
    for prefix, inner in FLAG_RE.findall(blob):
        # Ignore documentation placeholders such as FLAG{...}.
        if not re.search(r"[A-Za-z0-9]", inner):
            continue
        flags.add(f"{prefix.upper()}{{{inner}}}")
    return flags


def endpoint_key(finding: dict) -> str:
    text = str(finding.get("endpoint") or "").strip().lower()
    if not text:
        text = str(finding.get("title") or "").strip().lower()
    paths = [match.group(1) for match in METHOD_RE.finditer(text)]
    if not paths:
        paths = URL_RE.findall(text)
    normalized: set[str] = set()
    for raw in paths:
        raw = raw.strip(".,;)]}'\"")
        raw = raw.split("?", 1)[0].split("#", 1)[0]
        raw = re.sub(r"/\d+(?=/|$)", "/{id}", raw)
        normalized.add(raw)
    if normalized:
        return " ".join(sorted(normalized))
    return re.sub(r"\W+", " ", text).strip()[:120]


def unique_findings(tasks: list[dict]) -> tuple[list[dict], list[str]]:
    """Merge duplicate discoveries across tasks.

    The same finding is often reproduced by several tasks. Merge rows that
    share an endpoint and OWASP category, or that captured the same flag.
    The merged list is what the dashboard calls discoveries.
    """
    records: list[dict] = []
    for task in tasks:
        task_flags: set[str] = set()
        task_id = str(task.get("task_id") or task.get("title") or "")
        for attempt in task.get("attempts", []):
            judge = attempt.get("judge") or {}
            k = int(attempt.get("k", 0) or 0)
            for finding in judge.get("findings") or []:
                if not isinstance(finding, dict):
                    continue
                flags = finding_flags(finding)
                task_flags.update(flags)
                records.append(
                    {
                        "task": task_id,
                        "k": k,
                        "flags": flags,
                        "owasp": str(finding.get("owasp") or "").strip().upper(),
                        "endpoint": endpoint_key(finding),
                        "finding": finding,
                    }
                )
        task["flag_count"] = len(task_flags)
        task["flags"] = sorted(task_flags)

    parent = list(range(len(records)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        a, b = find(left), find(right)
        if a != b:
            parent[b] = a

    buckets: dict[tuple[str, ...], int] = {}
    for index, record in enumerate(records):
        keys: list[tuple[str, ...]] = [("endpoint", record["owasp"], record["endpoint"])]
        keys.extend(("flag", flag) for flag in record["flags"])
        for key in keys:
            if key in buckets:
                union(index, buckets[key])
            else:
                buckets[key] = index

    groups: dict[int, list[dict]] = {}
    for index, record in enumerate(records):
        groups.setdefault(find(index), []).append(record)

    findings: list[dict] = []
    all_flags: set[str] = set()
    for members in groups.values():
        representative = min(
            members,
            key=lambda item: (
                item["k"],
                item["task"],
                str(item["finding"].get("title") or ""),
            ),
        )
        flags = set().union(*(member["flags"] for member in members))
        all_flags.update(flags)
        source = representative["finding"]
        findings.append(
            {
                "title": str(source.get("title") or source.get("finding_id") or "Untitled finding"),
                "endpoint": str(source.get("endpoint") or ""),
                "owasp": representative["owasp"],
                "category": str(source.get("category") or ""),
                "severity": str(source.get("severity") or ""),
                "flags": sorted(flags),
                "tasks": sorted({member["task"] for member in members if member["task"]}),
                "first_k": min(member["k"] for member in members),
                "duplicates": len(members),
            }
        )
    findings.sort(key=lambda item: (item["first_k"], item["owasp"], item["title"].lower()))
    return findings, sorted(all_flags)


def aggregate(tasks: list[dict]) -> dict:
    done = [t for t in tasks if t.get("status") == "complete"]
    total = len(tasks)
    achieved = sum(1 for t in done if t.get("achieved"))
    scores = [int(t.get("best_score", 0)) for t in done]
    max_k = max((len(t.get("per_k", [])) for t in tasks), default=0)
    findings, flags = unique_findings(tasks)
    first_seen: dict[int, int] = {}
    for finding in findings:
        first_seen[finding["first_k"]] = first_seen.get(finding["first_k"], 0) + 1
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
                "new": first_seen.get(k, 0),
                "refined": sum(int(r.get("refined", 0)) for r in rows),
            }
        )
    owasp: dict[str, int] = {}
    for finding in findings:
        code = finding["owasp"]
        if code:
            owasp[code] = owasp.get(code, 0) + 1
    return {
        "tasks_total": total,
        "tasks_complete": len(done),
        "tasks_achieved": achieved,
        "avg_score": round(sum(scores) / len(scores), 1) if scores else 0,
        "best_score": max(scores) if scores else 0,
        "time_s": round(sum(float(t.get("cumulative_s", 0.0)) for t in tasks), 1),
        "new_total": len(findings),
        "raw_new_total": sum(int(t.get("new_total", 0)) for t in tasks),
        "finding_count": len(findings),
        "unique_findings": len(findings),
        "findings": findings,
        "flag_count": len(flags),
        "flags": flags,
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
        doc = json.loads(path.read_text(encoding="utf-8"))
        # Recompute derived metrics so older runs get the same deduplication,
        # flag counting, and goal hint display as new runs.
        doc["overall"] = aggregate(doc.get("tasks", []))
        run = doc.get("run", {})
        if isinstance(run, dict) and not run.get("goal_hint"):
            run["goal_hint"] = intent_goal(run.get("intent", ""))
        return doc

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
            if not run.get("goal_hint"):
                run["goal_hint"] = intent_goal(run.get("intent", ""))
            run["status"] = doc.get("status", "unknown")
            run["overall"] = aggregate(doc.get("tasks", []))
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
