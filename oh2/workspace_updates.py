"""Project-local selected harness updates.

The dashboard lets the user select harness updates from a run and submit them
to the current project. Selected updates are stored in the project, merged into
AGENTS.md, and shown in the workspace updates panel. Removing one rewrites the
project block and records a removal request for the next harness run.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

UPDATES_REL = Path(".opencode") / "agent-harness" / "selected-updates.json"
REMOVED_REL = Path(".opencode") / "agent-harness" / "removed-updates.json"
START = "<!-- project:start selected-updates -->"
END = "<!-- project:end selected-updates -->"


def _clean(text: str) -> str:
    value = str(text or "")
    value = re.sub(r"(?im)^\s*-?\s*Round\s+\d+[^:\n]*:\s*", "", value)
    value = re.sub(r"(?i)\b(?:flag|ctf)\{[^}\s]{3,}\}", "[flag]", value)
    return value.strip()


def _path(root: Path, rel: Path) -> Path:
    return Path(root) / rel


def _read_json(path: Path, default: dict) -> dict:
    if not path.is_file():
        return default
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default
    return doc if isinstance(doc, dict) else default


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


def _clean_update(item: dict) -> dict:
    return {
        "id": _clean(item.get("id"))[:120],
        "title": _clean(item.get("title"))[:160],
        "summary": _clean(item.get("summary"))[:500],
        "details": _clean(item.get("details"))[:3000],
        "task": _clean(item.get("task"))[:160],
        "k": int(item.get("k", 0) or 0),
        "edit": _clean(item.get("edit"))[:3000],
    }


def load(project_root: Path) -> dict:
    doc = _read_json(_path(project_root, UPDATES_REL), {"updates": []})
    updates = doc.get("updates")
    if not isinstance(updates, list):
        updates = []
    return {"updates": [_clean_update(item) for item in updates if isinstance(item, dict) and item.get("id")]}


def _rewrite_agents(project_root: Path, updates: list[dict]) -> None:
    path = Path(project_root) / "AGENTS.md"
    text = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
    lines = ["## SELECTED WORKSPACE UPDATES", ""]
    if updates:
        for item in updates:
            lines.append(f"- **{item.get('title') or 'Update'}** (k{item.get('k', 0)}): {item.get('summary') or item.get('edit', '')}")
    else:
        lines.append("- No selected updates.")
    block = START + "\n" + "\n".join(lines) + "\n" + END + "\n"
    if START in text and END in text:
        before, _, rest = text.partition(START)
        _, _, after = rest.partition(END)
        text = before + block + after.lstrip("\n")
    else:
        text = (text.rstrip() + "\n\n" if text.strip() else "") + block
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def apply(project_root: Path, updates: list[dict]) -> dict:
    """Merge newly selected updates into the workspace.

    A submitted request is never duplicated. Re-selecting the same id is a
    no-op replacement, so the user cannot submit the same request again.
    """
    merged = list(load(project_root).get("updates", []))
    positions = {item["id"]: index for index, item in enumerate(merged)}
    for item in updates:
        if not isinstance(item, dict):
            continue
        value = _clean_update(item)
        if not value["id"]:
            continue
        if value["id"] in positions:
            merged[positions[value["id"]]] = value
        else:
            positions[value["id"]] = len(merged)
            merged.append(value)
    doc = {"updates": merged}
    _write_json(_path(project_root, UPDATES_REL), doc)
    _rewrite_agents(project_root, merged)
    return doc


def remove(project_root: Path, update_id: str) -> dict:
    update_id = str(update_id or "").strip()
    doc = load(project_root)
    removed = [item for item in doc["updates"] if item["id"] == update_id]
    doc["updates"] = [item for item in doc["updates"] if item["id"] != update_id]
    _write_json(_path(project_root, UPDATES_REL), doc)
    _rewrite_agents(project_root, doc["updates"])
    if removed:
        path = _path(project_root, REMOVED_REL)
        previous = _read_json(path, {"removed": []})
        rows = previous.get("removed")
        if not isinstance(rows, list):
            rows = []
        rows.extend(removed)
        _write_json(path, {"removed": rows[-100:]})
    return doc
