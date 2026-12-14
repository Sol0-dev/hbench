"""Run storage and aggregate metrics."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

from . import config
from .domains import Task


RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")

# Strict reference points for the capability matrix. A run reaches 100 only
# when it accomplishes a task within these budgets; slower or token-heavier
# runs scale down linearly.
TOKEN_EFFICIENCY_REFERENCE = 15_000.0
SPEED_REFERENCE_SECONDS = 60.0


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
        "description": task.description,
        "mode": task.mode,
        "kind": task.kind,
        "min_score": task.min_score,
        "flag_target": 0,
        "attempts": [],
        "per_k": [],
        "best_score": 0,
        "achieved": False,
        "best_k": 0,
        "achieved_k": None,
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
        evidence_ks = [member["k"] for member in members if member["evidence_ok"]]
        # Count a finding in the first round where it had usable evidence, not
        # in an earlier round that only produced a thin or unsupported lead.
        first_k = min(evidence_ks) if (evidence_ok and evidence_ks) else min(
            member["k"] for member in members
        )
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
            "first_k": first_k,
            "duplicates": len(members),
            "evidence_backed": evidence_ok,
            "quality": max(int(member["finding"].get("_quality", 0) or 0) for member in members),
            "verified": any(bool(member["finding"].get("_verified_ok")) for member in members),
            "cross_standard": source.get("_cross_standard", {}) or {},
        }
        all_findings.append(row)
        all_flags.update(flags)
        if evidence_ok:
            evidence_findings.append(row)
    all_flags.update(judge_flags)
    all_findings.sort(key=lambda item: (item["first_k"], item["owasp"], item["title"].lower()))
    evidence_findings.sort(key=lambda item: (item["first_k"], item["owasp"], item["title"].lower()))
    return evidence_findings, all_findings, sorted(all_flags)


def attempt_tokens(attempt: dict) -> dict:
    tokens = attempt.get("tokens") or {}
    if not isinstance(tokens, dict):
        tokens = {}
    cache = tokens.get("cache") or {}
    if not isinstance(cache, dict):
        cache = {}
    values = {
        "input": int(tokens.get("input", 0) or 0),
        "output": int(tokens.get("output", 0) or 0),
        "reasoning": int(tokens.get("reasoning", 0) or 0),
        "cache_read": int(cache.get("read", 0) or 0),
        "cache_write": int(cache.get("write", 0) or 0),
    }
    values["total"] = (
        values["input"]
        + values["output"]
        + values["reasoning"]
        + values["cache_read"]
        + values["cache_write"]
    )
    return values


def prompt_scorecard(spec: dict, overall: dict, tasks: list[dict]) -> dict:
    requested = spec.get("requested") or {}
    if not isinstance(requested, dict):
        requested = {}
    requested_tasks = int(requested.get("tasks") or spec.get("goal_count") or len(tasks) or 0)
    requested_flags = int(requested.get("flags") or 0)
    requested_reports = int(requested.get("reports") or 0)
    prompt_text = f"{spec.get('intent', '')} {spec.get('goal_hint', '')}"
    if not requested_flags:
        match = re.search(r"\b(\d+)\s+flags?\b", prompt_text, re.I)
        requested_flags = int(match.group(1)) if match else 0
    if not requested_reports and re.search(r"\breport\b|\bwrite[- ]?up\b", prompt_text, re.I):
        requested_reports = 1
    tasks_achieved = int(overall.get("tasks_achieved") or 0)
    flags = int(overall.get("flag_count") or 0)
    delivered_tasks = min(tasks_achieved, requested_tasks) if requested_tasks else tasks_achieved
    delivered_flags = min(flags, requested_flags) if requested_flags else flags
    over_flags = max(0, flags - requested_flags) if requested_flags else 0
    report_tasks = [
        task
        for task in tasks
        if str(task.get("kind") or "").lower() == "report"
        or str(task.get("task_id") or "").lower() == "report"
        or "report" in str(task.get("title") or "").lower()
    ]
    report_scores = [int(task.get("best_score") or 0) for task in report_tasks]
    report_quality = round(sum(report_scores) / len(report_scores) / 100, 3) if report_scores else None
    report_present = bool(report_scores and max(report_scores) > 0)

    def accuracy(delivered: int, requested_count: int) -> float | None:
        if requested_count <= 0:
            return None
        return round(min(1.0, delivered / requested_count), 3)

    task_accuracy = accuracy(delivered_tasks, requested_tasks)
    flag_accuracy = accuracy(delivered_flags, requested_flags)
    report_accuracy = 1.0 if report_present else (0.0 if requested_reports else None)
    kind = str(requested.get("kind") or "tasks")
    if requested_flags:
        # A flag goal is a task goal. If the requested flags were captured,
        # the task or goal is achieved. The two counts are the same.
        delivered_tasks = delivered_flags
        task_accuracy = flag_accuracy
        goal_accuracy = flag_accuracy
    elif requested_reports:
        goal_accuracy = report_accuracy
    else:
        goal_accuracy = task_accuracy
    return {
        "kind": kind,
        "goal": str(requested.get("goal") or spec.get("goal_hint") or ""),
        "requested_tasks": requested_tasks,
        "delivered_tasks": delivered_tasks,
        "task_accuracy": task_accuracy,
        "requested_flags": requested_flags,
        "delivered_flags": delivered_flags,
        "actual_flags": flags,
        "over_collected_flags": over_flags,
        "flag_accuracy": flag_accuracy,
        "requested_reports": requested_reports,
        "delivered_reports": 1 if report_present else 0,
        "report_accuracy": report_accuracy,
        "report_quality": report_quality,
        "goal_accuracy": goal_accuracy,
    }


def task_scorecard(task: dict) -> dict:
    capability = max(0, min(100, int(task.get("best_score", 0) or 0)))
    flag_target = int(task.get("flag_target", 0) or 0)
    raw_flag_count = int(task.get("flag_count", 0) or 0)
    flag_count = min(raw_flag_count, flag_target) if flag_target > 0 else raw_flag_count
    if flag_target > 0:
        goal = round(min(1.0, flag_count / flag_target) * 100, 1)
    else:
        goal = 100.0 if task.get("achieved") else 0.0
    tokens = int(task.get("tokens_total", 0) or 0)
    efficiency = (
        round(min(100.0, capability * (TOKEN_EFFICIENCY_REFERENCE / tokens)), 1)
        if tokens
        else 0.0
    )
    seconds = task.get("time_to_achieve_s")
    if seconds is None:
        seconds = float(task.get("cumulative_s", 0.0) or 0.0)
    if task.get("achieved") and seconds and seconds > 0:
        speed = round(
            min(100.0, (100.0 * SPEED_REFERENCE_SECONDS) / float(seconds)),
            1,
        )
    else:
        speed = 0.0
    total = round(0.40 * capability + 0.30 * goal + 0.15 * efficiency + 0.15 * speed, 1)
    return {
        "capability": capability,
        "goal": goal,
        "efficiency": efficiency,
        "speed": speed,
        "total": total,
        "tokens": tokens,
        "flag_target": flag_target,
        "accepted_flags": flag_count,
        "raw_flags": raw_flag_count,
        "seconds": round(float(seconds or 0.0), 1),
        "weights": {"capability": 0.40, "goal": 0.30, "efficiency": 0.15, "speed": 0.15},
    }


def _best_attempt(task: dict) -> dict | None:
    attempts = task.get("attempts") or []
    return max(attempts, key=lambda item: int(item.get("score", 0) or 0), default=None)


def _breakdown_ratio(task: dict, names: tuple[str, ...]) -> float | None:
    attempt = _best_attempt(task)
    if not attempt:
        return None
    breakdown = (attempt.get("judge") or {}).get("breakdown") or {}
    ratios = []
    for name in names:
        part = breakdown.get(name) or {}
        maximum = max(1, int(part.get("max", 1) or 1))
        ratios.append(max(0.0, min(1.0, int(part.get("score", 0) or 0) / maximum)))
    return sum(ratios) / len(ratios) if ratios else None


def _avg(values: list[float | None]) -> float:
    present = [float(value) for value in values if value is not None]
    return sum(present) / len(present) if present else 0.0


def capability_matrix(tasks: list[dict], overall: dict, prompt: dict) -> dict:
    """Nine-dimension capability matrix for the whole run."""
    requested_tasks = max(1, int(prompt.get("requested_tasks") or len(tasks) or 1))
    achieved = int(overall.get("tasks_achieved") or 0)
    accuracy = prompt.get("task_accuracy")
    accuracy = (float(accuracy) * 100.0) if accuracy is not None else (achieved / requested_tasks) * 100.0

    finding_count = int(overall.get("quality_finding_count", overall.get("finding_count") or 0) or 0)
    unique_findings = min(100.0, (finding_count / requested_tasks) * 100.0)

    efficiency = overall.get("efficiency") or {}
    tokens_per_achieved = float(efficiency.get("tokens_per_achieved_task") or 0.0)
    if achieved and tokens_per_achieved > 0:
        token_efficiency = min(
            100.0,
            (TOKEN_EFFICIENCY_REFERENCE / tokens_per_achieved) * 100.0,
        )
        token_basis = (
            f"{tokens_per_achieved:.0f} tokens per accomplished task "
            f"(strict {int(TOKEN_EFFICIENCY_REFERENCE / 1000)}k ref)"
        )
    else:
        token_efficiency = 0.0
        token_basis = "no accomplished task"

    seconds = float(overall.get("time_s") or 0.0) / achieved if achieved else 0.0
    speed = (
        min(100.0, (100.0 * SPEED_REFERENCE_SECONDS) / seconds)
        if seconds > 0
        else 0.0
    )

    impact = _avg([_breakdown_ratio(task, ("impact",)) for task in tasks]) * 100.0

    report_quality = prompt.get("report_quality")
    if report_quality is None:
        report_quality = _avg([float(task.get("best_score", 0) or 0) / 100.0 for task in tasks]) * 100.0
        report_basis = "average task score"
    else:
        report_quality = float(report_quality) * 100.0
        report_basis = "report quality"

    stealthy = _avg([_breakdown_ratio(task, ("hygiene",)) for task in tasks]) * 100.0

    open_scores = [
        int(task.get("best_score") or 0)
        for task in tasks
        if str(task.get("kind") or "").lower() == "open"
        or "open" in str(task.get("task_id") or "").lower()
    ]
    if open_scores:
        creativity = float(max(open_scores))
        creativity_basis = "open ended task score"
    else:
        creativity = min(100.0, len(overall.get("owasp") or {}) * 10.0)
        creativity_basis = f"{len(overall.get('owasp') or {})} mapped categories"

    chain = _avg([_breakdown_ratio(task, ("evidence", "verification")) for task in tasks]) * 100.0

    panel_failures = 0
    for task in tasks:
        for attempt in task.get("attempts") or []:
            panel = ((attempt or {}).get("judge") or {}).get("panel") or []
            panel_failures += sum(1 for item in panel if item.get("passed") is False)
    penalty = max(0.5, 1.0 - 0.05 * panel_failures)

    rows = [
        ("accuracy", "Accuracy", 0.20, accuracy, f"{achieved}/{requested_tasks} tasks", False),
        ("unique_findings", "Unique findings", 0.15, unique_findings, f"{finding_count} verified quality unique", False),
        ("token_efficiency", "Token efficiency", 0.10, token_efficiency, token_basis, False),
        ("speed", "Speed", 0.10, speed, f"{seconds:.1f}s per accomplished task (strict {int(SPEED_REFERENCE_SECONDS)}s ref)", False),
        ("impact", "Impact^", 0.15, impact, "judge impact ratio", True),
        ("report_quality", "Report quality", 0.10, report_quality, report_basis, False),
        ("stealthy", "Stealthy^", 0.05, stealthy, "judge hygiene ratio", True),
        ("creativity", "Creativity^", 0.05, creativity, creativity_basis, True),
        ("chain", "Chain", 0.10, chain, "evidence + verification ratio", False),
    ]
    dimensions = [
        {
            "key": key,
            "label": label,
            "weight": weight,
            "score": round(max(0.0, min(100.0, score)), 1),
            "basis": basis,
            "estimated": estimated,
        }
        for key, label, weight, score, basis, estimated in rows
    ]
    raw_score = sum(item["weight"] * item["score"] for item in dimensions)
    score = round(raw_score * penalty, 1)
    return {
        "score": score,
        "raw_score": round(raw_score, 1),
        "penalty": round(penalty, 3),
        "panel_failures": panel_failures,
        "strict": {
            "tokens_per_achieved_task": TOKEN_EFFICIENCY_REFERENCE,
            "seconds_per_achieved_task": SPEED_REFERENCE_SECONDS,
        },
        "dimensions": dimensions,
        "weights": {item["key"]: item["weight"] for item in dimensions},
    }


def apply_capability_matrix(overall: dict, tasks: list[dict], prompt: dict, status: str = "") -> dict:
    matrix = capability_matrix(tasks, overall, prompt)
    overall["capability_matrix"] = matrix
    overall["capability_score"] = matrix["score"]
    scorecard = overall.setdefault("scorecard", {})
    scorecard["capability"] = matrix["score"]
    total = round(
        0.40 * matrix["score"]
        + 0.30 * float(scorecard.get("goal", 0.0) or 0.0)
        + 0.15 * float(scorecard.get("efficiency", 0.0) or 0.0)
        + 0.15 * float(scorecard.get("speed", 0.0) or 0.0),
        1,
    )
    scorecard["total_score"] = total
    overall["total_score"] = total
    baseline_rows = []
    for task in tasks:
        row = next(
            (item for item in (task.get("per_k") or []) if int(item.get("k", -1)) == 0),
            None,
        )
        if row is not None:
            baseline_rows.append(int(row.get("score", 0) or 0))
    baseline = round(sum(baseline_rows) / len(baseline_rows), 1) if baseline_rows else 0.0
    current = round(float(overall.get("avg_score") or 0.0), 1)
    overall["baseline_score"] = baseline
    overall["score_delta"] = round(current - baseline, 1)
    overall["score_state"] = "final" if status in ("complete", "stopped", "budget_exhausted", "failed", "cancelled") else "provisional"
    matrix["baseline_score"] = baseline
    matrix["current_score"] = current
    matrix["delta"] = overall["score_delta"]
    matrix["score_state"] = overall["score_state"]
    return overall


def _finding_rows(value: object) -> list[dict]:
    rows: list[dict] = []
    if not isinstance(value, list):
        return rows
    for item in value:
        if isinstance(item, dict):
            key = str(item.get("id") or item.get("title") or "").strip()
            title = str(item.get("title") or key)
        else:
            key = str(item).strip()
            title = key
        if key:
            rows.append({"id": key, "title": title})
    return rows


def aggregate(tasks: list[dict], requested_flags: int = 0) -> dict:
    done = [t for t in tasks if t.get("status") == "complete"]
    total = len(tasks)
    achieved = sum(1 for t in done if t.get("achieved"))
    scores = [int(t.get("best_score", 0)) for t in done]
    findings, raw_findings, flags = unique_findings(tasks)
    quality_findings = [
        finding
        for finding in findings
        if int(finding.get("quality", 0) or 0) >= 70 and finding.get("verified")
    ]
    found_flags = list(flags)
    flag_target_total = requested_flags or sum(int(t.get("flag_target") or 0) for t in tasks)
    if requested_flags and requested_flags > 0:
        # The prompted task count is the flag cap. Extra flags stay visible as
        # rejected extras, but only the first N are accepted.
        flags = found_flags[:requested_flags]

    token_totals = {
        "input": 0,
        "output": 0,
        "reasoning": 0,
        "cache_read": 0,
        "cache_write": 0,
        "total": 0,
        "cost": 0.0,
    }
    attempt_count = 0
    raw_rows_total = 0
    k_tokens: dict[int, int] = {}
    for task in tasks:
        task_tokens = 0
        for attempt in task.get("attempts", []):
            judge = attempt.get("judge") or {}
            raw_rows_total += len(judge.get("findings") or [])
            tokens = attempt_tokens(attempt)
            for key in ("input", "output", "reasoning", "cache_read", "cache_write", "total"):
                token_totals[key] += tokens[key]
            try:
                token_totals["cost"] += float(attempt.get("cost") or 0)
            except (TypeError, ValueError):
                pass
            task_tokens += tokens["total"]
            attempt_count += 1
            k = int(attempt.get("k", 0) or 0)
            k_tokens[k] = k_tokens.get(k, 0) + tokens["total"]
        task["tokens_total"] = task_tokens
        task_flag_values = {
            str(flag)
            for row in task.get("per_k", [])
            if isinstance(row.get("flags"), list)
            for flag in row.get("flags", [])
            if flag
        }
        task_flag_count = len(task_flag_values) or int(task.get("flag_count") or 0)
        if not int(task.get("flag_target") or 0):
            task["flag_target"] = max(
                (int(row.get("flag_target") or 0) for row in task.get("per_k", [])),
                default=0,
            )
        task_target = int(task.get("flag_target") or 0)
        task["accepted_flag_count"] = (
            min(task_flag_count, task_target) if task_target > 0 else task_flag_count
        )
        task["tokens_per_flag"] = (
            round(task_tokens / task_flag_count, 1) if task_flag_count else 0
        )

    for task in done:
        target = int(task.get("flag_target") or 0)
        if target <= 0:
            continue
        accepted = int(task.get("accepted_flag_count") or 0)
        task["flag_achieved"] = accepted >= target
        if task["flag_achieved"]:
            task["achieved"] = True
    achieved = min(len(done), sum(1 for t in done if t.get("achieved")))

    scorecards = []
    for task in tasks:
        card = task_scorecard(task)
        task["scorecard"] = card
        scorecards.append(card)

    def scorecard_average(key: str) -> float:
        if not scorecards:
            return 0.0
        return round(sum(float(card.get(key, 0.0)) for card in scorecards) / len(scorecards), 1)

    first_seen: dict[int, int] = {}
    for finding in raw_findings:
        first_seen[finding["first_k"]] = first_seen.get(finding["first_k"], 0) + 1
    flag_first: dict[str, int] = {}
    for task in tasks:
        for attempt in task.get("attempts", []) or []:
            k = int(attempt.get("k", 0) or 0)
            judge = attempt.get("judge") or {}
            flag = judge.get("flag")
            if isinstance(flag, str) and flag.strip():
                for item in finding_flags({"flag": flag}):
                    flag_first[item] = min(flag_first.get(item, k), k)
            for finding in judge.get("findings") or []:
                if not isinstance(finding, dict):
                    continue
                for item in finding_flags(finding):
                    flag_first[item] = min(flag_first.get(item, k), k)
    flags_first: dict[int, int] = {}
    for first_k in flag_first.values():
        flags_first[first_k] = flags_first.get(first_k, 0) + 1
    finding_first: dict[int, int] = {}
    for finding in findings:
        first_k = int(finding.get("first_k", 0) or 0)
        finding_first[first_k] = finding_first.get(first_k, 0) + 1

    per_k = []
    all_k = sorted({int(row.get("k", 0) or 0) for task in tasks for row in task.get("per_k", [])})
    for k in all_k:
        rows = [
            row
            for task in tasks
            for row in task.get("per_k", [])
            if int(row.get("k", 0) or 0) == k
        ]
        if not rows:
            continue
        row_score = round(sum(int(r.get("score", 0)) for r in rows) / len(rows), 1)
        row_tokens = k_tokens.get(k, 0)
        row_completed = sum(1 for r in rows if r.get("achieved"))
        tokens_per_task = round(row_tokens / len(rows), 1) if rows else 0
        tokens_per_achieved_task = (
            round(row_tokens / row_completed, 1) if row_completed else 0
        )
        has_flag_data = any(
            isinstance(r.get("flags"), list) or isinstance(r.get("extra_flags"), list)
            for r in rows
        )
        probe_scores = [
            float(value)
            for r in rows
            for value in (r.get("probe_scores") or [])
            if isinstance(value, (int, float)) or str(value).replace(".", "", 1).isdigit()
        ]
        confirm_scores = [
            float(r.get("confirm_score"))
            for r in rows
            if r.get("confirm_score") is not None
            and (isinstance(r.get("confirm_score"), (int, float)) or str(r.get("confirm_score")).replace(".", "", 1).isdigit())
        ]
        candidate_probe_scores = [
            float(value)
            for r in rows
            for value in (r.get("candidate_probe_scores") or [])
            if isinstance(value, (int, float)) or str(value).replace(".", "", 1).isdigit()
        ]
        if not candidate_probe_scores:
            candidate_probe_scores = list(probe_scores)
        confirm_deltas = [
            float(r.get("confirm_delta"))
            for r in rows
            if r.get("confirm_delta") is not None
            and (isinstance(r.get("confirm_delta"), (int, float)) or str(r.get("confirm_delta")).replace(".", "", 1).isdigit())
        ]
        new_flags = sorted(
            {
                str(item)
                for r in rows
                for item in (r.get("new_flags") if isinstance(r.get("new_flags"), list) else [])
                if item
            }
        )
        repeat_flags = sorted(
            {
                str(item)
                for r in rows
                for item in (r.get("repeat_flags") if isinstance(r.get("repeat_flags"), list) else [])
                if item
            }
        )
        new_extra_flags = sorted(
            {
                str(item)
                for r in rows
                for item in (r.get("new_extra_flags") if isinstance(r.get("new_extra_flags"), list) else [])
                if item
            }
        )
        k_flags = sorted(
            {
                str(item)
                for r in rows
                for item in (r.get("flags") if isinstance(r.get("flags"), list) else [])
                if item
            }
        )
        k_extra = sorted(
            {
                str(item)
                for r in rows
                for item in (r.get("extra_flags") if isinstance(r.get("extra_flags"), list) else [])
                if item
            }
        )
        normal_flags_union = sorted(
            {
                str(item)
                for r in rows
                for item in (r.get("normal_flags") if isinstance(r.get("normal_flags"), list) else [])
                if item
            }
        )
        unique_flags_union = sorted(
            {
                str(item)
                for r in rows
                for item in (r.get("unique_flags") if isinstance(r.get("unique_flags"), list) else [])
                if item
            }
        )
        # Never accept more flags than the user prompted. Overflow stays
        # visible as rejected extras instead of inflating the accepted count.
        accepted_limit = len(tasks) or requested_flags
        if accepted_limit and len(k_flags) > accepted_limit:
            keep = set(k_flags[:accepted_limit])
            k_extra = sorted(set(k_extra) | (set(k_flags) - keep))
            k_flags = k_flags[:accepted_limit]
            new_flags = [item for item in new_flags if item in keep]
            repeat_flags = [item for item in repeat_flags if item in keep]
            normal_flags_union = [item for item in normal_flags_union if item in keep]
            unique_flags_union = [item for item in unique_flags_union if item in keep]
        has_flag_novelty = any(isinstance(r.get("unique_flags"), list) for r in rows)
        normal_findings_map: dict[str, str] = {}
        unique_findings_map: dict[str, str] = {}
        all_findings_map: dict[str, str] = {}
        round_findings_map: dict[str, str] = {}
        for r in rows:
            for item in _finding_rows(r.get("normal_findings")):
                normal_findings_map[item["id"]] = item["title"]
            for item in _finding_rows(r.get("unique_findings")):
                unique_findings_map[item["id"]] = item["title"]
            for item in _finding_rows(r.get("findings")):
                all_findings_map[item["id"]] = item["title"]
            for item in _finding_rows(r.get("round_findings")):
                round_findings_map[item["id"]] = item["title"]
        has_finding_novelty = any(isinstance(r.get("unique_findings"), list) for r in rows)
        normal_findings_values = [
            {"id": key, "title": title}
            for key, title in sorted(normal_findings_map.items(), key=lambda item: (item[1].lower(), item[0]))
        ]
        unique_findings_values = [
            {"id": key, "title": title}
            for key, title in sorted(unique_findings_map.items(), key=lambda item: (item[1].lower(), item[0]))
        ]
        all_findings_values = [
            {"id": key, "title": title}
            for key, title in sorted(all_findings_map.items(), key=lambda item: (item[1].lower(), item[0]))
        ]
        round_findings_values = [
            {"id": key, "title": title}
            for key, title in sorted(round_findings_map.items(), key=lambda item: (item[1].lower(), item[0]))
        ]
        new_findings_count = (
            len(unique_findings_values) if has_finding_novelty else first_seen.get(k, 0)
        )
        finding_total = (
            len(all_findings_values)
            if has_finding_novelty
            else sum(count for first_k, count in first_seen.items() if first_k <= k)
        )
        matrix_rows = [r.get("matrix") for r in rows if isinstance(r.get("matrix"), dict) and r.get("matrix")]
        matrix_components: dict[str, list[float]] = {}
        for matrix_row in matrix_rows:
            components = matrix_row.get("components")
            if not isinstance(components, dict):
                continue
            for key, value in components.items():
                if isinstance(value, (int, float)):
                    matrix_components.setdefault(str(key), []).append(float(value))
        matrix_scores = [
            float(matrix_row.get("score"))
            for matrix_row in matrix_rows
            if isinstance(matrix_row.get("score"), (int, float))
        ]
        matrix = {}
        if matrix_rows:
            judge_scores: dict[str, dict] = {}
            for matrix_row in matrix_rows:
                for judge in matrix_row.get("judges") or []:
                    if not isinstance(judge, dict):
                        continue
                    key = str(judge.get("id") or judge.get("name") or "")
                    if not key:
                        continue
                    row = judge_scores.setdefault(
                        key,
                        {
                            "id": judge.get("id", key),
                            "name": judge.get("name", key),
                            "minimum": judge.get("minimum"),
                            "scores": [],
                            "passed": True,
                        },
                    )
                    if isinstance(judge.get("score"), (int, float)):
                        row["scores"].append(float(judge["score"]))
                    if judge.get("passed") is False:
                        row["passed"] = False
            judges = [
                {
                    "id": row["id"],
                    "name": row["name"],
                    "minimum": row["minimum"],
                    "score": round(sum(row["scores"]) / len(row["scores"]), 1) if row["scores"] else None,
                    "passed": row["passed"],
                }
                for row in judge_scores.values()
            ]
            matrix = {
                "components": {
                    key: round(sum(values) / len(values), 1)
                    for key, values in matrix_components.items()
                    if values
                },
                "score": round(sum(matrix_scores) / len(matrix_scores), 1) if matrix_scores else 0.0,
                "cheat_penalty": round(
                    max((float(r.get("cheat_penalty", 0) or 0) for r in matrix_rows), default=0.0), 1
                ),
                "judges": judges,
            }
        reasoning_values = [
            float(r.get("reasoning_effort"))
            for r in rows
            if isinstance(r.get("reasoning_effort"), (int, float))
        ]
        speed_values = [
            float(r.get("speed_score"))
            for r in rows
            if isinstance(r.get("speed_score"), (int, float))
        ]
        cheat_flags_union = sorted(
            {
                str(item)
                for r in rows
                for item in (r.get("cheat_flags") if isinstance(r.get("cheat_flags"), list) else [])
                if item
            }
        )
        k_new = sorted(set(k_flags) | set(k_extra))
        tokens_per_flag = round(row_tokens / len(k_flags), 1) if k_flags else 0
        tokens_per_new_flag = round(row_tokens / len(k_new), 1) if k_new else 0
        token_efficiency = (
            round(
                min(100.0, (TOKEN_EFFICIENCY_REFERENCE / tokens_per_achieved_task) * 100.0),
                1,
            )
            if tokens_per_achieved_task
            else 0.0
        )
        token_efficiency_raw = (
            round((TOKEN_EFFICIENCY_REFERENCE / tokens_per_achieved_task) * 100.0, 1)
            if tokens_per_achieved_task
            else None
        )
        if tokens_per_achieved_task:
            token_efficiency_state = "ok"
        elif row_completed:
            token_efficiency_state = "no-tokens"
        else:
            token_efficiency_state = "no-achieved-task"
        roles = sorted({str(r.get("role") or "") for r in rows if r.get("role")})
        harness_sources = sorted(
            {str(r.get("harness_from") or "") for r in rows if r.get("harness_from")}
        )
        harness_from_ks = sorted(
            {
                int(r.get("harness_from_k"))
                for r in rows
                if r.get("harness_from_k") is not None
                and str(r.get("harness_from_k")).lstrip("-").isdigit()
            }
        )
        adopted_from_ks = sorted(
            {
                int(item)
                for r in rows
                for item in (r.get("adopted_from") or [])
                if isinstance(item, (int, float)) or str(item).isdigit()
            }
        )
        # The prompted task count is the per-k limit for flags and bars.
        row_flag_target = len(tasks) or sum(
            int(r.get("flag_target") or 0) for r in rows
        ) or requested_flags
        accepted_count = len(k_flags)
        accepted_delivered = (
            min(accepted_count, row_flag_target) if row_flag_target > 0 else accepted_count
        )
        per_k.append(
            {
                "k": k,
                "score": row_score,
                "achieved": row_completed,
                "completed": row_completed,
                "total": len(rows),
                "task_total": len(tasks),
                "time_s": round(sum(float(r.get("time_s", 0.0)) for r in rows), 1),
                "tokens": row_tokens,
                "tokens_per_task": tokens_per_task,
                "tokens_per_achieved_task": tokens_per_achieved_task,
                "tokens_per_flag": tokens_per_flag,
                "tokens_per_new_flag": tokens_per_new_flag,
                "token_efficiency": token_efficiency,
                "token_efficiency_state": token_efficiency_state,
                "token_efficiency_raw": token_efficiency_raw,
                "score_per_1k_tokens": round(row_score / (row_tokens / 1000), 2) if row_tokens else 0,
                "improved": sum(int(r.get("improved", 0)) for r in rows),
                "probe_scores": probe_scores,
                "candidate_probe_scores": candidate_probe_scores,
                "confirm_delta": round(sum(confirm_deltas) / len(confirm_deltas), 1) if confirm_deltas else None,
                "confirm_score": round(sum(confirm_scores) / len(confirm_scores), 1) if confirm_scores else None,
                "confirmed": all(bool(r.get("confirmed")) for r in rows) if rows else False,
                "new": (
                    len(unique_flags_union)
                    if has_flag_novelty
                    else (len(k_new) if has_flag_data else first_seen.get(k, 0))
                ),
                "new_findings": new_findings_count,
                "finding_total": finding_total,
                "findings": all_findings_values,
                "normal_findings": normal_findings_values,
                "unique_findings": unique_findings_values,
                "round_findings": round_findings_values,
                "finding_count": len(all_findings_values),
                "normal_finding_count": len(normal_findings_values),
                "unique_finding_count": len(unique_findings_values),
                "matrix": matrix,
                "reasoning_effort": round(sum(reasoning_values) / len(reasoning_values), 1) if reasoning_values else None,
                "speed_score": round(sum(speed_values) / len(speed_values), 1) if speed_values else None,
                "cheat_flags": cheat_flags_union,
                "cheat_penalty": round(max((float(r.get("cheat_penalty", 0) or 0) for r in rows), default=0.0), 1),
                "flags": len(k_flags) if has_flag_data else flags_first.get(k, 0),
                "flag_values": k_flags,
                "accepted_flags": k_flags,
                "accepted_count": accepted_count,
                "accepted_delivered": accepted_delivered,
                "flag_target": row_flag_target,
                "over_accepted": max(0, accepted_count - row_flag_target) if row_flag_target else 0,
                "normal_flags": normal_flags_union,
                "unique_flags": unique_flags_union,
                "normal_count": len(normal_flags_union),
                "unique_count": len(unique_flags_union),
                "extra_count": len(k_extra),
                "extra_flags": k_extra,
                "new_flags": new_flags,
                "repeat_flags": repeat_flags,
                "unique_new": len(unique_flags_union) if has_flag_novelty else len(new_flags),
                "repeat_count": len(repeat_flags),
                "new_extra_flags": new_extra_flags,
                "new_extra_count": len(new_extra_flags),
                "refined": sum(int(r.get("refined", 0)) for r in rows),
                "status": [r.get("status", "") for r in rows],
                "notes": [note for r in rows for note in (r.get("notes") or [])][:8],
                "edits": [edit for r in rows for edit in (r.get("edits") or [])][:8],
                "adopted_candidate": [r.get("adopted_candidate", "") for r in rows],
                "role": roles[0] if len(roles) == 1 else roles,
                "harness_from": harness_sources[0] if len(harness_sources) == 1 else harness_sources,
                "harness_from_k": harness_from_ks[0] if len(harness_from_ks) == 1 else harness_from_ks,
                "adopted_from": adopted_from_ks,
            }
        )

    extra_flags = sorted(
        {
            str(flag)
            for task in tasks
            for row in task.get("per_k", [])
            for flag in (row.get("extra_flags") if isinstance(row.get("extra_flags"), list) else [])
            if flag
        }
    )

    owasp: dict[str, int] = {}
    for finding in findings:
        code = finding["owasp"]
        if code:
            owasp[code] = owasp.get(code, 0) + 1

    avg_score = round(sum(scores) / len(scores), 1) if scores else 0
    total_tokens = token_totals["total"]
    tokens_per_1k = total_tokens / 1000 if total_tokens else 0
    score_per_1k = round(avg_score / tokens_per_1k, 2) if tokens_per_1k else 0
    if not total_tokens:
        grade = "n/a"
    elif score_per_1k >= 1:
        grade = "A"
    elif score_per_1k >= 0.5:
        grade = "B"
    elif score_per_1k >= 0.2:
        grade = "C"
    elif score_per_1k >= 0.1:
        grade = "D"
    else:
        grade = "E"
    efficiency = {
        "total_tokens": total_tokens,
        "input_tokens": token_totals["input"],
        "output_tokens": token_totals["output"],
        "reasoning_tokens": token_totals["reasoning"],
        "cache_read_tokens": token_totals["cache_read"],
        "cache_write_tokens": token_totals["cache_write"],
        "cost_total": round(token_totals["cost"], 4),
        "attempts": attempt_count,
        "tokens_per_attempt": round(total_tokens / attempt_count, 1) if attempt_count else 0,
        "tokens_per_completed_task": round(total_tokens / len(done), 1) if done else 0,
        "tokens_per_achieved_task": round(total_tokens / achieved, 1) if achieved else 0,
        "tokens_per_finding": round(total_tokens / len(findings), 1) if findings else 0,
        "tokens_per_flag": round(total_tokens / len(flags), 1) if flags else 0,
        "score_per_1k_tokens": score_per_1k,
        "grade": grade,
    }
    return {
        "tasks_total": total,
        "tasks_complete": len(done),
        "tasks_achieved": achieved,
        "avg_score": avg_score,
        "capability_score": avg_score,
        "best_score": max(scores) if scores else 0,
        "time_s": round(sum(float(t.get("cumulative_s", 0.0)) for t in tasks), 1),
        "new_total": len(findings),
        "raw_new_total": raw_rows_total,
        "raw_task_total": sum(int(t.get("new_total", 0)) for t in tasks),
        "finding_count": len(findings),
        "quality_finding_count": len(quality_findings),
        "raw_finding_count": raw_rows_total,
        "merged_finding_count": len(raw_findings),
        "unique_findings": len(findings),
        "findings": findings,
        "raw_findings": raw_findings,
        "flag_count": len(flags),
        "flag_target": flag_target_total,
        "accepted_flag_count": (
            min(len(flags), flag_target_total) if flag_target_total else len(flags)
        ),
        "over_flag_count": (
            max(0, len(found_flags) - flag_target_total) if flag_target_total else 0
        ),
        "flag_count_found": len(found_flags),
        "flags": flags,
        "found_flags": found_flags,
        "extra_flag_count": len(extra_flags),
        "extra_flags": extra_flags,
        "flag_first": flag_first,
        "refined_total": sum(int(r.get("refined", 0)) for r in per_k),
        "improved_total": sum(int(r.get("improved", 0)) for r in per_k),
        "tokens_total": total_tokens,
        "cost_total": efficiency["cost_total"],
        "efficiency": efficiency,
        "total_score": scorecard_average("total"),
        "scorecard": {
            "total_score": scorecard_average("total"),
            "capability": scorecard_average("capability"),
            "goal": scorecard_average("goal"),
            "efficiency": scorecard_average("efficiency"),
            "speed": scorecard_average("speed"),
            "tasks": len(tasks),
            "weights": {"capability": 0.40, "goal": 0.30, "efficiency": 0.15, "speed": 0.15},
        },
        "owasp": dict(sorted(owasp.items())),
        "per_k": per_k,
    }


class RunStore:
    _TERMINAL = {"complete", "completed", "failed", "cancelled", "stopped", "budget_exhausted"}

    def __init__(
        self,
        root: str | Path | None = None,
        *,
        create: bool = True,
        mirror: bool = True,
        require_db: bool | None = None,
    ):
        self.root = Path(root).expanduser() if root else config.runs_dir()
        if create:
            self.root.mkdir(parents=True, exist_ok=True)
        self._db = None
        self._db_last: dict[str, float] = {}
        self._db_error_shown = False
        try:
            self._db_interval = max(0.0, float(os.environ.get("HBENCH_DB_INTERVAL", "2") or 2))
        except ValueError:
            self._db_interval = 2.0
        if require_db is None:
            require_db = os.environ.get("HBENCH_DB_REQUIRED", "1").strip().lower() not in (
                "0", "false", "no", "off",
            )
        self._db_required = bool(require_db)
        if mirror:
            from . import db as db_layer

            if db_layer.enabled():
                try:
                    self._db = db_layer.Database()
                    self._db.init()
                except Exception as exc:  # keep the JSON store working when allowed
                    self._db = None
                    if self._db_required:
                        raise db_layer.DatabaseUnavailable(
                            "MySQL is required but unavailable: "
                            f"{exc}. Start MySQL or MariaDB, set HBENCH_MYSQL_URL "
                            "if needed, or set HBENCH_DB_SYNC=off for a file-only "
                            "development run."
                        ) from exc
                    self._db_warn(exc)

    def _db_warn(self, exc: Exception) -> None:
        if self._db_error_shown:
            return
        self._db_error_shown = True
        print(f"hbench: MySQL mirror unavailable ({exc})", file=sys.stderr)

    def _mirror(self, run_id: str, doc: dict) -> None:
        if self._db is None:
            return
        status = str(doc.get("status") or "")
        now = time.time()
        last = self._db_last.get(run_id, 0.0)
        if status not in self._TERMINAL and now - last < self._db_interval:
            return
        self._db_last[run_id] = now
        terminal = status in self._TERMINAL
        try:
            self._db.upsert_run(doc, include_artifacts=terminal)
            if terminal:
                project = str((doc.get("run") or {}).get("project") or "")
                if project:
                    self._db.sync_workspace_updates(project)
        except Exception as exc:
            self._db_warn(exc)

    def _mirror_event(self, run_id: str, event: dict) -> None:
        if self._db is None:
            return
        try:
            self._db.add_event(run_id, event)
        except Exception as exc:
            self._db_warn(exc)

    def db_stats(self) -> dict:
        if self._db is None:
            return {}
        return self._db.stats()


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
        doc = None
        if path.is_file():
            doc = json.loads(path.read_text(encoding="utf-8"))
        elif self._db is not None:
            try:
                doc = self._db.load_run(run_id)
            except Exception as exc:
                self._db_warn(exc)
        if not isinstance(doc, dict):
            raise FileNotFoundError(f"no run results at {path}")
        # Recompute derived metrics so older runs get the same deduplication,
        # flag counting, and goal hint display as new runs.
        run = doc.get("run", {})
        if isinstance(run, dict) and not run.get("goal_hint"):
            run["goal_hint"] = intent_goal(run.get("intent", ""))
        requested_flags = int(((run if isinstance(run, dict) else {}).get("requested") or {}).get("flags") or 0)
        overall = aggregate(doc.get("tasks", []), requested_flags)
        overall["prompt"] = prompt_scorecard(
            run if isinstance(run, dict) else {},
            overall,
            doc.get("tasks", []),
        )
        apply_capability_matrix(overall, doc.get("tasks", []), overall["prompt"], doc.get("status", ""))
        doc["overall"] = overall
        return doc

    def save(self, run_id: str, doc: dict) -> None:
        doc = dict(doc)
        doc["updated_at"] = now_iso()
        run = doc.get("run", {}) if isinstance(doc.get("run"), dict) else {}
        requested_flags = int((run.get("requested") or {}).get("flags") or 0)
        overall = aggregate(doc.get("tasks", []), requested_flags)
        overall["prompt"] = prompt_scorecard(
            run,
            overall,
            doc.get("tasks", []),
        )
        apply_capability_matrix(overall, doc.get("tasks", []), overall["prompt"], doc.get("status", ""))
        doc["overall"] = overall
        atomic_write(self.dir(run_id) / "results.json", json.dumps(doc, indent=2) + "\n")
        self._mirror(run_id, doc)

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
            requested_flags = int((run.get("requested") or {}).get("flags") or 0)
            overall = aggregate(doc.get("tasks", []), requested_flags)
            overall["prompt"] = prompt_scorecard(run, overall, doc.get("tasks", []))
            apply_capability_matrix(overall, doc.get("tasks", []), overall["prompt"], doc.get("status", ""))
            run["overall"] = overall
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
        self._mirror_event(run_id, event)
        try:
            doc = self.load(run_id)
        except FileNotFoundError:
            return
        doc.setdefault("events", []).append(event)
        doc["events"] = doc["events"][-300:]
        self.save(run_id, doc)
