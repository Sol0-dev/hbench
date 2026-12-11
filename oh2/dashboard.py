"""Static, dependency free dashboard rendering."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config, control, standards
from .store import RunStore, aggregate, intent_goal, now_iso


def _assets() -> tuple[str, str, str]:
    css = (config.ASSETS / "dashboard.css").read_text(encoding="utf-8")
    js = (config.ASSETS / "dashboard.js").read_text(encoding="utf-8")
    html = (config.ASSETS / "dashboard.html").read_text(encoding="utf-8")
    return css, js, html


def _safe_json(doc: dict) -> str:
    text = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
    return text.replace("</", "<\\/")


def build_data(store: RunStore, current: str | None = None) -> dict:
    runs = []
    for path in sorted(store.root.glob("*/results.json")):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        meta = doc.get("run", {})
        meta = dict(meta)
        if not meta.get("goal_hint"):
            meta["goal_hint"] = intent_goal(meta.get("intent", ""))
        meta["status"] = doc.get("status", "unknown")
        meta["overall"] = aggregate(doc.get("tasks", []))
        meta["tasks"] = doc.get("tasks", [])
        meta["target_info"] = doc.get("target", {})
        meta["created_at"] = doc.get("created_at", "")
        meta["finished_at"] = doc.get("finished_at", "")
        meta["events"] = doc.get("events", [])[-80:]
        meta["mcp"] = doc.get("mcp", {})
        meta["adoption"] = doc.get("adoption", {})
        meta["improvement"] = doc.get("improvement", {})
        meta["live"] = doc.get("live", {})
        run_dir = store.dir(meta.get("id", ""))
        visible = [
            "AGENTS.md with the refined harness",
            "task.json input fields: id, title, objective, kind, k, candidate, harness",
            "prompt.txt",
            "its own artifacts/ and artifacts/raw/",
            "history/previous-steps.md, exact prior tool commands",
            "history/previous-scores.md, prior scores and judge notes",
            "history/other-runs.md, run summaries only",
            "history/sandbox-check.txt, sandbox probe output",
            "FLAGS.md and adopted AGENTS.md captured flags, only after adoption",
        ]
        hidden = [
            "attempt.json for any attempt",
            "full judge audit and finding objects",
            "raw prior findings and raw tool responses",
            "other run directory contents",
            "run results.json and sweep records",
            "improvement library raw evidence",
            "adoption internals and generated asset source outside its workspace",
            "the bubblewrap wrapper outside the workspace",
            "captured flags during benchmark rounds, before adoption",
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
        .replace("__HBENCH_DATA__", _safe_json(data))
        .replace("__HBENCH_TITLE__", title)
        .replace("__HBENCH_TIME__", data["generatedAt"])
        .replace("__HBENCH_VERSION__", config.VERSION)
    )
    # One global template for every run. A bench never writes its own UI.
    path = store.root / "index.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(page, encoding="utf-8")
    payload = build_data(store, current)
    (store.root / "dashboard.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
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
    control.write(run_dir, "stop" if action == "complete" else action)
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
        pid = int((doc.get("run") or {}).get("pid") or 0)
        if pid:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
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


def delete_run(store: RunStore, run_id: str) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9._-]+", run_id or ""):
        raise ValueError("invalid run id")
    path = (store.root / run_id).resolve()
    root = store.root.resolve()
    if root not in path.parents or not (path / "results.json").is_file():
        raise FileNotFoundError("run not found")
    shutil.rmtree(path)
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
        try:
            status = json.loads((path / "results.json").read_text(encoding="utf-8")).get("status")
        except json.JSONDecodeError:
            status = ""
        if status in ("running", "preparing", "ready", "queued", "resuming") and not force:
            raise RuntimeError("run is active: " + run_id)
        allowed.append(path)
    for path in allowed:
        shutil.rmtree(path)
    render(store)
    return {"deleted": [path.name for path in allowed]}


def stop_all_runs(store: RunStore) -> dict:
    stopped = []
    for result in sorted(store.root.glob("*/results.json")):
        try:
            doc = json.loads(result.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        status = doc.get("status")
        if status not in ("running", "preparing", "ready", "queued", "resuming", "paused", "pausing", "stopping"):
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
    server = stop_background(store)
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
        if status in ("running", "preparing", "ready", "queued", "resuming", "paused", "pausing", "stopping") and not force:
            continue
        removed.append(result.parent.name)
        shutil.rmtree(result.parent, ignore_errors=True)
    render(store)
    return {"deleted": removed}


def delete_completed(store: RunStore) -> dict:
    removed = []
    for result in sorted(store.root.glob("*/results.json")):
        try:
            doc = json.loads(result.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if doc.get("status") in ("running", "preparing", "ready", "queued", "resuming"):
            continue
        removed.append(result.parent.name)
        shutil.rmtree(result.parent, ignore_errors=True)
    render(store)
    return {"deleted": removed}


class DashboardHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, store: RunStore | None = None, **kwargs):
        self.store = store
        super().__init__(*args, directory=str(store.root) if store else None, **kwargs)

    def do_POST(self) -> None:  # noqa: N802
        if self.path not in ("/api/delete-run", "/api/control-run", "/api/stop-all"):
            self.send_error(404)
            return
        client = self.client_address[0] if self.client_address else ""
        if client not in ("127.0.0.1", "::1", "localhost"):
            self.send_error(403, "admin control is allowed from localhost only")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
            if self.path == "/api/stop-all":
                result = stop_all_runs(self.store)
            elif self.path == "/api/control-run":
                result = control_run(self.store, str(body.get("run_id", "")), str(body.get("action", "")))
            elif body.get("all_completed"):
                result = delete_completed(self.store)
            elif isinstance(body.get("run_ids"), list):
                result = delete_runs(self.store, [str(item) for item in body["run_ids"]], force=bool(body.get("force")))
            else:
                result = delete_run(self.store, str(body.get("run_id", "")))
        except Exception as exc:
            payload = json.dumps({"error": str(exc)}).encode("utf-8")
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        payload = json.dumps(result).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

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


def urls(host: str, port: int) -> dict:
    local = f"http://127.0.0.1:{port}/index.html"
    shown = host if host not in ("0.0.0.0", "::") else "0.0.0.0"
    return {
        "local": local,
        "bind": f"http://{shown}:{port}/index.html",
        "lan": f"http://{lan_ip()}:{port}/index.html",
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
    handler = lambda *args, **kwargs: DashboardHandler(*args, store=store, **kwargs)  # noqa: E731
    server = ThreadingHTTPServer((host, port), handler)
    links = urls(host, port)
    print(f"dashboard bind: {links['bind']}")
    print(f"dashboard local: {links['local']}")
    print(f"dashboard LAN:   {links['lan']}")
    print("local prototype only. The server has no authentication. Use it on a trusted network.")
    if tunnel:
        public = start_tunnel(store, port)
        if public.get("url"):
            print(f"public:  {public['url']}")
    print("press Ctrl+C to stop")
    meta = {
        "pid": os.getpid(),
        "host": host,
        "port": port,
        "url": links["lan"],
        "local": links["local"],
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


def start_background(
    store: RunStore,
    *,
    host: str = "0.0.0.0",
    port: int = 8787,
    tunnel: bool = True,
) -> dict:
    status = server_status(store)
    if status.get("running"):
        return status
    render(store)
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
    ]
    proc = subprocess.Popen(
        argv,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        env=dict(os.environ),
    )
    links = urls(host, port)
    meta = {
        "pid": proc.pid,
        "host": host,
        "port": port,
        "url": links["lan"],
        "local": links["local"],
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
