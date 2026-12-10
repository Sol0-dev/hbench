"""Persist the best benchmark harness and its generated assets.

Adoption is explicit with --adopt, and the /hbench command defaults to the
current project. It writes the active AGENTS.md in the launched project, never
in the global OpenCode AGENTS.md. Global adoption updates global OpenCode
settings directly: instructions, agents, plugins, and MCP servers.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from . import standards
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


def _collect_flags(task_runs: list[dict], scope: str, selected: list[str] | None = None) -> list[dict]:
    if scope == "none":
        return []
    wanted = {item.strip() for item in (selected or []) if item.strip()}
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
    body = harness.render_guidance(domain, standard)
    if captured:
        body += "\n## CAPTURED FLAGS (visible only after adoption)\n"
        body += "\n".join(
            f"- `{item['task_id']}` k{item['k']}: `{item['flag']}`" for item in captured
        )
        body += "\n"
    record = {
        "run_id": run_id,
        "domain": domain.name,
        "standard": standard.name,
        "score": max((int(r.get("best_score", 0)) for r in task_runs), default=0),
        "components": harness.components,
        "assets": harness.assets,
        "edits": list(harness.edits),
        "flags": captured,
    }
    paths: list[str] = []
    attached: list[str] = []

    if scope in ("project", "both"):
        base = Path(project_root) / ".opencode" / "harness2" / run_id
        base.mkdir(parents=True, exist_ok=True)
        (base / "AGENTS.md").write_text(body, encoding="utf-8")
        (base / "harness.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        (base / "FLAGS.md").write_text(_flags_doc(run_id, captured), encoding="utf-8")
        _merge(Path(project_root) / "AGENTS.md", run_id, body)
        paths.extend([str(base / "AGENTS.md"), str(base / "harness.json"), str(Path(project_root) / "AGENTS.md")])
        for rel, content in harness.assets.items():
            attached.extend(
                _install_asset(
                    rel=rel, content=content, run_dir=base,
                    project_root=Path(project_root), config_home=Path(config_home), global_scope=False,
                )
            )
        attached.extend(
            _install_mcp(
                run_dir=base, project_root=Path(project_root), config_home=Path(config_home),
                global_scope=False, run_id=run_id, assets=harness.assets,
            )
        )

    if scope in ("global", "both"):
        base = Path(config_home) / "opencode" / "harness2" / run_id
        base.mkdir(parents=True, exist_ok=True)
        (base / "AGENTS.md").write_text(body, encoding="utf-8")
        (base / "harness.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        (base / "FLAGS.md").write_text(_flags_doc(run_id, captured), encoding="utf-8")
        paths.extend([str(base / "AGENTS.md"), str(base / "harness.json"), str(base / "FLAGS.md")])
        # Never write ~/.config/opencode/AGENTS.md. Activate through settings instead.
        attached.extend(_install_instructions(config_home=Path(config_home), harness_agents=base / "AGENTS.md"))
        for rel, content in harness.assets.items():
            attached.extend(
                _install_asset(
                    rel=rel, content=content, run_dir=base,
                    project_root=Path(project_root), config_home=Path(config_home), global_scope=True,
                )
            )
        attached.extend(
            _install_mcp(
                run_dir=base, project_root=Path(project_root), config_home=Path(config_home),
                global_scope=True, run_id=run_id, assets=harness.assets,
            )
        )

    return {
        "scope": scope,
        "paths": paths,
        "attached": attached,
        "harness_id": harness.id,
        "score": record["score"],
        "assets": sorted(harness.assets),
        "flags": captured,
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
