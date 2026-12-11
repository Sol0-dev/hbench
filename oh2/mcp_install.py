"""Install the read only hbench MCP without touching any other MCP server."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

from . import config


def _path(raw: str | None = None) -> Path:
    return Path(raw).expanduser() if raw else config.CONFIG_HOME / "opencode" / "opencode.json"


def _load(path: Path) -> dict:
    if not path.is_file():
        return {"$schema": "https://opencode.ai/config.json"}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"{path} is not valid JSON: {exc}") from exc


def _write(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(doc, indent=2) + "\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def install(path: str | None = None) -> dict:
    target = _path(path)
    doc = _load(target)
    servers = doc.setdefault("mcp", {}).setdefault("servers", {})
    servers["hbench"] = {
        "type": "local",
        "command": [sys.executable, str(config.REPO_DIR / "hbench_mcp.py")],
        "environment": {"HBENCH_RUNS_DIR": str(config.DEFAULT_RUNS_DIR)},
        "enabled": True,
    }
    _write(target, doc)
    return {"config": str(target), "server": "hbench", "command": servers["hbench"]["command"]}


def uninstall(path: str | None = None) -> dict:
    target = _path(path)
    if not target.is_file():
        return {"config": str(target), "removed": False}
    doc = _load(target)
    servers = (doc.get("mcp") or {}).get("servers") or {}
    removed = servers.pop("hbench", None) is not None
    if removed:
        _write(target, doc)
    return {"config": str(target), "removed": removed}


def status(path: str | None = None) -> dict:
    target = _path(path)
    doc = _load(target)
    server = ((doc.get("mcp") or {}).get("servers") or {}).get("hbench")
    command = (server or {}).get("command") or []
    entry = command[-1] if command else ""
    return {
        "config": str(target),
        "installed": bool(server),
        "server": server or {},
        "entry_exists": bool(entry and Path(entry).is_file()),
    }
