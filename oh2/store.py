"""Run storage and aggregate metrics."""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

from . import config
from .domains import Task


RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def valid_run_id(run_id: str) -> bool:
    value = str(run_id or "")
    return bool(RUN_ID_RE.fullmatch(value)) and value not in (".", "..")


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


METHOD_TARGET_RE = re.compile(
    r"(?i)\b(?:GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\s+([^\s,;]+)|(https?://[^\s,;)]+)|(/[^\s,;)]+)"
)
UUID_RE = re.compile(
    r"(?i)[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)
TITLE_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "could", "for",
    "from", "has", "have", "in", "into", "is", "it", "its", "of", "on", "or",
    "that", "the", "their", "this", "to", "via", "with", "allows", "lets",
    "user", "users", "any", "one", "other", "endpoint", "api", "discovered",
    "found", "leaks", "leak", "exposes", "expose", "returned", "returns",
}


def _normalize_path(value: str) -> str:
    raw = str(value or "").strip().strip(".,;)]}'\"")
    if not raw:
        return ""
    if "://" in raw:
        parsed = urlparse(raw)
        raw = parsed.path or "/"
        raw = f"{raw}?{parsed.query}" if parsed.query else raw
    raw = raw.split("#", 1)[0]
    path, _, query = raw.partition("?")
    params = sorted({name for name, _ in parse_qsl(query, keep_blank_values=True)})
    path = path if path.startswith("/") else "/" + path
    path = re.sub(r"/{2,}", "/", path)
    path = UUID_RE.sub("{id}", path)
    path = re.sub(r"/\d+(?=/|$)", "/{id}", path)
    path = path.rstrip("/") or "/"
    return path + (("?" + "&".join(params)) if params else "")


def endpoint_key(finding: dict) -> str:
    text = str(finding.get("endpoint") or "").strip().lower()
    if not text:
        text = str(finding.get("title") or "").strip().lower()
    normalized: set[str] = set()
    for match in METHOD_TARGET_RE.finditer(text):
        target = match.group(1) or match.group(2) or match.group(3) or ""
        key = _normalize_path(target)
        if key:
            normalized.add(key)
    if normalized:
        return " ".join(sorted(normalized))
    return re.sub(r"\W+", " ", text).strip()[:120]


def title_signature(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", (title or "").lower())
    return {word for word in words if len(word) > 2 and word not in TITLE_STOPWORDS}


def signatures_match(left: set[str], right: set[str]) -> bool:
    if not left or not right:
        return True
    return len(left & right) >= 2 or left <= right or right <= left


def unique_findings(tasks: list[dict]) -> tuple[list[dict], list[dict], list[str]]:
    """Merge duplicate discoveries across tasks.

    Merge by shared flag, or by endpoint plus a compatible title signature.
    Endpoint keys keep query parameter names and normalize method, host, and
    numeric object IDs. This avoids merging distinct parameterized or object
    findings while still collapsing the same discovery found by several tasks.

    Returns evidence backed findings, all findings, and captured flags.
    """
    records: list[dict] = []
    judge_flags: set[str] = set()
    for task in tasks:
        task_flags: set[str] = set()
        task_id = str(task.get("task_id") or task.get("title") or "")
        for attempt in task.get("attempts", []):
            judge = attempt.get("judge") or {}
            k = int(attempt.get("k", 0) or 0)
            if isinstance(judge.get("flag"), str) and judge["flag"].strip():
                captured = finding_flags({"flag": judge["flag"]})
                task_flags.update(captured)
                judge_flags.update(captured)
            for finding in judge.get("findings") or []:
                if not isinstance(finding, dict):
                    continue
                flags = finding_flags(finding)
                title = str(finding.get("title") or finding.get("finding_id") or "")
                evidence_ok = bool(finding.get("_evidence_ok", True)) and bool(
                    finding.get("_mapped", True)
                )
                if evidence_ok:
                    task_flags.update(flags)
                records.append(
                    {
                        "task": task_id,
                        "k": k,
                        "flags": flags,
                        "owasp": str(finding.get("owasp") or "").strip().upper(),
                        "endpoint": endpoint_key(finding),
                        "signature": title_signature(title),
                        "evidence_ok": evidence_ok,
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
        for flag in record["flags"]:
            key = ("flag", flag)
            if key in buckets:
                union(index, buckets[key])
            else:
                buckets[key] = index

    by_endpoint: dict[tuple[str, str], list[int]] = {}
    for index, record in enumerate(records):
        by_endpoint.setdefault((record["owasp"], record["endpoint"]), []).append(index)
    for indexes in by_endpoint.values():
        for left_pos, left in enumerate(indexes):
            for right in indexes[left_pos + 1:]:
                if signatures_match(records[left]["signature"], records[right]["signature"]):
                    union(left, right)

    groups: dict[int, list[dict]] = {}
    for index, record in enumerate(records):
        groups.setdefault(find(index), []).append(record)

    all_findings: list[dict] = []
    evidence_findings: list[dict] = []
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
        evidence_ok = any(member["evidence_ok"] for member in members)
        if evidence_ok:
            all_flags.update(flags)
        source = representative["finding"]
        row = {
            "title": str(source.get("title") or source.get("finding_id") or "Untitled finding"),
            "endpoint": str(source.get("endpoint") or ""),
            "owasp": representative["owasp"],
            "category": str(source.get("category") or ""),
            "severity": str(source.get("severity") or ""),
            "flags": sorted(flags),
            "tasks": sorted({member["task"] for member in members if member["task"]}),
            "first_k": min(member["k"] for member in members),
            "duplicates": len(members),
            "evidence_backed": evidence_ok,
        }
        all_findings.append(row)
        if evidence_ok:
            evidence_findings.append(row)
    all_flags.update(judge_flags)
    all_findings.sort(key=lambda item: (item["first_k"], item["owasp"], item["title"].lower()))
    evidence_findings.sort(key=lambda item: (item["first_k"], item["owasp"], item["title"].lower()))
    return evidence_findings, all_findings, sorted(all_flags)


def aggregate(tasks: list[dict]) -> dict:
    done = [t for t in tasks if t.get("status") == "complete"]
    total = len(tasks)
    achieved = sum(1 for t in done if t.get("achieved"))
    scores = [int(t.get("best_score", 0)) for t in done]
    max_k = max((len(t.get("per_k", [])) for t in tasks), default=0)
    findings, raw_findings, flags = unique_findings(tasks)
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
        "raw_new_total": len(raw_findings),
        "raw_task_total": sum(int(t.get("new_total", 0)) for t in tasks),
        "finding_count": len(findings),
        "raw_finding_count": len(raw_findings),
        "unique_findings": len(findings),
        "findings": findings,
        "raw_findings": raw_findings,
        "flag_count": len(flags),
        "flags": flags,
        "refined_total": sum(int(r.get("refined", 0)) for r in per_k),
        "improved_total": sum(int(r.get("improved", 0)) for r in per_k),
        "owasp": dict(sorted(owasp.items())),
        "per_k": per_k,
    }


class RunStore:
    def __init__(self, root: str | Path | None = None, *, create: bool = True):
        self.root = Path(root).expanduser() if root else config.runs_dir()
        if create:
            self.root.mkdir(parents=True, exist_ok=True)

    def dir(self, run_id: str) -> Path:
        if not valid_run_id(run_id):
            raise ValueError(f"invalid run id: {run_id!r}")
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
