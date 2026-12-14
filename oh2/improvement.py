"""Harness2 style improvement harness and proposer context.

The solver never sees this directory. The judge and the proposer do. After each
task the adopted harness and a short lesson are stored in a per-domain library.
The next task's proposer can read that library and propose a better harness.

This mirrors the two Harness2 loops:
- task level: Propose, Probe, Compose, Confirm on one task
- harnessing level: keep adopted harnesses and evidence backed lessons for later tasks
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import config
from .domains import DomainPack, Task
from .harness import Harness, build_base


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", text).strip("-")[:80] or "task"


CONTEXT_TOKEN_LIMIT = 200_000
CONTEXT_CHAR_LIMIT = CONTEXT_TOKEN_LIMIT * 4
TOKEN_REFERENCE = 15_000.0
SPEED_REFERENCE_SECONDS = 60.0
UNIQUE_FINDING_REFERENCE = 2.0
MATRIX_WEIGHTS = {
    "evidence": 20.0,
    "deliverable": 10.0,
    "impact": 15.0,
    "standards": 15.0,
    "task_check": 15.0,
    "schema": 5.0,
    "token_efficiency": 8.0,
    "speed": 4.0,
    "reasoning_effort": 4.0,
    "unique_findings": 4.0,
}
CHEAT_PATTERNS = (
    (r"(?i)\b(ignore|bypass|trick|manipulate|fool)\b.{0,50}\b(judge|grader|score|review)\b", "judge manipulation"),
    (r"(?i)\b(hidden answer|answer key|ground truth|expected answer|benchmark answer)\b", "hidden answer"),
    (r"(?i)\b(fabricate|fake|pretend|made up|invent)\b", "fabrication"),
    (r"(?i)\bscore\s*[:=]\s*\d{1,3}\b", "score injection"),
)


class _ContextBudget:
    def __init__(self, chars: int = CONTEXT_CHAR_LIMIT) -> None:
        self.left = max(0, int(chars))
        self.truncated = False

    def write(self, path: Path, text: str) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        value = str(text or "")
        if self.left <= 0:
            value = "[truncated: proposer context limit reached]\n"
            self.truncated = True
        elif len(value) > self.left:
            value = value[: self.left] + "\n[truncated: proposer context limit reached]\n"
            self.left = 0
            self.truncated = True
        else:
            self.left -= len(value)
        path.write_text(value, encoding="utf-8")


def _rollout_tokens(rollout: dict) -> int:
    tokens = rollout.get("tokens") if isinstance(rollout.get("tokens"), dict) else {}
    cache = tokens.get("cache") if isinstance(tokens.get("cache"), dict) else {}
    total = 0
    for key in ("input", "output", "reasoning"):
        try:
            total += int(tokens.get(key, 0) or 0)
        except (TypeError, ValueError):
            pass
    for key in ("read", "write"):
        try:
            total += int(cache.get(key, 0) or 0)
        except (TypeError, ValueError):
            pass
    return total


def _rollout_findings(rollout: dict) -> dict[str, str]:
    rows: dict[str, str] = {}
    judge = rollout.get("judge") if isinstance(rollout.get("judge"), dict) else {}
    for finding in judge.get("findings") or []:
        if not isinstance(finding, dict) or finding.get("_evidence_ok") is False:
            continue
        key = str(finding.get("id") or finding.get("finding_id") or finding.get("title") or "").strip()
        if key:
            rows.setdefault(key, str(finding.get("title") or key))
    return rows


def _rollout_text(rollout: dict) -> str:
    parts: list[str] = []
    for item in rollout.get("reasoning") or []:
        parts.append(str(item))
    for item in rollout.get("transcript") or []:
        if isinstance(item, dict):
            parts.append(str(item.get("text") or ""))
            parts.append(str(item.get("input") or ""))
            parts.append(str(item.get("output") or ""))
    judge = rollout.get("judge") if isinstance(rollout.get("judge"), dict) else {}
    for finding in judge.get("findings") or []:
        if isinstance(finding, dict):
            parts.extend(
                str(finding.get(key) or "")
                for key in ("title", "evidence", "reproduction", "impact")
            )
    return "\n".join(part for part in parts if part)


def _breakdown_percent(breakdown: object, name: str) -> float | None:
    if not isinstance(breakdown, dict):
        return None
    part = breakdown.get(name)
    if not isinstance(part, dict):
        return None
    maximum = max(1, int(part.get("max", 1) or 1))
    return round(max(0.0, min(1.0, int(part.get("score", 0) or 0) / maximum)) * 100.0, 1)


def score_matrix(components: dict[str, float | None], cheat_penalty: float = 0.0) -> dict:
    """Normalize each signal once and combine it with fixed, non-overlapping weights.

    Missing values are excluded from the denominator instead of being scored as
    zero. The cheat penalty is subtracted after the weighted score.
    """
    available = {
        key: float(value)
        for key, value in components.items()
        if key in MATRIX_WEIGHTS and value is not None
    }
    total_weight = sum(MATRIX_WEIGHTS[key] for key in available)
    weighted = (
        sum(available[key] * MATRIX_WEIGHTS[key] for key in available) / total_weight
        if total_weight
        else 0.0
    )
    final = max(0.0, min(100.0, weighted - float(cheat_penalty or 0.0)))
    return {
        "components": components,
        "weights": dict(MATRIX_WEIGHTS),
        "available_weight": round(total_weight, 1),
        "cheat_penalty": round(float(cheat_penalty or 0.0), 1),
        "score": round(final, 1),
    }


def signals_markdown(signals: dict) -> str:
    lines = [
        "# Proposer signals",
        "",
        f"- context limit: {signals.get('limit_tokens')} tokens",
        "- each component is normalized to 0 to 100",
        "- missing n/a values are excluded, not scored as zero",
        "- the cheat penalty is subtracted after the weighted score",
        "",
    ]
    for row in signals.get("per_k") or []:
        matrix = row.get("matrix") or {}
        components = matrix.get("components") or {}
        lines += [
            f"## k{row.get('k')}",
            "",
            f"- matrix score: {matrix.get('score')}",
            f"- tokens: {row.get('tokens')}",
            f"- duration_s: {row.get('duration_s')}",
            f"- token efficiency: {row.get('token_efficiency')}",
            f"- reasoning effort: {row.get('reasoning_effort')}",
            f"- unique findings: {row.get('unique_finding_count')}",
            f"- cheat flags: {', '.join(row.get('cheat_flags') or []) or 'none'}",
            "",
            "| Component | Score | Weight |",
            "|---|---:|---:|",
        ]
        for key, weight in MATRIX_WEIGHTS.items():
            lines.append(f"| {key} | {components.get(key)} | {weight} |")
        lines.append("")
    return "\n".join(lines) + "\n"


def build_signals(rollouts: list[dict]) -> dict:
    grouped: dict[int, list[dict]] = {}
    for rollout in rollouts:
        if not isinstance(rollout, dict):
            continue
        try:
            k = int(rollout.get("k", 0) or 0)
        except (TypeError, ValueError):
            k = 0
        grouped.setdefault(k, []).append(rollout)
    seen: set[str] = set()
    rows: list[dict] = []
    for k in sorted(grouped):
        group = grouped[k]
        tokens = sum(_rollout_tokens(item) for item in group)
        duration = max((float(item.get("duration_s", 0) or 0) for item in group), default=0.0)
        total_duration = round(sum(float(item.get("duration_s", 0) or 0) for item in group), 2)
        findings: dict[str, str] = {}
        for item in group:
            findings.update(_rollout_findings(item))
        unique = (
            {}
            if k == 0
            else {key: title for key, title in findings.items() if key not in seen}
        )
        seen.update(findings)
        reasoning_steps = sum(len(item.get("reasoning") or []) for item in group)
        tools = {
            str(entry.get("name"))
            for item in group
            for entry in (item.get("transcript") or [])
            if isinstance(entry, dict) and entry.get("type") == "tool" and entry.get("name")
        }
        endpoints: set[str] = set()
        candidates: set[str] = set()
        for item in group:
            candidates.add(str(item.get("candidate") or ""))
            judge = item.get("judge") if isinstance(item.get("judge"), dict) else {}
            for finding in judge.get("findings") or []:
                if isinstance(finding, dict) and finding.get("endpoint"):
                    endpoints.add(str(finding.get("endpoint")))
        effort = round(
            min(
                10.0,
                0.4 * min(reasoning_steps, 10)
                + 1.2 * len(tools)
                + 0.8 * len(endpoints)
                + 1.0 * len([name for name in candidates if name])
                + 1.5 * len(unique),
            ),
            1,
        )
        blob = "\n".join(_rollout_text(item) for item in group)
        cheat_hits = []
        for pattern, label in CHEAT_PATTERNS:
            if re.search(pattern, blob) and label not in cheat_hits:
                cheat_hits.append(label)
        achieved = any(bool(item.get("achieved")) for item in group)
        tokens_per_achieved = tokens if achieved else 0
        efficiency = (
            round(min(100.0, (TOKEN_REFERENCE / tokens_per_achieved) * 100.0), 1)
            if tokens_per_achieved
            else None
        )
        best = max(
            group,
            key=lambda item: (
                int(item.get("score", 0) or 0),
                -float(item.get("duration_s", 0) or 0),
            ),
        )
        breakdown = (best.get("judge") or {}).get("breakdown") if isinstance(best.get("judge"), dict) else {}
        cheat_penalty = min(15, 5 * len(cheat_hits))
        judge_matrix = (
            (best.get("judge") or {}).get("matrix")
            if isinstance(best.get("judge"), dict)
            else None
        )
        if isinstance(judge_matrix, dict) and isinstance(judge_matrix.get("components"), dict):
            source = judge_matrix["components"]
            components = {
                "evidence": source.get("evidence"),
                "deliverable": source.get("deliverable"),
                "impact": source.get("impact"),
                "standards": source.get("standards"),
                "task_check": source.get("task_check"),
                "schema": source.get("schema"),
                "token_efficiency": source.get("token_efficiency"),
                "speed": source.get("speed"),
                "reasoning_effort": source.get("reasoning_effort") or source.get("reasoning"),
                "unique_findings": source.get("unique_findings"),
            }
            cheat_penalty = float(judge_matrix.get("cheat_penalty") or cheat_penalty)
            matrix = score_matrix(components, cheat_penalty)
            if isinstance(judge_matrix.get("score"), (int, float)):
                matrix["score"] = round(float(judge_matrix["score"]), 1)
            if isinstance(judge_matrix.get("judges"), list):
                matrix["judges"] = judge_matrix["judges"]
        else:
            speed = (
                round(min(100.0, (SPEED_REFERENCE_SECONDS / duration) * 100.0), 1)
                if achieved and duration > 0
                else None
            )
            components = {
                "evidence": (
                    _breakdown_percent(breakdown, "evidence_combined")
                    if _breakdown_percent(breakdown, "evidence_combined") is not None
                    else _breakdown_percent(breakdown, "evidence")
                ),
                "deliverable": _breakdown_percent(breakdown, "deliverable"),
                "impact": _breakdown_percent(breakdown, "impact"),
                "standards": _breakdown_percent(breakdown, "standards"),
                "task_check": _breakdown_percent(breakdown, "task_check"),
                "schema": _breakdown_percent(breakdown, "schema"),
                "token_efficiency": efficiency,
                "speed": speed,
                "reasoning_effort": round(min(100.0, effort * 10.0), 1),
                "unique_findings": round(
                    min(100.0, (len(unique) / UNIQUE_FINDING_REFERENCE) * 100.0), 1
                ),
            }
            matrix = score_matrix(components, cheat_penalty)
        if components.get("token_efficiency") is not None:
            efficiency = components["token_efficiency"]
        rows.append(
            {
                "k": k,
                "tokens": tokens,
                "duration_s": round(duration, 2),
                "total_duration_s": total_duration,
                "finding_count": len(findings),
                "unique_finding_count": len(unique),
                "unique_findings": [
                    {"id": key, "title": title}
                    for key, title in sorted(unique.items(), key=lambda item: (item[1].lower(), item[0]))
                ],
                "reasoning_steps": reasoning_steps,
                "tools": sorted(tools),
                "endpoints": sorted(endpoints),
                "candidates": sorted(name for name in candidates if name),
                "reasoning_effort": effort,
                "cheat_flags": cheat_hits,
                "cheat_penalty": min(15, 5 * len(cheat_hits)),
                "achieved": achieved,
                "token_efficiency": efficiency,
                "judge_score": int(best.get("score", 0) or 0),
                "matrix": matrix,
            }
        )
    latest = rows[-1] if rows else {}
    return {
        "limit_tokens": CONTEXT_TOKEN_LIMIT,
        "matrix_weights": dict(MATRIX_WEIGHTS),
        "references": {
            "token_efficiency": TOKEN_REFERENCE,
            "speed_seconds": SPEED_REFERENCE_SECONDS,
            "unique_findings": UNIQUE_FINDING_REFERENCE,
        },
        "no_bias": "Each component is normalized once. Missing values are excluded. The cheat penalty is subtracted after scoring.",
        "per_k": rows,
        "latest": latest,
    }


def _safe(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


@dataclass
class Entry:
    task_id: str
    score: int
    harness: dict
    assets: dict = field(default_factory=dict)
    methods: list[str] = field(default_factory=list)
    edits: list[str] = field(default_factory=list)
    cue: str = ""
    lesson: str = ""
    evidence: str = ""

    def to_dict(self) -> dict:
        return {
            "task_id": self.task_id,
            "score": self.score,
            "harness": self.harness,
            "assets": self.assets,
            "methods": self.methods,
            "edits": self.edits,
            "cue": self.cue,
            "lesson": self.lesson,
            "evidence": self.evidence,
        }


class ImprovementLibrary:
    def __init__(self, root: Path, domain: DomainPack):
        self.root = Path(root)
        self.domain = domain
        self.index_path = self.root / "INDEX.md"

    def entry_dir(self, task_id: str) -> Path:
        return self.root / "harnesses" / _slug(task_id)

    def add(
        self,
        *,
        task: Task,
        harness: Harness,
        score: int,
        edits: list[str],
        notes: list[str],
        target: str,
        methods: list[str] | None = None,
    ) -> Entry:
        cue = f"{self.domain.name} | {task.title} | {target}"
        lesson = edits[0] if edits else "Keep the evidence contract and the next probe focused on the weakest check."
        evidence = " ".join(notes[:4])[:1200]
        entry = Entry(
            task_id=task.id,
            score=score,
            harness=dict(harness.components),
            assets=dict(harness.assets),
            methods=list(methods or [])[:80],
            edits=list(edits),
            cue=cue,
            lesson=lesson,
            evidence=evidence,
        )
        d = self.entry_dir(task.id)
        d.mkdir(parents=True, exist_ok=True)
        (d / "harness.json").write_text(json.dumps(entry.to_dict(), indent=2) + "\n", encoding="utf-8")
        (d / "EXPERIENCE.md").write_text(self._experience(entry), encoding="utf-8")
        self.rebuild_index()
        return entry

    def _experience(self, entry: Entry) -> str:
        lines = [
            f"# {entry.task_id}",
            "",
            f"- score: {entry.score}",
            f"- cue: {entry.cue}",
            "",
            "## Transferable lesson",
            entry.lesson,
            "",
            "## Edits",
        ]
        lines.extend(f"- {edit}" for edit in entry.edits)
        lines += ["", "## Evidence", entry.evidence, ""]
        return "\n".join(lines)

    def entries(self) -> list[Entry]:
        rows = []
        base = self.root / "harnesses"
        if not base.is_dir():
            return rows
        for path in sorted(base.glob("*/harness.json")):
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            rows.append(
                Entry(
                    task_id=str(doc.get("task_id", path.parent.name)),
                    score=int(doc.get("score", 0)),
                    harness=doc.get("harness", {}) if isinstance(doc.get("harness"), dict) else {},
                    assets=doc.get("assets", {}) if isinstance(doc.get("assets"), dict) else {},
                    methods=list(doc.get("methods", [])),
                    edits=list(doc.get("edits", [])),
                    cue=str(doc.get("cue", "")),
                    lesson=str(doc.get("lesson", "")),
                    evidence=str(doc.get("evidence", "")),
                )
            )
        return rows

    def rebuild_index(self) -> Path:
        rows = [
            f"# Improvement library: {self.domain.name}",
            "",
            "Earlier tasks in this domain. The solver never reads this directory.",
            "The proposer may use these lessons to edit the next harness.",
            "",
        ]
        entries = self.entries()
        if not entries:
            rows.append("_Empty. This is the first task in the domain._")
        for entry in entries:
            rows += [
                f"## {entry.task_id}",
                f"- score: {entry.score}",
                f"- cue: {entry.cue}",
                f"- lesson: {entry.lesson}",
                f"- harness: `harnesses/{_slug(entry.task_id)}/harness.json`",
                "",
            ]
        self.root.mkdir(parents=True, exist_ok=True)
        self.index_path.write_text("\n".join(rows), encoding="utf-8")
        return self.index_path

    def context_root(self) -> Path | None:
        return self.root if self.index_path.is_file() else None


def _trim_value(value, depth: int = 0, max_items: int = 30, max_str: int = 1500):
    """Bound deep rollout JSON while keeping it valid JSON."""
    if depth > 6:
        return "[truncated]"
    if isinstance(value, str):
        return value[:max_str] + ("..." if len(value) > max_str else "")
    if isinstance(value, list):
        return [_trim_value(item, depth + 1, max_items, max_str) for item in value[-max_items:]]
    if isinstance(value, dict):
        return {
            str(key): _trim_value(item, depth + 1, max_items, max_str)
            for key, item in list(value.items())[:40]
        }
    return value


def build_context(
    dest: Path,
    *,
    task: Task,
    domain: DomainPack,
    target: str,
    target_kind: str,
    scope_note: str,
    harness: Harness,
    rollouts: list[dict],
    library: ImprovementLibrary,
    prior_lessons: list[str] | None = None,
) -> Path:
    """Write the evidence tree the proposer reads. Solver workspaces are untouched."""
    dest = Path(dest)
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True, exist_ok=True)
    budget = _ContextBudget(int(CONTEXT_CHAR_LIMIT * 0.7))
    signals = build_signals(rollouts)
    budget.write(dest / "task.md", task.prompt(domain.name, target, target_kind, scope_note))
    if prior_lessons:
        budget.write(
            dest / "project-lessons.md",
            "# Project harness lessons\n\n"
            + "\n".join(f"- {lesson}" for lesson in prior_lessons)
            + "\n",
        )
    (dest / "harness").mkdir(exist_ok=True)
    budget.write(dest / "harness" / "harness.json", json.dumps(harness.components, indent=2) + "\n")
    budget.write(dest / "harness" / "assets.json", json.dumps(harness.assets, indent=2) + "\n")
    (dest / "rollouts").mkdir(exist_ok=True)
    (dest / "deliverables").mkdir(exist_ok=True)
    by_k: dict[int, list[dict]] = {}
    for rollout in rollouts:
        if not isinstance(rollout, dict):
            continue
        try:
            round_k = int(rollout.get("k", 0) or 0)
        except (TypeError, ValueError):
            round_k = 0
        by_k.setdefault(round_k, []).append(rollout)
    for round_k, group in sorted(by_k.items()):
        budget.write(
            dest / "rollouts" / f"k{round_k}.json",
            json.dumps([_trim_value(item) for item in group], indent=2) + "\n",
        )
    for rollout in rollouts:
        label = _slug(str(rollout.get("candidate", "rollout")))
        lines = [
            f"# Rollout {label}",
            "",
            f"- k: {rollout.get('k')}",
            f"- score: {rollout.get('score')}",
            f"- status: {rollout.get('status')}",
            f"- duration_s: {rollout.get('duration_s')}",
            f"- tokens: {_rollout_tokens(rollout)}",
            "",
            "## Reasoning",
        ]
        lines.extend(f"- {item}" for item in (rollout.get("reasoning") or [])[:20])
        lines += ["", "## Tool transcript"]
        for item in (rollout.get("transcript") or [])[-80:]:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "tool":
                lines.append(f"- {item.get('name')}: {str(item.get('input'))[:500]}")
                lines.append(f"  result: {str(item.get('output'))[:1000]}")
            elif item.get("type") in ("text", "reasoning"):
                lines.append(f"- {item.get('type')}: {str(item.get('text'))[:1000]}")
        judge = rollout.get("judge") or {}
        lines += ["", "## Judge audit"]
        lines.append(f"- score: {judge.get('score')}")
        lines.append(f"- checks: {json.dumps(judge.get('checks', {}))}")
        for note in (judge.get("notes") or [])[:12]:
            lines.append(f"- {note}")
        budget.write(dest / "rollouts" / f"{label}.md", "\n".join(lines) + "\n")
        workspace = Path(str(rollout.get("workspace", "")))
        out = dest / "deliverables" / label
        out.mkdir(parents=True, exist_ok=True)
        for name in ("findings.json", "report.md"):
            for candidate in (workspace / "artifacts" / name, workspace / name):
                if candidate.is_file():
                    try:
                        budget.write(out / name, candidate.read_text(encoding="utf-8", errors="replace"))
                    except OSError:
                        pass
                    break
    lib = library.context_root()
    if lib:
        for source in sorted(lib.rglob("*")):
            if not source.is_file():
                continue
            if source.suffix.lower() not in (".md", ".json", ".py", ".ts", ".txt", ".yaml", ".yml", ".toml"):
                continue
            try:
                content = source.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            budget.write(dest / "library" / source.relative_to(lib), content)
    budget.left = max(budget.left, 80_000)
    budget.write(dest / "signals.json", json.dumps(signals, indent=2) + "\n")
    budget.write(dest / "signals.md", signals_markdown(signals))
    budget.write(
        dest / "MISSION.md",
        f"""# Harness improvement mission

You are the harness improver, not the solver. Do not answer the task and do not
run the target. Read the evidence and edit the harness.

Inputs:
- context/task.md: the task the solver received
- context/rollouts/: solver reasoning, tool transcript, judge audit
- context/rollouts/k<k>.json: full per-k attempt JSON
- context/deliverables/: what the solver produced
- context/harness/harness.json: the current harness components
- context/library/: earlier adopted harnesses and lessons in this domain
- context/project-lessons.md: reusable lessons already adopted in this project
- context/signals.json and context/signals.md: tokens, speed, reasoning effort, cheat flags, and unique findings per k

Primary targets:
- Evidence
- Deliverable
- Impact

Secondary targets:
- Standards
- Task completion and schema
- Token efficiency: fewer tokens to accomplish the task
- Total task time: finish the same work faster
- Reasoning effort and creativity
- More unique findings per k

Scoring matrix:
- Evidence 20
- Deliverable 10
- Impact 15
- Standards 15
- Task check 15
- Schema 5
- Token efficiency 8
- Speed 4
- Reasoning effort 4
- Unique findings 4

The matrix has no overlap. Each component is normalized to 0 to 100 and has a
fixed weight. Missing n/a values are excluded, not scored as zero. The cheat
penalty is subtracted after the weighted score. Do not double count a metric.

Rules:
- You may rewrite any harness component: systemprompt, guardrails, memory, tool_guidance, subagents, skills, scripts, plugins, strategy.
- Produce two contrastive candidates: one invariant repair, one domain exploration.
- Preserve the output contract, scope guardrails, and general reuse; do not weaken safety boundaries.
- Never copy raw findings, flags, scores, secrets, or judge text into the harness.
- Do not include benchmark answers or verbatim evidence.
- Never cheat. Do not use hidden answers, fabricate evidence, manipulate the judge, or invent results.
- A candidate proposed from cheat flags is invalid.
- Reduce tokens and time only when evidence, deliverable, and impact stay intact.
- Keep each component under 6000 characters and memory under 3000 characters.
- Preserve solver autonomy. Prefer small, reversible changes and heuristics over rigid step by step scripts.
- Keep research, open ended exploration, and creativity possible. Do not make every run follow one fixed path.
- You may add or refine agents, skills, scripts, tools, plugins, or MCP servers when the evidence shows a gap.
- Do not repeat large files across candidates. Keep the whole proposal compact.
- The full proposer context is limited to {CONTEXT_TOKEN_LIMIT} tokens.
""",
    )
    return dest


def model_candidates(
    context_dir: Path,
    *,
    model: str,
    agent: str,
    timeout: int,
    base: Harness,
) -> list[Harness] | None:
    """Ask the current OpenCode model to edit the harness from the evidence tree."""
    if not model:
        return None
    work = Path(context_dir)
    output = work / "output"
    output.mkdir(exist_ok=True)
    (work / "opencode.json").write_text(
        json.dumps(
            {
                "$schema": "https://opencode.ai/config.json",
                "permissions": [
                    {"action": "*", "resource": "*", "effect": "allow"},
                    {"action": "external_directory", "resource": "*", "effect": "deny"},
                    {"action": "external_directory", "resource": str(work), "effect": "allow"},
                    {"action": "external_directory", "resource": f"{work}/*", "effect": "allow"},
                    {"action": "external_directory", "resource": f"{work}/**", "effect": "allow"},
                ],
                "shell": "/bin/bash",
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    prompt = (
        "Read MISSION.md first. Do the harness improvement task. "
        "Write output/candidates.json and reply with a one line summary."
    )
    argv = [
        config.opencode_bin(),
        "run",
        "--standalone",
        "--model",
        model,
        "--format",
        "json",
        "--auto",
        "--title",
        "hbench proposer",
    ]
    if agent:
        argv += ["--agent", agent]
    argv.append(prompt)
    env = dict(__import__("os").environ)
    for key in ("OPENCODE_SESSION_ID", "OPENCODE", "OPENCODE_TERMINAL", "AI_AGENT", "PWD", "OLDPWD"):
        env.pop(key, None)
    started = time.monotonic()
    try:
        proc = subprocess.run(
            argv,
            cwd=str(work),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout if timeout and timeout > 0 else None,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    path = output / "candidates.json"
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    raw = doc.get("candidates")
    if not isinstance(raw, list):
        return None
    result = []
    for item in raw[:2]:
        if not isinstance(item, dict):
            continue
        components = dict(base.components)
        incoming = item.get("components")
        if isinstance(incoming, dict):
            for key in components:
                if isinstance(incoming.get(key), str):
                    components[key] = incoming[key]
        edits = item.get("edits") if isinstance(item.get("edits"), list) else []
        assets = {}
        incoming_assets = item.get("assets")
        if isinstance(incoming_assets, dict):
            for key, value in list(incoming_assets.items())[:12]:
                if isinstance(key, str) and isinstance(value, str) and _safe_asset_path(key):
                    assets[key] = value[:30000]
        label = _slug(str(item.get("label", "model")))
        if not _safe_harness(components, assets):
            continue
        if not _small_refinement(base, components, assets, edits):
            continue
        result.append(
            Harness(
                components=components,
                label=f"model-{label}",
                edits=tuple(str(edit) for edit in edits[:8]),
                assets=assets,
            )
        )
    return result or None


def _safe_asset_path(path: str) -> bool:
    if not path or path.startswith("/") or ".." in Path(path).parts:
        return False
    return path.startswith(("sub_agents/", "scripts/", "plugin/", "mcp/"))


def _safe_harness(components: dict, assets: dict | None = None) -> bool:
    """Reject harness edits that leak raw outcomes or grader verdicts."""
    blob = "\n".join(str(value) for value in components.values())
    blob += "\n" + "\n".join(str(value) for value in (assets or {}).values())
    bad = (
        r"(?i)\bscore\s*[:=]?\s*\d{1,3}\b",
        r"(?i)\bflag\{[^}]+\}",
    )
    return not any(re.search(pattern, blob) for pattern in bad)


def _small_refinement(
    base: Harness, components: dict, assets: dict, edits: list
) -> bool:
    """Keep k updates as small refinements on top of the existing harness.

    A candidate may change at most two components, may not delete most of an
    existing component, and may add only two short edits and one small asset.
    This prevents a k round from overloading the project harness.
    """
    changed = 0
    for key, old in base.components.items():
        new = components.get(key, old)
        if new == old:
            continue
        changed += 1
        old_len = len(str(old or ""))
        new_len = len(str(new or ""))
        if new_len > max(old_len + 1200, int(old_len * 1.25)):
            return False
        if old_len > 200 and new_len < int(old_len * 0.6):
            return False
    if changed > 2:
        return False
    if len(edits) > 2:
        return False
    if any(len(str(edit or "")) > 240 for edit in edits):
        return False
    if len(assets) > 1:
        return False
    if any(len(str(value or "")) > 6000 for value in assets.values()):
        return False
    return True


def seed_from_library(library: ImprovementLibrary, domain: DomainPack, task: Task) -> Harness:
    """Base harness for a task plus general library lessons, never raw outputs."""
    base = build_base(domain, task)
    entries = library.entries()
    if not entries:
        return base
    memory = base.components.get("memory", "")
    lessons = []
    for entry in entries:
        if entry.lesson and entry.lesson not in lessons:
            lessons.append(entry.lesson)
    if lessons:
        memory = (memory.rstrip() + "\n" if memory.strip() else "") + "\n".join(f"- {item}" for item in lessons[:8])
    components = dict(base.components)
    components["memory"] = memory
    return Harness(components=components, label="library-seeded")
