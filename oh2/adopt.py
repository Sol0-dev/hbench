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

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None
import shutil
import sys
import tempfile
from pathlib import Path

from . import history, standards
from .domains import DomainPack
from .harness import DEFAULT_ASSETS, Harness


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
ASSET_MAX_FILES = 12
ASSET_MAX_CHARS = 30_000
ASSET_SUFFIXES = (".md", ".py", ".sh", ".ts", ".js", ".mjs")


def _asset_target(key: str) -> Path | None:
    """Map a harness asset key to a real project file, or None when unsupported."""
    raw = str(key or "").replace("\\", "/").strip()
    while raw.startswith("./"):
        raw = raw[2:]
    if not raw or raw.startswith("/"):
        return None
    parts = [part for part in raw.split("/") if part]
    if not parts or any(part in (".", "..") for part in parts):
        return None
    head = parts[0].lower()
    if head in ("sub_agents", "subagents"):
        if len(parts) == 3 and parts[2].lower() == "agent.md":
            return Path(".opencode") / "agents" / f"{parts[1].replace('_', '-')}.md"
        return None
    if head in ("agents", "agent"):
        if len(parts) == 2 and parts[1].lower().endswith(".md"):
            return Path(".opencode") / "agents" / parts[1]
        if len(parts) == 3 and parts[2].lower() == "agent.md":
            return Path(".opencode") / "agents" / f"{parts[1].replace('_', '-')}.md"
        return None
    if head in ("skills", "skill"):
        if len(parts) == 3 and parts[2].lower() == "skill.md":
            return Path(".opencode") / "skills" / parts[1] / "SKILL.md"
        return None
    if head == "scripts":
        return Path(*parts) if len(parts) >= 2 else None
    if head in ("tool", "opencode_tool"):
        if len(parts) >= 2 and Path(parts[-1]).suffix.lower() in (".ts", ".js", ".mjs"):
            return Path(".opencode") / "tool" / Path(*parts[1:])
        return None
    if head in ("plugins", "plugin"):
        return Path(".opencode") / "plugin" / Path(*parts[1:]) if len(parts) >= 2 else None
    if head == "tools":
        return Path(*parts) if len(parts) >= 2 else None
    return None


def _asset_body(path: Path, body: str) -> str:
    """Add the managed marker as a comment valid for the target file type."""
    body = body.rstrip() + "\n"
    if "project:start agent-guidance" in body:
        return body
    if path.suffix == ".md":
        return body + "\n" + PROJECT_START + "\n"
    if path.suffix in (".py", ".sh", ".rb", ".pl"):
        return f"# {PROJECT_START}\n" + body
    if path.suffix in (".ts", ".js", ".mjs", ".cjs"):
        return f"// {PROJECT_START}\n" + body
    return body


MCP_CONFIG_PATH = Path(".opencode") / "opencode.jsonc"
MCP_MARK = "managed by hbench agent adoption"


def _strip_jsonc(text: str) -> str:
    lines: list[str] = []
    in_block = False
    for line in str(text or "").splitlines():
        stripped = line.strip()
        if in_block:
            if "*/" in stripped:
                in_block = False
            continue
        if stripped.startswith("/*"):
            if "*/" not in stripped:
                in_block = True
            continue
        if stripped.startswith("//"):
            continue
        lines.append(line)
    return "\n".join(lines)


def _mcp_servers(harness: Harness) -> dict[str, dict]:
    servers: dict[str, dict] = {}
    for key in sorted(harness.assets or {}):
        raw_key = str(key).replace("\\", "/")
        if not raw_key.lower().startswith("mcp/") or not raw_key.lower().endswith(".json"):
            continue
        name = Path(raw_key).stem
        if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
            continue
        try:
            doc = json.loads(str((harness.assets or {}).get(key) or ""))
        except (TypeError, ValueError):
            continue
        if not isinstance(doc, dict):
            continue
        server = doc.get("server") if isinstance(doc.get("server"), dict) else doc
        if not isinstance(server, dict):
            continue
        kind = str(server.get("type") or "")
        if kind == "local" and not server.get("command"):
            continue
        if kind == "remote" and not server.get("url"):
            continue
        if kind not in ("local", "remote"):
            continue
        servers[name] = server
    return servers


def _config_document(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    try:
        document = json.loads(_strip_jsonc(text))
    except (TypeError, ValueError):
        return {}
    return document if isinstance(document, dict) else {}


def _existing_project_permissions(root: Path, managed: Path) -> list[dict]:
    """Keep the project's own permission rules when the managed config adds a deny."""
    rules: list[dict] = []
    seen: set[str] = set()
    for candidate in (
        root / "opencode.json",
        root / "opencode.jsonc",
        root / ".opencode" / "opencode.json",
        root / ".opencode" / "opencode.jsonc",
    ):
        if candidate == managed or not candidate.is_file():
            continue
        document = _config_document(candidate)
        values = document.get("permissions")
        if not isinstance(values, list):
            continue
        for rule in values:
            if not isinstance(rule, dict):
                continue
            key = json.dumps(rule, sort_keys=True)
            if key in seen:
                continue
            seen.add(key)
            rules.append(rule)
    return rules


def _write_project_config(project_root: Path, harness: Harness) -> tuple[list[str], str]:
    """Write one managed project config that removes web search and adds MCP."""
    root = Path(project_root).expanduser().resolve()
    path = root / MCP_CONFIG_PATH
    document: dict = {}
    if path.is_file():
        text = path.read_text(encoding="utf-8", errors="replace")
        if MCP_MARK not in text:
            return [], f"left user owned {MCP_CONFIG_PATH.as_posix()} unchanged"
        try:
            loaded = json.loads(_strip_jsonc(text))
        except (TypeError, ValueError):
            loaded = {}
        if isinstance(loaded, dict):
            document = loaded
    document.setdefault("$schema", "https://opencode.ai/config.json")
    permissions = document.get("permissions")
    if not isinstance(permissions, list):
        permissions = _existing_project_permissions(root, path)
        document["permissions"] = permissions
    if not any(
        isinstance(rule, dict)
        and rule.get("action") == "websearch"
        and str(rule.get("effect") or "") == "deny"
        for rule in permissions
    ):
        permissions.append({"action": "websearch", "resource": "*", "effect": "deny"})
    servers = _mcp_servers(harness)
    if servers:
        mcp = document.get("mcp")
        if not isinstance(mcp, dict):
            mcp = {}
            document["mcp"] = mcp
        current = mcp.get("servers")
        if not isinstance(current, dict):
            current = {}
            mcp["servers"] = current
        current.update(servers)
    path.parent.mkdir(parents=True, exist_ok=True)
    header = f"// {MCP_MARK}. Remove this line to take ownership of the file.\n"
    path.write_text(header + json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return [str(path)], ""


COMPONENT_NAMES = (
    "systemprompt",
    "guardrails",
    "memory",
    "tool_guidance",
    "subagents",
    "skills",
    "scripts",
    "plugins",
    "strategy",
)


def _adoption_layout(agents_path: Path, written: list[str]) -> dict[str, list[str]]:
    """Map each harness component to the real files adoption wrote for it."""
    layout: dict[str, list[str]] = {name: [str(agents_path)] for name in COMPONENT_NAMES}
    for raw in written:
        path = Path(raw)
        if path.name == "AGENTS.md":
            continue
        text = path.as_posix()
        if "/agents/" in text:
            layout["subagents"].append(raw)
        elif "/skills/" in text:
            layout["skills"].append(raw)
        elif "/plugin/" in text:
            layout["plugins"].append(raw)
        elif "/tool/" in text or path.name == "opencode.jsonc":
            layout["tool_guidance"].append(raw)
        elif path.name == "lessons.md":
            layout["memory"].append(raw)
        elif "/scripts/" in text or "/tools/" in text:
            layout["scripts"].append(raw)
    return {name: sorted(dict.fromkeys(values)) for name, values in layout.items()}


def _write_project_assets(project_root: Path, harness: Harness) -> list[str]:
    """Write adopted subagents, skills, scripts, plugin, and tool files."""
    root = Path(project_root).expanduser().resolve()
    assets = dict(harness.assets or {})
    has_script = any(
        str(key).replace("\\", "/").lower().startswith("scripts/") for key in assets
    )
    if not has_script:
        for key, value in DEFAULT_ASSETS.items():
            if str(key).startswith("scripts/"):
                assets.setdefault(key, value)
    written: list[str] = []
    for key in sorted(assets):
        if len(written) >= ASSET_MAX_FILES:
            break
        target = _asset_target(key)
        if target is None:
            continue
        target_path = root / target
        if target_path.is_symlink():
            continue
        path = target_path.resolve()
        if root not in path.parents:
            continue
        if path.suffix.lower() not in ASSET_SUFFIXES:
            continue
        raw = str(assets.get(key) or "")
        if not raw.strip():
            continue
        body = history.sanitize_text(raw, ASSET_MAX_CHARS)
        path.parent.mkdir(parents=True, exist_ok=True)
        if _write_managed(path, _asset_body(path, body)):
            written.append(str(path))
    return written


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
    lock_path = root / ".hbench" / "adopt.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as lock:
        if fcntl is not None:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
            text = _strip_legacy_hbench(text)
            text = _strip_managed_blocks(text)
            block = f"{PROJECT_START}\n{body.strip()}\n{PROJECT_END}\n"
            text = (text.rstrip() + "\n\n" if text.strip() else "") + block
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        finally:
            if fcntl is not None:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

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
    adopted_assets = _write_project_assets(root, harness)
    written.extend(adopted_assets)
    config_paths, config_note = _write_project_config(root, harness)
    written.extend(config_paths)

    return {
        "scope": "project",
        "path": str(path),
        "paths": written,
        "assets": adopted_assets + config_paths,
        "layout": _adoption_layout(path, written),
        "warnings": [config_note] if config_note else [],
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
    doc = {
        "managed": "agent-harness",
        "components": components,
        "assets": sorted(str(name) for name in harness.assets),
    }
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
    paths = list(result.get("paths") or [])
    if not paths and result.get("path"):
        paths = [str(result["path"])]
    assets = list(result.get("assets") or [])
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
        "assets": assets,
        "layout": result.get("layout") or {},
        "warnings": list(result.get("warnings") or []),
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
