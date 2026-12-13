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
        cue = f"{self.domain.name} | {task.focus} | {target}"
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
    (dest / "task.md").write_text(
        task.prompt(domain.name, target, target_kind, scope_note), encoding="utf-8"
    )
    if prior_lessons:
        (dest / "project-lessons.md").write_text(
            "# Project harness lessons\n\n"
            + "\n".join(f"- {lesson}" for lesson in prior_lessons)
            + "\n",
            encoding="utf-8",
        )
    (dest / "harness").mkdir(exist_ok=True)
    (dest / "harness" / "harness.json").write_text(
        json.dumps(harness.components, indent=2) + "\n", encoding="utf-8"
    )
    (dest / "harness" / "assets.json").write_text(
        json.dumps(harness.assets, indent=2) + "\n", encoding="utf-8"
    )
    (dest / "rollouts").mkdir(exist_ok=True)
    (dest / "deliverables").mkdir(exist_ok=True)
    for rollout in rollouts:
        label = _slug(str(rollout.get("candidate", "rollout")))
        lines = [
            f"# Rollout {label}",
            "",
            f"- score: {rollout.get('score')}",
            f"- status: {rollout.get('status')}",
            f"- duration_s: {rollout.get('duration_s')}",
            "",
            "## Reasoning",
        ]
        lines.extend(f"- {item}" for item in (rollout.get("reasoning") or [])[:20])
        lines += ["", "## Tool transcript"]
        for item in (rollout.get("transcript") or [])[-80:]:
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
        (dest / "rollouts" / f"{label}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        workspace = Path(str(rollout.get("workspace", "")))
        out = dest / "deliverables" / label
        out.mkdir(parents=True, exist_ok=True)
        for name in ("findings.json", "report.md"):
            for candidate in (workspace / "artifacts" / name, workspace / name):
                if candidate.is_file():
                    try:
                        (out / name).write_text(
                            candidate.read_text(encoding="utf-8", errors="replace"), encoding="utf-8"
                        )
                    except OSError:
                        pass
                    break
    lib = library.context_root()
    if lib:
        shutil.copytree(lib, dest / "library", dirs_exist_ok=True)
    (dest / "MISSION.md").write_text(
        f"""# Harness improvement mission

You are the harness improver, not the solver. Do not answer the task and do not
run the target. Read the evidence and edit the harness.

Inputs:
- context/task.md: the task the solver received
- context/rollouts/: solver reasoning, tool transcript, judge audit
- context/deliverables/: what the solver produced
- context/harness/harness.json: the current harness components
- context/library/: earlier adopted harnesses and lessons in this domain
- context/project-lessons.md: reusable lessons already adopted in this project

Write exactly one file: output/candidates.json

Schema:
{{
  "candidates": [
    {{
      "label": "short label",
      "edits": ["general lesson, no raw finding text"],
      "components": {{
        "systemprompt": "...",
        "guardrails": "...",
        "memory": "...",
        "tool_guidance": "...",
        "subagents": "...",
        "skills": "...",
        "scripts": "...",
        "plugins": "...",
        "strategy": "..."
      }},
      "assets": {{
        "sub_agents/<name>/AGENT.md": "subagent instructions",
        "scripts/<name>.py": "small helper script",
        "plugin/<name>.ts": "opencode plugin",
        "mcp/<name>.py": "small MCP server"
      }}
    }}
  ]
}}

Rules:
- You may rewrite any harness component: systemprompt, guardrails, memory, tool_guidance, subagents, skills, scripts, plugins, strategy.
- Produce two contrastive candidates: one invariant repair, one domain exploration.
- Preserve the output contract, scope guardrails, and general reuse; do not weaken safety boundaries.
- Never copy raw findings, flags, scores, secrets, or judge text into the harness.
- Do not include benchmark answers or verbatim evidence.
- Keep each component under 12000 characters.
""",
        encoding="utf-8",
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
