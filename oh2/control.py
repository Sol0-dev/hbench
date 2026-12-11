"""Cooperative run controls for pause, resume, and stop."""

from __future__ import annotations

import json
import time
from pathlib import Path


def path_for(run_dir: Path) -> Path:
    return Path(run_dir) / "control.json"


def read(run_dir: Path) -> dict:
    path = path_for(run_dir)
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return doc if isinstance(doc, dict) else {}


def write(run_dir: Path, action: str) -> dict:
    doc = {"action": action, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    path = path_for(run_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return doc


def clear(run_dir: Path) -> None:
    path_for(run_dir).unlink(missing_ok=True)


def wait_if_paused(run_dir: Path, on_pause=None, on_resume=None) -> str:
    """Block while paused. Return stop, resume, or empty."""
    paused = False
    while True:
        action = str(read(run_dir).get("action", ""))
        if action == "stop":
            if paused and on_resume:
                on_resume()
            return "stop"
        if action == "complete":
            if paused and on_resume:
                on_resume()
            return "complete"
        if action == "pause":
            if not paused:
                paused = True
                if on_pause:
                    on_pause()
            time.sleep(0.5)
            continue
        if paused and on_resume:
            on_resume()
        return "resume" if paused else ""
