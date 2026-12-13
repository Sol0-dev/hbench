"""Persist the best benchmark harness and its generated assets.

Adoption is explicit with --adopt, and the /hbench command defaults to the
current project. It writes the active AGENTS.md in the launched project, never
in the global OpenCode AGENTS.md. Global adoption updates global OpenCode
settings directly: instructions, agents, plugins, and MCP servers.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

from . import history, standards
from .domains import DomainPack
from .harness import Harness


def _best_harness(task_runs: list[dict]) -> Harness:
    best = None
    best_score = -1
    memory: list[str] = []
    edits: list[str] = []
    assets: dict[str, str] = {}
    for run in task_runs:
        components = run.get("best_harness") or {}
        if not components:
            continue
        if int(run.get("best_score", 0)) > best_score:
            best = components
            best_score = int(run.get("best_score", 0))
            assets = dict(run.get("best_assets") or {})
        for line in str(components.get("memory", "")).splitlines():
            line = line.strip()
            if line.startswith("- ") and line not in memory:
                memory.append(line)
        history = run.get("harness_history") or []
        for edit in history[-1].get("edits", []) if history else []:
            if edit not in edits:
                edits.append(edit)
    if best is None:
        return Harness(components={}, label="empty")
    components = dict(best)
    if memory:
        components["memory"] = "\n".join(memory)
    return Harness(components=components, label="adopted", edits=tuple(edits), assets=assets)


def _block(marker: str, body: str) -> str:
    return (
        f"<!-- hbench:start {marker} -->\n"
        f"{body.strip()}\n"
        f"<!-- hbench:end {marker} -->\n"
    )


def _merge(path: Path, marker: str, body: str) -> None:
    text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    start = f"<!-- hbench:start {marker} -->"
    end = f"<!-- hbench:end {marker} -->"
    block = _block(marker, body)
    if start in text and end in text:
        before, _, rest = text.partition(start)
        _, _, after = rest.partition(end)
        text = before + block + after.lstrip("\n")
    else:
        text = (text.rstrip() + "\n\n" if text.strip() else "") + block
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


PROJECT_START = "<!-- project:start agent-guidance -->"
PROJECT_END = "<!-- project:end agent-guidance -->"
MAX_PROJECT_BLOCK_CHARS = 40_000


def _strip_managed_blocks(text: str) -> str:
    """Remove every managed guidance block plus stale or unterminated markers.

    Older adoptions could leave many blocks in one AGENTS.md, or an opening
    marker with no closing marker. User text before the first opening marker and
    after the last closing marker is kept. Everything between them is managed,
    so dropping it makes adoption idempotent and repairs files that already grew.
    """
    first = text.find(PROJECT_START)
    if first != -1:
        last_end = text.rfind(PROJECT_END)
        text = text[:first] + text[last_end + len(PROJECT_END):] if last_end > first else text[:first]
    if PROJECT_START in text:
        text = text[: text.index(PROJECT_START)]
    text = text.replace(PROJECT_END, "")
    return text.rstrip() + "\n" if text.strip() else ""


def _strip_legacy_hbench(text: str) -> str:
    # Remove our own old benchmark blocks. Never touch other user content.
    return re.sub(
        r"<!-- hbench:start .*? -->.*?<!-- hbench:end .*? -->\n?",
        "",
        text,
        flags=re.S,
    )


def _clean_project_line(line: str) -> str:
    low = line.lower()
    blocked = (
        "benchmark",
        "hbench",
        "harness2",
        "owasp",
        "top 10",
        "grader",
        "rubric",
        "candidate",
        "run id",
        "task id",
    )
    if any(word in low for word in blocked):
        return ""
    line = history.sanitize(line)
    line = re.sub(r"(?i)\b(MESH_TOKEN|OPENCODE_API_KEY|API_KEY|APIKEY|SECRET|TOKEN)\b\s*[:=]\s*\S+", r"\1=[redacted]", line)
    line = re.sub(r"https?://\S+", "[link]", line)
    line = re.sub(r"\blab://\S+", "[target]", line)
    line = re.sub(r"(?i)\b(?:flag|ctf)\{[^}\s]{3,}\}", "[flag]", line)
    return line


def _clean_project_body(text: str) -> str:
    lines = []
    for line in str(text or "").splitlines():
        cleaned = _clean_project_line(line)
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines).strip()


def apply_project_guidance(*, project_root: Path, task_runs: list[dict]) -> dict:
    """Merge reusable harness guidance into the current project only.

    The project AGENTS.md keeps all user content. Only one marked block is
    replaced. No run id, task id, k, candidate, score, flag, target, domain,
    standard, benchmark, global config, or OpenCode root file is written.
    """
    harness = _best_harness(task_runs)
    if not harness.components:
        return {"scope": "project", "path": "", "note": "no completed harness to adopt"}
    body = _clean_project_body(harness.render_project())
    if not body.startswith("# PROJECT GUIDANCE"):
        body = "# PROJECT GUIDANCE\n\n" + body
    if len(body) > MAX_PROJECT_BLOCK_CHARS:
        body = (
            body[:MAX_PROJECT_BLOCK_CHARS]
            + "\n\n[truncated: managed guidance exceeded the project block limit]\n"
        )
    root = Path(project_root)
    # Remove only files generated by earlier hbench adoptions. User files with
    # other names, and the rest of the project, are left untouched.
    legacy = root / ".opencode" / "harness2"
    if legacy.is_dir():
        shutil.rmtree(legacy, ignore_errors=True)
    skills_dir = root / ".opencode" / "skills"
    if skills_dir.is_dir():
        for old_skill in skills_dir.glob("hbench-*"):
            if old_skill.is_dir():
                shutil.rmtree(old_skill, ignore_errors=True)
    path = root / "AGENTS.md"
    text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    text = _strip_legacy_hbench(text)
    text = _strip_managed_blocks(text)
    block = f"{PROJECT_START}\n{body.strip()}\n{PROJECT_END}\n"
    text = (text.rstrip() + "\n\n" if text.strip() else "") + block
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")

    written = [str(path)]
    # Improve the OpenCode harness in the current project. Only create files
    # that are absent or already managed by this harness. Never overwrite or
    # delete unrelated user files.
    agent_path = root / ".opencode" / "agents" / "evidence-reviewer.md"
    agent_body = """---
description: Review evidence for gaps before the final report
mode: subagent
---
Check that every finding has a concrete request or command, an observed response,
a reproduction, a severity that matches the impact, and a clear category.
Return a short list of gaps. Do not invent findings.

<!-- project:start agent-guidance -->
"""
    if _write_managed(agent_path, agent_body):
        written.append(str(agent_path))

    skill_path = root / ".opencode" / "skills" / "security-evidence" / "SKILL.md"
    skill_body = """---
name: security-evidence
description: Reusable evidence and reporting method for this project
---
# Security evidence

## When to use
Use this when the work needs reproducible security evidence.

## Method
- Map the reachable surface before testing.
- Test one variable at a time and record the exact request or command.
- Save the observed response, status, headers, or output under artifacts/raw/.
- Separate confirmed issues from unverified leads.
- Reproduce an effect before marking it confirmed.
- Keep payloads benign, reversible, and inside the authorized scope.

## Output
- Write artifacts/findings.json with reproducible evidence.
- Write artifacts/report.md with Scope, Method, Findings, Evidence, and Limitations.

<!-- project:start agent-guidance -->
"""
    if _write_managed(skill_path, skill_body):
        written.append(str(skill_path))

    lessons_path = root / PROJECT_LESSONS
    if _merge_project_lessons(lessons_path, _lessons_from_harness(harness)):
        written.append(str(lessons_path))
    harness_path = _write_project_harness(root, harness)
    if harness_path:
        written.append(harness_path)

    return {
        "scope": "project",
        "path": str(path),
        "paths": written,
        "harness_id": harness.id,
        "components": sorted(harness.components),
    }


def _write_managed(path: Path, body: str) -> bool:
    marker = "<!-- project:start agent-guidance -->"
    if path.is_file():
        existing = path.read_text(encoding="utf-8", errors="replace")
        if "project:start agent-guidance" not in existing:
            return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body.rstrip() + "\n", encoding="utf-8")
    return True


PROJECT_LESSONS = Path(".opencode") / "agent-harness" / "lessons.md"
PROJECT_HARNESS = Path(".opencode") / "agent-harness" / "harness.json"


def _lessons_from_harness(harness: Harness) -> list[str]:
    raw = []
    raw.extend(str(harness.components.get("memory", "")).splitlines())
    raw.extend(str(edit) for edit in harness.edits)
    lessons: list[str] = []
    for line in raw:
        line = re.sub(r"(?im)^\s*-?\s*Round\s+\d+[^:\n]*:\s*", "", line).strip("- ").strip()
        if not line:
            continue
        cleaned = _clean_project_line(line)
        if not cleaned:
            continue
        cleaned = cleaned.strip("- ").strip()
        if cleaned and cleaned not in lessons:
            lessons.append(cleaned)
    return lessons[:30]


def _merge_project_lessons(path: Path, lessons: list[str]) -> bool:
    marker = "<!-- project:start agent-guidance -->"
    if path.is_file():
        existing = path.read_text(encoding="utf-8", errors="replace")
        if existing.strip() and marker not in existing:
            return False
        raw_bullets = [
            line.strip()[2:].strip()
            for line in existing.splitlines()
            if line.strip().startswith("- ")
        ]
    else:
        raw_bullets = []
    bullets: list[str] = []
    for raw in raw_bullets + list(lessons):
        cleaned = re.sub(r"(?im)^\s*-?\s*Round\s+\d+[^:\n]*:\s*", "", str(raw)).strip("- ").strip()
        cleaned = _clean_project_line(cleaned).strip("- ").strip()
        if cleaned and cleaned not in bullets:
            bullets.append(cleaned)
    body = ["# AGENT HARNESS LESSONS", ""]
    body.extend(f"- {lesson}" for lesson in bullets[:40])
    body += ["", marker, ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(body), encoding="utf-8")
    return True


def load_project_lessons(project_root: Path) -> list[str]:
    path = Path(project_root) / PROJECT_LESSONS
    if not path.is_file():
        return []
    lessons = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line.startswith("- "):
            value = line[2:].strip()
            if value and value not in lessons:
                lessons.append(value)
    return lessons[:30]


def _write_project_harness(project_root: Path, harness: Harness) -> str:
    path = Path(project_root) / PROJECT_HARNESS
    if path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return ""
        if existing.get("managed") != "agent-harness":
            return ""
    components = {
        key: _clean_project_body(value)
        for key, value in harness.project_components().items()
        if isinstance(value, str)
    }
    doc = {"managed": "agent-harness", "components": components}
    _write_json(path, doc)
    return str(path)


def _write_json(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(doc, indent=2) + "\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _load_json(path: Path) -> dict:
    if not path.is_file():
        return {"$schema": "https://opencode.ai/config.json"}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"$schema": "https://opencode.ai/config.json"}


def _frontmatter(name: str, body: str) -> str:
    if body.lstrip().startswith("---"):
        return body
    return (
        "---\n"
        "mode: subagent\n"
        f"description: Generated hbench subagent {name}\n"
        "---\n\n"
        f"{body.strip()}\n"
    )


def _install_asset(
    *,
    rel: str,
    content: str,
    run_dir: Path,
    project_root: Path,
    config_home: Path,
    global_scope: bool,
) -> list[str]:
    paths: list[str] = []
    asset_path = run_dir / "assets" / rel
    asset_path.parent.mkdir(parents=True, exist_ok=True)
    asset_path.write_text(content, encoding="utf-8")
    paths.append(str(asset_path))
    if os.name != "nt" and rel.startswith(("scripts/", "mcp/")) and rel.endswith((".py", ".sh")):
        asset_path.chmod(asset_path.stat().st_mode | 0o111)

    parts = Path(rel).parts
    if not parts:
        return paths
    root = config_home / "opencode" if global_scope else project_root / ".opencode"
    if parts[0] == "sub_agents" and len(parts) >= 3:
        target = root / "agents" / f"{parts[1]}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_frontmatter(parts[1], content), encoding="utf-8")
        paths.append(str(target))
    elif parts[0] == "plugin" and len(parts) >= 2:
        target = root / "plugin" / parts[-1]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        paths.append(str(target))
    return paths


def _install_mcp(
    *,
    run_dir: Path,
    project_root: Path,
    config_home: Path,
    global_scope: bool,
    run_id: str,
    assets: dict[str, str],
) -> list[str]:
    paths: list[str] = []
    servers = {name: body for name, body in assets.items() if name.startswith("mcp/")}
    if not servers:
        return paths
    config_path = (config_home / "opencode" / "opencode.json") if global_scope else (project_root / "opencode.json")
    doc = _load_json(config_path)
    mcp = doc.setdefault("mcp", {})
    if not isinstance(mcp, dict):
        mcp = {}
        doc["mcp"] = mcp
    table = mcp.setdefault("servers", {})
    if not isinstance(table, dict):
        table = {}
        mcp["servers"] = table
    for rel, body in servers.items():
        name = Path(rel).stem
        script = run_dir / "assets" / rel
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(body, encoding="utf-8")
        if os.name != "nt":
            script.chmod(script.stat().st_mode | 0o111)
        server_name = f"hbench_{name}".replace("-", "_")
        table[server_name] = {
            "type": "local",
            "command": [sys.executable, str(script)],
            "enabled": True,
        }
        paths.append(str(script))
    _write_json(config_path, doc)
    paths.append(str(config_path))
    return paths


def _install_instructions(*, config_home: Path, harness_agents: Path) -> list[str]:
    path = config_home / "opencode" / "opencode.json"
    doc = _load_json(path)
    values = doc.get("instructions")
    if not isinstance(values, list):
        values = []
    harness = str(harness_agents)
    if harness not in values:
        values.append(harness)
    doc["instructions"] = values
    _write_json(path, doc)
    return [str(path)]




def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:70] or "task"


def _skills(
    *,
    task_runs: list[dict],
    domain: DomainPack,
    standard: standards.Standard,
    project_root: Path,
    config_home: Path,
    global_scope: bool,
) -> list[str]:
    paths: list[str] = []
    root = (config_home / "opencode" / "skills") if global_scope else (project_root / ".opencode" / "skills")
    for task in task_runs:
        task_id = str(task.get("task_id", ""))
        if not task_id:
            continue
        title = str(task.get("title", task_id))
        objective = str(task.get("objective", "")).strip()
        name = f"hbench-{domain.id}-{_slug(task_id)}"
        components = task.get("best_harness") or {}
        memory = str(components.get("memory", "")).strip()
        steps = []
        for attempt in task.get("attempts", []):
            for item in attempt.get("transcript") or []:
                if item.get("type") != "tool":
                    continue
                raw = item.get("input")
                if isinstance(raw, dict):
                    value = raw.get("command") or raw.get("path") or raw.get("url") or json.dumps(raw, ensure_ascii=False)
                else:
                    value = str(raw or "")
                value = history.sanitize(value)
                if value and value not in steps:
                    steps.append(value)
                if len(steps) >= 30:
                    break
            if len(steps) >= 30:
                break
        lines = [
            "---",
            f"name: {name}",
            f"description: Apply the adopted {title} playbook for {domain.name.lower()} work, including bug bounty and security assessments.",
            "---",
            "",
            f"# {title}",
            "",
            "## When to use",
            f"Use this playbook for {domain.name.lower()} tasks similar to this goal.",
            "",
            "## Objective",
            objective or title,
            "",
            "## Procedure",
        ]
        if memory:
            lines.extend(memory.splitlines())
        else:
            lines.append("- Follow the evidence contract and keep the probe focused.")
        lines += [
            "",
            "## Evidence contract",
            "- Save exact commands, requests, and observed responses under artifacts/raw/.",
            "- Write findings.json and report.md with reproducible evidence.",
            f"- Map each finding to {standard.name}.",
            "",
            "## Guardrails",
            str(components.get("guardrails", "- Authorized scope only.")),
            "",
            "## Prior method steps",
        ]
        lines.extend(f"- `{step}`" for step in steps) if steps else lines.append("- No prior steps recorded.")
        d = root / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
        paths.append(str(d / "SKILL.md"))
    return paths


def _collect_flags(task_runs: list[dict], scope: str, selected: list[str] | None = None) -> list[dict]:
    if scope == "none":
        return []
    wanted = {
        str(getattr(item, "id", item)).strip()
        for item in (selected or [])
        if str(getattr(item, "id", item)).strip()
    }
    rows: list[dict] = []
    for task in task_runs:
        task_id = str(task.get("task_id", ""))
        if scope == "specific" and wanted and task_id not in wanted:
            continue
        seen = set()
        for attempt in task.get("attempts", []):
            judge = attempt.get("judge") or {}
            found = str(judge.get("flag") or "")
            if not found:
                for item in judge.get("findings") or []:
                    text = " ".join(str(item.get(key, "")) for key in ("evidence", "reproduction", "title", "impact"))
                    match = __import__("re").search(r"(?:flag|ctf)\{[^}\s]{3,}\}", text, __import__("re").I)
                    if match:
                        found = match.group(0)
                        break
            if found and found not in seen:
                seen.add(found)
                rows.append(
                    {
                        "task_id": task_id,
                        "title": task.get("title", ""),
                        "k": attempt.get("k"),
                        "candidate": attempt.get("candidate"),
                        "flag": found,
                    }
                )
    return rows


def apply(
    *,
    run_id: str,
    domain: DomainPack,
    standard: standards.Standard,
    task_runs: list[dict],
    scope: str,
    project_root: Path,
    config_home: Path,
    flags: str = "all",
    flag_tasks: list[str] | None = None,
) -> dict:
    scope = (scope or "none").lower()
    if scope not in ("project", "global", "both"):
        return {"scope": "none", "paths": [], "attached": []}
    harness = _best_harness(task_runs)
    if not harness.components:
        return {"scope": scope, "paths": [], "attached": [], "note": "no completed harness to adopt"}
    captured = _collect_flags(task_runs, flags, flag_tasks)
    result = apply_project_guidance(project_root=Path(project_root), task_runs=task_runs)
    paths = [result["path"]] if result.get("path") else []
    note = ""
    if scope in ("global", "both"):
        # The project is the target. Global OpenCode config and global harness
        # files are intentionally left untouched.
        note = "global adoption is disabled; only the current project was changed"
    return {
        "scope": "project" if paths else scope,
        "paths": paths,
        "attached": [],
        "harness_id": harness.id,
        "score": max((int(r.get("best_score", 0)) for r in task_runs), default=0),
        "assets": [],
        "flags": captured,
        "note": note,
    }


def _flags_doc(run_id: str, captured: list[dict]) -> str:
    lines = [
        "# Captured flags",
        "",
        f"Run: {run_id}",
        "",
        "These flags were captured during the benchmark. They are written only after",
        "adoption and are not visible during the benchmark rounds.",
        "",
    ]
    if not captured:
        lines.append("_No flags captured._")
    for item in captured:
        lines.append(f"- `{item['task_id']}` k{item['k']}: `{item['flag']}`")
    return "\n".join(lines) + "\n"
