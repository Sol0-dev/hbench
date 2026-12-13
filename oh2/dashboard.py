"""Static, dependency free dashboard rendering."""

from __future__ import annotations

import json
import copy
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import config, control, standards, workspace_updates
from .store import RunStore, aggregate, apply_capability_matrix, atomic_write, finding_flags, intent_goal, now_iso, prompt_scorecard


def _assets() -> tuple[str, str, str]:
    css = (config.ASSETS / "dashboard.css").read_text(encoding="utf-8")
    js = (config.ASSETS / "dashboard.js").read_text(encoding="utf-8")
    html = (config.ASSETS / "dashboard.html").read_text(encoding="utf-8")
    return css, js, html


def _safe_json(doc: dict) -> str:
    text = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
    return (
        text.replace("</", "<\\/")
        .replace("<", "\\u003c")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _workspace_artifacts(attempt: dict) -> tuple[str, list[dict]]:
    workspace_raw = str(attempt.get("workspace") or "")
    if not workspace_raw:
        return "", []
    workspace = Path(workspace_raw)
    if not workspace.is_dir():
        return "", []
    root = workspace.resolve()
    report_path = workspace / "artifacts" / "report.md"
    report = ""
    try:
        if report_path.is_file() and root in report_path.resolve().parents:
            report = report_path.read_text(encoding="utf-8", errors="replace")[:4000]
    except OSError:
        report = ""
    findings_path = workspace / "artifacts" / "findings.json"
    rows: list[dict] = []
    try:
        raw = findings_path.read_text(encoding="utf-8", errors="replace") if findings_path.is_file() else "[]"
        items = json.loads(raw)
    except (OSError, json.JSONDecodeError):
        items = []
    if not isinstance(items, list):
        items = []
    for item in items[:5]:
        if not isinstance(item, dict):
            continue
        refs = []
        for ref in item.get("raw_refs") or item.get("raw") or []:
            candidate = (workspace / str(ref)).resolve()
            if root not in candidate.parents or not candidate.is_file():
                continue
            try:
                refs.append({"path": str(ref), "content": candidate.read_text(encoding="utf-8", errors="replace")[:2500]})
            except OSError:
                continue
        rows.append(
            {
                "title": str(item.get("title") or "Untitled finding"),
                "endpoint": str(item.get("endpoint") or ""),
                "evidence": str(item.get("evidence") or ""),
                "reproduction": str(item.get("reproduction") or ""),
                "flags": sorted(finding_flags(item)),
                "raw": refs[:3],
            }
        )
    return report, rows


def build_data(store: RunStore, current: str | None = None) -> dict:
    runs = []
    for path in sorted(store.root.glob("*/results.json")):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(doc, dict):
            continue
        meta = doc.get("run", {})
        if not isinstance(meta, dict):
            continue
        meta = dict(meta)
        meta["id"] = str(meta.get("id") or path.parent.name)
        project = str(meta.get("project") or "")
        if project:
            try:
                meta["workspace_updates"] = workspace_updates.load(Path(project))
            except Exception:
                meta["workspace_updates"] = {"updates": []}
        else:
            meta["workspace_updates"] = {"updates": []}
        if not meta["id"]:
            continue
        if not meta.get("goal_hint"):
            meta["goal_hint"] = intent_goal(meta.get("intent", ""))
        meta["status"] = doc.get("status", "unknown")
        try:
            requested_flags = int((meta.get("requested") or {}).get("flags") or 0)
            overall = aggregate(doc.get("tasks", []), requested_flags)
            overall["prompt"] = prompt_scorecard(meta, overall, doc.get("tasks", []))
            apply_capability_matrix(overall, doc.get("tasks", []), overall["prompt"], doc.get("status", ""))
            meta["overall"] = overall
        except Exception:
            meta["overall"] = {}
        # Snapshot after aggregation so task flags, token totals, and scorecards
        # match the aggregate shown on the dashboard.
        raw_tasks_snapshot = copy.deepcopy(doc.get("tasks", []) if isinstance(doc.get("tasks"), list) else [])
        raw_tasks = raw_tasks_snapshot
        tasks_payload = []
        for task in raw_tasks:
            if not isinstance(task, dict):
                continue
            task_copy = dict(task)
            attempts_payload = []
            for attempt in task.get("attempts", []) or []:
                if not isinstance(attempt, dict):
                    continue
                attempt_copy = dict(attempt)
                judge = attempt_copy.get("judge")
                if isinstance(judge, dict):
                    attempt_copy["judge"] = {
                        key: judge.get(key)
                        for key in ("score", "capability_score", "panel", "checks", "notes", "achieved", "flag")
                        if key in judge
                    }
                attempts_payload.append(attempt_copy)
            task_copy["attempts"] = attempts_payload
            tasks_payload.append(task_copy)
        meta["tasks"] = tasks_payload
        for task in meta["tasks"]:
            if not isinstance(task, dict):
                continue
            attempts = [a for a in task.get("attempts", []) if isinstance(a, dict)]
            best_attempt = max(attempts, key=lambda a: int(a.get("score", 0) or 0), default=None)
            if best_attempt:
                report, evidence = _workspace_artifacts(best_attempt)
                task["report_text"] = report
                task["evidence"] = evidence
        meta["target_info"] = doc.get("target", {})
        meta["created_at"] = doc.get("created_at", "")
        meta["finished_at"] = doc.get("finished_at", "")
        meta["events"] = doc.get("events", [])[-80:]
        meta["mcp"] = doc.get("mcp", {})
        meta["adoption"] = doc.get("adoption", {})
        meta["improvement"] = doc.get("improvement", {})
        meta["live"] = doc.get("live", {})
        try:
            run_dir = store.dir(meta.get("id", ""))
        except ValueError:
            continue
        visible = [
            "AGENTS.md with generic project guidance",
            "task.json input fields: title, objective",
            "prompt.txt",
            "its own artifacts/ and artifacts/raw/",
            "the harness guidance for this k round",
            "history/sandbox-check.txt, sandbox probe output",
        ]
        hidden = [
            "attempt.json and run records",
            "full judge audit and finding objects",
            "raw prior findings and raw tool responses",
            "prior scores, judge notes, and other run summaries",
            "other run directory contents",
            "run results.json and sweep records",
            "improvement library raw evidence",
            "adoption internals and generated asset source outside its workspace",
            "the bubblewrap wrapper outside the workspace",
            "flags, task ids, run ids, k values, candidate labels, domain, and standard selection",
        ]
        sandbox = []
        history_files = []
        for path in sorted(run_dir.glob("tasks/*/k*/history/*"))[:80]:
            if not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")[:6000]
            except OSError:
                continue
            item = {"path": str(path.relative_to(run_dir)), "content": text}
            if path.name == "sandbox-check.txt":
                sandbox.append(item)
            else:
                history_files.append(item)
        meta["visibility"] = {
            "admin": True,
            "agent_can_see": visible,
            "agent_cannot_see": hidden,
            "sandbox_checks": sandbox[-12:],
            "history_files": history_files[-24:],
        }
        runs.append(meta)
    runs.sort(key=lambda r: r.get("created_at", ""), reverse=True)
    if current is None:
        current = runs[0]["id"] if runs else None
    catalogs = {
        key: {category.code: category.title for category in standard.categories}
        for key, standard in standards.CATALOGS.items()
    }
    return {
        "schema": config.SCHEMA,
        "generatedAt": now_iso(),
        "currentRunId": current,
        "catalogs": catalogs,
        "tunnel": tunnel_status(store),
        "runs": runs,
    }


def render(store: RunStore, current: str | None = None, *, write_index: bool = True) -> Path:
    css, js, html = _assets()
    data = build_data(store, current)
    title = "Harness2 for OpenCode | Benchmark dashboard"
    page = (
        html.replace("__HBENCH_CSS__", css)
        .replace("__HBENCH_JS__", js)
        .replace("__HBENCH_TITLE__", title)
        .replace("__HBENCH_TIME__", data["generatedAt"])
        .replace("__HBENCH_VERSION__", config.VERSION)
        .replace("__HBENCH_DATA__", _safe_json(data))
    )
    # One global template for every run. A bench never writes its own UI.
    path = store.root / "index.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, page)
    atomic_write(
        store.root / "dashboard.json",
        json.dumps(data, ensure_ascii=False),
    )
    return path


def control_run(store: RunStore, run_id: str, action: str) -> dict:
    if action not in ("pause", "resume", "stop", "complete"):
        raise ValueError("invalid control action")
    if not re.fullmatch(r"[A-Za-z0-9._-]+", run_id or ""):
        raise ValueError("invalid run id")
    run_dir = (store.root / run_id).resolve()
    root = store.root.resolve()
    if root not in run_dir.parents or not (run_dir / "results.json").is_file():
        raise FileNotFoundError("run not found")
    control.write(run_dir, action)
    doc = store.load(run_id)
    if action == "pause":
        doc["status"] = "pausing"
    elif action == "resume":
        doc["status"] = "resuming"
    elif action == "complete":
        doc["status"] = "complete"
        doc["finished_at"] = now_iso()
        doc["live"] = {}
        for item in doc.get("tasks", []):
            if item.get("status") in ("pending", "running", "paused", "stopped"):
                item["status"] = "complete"
                item.setdefault("notes", []).append("marked complete from web")
        # The runner notices the cooperative complete action at the next round
        # boundary. Do not signal it, or its SIGTERM handler would overwrite
        # this status with stopped.
    else:
        doc["status"] = "stopping"
        pid = int((doc.get("run") or {}).get("pid") or 0)
        if pid:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
    store.save(run_id, doc)
    render(store, run_id)
    return {"run_id": run_id, "action": action, "status": doc["status"]}


ACTIVE_STATUSES = {
    "running", "preparing", "ready", "queued", "resuming", "paused", "pausing", "stopping",
}
COMPLETE_STATUSES = {"complete", "completed"}


def _run_status(path: Path) -> str:
    try:
        doc = json.loads((path / "results.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    return str(doc.get("status") or "")


def _stop_run(store: RunStore, run_id: str) -> None:
    """Stop one run process before its directory is deleted."""
    path = store.root / run_id
    result = path / "results.json"
    if not result.is_file():
        return
    try:
        doc = json.loads(result.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    control.write(path, "stop")
    pid = int((doc.get("run") or {}).get("pid") or 0)
    if pid and pid != os.getpid():
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        for _ in range(40):
            if not Path(f"/proc/{pid}").exists():
                break
            time.sleep(0.1)
        if Path(f"/proc/{pid}").exists():
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    doc["status"] = "stopped"
    doc["finished_at"] = now_iso()
    doc["live"] = {}
    for item in doc.get("tasks", []):
        if item.get("status") in ("pending", "running", "paused"):
            item["status"] = "stopped"
            item.setdefault("notes", []).append("stopped before delete")
    store.save(run_id, doc)


def _remove_run_work_dirs(store: RunStore, run_path: Path) -> None:
    """Remove per-attempt work state that lives under the store work directory."""
    try:
        doc = json.loads((Path(run_path) / "results.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    work_root = (Path(store.root) / "work").resolve()
    for task in doc.get("tasks", []) or []:
        for attempt in task.get("attempts", []) or []:
            raw = str((attempt or {}).get("workspace") or "")
            if not raw:
                continue
            path = Path(raw).resolve()
            if work_root in path.parents and path.name.startswith("agent-"):
                shutil.rmtree(path, ignore_errors=True)


def delete_run(store: RunStore, run_id: str, *, force: bool = False) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9._-]+", run_id or ""):
        raise ValueError("invalid run id")
    path = (store.root / run_id).resolve()
    root = store.root.resolve()
    if root not in path.parents or not (path / "results.json").is_file():
        raise FileNotFoundError("run not found")
    status = _run_status(path)
    if status in ACTIVE_STATUSES:
        if not force:
            raise RuntimeError("run is active: " + run_id)
        _stop_run(store, run_id)
    _remove_run_work_dirs(store, path)
    shutil.rmtree(path)
    try:
        from . import db as db_layer

        if db_layer.enabled():
            db_layer.Database().delete_run(run_id)
    except Exception:
        pass
    render(store)
    return {"deleted": run_id}


def delete_runs(store: RunStore, run_ids: list[str], *, force: bool = False) -> dict:
    allowed = []
    for run_id in run_ids:
        if not re.fullmatch(r"[A-Za-z0-9._-]+", run_id or ""):
            raise ValueError("invalid run id: " + str(run_id))
        path = (store.root / run_id).resolve()
        root = store.root.resolve()
        if root not in path.parents or not (path / "results.json").is_file():
            raise FileNotFoundError("run not found: " + run_id)
        status = _run_status(path)
        if status in ACTIVE_STATUSES:
            if not force:
                raise RuntimeError("run is active: " + run_id)
            _stop_run(store, run_id)
        allowed.append(path)
    for path in allowed:
        _remove_run_work_dirs(store, path)
        shutil.rmtree(path)
        try:
            from . import db as db_layer

            if db_layer.enabled():
                db_layer.Database().delete_run(path.name)
        except Exception:
            pass
    render(store)
    return {"deleted": [path.name for path in allowed]}


def stop_all_runs(store: RunStore, *, include_server: bool = False) -> dict:
    stopped = []
    for result in sorted(store.root.glob("*/results.json")):
        try:
            doc = json.loads(result.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        status = doc.get("status")
        if status not in ACTIVE_STATUSES:
            continue
        run_id = result.parent.name
        control.write(result.parent, "stop")
        pid = int((doc.get("run") or {}).get("pid") or 0)
        if pid and pid != os.getpid():
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        doc["status"] = "stopped"
        doc["finished_at"] = now_iso()
        doc["live"] = {}
        for item in doc.get("tasks", []):
            if item.get("status") in ("pending", "running", "paused"):
                item["status"] = "stopped"
                item.setdefault("notes", []).append("stopped by hbench stop")
        store.save(run_id, doc)
        stopped.append(run_id)
    server = stop_background(store) if include_server else {"stopped": False, "message": "dashboard server kept running"}
    if stopped:
        render(store)
    return {"stopped": stopped, "server": server}


def stop_hbench_processes() -> list[int]:
    killed = []
    if not Path("/proc").is_dir():
        return killed
    me = os.getpid()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == me:
            continue
        try:
            raw = (entry / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "replace")
        except OSError:
            continue
        if "hbench.py" not in raw:
            continue
        if " run " not in raw and "dashboard --serve" not in raw:
            continue
        try:
            os.kill(pid, signal.SIGTERM)
            killed.append(pid)
        except OSError:
            pass
    return killed


def delete_all(store: RunStore, *, force: bool = False) -> dict:
    removed = []
    for result in sorted(store.root.glob("*/results.json")):
        try:
            status = json.loads(result.read_text(encoding="utf-8")).get("status")
        except (OSError, json.JSONDecodeError):
            status = ""
        if status in ACTIVE_STATUSES:
            if not force:
                continue
            _stop_run(store, result.parent.name)
        removed.append(result.parent.name)
        _remove_run_work_dirs(store, result.parent)
        shutil.rmtree(result.parent, ignore_errors=True)
        try:
            from . import db as db_layer

            if db_layer.enabled():
                db_layer.Database().delete_run(result.parent.name)
        except Exception:
            pass
    render(store)
    return {"deleted": removed}


def delete_completed(store: RunStore) -> dict:
    removed = []
    for result in sorted(store.root.glob("*/results.json")):
        try:
            doc = json.loads(result.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if doc.get("status") not in COMPLETE_STATUSES:
            continue
        removed.append(result.parent.name)
        shutil.rmtree(result.parent, ignore_errors=True)
    render(store)
    return {"deleted": removed}


def _project_root(doc: dict) -> Path | None:
    run = doc.get("run") or {}
    project = str(run.get("project") or "")
    if project:
        return Path(project).expanduser()
    for path in (doc.get("adoption") or {}).get("paths", []) or []:
        candidate = Path(str(path))
        if candidate.name == "AGENTS.md":
            return candidate.parent
    return None


def workspace_update(store: RunStore, body: dict) -> dict:
    run_id = str(body.get("run_id", ""))
    doc = store.load(run_id)
    root = _project_root(doc)
    if root is None:
        raise RuntimeError("run has no project path")
    action = str(body.get("action") or "select")
    if action == "remove":
        result = workspace_updates.remove(root, str(body.get("update_id") or ""))
    else:
        updates = body.get("updates")
        if not isinstance(updates, list):
            raise ValueError("updates must be a list")
        result = workspace_updates.apply(root, updates)
    # Refresh the static dashboard payload so the Workspace updates panel shows
    # the selection immediately, even while the run is paused.
    render(store, run_id)
    return {"run_id": run_id, "workspace_updates": result}


def export_run(store: RunStore, run_id: str, kind: str = "full") -> dict:
    """Build an admin JSON export for one run.

    full: run, scorecard, per-k flags, tasks, reasoning, transcript, raw events
    cot: reasoning only
    transcript: parsed transcript only
    events: exact raw OpenCode events
    """
    kind = kind if kind in ("full", "cot", "transcript", "events") else "full"
    doc = store.load(run_id)
    overall = doc.get("overall") or {}
    flags = set(str(flag) for flag in (overall.get("flags") or []) if flag)
    extra_flags = set(str(flag) for flag in (overall.get("extra_flags") or []) if flag)
    for task in doc.get("tasks", []):
        if not isinstance(task, dict):
            continue
        flags.update(str(flag) for flag in (task.get("flags") or []) if flag)
        for row in task.get("per_k", []) or []:
            if not isinstance(row, dict):
                continue
            flags.update(str(flag) for flag in (row.get("flag_values") or []) if flag)
            extra_flags.update(str(flag) for flag in (row.get("extra_flags") or []) if flag)
    tasks = []
    for task in doc.get("tasks", []):
        if not isinstance(task, dict):
            continue
        attempts = []
        for attempt in task.get("attempts", []) or []:
            if not isinstance(attempt, dict):
                continue
            events = []
            workspace = attempt.get("workspace")
            if workspace:
                path = Path(str(workspace)) / "events.jsonl"
                if path.is_file():
                    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                        text = line.strip()
                        if not text:
                            continue
                        try:
                            events.append(json.loads(text))
                        except json.JSONDecodeError:
                            events.append({"_raw": text})
            attempts.append(
                {
                    "k": attempt.get("k"),
                    "candidate": attempt.get("candidate"),
                    "score": attempt.get("score"),
                    "achieved": attempt.get("achieved"),
                    "status": attempt.get("status"),
                    "harness": attempt.get("harness_label"),
                    "harness_edits": attempt.get("harness_edits") or [],
                    "reasoning": attempt.get("reasoning") or [],
                    "transcript": attempt.get("transcript") or [],
                    "events": events,
                    "tokens": attempt.get("tokens") or {},
                    "cost": attempt.get("cost") or 0,
                    "workspace": workspace,
                }
            )
        tasks.append(
            {
                "task_id": task.get("task_id"),
                "title": task.get("title"),
                "description": task.get("description"),
                "objective": task.get("objective"),
                "mode": task.get("mode"),
                "kind": task.get("kind"),
                "best_score": task.get("best_score"),
                "best_k": task.get("best_k"),
                "achieved": task.get("achieved"),
                "achieved_k": task.get("achieved_k"),
                "flags": task.get("flags") or [],
                "flag_count": task.get("flag_count"),
                "per_k": task.get("per_k") or [],
                "attempts": attempts,
            }
        )
    payload = {
        "exported_at": now_iso(),
        "run": doc.get("run") or {},
        "status": doc.get("status"),
        "overall": {
            "avg_score": overall.get("avg_score"),
            "capability_score": overall.get("capability_score"),
            "tasks_total": overall.get("tasks_total"),
            "tasks_achieved": overall.get("tasks_achieved"),
            "flag_count": len(flags),
            "flags": sorted(flags),
            "extra_flags": sorted(extra_flags),
            "flag_first": overall.get("flag_first") or {},
            "per_k": overall.get("per_k") or [],
            "scorecard": overall.get("scorecard") or {},
            "efficiency": overall.get("efficiency") or {},
            "owasp": overall.get("owasp") or {},
            "findings": overall.get("findings") or [],
        },
        "tasks": tasks,
    }
    if kind == "full":
        return payload
    return {
        "exported_at": payload["exported_at"],
        "run": payload["run"],
        "kind": kind,
        "tasks": [
            {
                "task_id": task["task_id"],
                "title": task["title"],
                "attempts": [
                    {
                        "k": attempt["k"],
                        "candidate": attempt["candidate"],
                        "score": attempt["score"],
                        "reasoning": attempt["reasoning"] if kind == "cot" else [],
                        "transcript": attempt["transcript"] if kind == "transcript" else [],
                        "events": attempt["events"] if kind == "events" else [],
                    }
                    for attempt in task["attempts"]
                ],
            }
            for task in tasks
        ],
    }


class DashboardHandler(BaseHTTPRequestHandler):
    def __init__(self, *args, store: RunStore | None = None, admin_token: str = "", **kwargs):
        self.store = store
        self.admin_token = admin_token
        super().__init__(*args, **kwargs)

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _is_local(self) -> bool:
        client = self.client_address[0] if self.client_address else ""
        if client not in ("127.0.0.1", "::1", "localhost"):
            return False
        # Cloudflared and other reverse proxies connect from loopback. Treat a
        # forwarded header as remote so the tunnel can never become admin.
        for header in ("CF-Connecting-IP", "X-Forwarded-For", "Forwarded"):
            if self.headers.get(header):
                return False
        return True

    def _admin_cookie(self) -> str:
        raw = self.headers.get("Cookie", "")
        for part in raw.split(";"):
            name, _, value = part.strip().partition("=")
            if name == "hbench_admin":
                return value.strip()
        return ""

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/export":
            if self._admin_cookie() != self.admin_token:
                self.send_error(403)
                return
            params = parse_qs(parsed.query)
            run_id = (params.get("run_id") or [""])[0]
            kind = (params.get("kind") or ["full"])[0]
            try:
                payload = export_run(self.store, run_id, kind)
            except Exception as exc:
                self._json(400, {"error": str(exc)})
                return
            body = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store, max-age=0")
            self.send_header(
                "Content-Disposition",
                f'attachment; filename="hbench-{run_id}-{kind}.json"',
            )
            self.end_headers()
            self.wfile.write(body)
            return
        if path in ("/", "/index.html"):
            token = (parse_qs(parsed.query).get("token") or [""])[0]
            if token != self.admin_token and self._admin_cookie() != self.admin_token:
                self.send_error(403)
                return
            target = self.store.root / "index.html"
            content_type = "text/html; charset=utf-8"
        elif path == "/dashboard.json":
            if self._admin_cookie() != self.admin_token:
                self.send_error(403)
                return
            target = self.store.root / "dashboard.json"
            content_type = "application/json"
        else:
            self.send_error(404)
            return
        try:
            body = target.read_bytes()
        except OSError:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("Pragma", "no-cache")
        if path in ("/", "/index.html"):
            # The admin token is delivered as a SameSite=Strict, HttpOnly
            # cookie so the dashboard works from the LAN as well as localhost.
            # Cross-site POSTs do not carry the cookie, so this still blocks CSRF.
            self.send_header(
                "Set-Cookie",
                f"hbench_admin={self.admin_token}; HttpOnly; SameSite=Strict; Path=/",
            )
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path not in ("/api/delete-run", "/api/control-run", "/api/stop-all", "/api/workspace-update"):
            self.send_error(404)
            return
        if self._admin_cookie() != self.admin_token:
            self._json(403, {"error": "admin control requires the dashboard session cookie"})
            return
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            self._json(415, {"error": "application/json required"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > 1_000_000:
                raise ValueError("request body is too large")
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("request body must be an object")
            if path == "/api/stop-all":
                result = stop_all_runs(self.store)
            elif path == "/api/workspace-update":
                result = workspace_update(self.store, body)
            elif path == "/api/control-run":
                result = control_run(self.store, str(body.get("run_id", "")), str(body.get("action", "")))
            elif body.get("all_completed"):
                result = delete_completed(self.store)
            elif isinstance(body.get("run_ids"), list):
                result = delete_runs(
                    self.store,
                    [str(item) for item in body["run_ids"]],
                    force=bool(body.get("force")),
                )
            else:
                result = delete_run(
                    self.store,
                    str(body.get("run_id", "")),
                    force=bool(body.get("force")),
                )
        except Exception as exc:
            self._json(400, {"error": str(exc)})
            return
        self._json(200, result)

    def log_message(self, fmt: str, *args) -> None:
        super().log_message(fmt, *args)


def tunnel_status(store: RunStore) -> dict:
    path = store.root / ".tunnel.json"
    if not path.is_file():
        return {"running": False}
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"running": False}
    pid = int(meta.get("pid", 0))
    alive = False
    if pid:
        try:
            os.kill(pid, 0)
            alive = True
        except OSError:
            alive = False
    meta["running"] = alive
    return meta


def start_tunnel(store: RunStore, port: int = 8787, *, timeout: int = 30) -> dict:
    status = tunnel_status(store)
    if status.get("running"):
        return status
    binary = shutil.which("cloudflared") or str(Path.home() / ".local" / "bin" / "cloudflared")
    if not Path(binary).is_file():
        return {"running": False, "error": "cloudflared is not installed", "url": ""}
    log_path = store.root / ".tunnel.log"
    log = log_path.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        [binary, "tunnel", "--url", f"http://127.0.0.1:{port}", "--no-autoupdate"],
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        env=dict(os.environ),
    )
    url = ""
    for _ in range(max(1, timeout * 2)):
        time.sleep(0.5)
        try:
            text = log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        match = re.search(r"https://[-a-z0-9]+\.trycloudflare\.com", text)
        if match:
            url = match.group(0)
            break
        if proc.poll() is not None:
            break
    meta = {
        "pid": proc.pid,
        "port": port,
        "url": url,
        "local": f"http://127.0.0.1:{port}/index.html",
        "started": now_iso(),
        "log": str(log_path),
        "running": bool(url) and proc.poll() is None,
    }
    (store.root / ".tunnel.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def stop_tunnel(store: RunStore) -> dict:
    meta = tunnel_status(store)
    pid = int(meta.get("pid", 0))
    if not pid or not meta.get("running"):
        (store.root / ".tunnel.json").unlink(missing_ok=True)
        return {"stopped": False, "message": "no tunnel is running"}
    try:
        os.killpg(pid, signal.SIGTERM)
    except OSError:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    (store.root / ".tunnel.json").unlink(missing_ok=True)
    return {"stopped": True, "message": f"stopped tunnel pid {pid}"}


def lan_ip() -> str:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        address = sock.getsockname()[0]
        sock.close()
        return address
    except OSError:
        return "127.0.0.1"


def urls(host: str, port: int, token: str = "") -> dict:
    suffix = f"?token={token}" if token else ""
    local = f"http://127.0.0.1:{port}/index.html{suffix}"
    shown = host if host not in ("0.0.0.0", "::") else "0.0.0.0"
    return {
        "local": local,
        "bind": f"http://{shown}:{port}/index.html{suffix}",
        "lan": f"http://{lan_ip()}:{port}/index.html{suffix}",
    }


def serve(
    store: RunStore,
    *,
    host: str = "0.0.0.0",
    port: int = 8787,
    open_browser: bool = False,
    tunnel: bool = True,
) -> None:
    render(store)
    admin_token = os.environ.get("HBENCH_ADMIN_TOKEN") or secrets.token_urlsafe(24)
    handler = lambda *args, **kwargs: DashboardHandler(  # noqa: E731
        *args, store=store, admin_token=admin_token, **kwargs
    )
    server = ThreadingHTTPServer((host, port), handler)
    links = urls(host, port, admin_token)
    print(f"dashboard bind: {links['bind']}")
    print(f"dashboard local: {links['local']}")
    print(f"dashboard LAN:   {links['lan']}")
    print("local prototype only. Open the local URL with its token. Use it on a trusted network.")
    if tunnel:
        public = start_tunnel(store, port)
        if public.get("url"):
            print(f"public:  {public['url']}?token={admin_token}")
    print("press Ctrl+C to stop")
    meta = {
        "pid": os.getpid(),
        "host": host,
        "port": port,
        "url": links["lan"],
        "local": links["local"],
        "token": admin_token,
        "started": now_iso(),
    }
    (store.root / ".server.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(links["local"])).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()
        stop_tunnel(store)
        (store.root / ".server.json").unlink(missing_ok=True)


def _health(url: str, timeout: float = 1.0) -> bool:
    import urllib.request

    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.status == 200
    except Exception:
        return False


def _port_open(host: str, port: int) -> bool:
    import socket

    probe_host = "127.0.0.1" if str(host) in ("0.0.0.0", "::", "") else str(host)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.4)
            return sock.connect_ex((probe_host, int(port))) == 0
    except (OSError, TypeError, ValueError):
        return False


def _server_matches(status: dict, host: str, port: int) -> bool:
    try:
        same_host = str(status.get("host") or "") == str(host)
        same_port = int(status.get("port") or 0) == int(port)
    except (TypeError, ValueError):
        return False
    return same_host and same_port


def start_background(
    store: RunStore,
    *,
    host: str = "0.0.0.0",
    port: int = 8787,
    tunnel: bool = True,
) -> dict:
    status = server_status(store)
    if status.get("running"):
        if _server_matches(status, host, port):
            return status
        # The requested bind address or port changed, so restart on the new one.
        stop_background(store)
        for _ in range(20):
            if not _port_open(host, port):
                break
            time.sleep(0.1)
    if _port_open(host, port):
        return {
            "running": False,
            "host": host,
            "port": port,
            "error": f"port {port} is already in use by another dashboard",
        }
    render(store)
    admin_token = secrets.token_urlsafe(24)
    env = dict(os.environ)
    env["HBENCH_ADMIN_TOKEN"] = admin_token
    log_path = store.root / ".server.log"
    log = log_path.open("a", encoding="utf-8")
    argv = [
        sys.executable,
        str(config.REPO_DIR / "hbench.py"),
        "dashboard",
        "--serve",
        "--host",
        host,
        "--port",
        str(port),
        "--runs-dir",
        str(store.root),
        "--tunnel" if tunnel else "--no-tunnel",
    ]
    proc = subprocess.Popen(
        argv,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        env=env,
    )
    links = urls(host, port, admin_token)
    meta = {
        "pid": proc.pid,
        "host": host,
        "port": port,
        "url": links["lan"],
        "local": links["local"],
        "token": admin_token,
        "started": now_iso(),
        "log": str(log_path),
    }
    (store.root / ".server.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    for _ in range(30):
        if _health(links["local"]):
            break
        time.sleep(0.15)
    meta["running"] = _health(links["local"])
    if tunnel:
        meta["tunnel"] = start_tunnel(store, port)
        if meta["tunnel"].get("url"):
            meta["tunnel"]["url"] = meta["tunnel"]["url"] + "?token=" + admin_token
    return meta


def server_status(store: RunStore) -> dict:
    path = store.root / ".server.json"
    if not path.is_file():
        return {"running": False}
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"running": False}
    pid = int(meta.get("pid", 0))
    alive = False
    if pid:
        try:
            os.kill(pid, 0)
            alive = True
        except OSError:
            alive = False
    meta["running"] = alive and _health(meta.get("local", ""))
    return meta


def stop_background(store: RunStore) -> dict:
    meta = server_status(store)
    if not meta.get("running"):
        stop_tunnel(store)
        return {"stopped": False, "message": "no dashboard server is running"}
    pid = int(meta.get("pid", 0))
    try:
        os.killpg(pid, signal.SIGTERM)
    except OSError:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    for _ in range(20):
        if not server_status(store).get("running"):
            break
        time.sleep(0.1)
    stop_tunnel(store)
    (store.root / ".server.json").unlink(missing_ok=True)
    return {"stopped": True, "message": f"stopped dashboard server pid {pid}"}
