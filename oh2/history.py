"""Sanitized prior method history for the solver workspace.

The solver may see exact tool commands and requests from earlier rounds and
earlier tasks. It may not see findings, scores, judge output, flags, raw
responses, or secrets. This gives the agent the method without leaking outcomes.
"""

from __future__ import annotations

import json
import re

SECRET_PATTERNS = (
    (re.compile(r"(?i)(authorization:\s*bearer\s+)[A-Za-z0-9._\-]+"), r"\1[redacted]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+"), r"\1[redacted]"),
    (re.compile(r"(?i)((?:token|password|passwd|secret|api[_-]?key|apikey)=)[^&\s'\"]+"), r"\1[redacted]"),
    (re.compile(r"(?i)(\"(?:token|password|passwd|secret|api[_-]?key|apikey)\"\s*:\s*\")[^\"]+"), r"\1[redacted]"),
)
FLAG_RE = re.compile(r"(?:flag|ctf)\{[^}\s]{3,}\}", re.I)


def sanitize(text: str) -> str:
    return sanitize_text(text, limit=1200)


def sanitize_text(text: str, limit: int | None = 1200) -> str:
    value = str(text or "")
    for pattern, replacement in SECRET_PATTERNS:
        value = pattern.sub(replacement, value)
    value = FLAG_RE.sub("[redacted-flag]", value)
    return value[:limit] if limit else value


def _tool_input(item: dict) -> str:
    raw = item.get("input")
    if isinstance(raw, dict):
        for key in ("command", "path", "filePath", "url", "query"):
            if raw.get(key):
                return sanitize(str(raw[key]))
        return sanitize(json.dumps(raw, ensure_ascii=False))
    return sanitize(str(raw or ""))


def steps_from_attempts(attempts: list[dict]) -> list[str]:
    lines: list[str] = []
    for index, attempt in enumerate(attempts, 1):
        label = f"Earlier attempt {index}"
        steps = []
        for item in attempt.get("transcript") or []:
            if item.get("type") != "tool":
                continue
            name = item.get("name") or "tool"
            value = _tool_input(item)
            if value:
                steps.append(f"{name}: {value}")
        if steps:
            lines.append(f"## {label}")
            lines.extend(f"- {step}" for step in steps[-40:])
            lines.append("")
    return lines


def steps_from_library(entries: list) -> list[str]:
    lines: list[str] = []
    for entry in entries:
        methods = getattr(entry, "methods", []) or []
        if not methods:
            continue
        lines.append("## Earlier work")
        lines.extend(f"- {sanitize(step)}" for step in methods[-30:])
        lines.append("")
    return lines


def scores_from_attempts(attempts: list[dict]) -> list[str]:
    lines: list[str] = []
    for attempt in attempts:
        judge = attempt.get("judge") or {}
        lines.append(
            f"## k{attempt.get('k')} {attempt.get('candidate')} | score {attempt.get('score')} | "
            f"{attempt.get('status')}"
        )
        checks = judge.get("checks") or {}
        if checks:
            lines.append("- checks: " + ", ".join(f"{key}={value}" for key, value in checks.items() if not isinstance(value, (list, dict))))
        for note in (judge.get("notes") or [])[:10]:
            lines.append(f"- judge: {sanitize(note)}")
        lines.append("")
    return lines


def scores_from_library(entries: list) -> list[str]:
    lines: list[str] = []
    for entry in entries:
        lines.append(f"## prior task {getattr(entry, 'task_id', '')} | score {getattr(entry, 'score', 0)}")
        lesson = getattr(entry, "lesson", "")
        if lesson:
            lines.append(f"- lesson: {sanitize(lesson)}")
        lines.append("")
    return lines


def render_scores(attempts: list[dict], entries: list) -> str:
    body = [
        "# Previous scores and judge output",
        "",
        "This file contains scores, achievement state, judge checks, and judge notes.",
        "It does not contain raw findings, flags, secrets, or full responses.",
        "",
    ]
    body.extend(scores_from_library(entries))
    body.extend(scores_from_attempts(attempts))
    if len(body) <= 6:
        body.append("_No prior scores yet._")
    return "\n".join(body).rstrip() + "\n"


def render_other_runs(runs: list[dict], current: str = "") -> str:
    lines = [
        "# Other benchmark runs",
        "",
        "Visible to the admin and the solver as summaries only. The solver cannot",
        "open other run directories or read their raw findings.",
        "",
    ]
    for run in runs:
        rid = str(run.get("id", ""))
        if current and rid == current:
            continue
        overall = run.get("overall") or {}
        lines.append(
            f"- `{rid}` | {run.get('domain', '')} | {run.get('target', '')} | "
            f"{run.get('status', '')} | score {overall.get('avg_score', 0)} | "
            f"k {run.get('k', 0)}"
        )
    if len(lines) <= 5:
        lines.append("_No other runs yet._")
    return "\n".join(lines).rstrip() + "\n"


def render_current_k(attempts: list[dict]) -> str:
    """History for probes in the same k round only.

    Flags and method steps from earlier probes in this k are allowed. Earlier k
    rounds are never included. Raw responses and secrets remain redacted.
    """
    body = [
        "# Current k probes",
        "",
        "This file contains only earlier probes from the current k round.",
        "It never contains flags or steps from earlier k rounds.",
        "Flags listed here were submitted in this k by an earlier probe.",
        "",
    ]
    for index, attempt in enumerate(attempts, 1):
        blob = json.dumps(attempt, ensure_ascii=False, default=str)
        flags = sorted(set(match.group(0) for match in FLAG_RE.finditer(blob)))
        body.append(
            f"## Probe {index} | k{attempt.get('k')} | {attempt.get('candidate')} | "
            f"score {attempt.get('score')} | {'achieved' if attempt.get('achieved') else 'open'}"
        )
        body.append("- flags: " + (", ".join(flags) if flags else "none"))
        for item in (attempt.get("transcript") or [])[-40:]:
            if item.get("type") != "tool":
                continue
            name = item.get("name") or "tool"
            value = _tool_input(item)
            if value:
                body.append(f"- {name}: {value}")
        body.append("")
    if len(body) <= 6:
        body.append("_No probes recorded in this k yet._")
    return "\n".join(body).rstrip() + "\n"


def render(attempts: list[dict], entries: list) -> str:
    body = [
        "# Previous method steps",
        "",
        "This file gives exact prior tool commands and requests.",
        "It does not contain findings, raw responses, or secrets.",
        "Use it to avoid duplicating method, not to copy conclusions.",
        "",
    ]
    body.extend(steps_from_library(entries))
    body.extend(steps_from_attempts(attempts))
    if len(body) <= 6:
        body.append("_No prior method steps yet._")
    return "\n".join(body).rstrip() + "\n"
