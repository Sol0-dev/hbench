"""Single-run lock for one benchmark request."""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path


def fingerprint(
    *,
    intent: str,
    domain: str,
    target: str,
    task_ids: list[str],
    k: int,
    model: str,
) -> str:
    body = "\n".join(
        [
            (intent or "").strip(),
            domain or "",
            target or "",
            ",".join(task_ids or []),
            str(k),
            model or "",
        ]
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:20]


def _path(root: Path, key: str) -> Path:
    return Path(root) / ".active" / f"{key}.json"


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _read(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return doc if isinstance(doc, dict) else {}


def active_other(root: Path, run_id: str = "") -> dict:
    """Return any other live benchmark lock for this store, regardless of key."""
    folder = Path(root) / ".active"
    if not folder.is_dir():
        return {}
    for path in sorted(folder.glob("*.json")):
        doc = _read(path)
        pid = int(doc.get("pid", 0) or 0)
        if not pid or not _alive(pid):
            continue
        if run_id and str(doc.get("run_id") or "") == run_id:
            continue
        return doc
    return {}


def acquire(root: Path, key: str, run_id: str, intent: str) -> tuple[bool, dict]:
    """Try to own one benchmark request.

    Returns (True, lock) when this process owns the request. Returns
    (False, existing) when another live process already owns it.
    """
    path = _path(root, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(3):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            existing = _read(path)
            pid = int(existing.get("pid", 0) or 0)
            if pid and _alive(pid):
                return False, existing
            if not pid:
                # The winner may not have written the file yet.
                time.sleep(0.2)
                existing = _read(path)
                pid = int(existing.get("pid", 0) or 0)
                if pid and _alive(pid):
                    return False, existing
                if not existing:
                    return False, {"pid": 0, "run_id": "", "state": "starting"}
            try:
                path.unlink()
            except OSError:
                pass
            continue
        lock = {
            "pid": os.getpid(),
            "run_id": run_id,
            "intent": (intent or "").strip()[:500],
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(lock, indent=2) + "\n")
        return True, lock
    return False, _read(path)


def release(root: Path, key: str, run_id: str) -> None:
    path = _path(root, key)
    existing = _read(path)
    if existing.get("run_id") and existing.get("run_id") != run_id:
        return
    try:
        path.unlink()
    except OSError:
        pass
