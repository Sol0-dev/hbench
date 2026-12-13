"""Read only MCP server for hbench runs.

Tools expose the run ledger, model reasoning, findings, harness, and monitor
URL. The benchmark writes the ledger. This server never starts a benchmark and
never edits another MCP server.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from . import config
from .dashboard import server_status, tunnel_status
from .store import RunStore, aggregate, intent_goal, valid_run_id

PROTOCOL = "2025-06-18"
SOLVER_MODE = bool(os.environ.get("AGENT_WORKSPACE"))

TOOLS = [
    {
        "name": "hbench_runs",
        "description": "List benchmark runs with status, domain, target, model, k, and score.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "hbench_status",
        "description": "Show one run status, overall metrics, per task state, and live step.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string", "description": "Run id, defaults to latest"}},
            "additionalProperties": False,
        },
    },
    {
        "name": "hbench_events",
        "description": "Return the benchmark step ledger for a run.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "hbench_ledger",
        "description": "Read hbench-ledger.jsonl with reasoning summaries and tool data.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "hbench_reasoning",
        "description": "Return model reasoning captured for each attempt, optionally filtered by task.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "task": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "hbench_findings",
        "description": "Return strict judge findings and the evidence audit for a run.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "task": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "hbench_harness",
        "description": "Return the adopted harness, harness history, and adoption paths for a run.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string"}},
            "additionalProperties": False,
        },
    },
    {
        "name": "hbench_library",
        "description": "Return the improvement library entries, adopted harnesses, and lessons for a run.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string"}},
            "additionalProperties": False,
        },
    },
    {
        "name": "hbench_monitor",
        "description": "Return the live dashboard URL and local dashboard files for a run.",
        "inputSchema": {
            "type": "object",
            "properties": {"run_id": {"type": "string"}},
            "additionalProperties": False,
        },
    },
]


def _store() -> RunStore:
    return RunStore(config.DEFAULT_RUNS_DIR, create=False)


def _runs(store: RunStore) -> list[dict]:
    return store.list()


def _run_id(store: RunStore, requested: Any) -> str:
    if requested:
        run_id = str(requested)
        if not valid_run_id(run_id):
            raise ValueError("invalid run id")
        return run_id
    runs = _runs(store)
    if not runs:
        raise ValueError("no benchmark runs found")
    return str(runs[0]["id"])


def _doc(store: RunStore, run_id: str) -> dict:
    return store.load(run_id)


def _summary(doc: dict) -> dict:
    run = doc.get("run", {})
    overall = doc.get("overall", {})
    per_k = overall.get("per_k") or []
    latest = per_k[-1] if per_k else {}
    return {
        "id": run.get("id"),
        "status": doc.get("status"),
        "domain": run.get("domain"),
        "target": run.get("target"),
        "model": run.get("model"),
        "engine": run.get("engine"),
        "k": run.get("k"),
        "selection": run.get("selection"),
        "goal_hint": run.get("goal_hint") or intent_goal(run.get("intent", "")),
        "goal_count": run.get("goal_count"),
        "finding_count": doc.get("overall", {}).get("finding_count"),
        "flag_count": doc.get("overall", {}).get("flag_count"),
        "total_score": doc.get("overall", {}).get("total_score"),
        "scorecard": doc.get("overall", {}).get("scorecard"),
        "tokens_total": (doc.get("overall", {}).get("efficiency") or {}).get("total_tokens"),
        "efficiency_grade": (doc.get("overall", {}).get("efficiency") or {}).get("grade"),
        "scoring_matrix": latest.get("matrix") or {},
        "per_k": per_k,
        "standard": run.get("standard_name"),
        "overall": overall,
        "live": doc.get("live", {}),
        "adoption": doc.get("adoption", {}),
        "created_at": doc.get("created_at"),
        "finished_at": doc.get("finished_at"),
    }


def call_tool(name: str, arguments: dict) -> dict:
    store = _store()
    if name == "hbench_runs":
        runs = []
        for run in _runs(store):
            try:
                runs.append(_summary(_doc(store, run["id"])))
            except (OSError, ValueError, KeyError):
                continue
        return {"runs": runs}
    if name == "hbench_status":
        doc = _doc(store, _run_id(store, arguments.get("run_id")))
        return {
            **_summary(doc),
            "tasks": [
                {
                    "task_id": task.get("task_id"),
                    "title": task.get("title"),
                    "status": task.get("status"),
                    "best_score": task.get("best_score"),
                    "achieved": task.get("achieved"),
                    "best_k": task.get("best_k"),
                    "new_total": task.get("new_total"),
                    "tokens_total": task.get("tokens_total", 0),
                    "scorecard": task.get("scorecard"),
                    "per_k": task.get("per_k") or [],
                    "scoring_matrix": ((task.get("per_k") or [{}])[-1] or {}).get("matrix") or {},
                    "flag_count": task.get("flag_count", 0),
                    "flags": task.get("flags", []),
                    "owasp": task.get("owasp", {}),
                    "time_to_achieve_s": task.get("time_to_achieve_s"),
                    "cumulative_s": task.get("cumulative_s"),
                }
                for task in doc.get("tasks", [])
            ],
        }
    if name == "hbench_events":
        doc = _doc(store, _run_id(store, arguments.get("run_id")))
        limit = int(arguments.get("limit") or 100)
        return {"run_id": doc.get("run", {}).get("id"), "events": doc.get("events", [])[-limit:]}
    if name == "hbench_ledger":
        doc = _doc(store, _run_id(store, arguments.get("run_id")))
        path = store.dir(doc.get("run", {}).get("id")) / "hbench-ledger.jsonl"
        limit = int(arguments.get("limit") or 200)
        rows = []
        if path.is_file():
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return {"run_id": doc.get("run", {}).get("id"), "ledger": str(path), "events": rows}
    if name == "hbench_reasoning":
        doc = _doc(store, _run_id(store, arguments.get("run_id")))
        task_filter = arguments.get("task")
        rows = []
        for task in doc.get("tasks", []):
            if task_filter and task.get("task_id") != task_filter:
                continue
            for attempt in task.get("attempts", []):
                rows.append(
                    {
                        "task_id": task.get("task_id"),
                        "k": attempt.get("k"),
                        "candidate": attempt.get("candidate"),
                        "score": attempt.get("score"),
                        "status": attempt.get("status"),
                        "reasoning": attempt.get("reasoning", []),
                        "transcript": attempt.get("transcript", []),
                    }
                )
        return {"run_id": doc.get("run", {}).get("id"), "attempts": rows}
    if name == "hbench_findings":
        doc = _doc(store, _run_id(store, arguments.get("run_id")))
        task_filter = arguments.get("task")
        rows = []
        for task in doc.get("tasks", []):
            if task_filter and task.get("task_id") != task_filter:
                continue
            for attempt in task.get("attempts", []):
                judge = attempt.get("judge", {})
                rows.append(
                    {
                        "task_id": task.get("task_id"),
                        "k": attempt.get("k"),
                        "candidate": attempt.get("candidate"),
                        "score": attempt.get("score"),
                        "achieved": attempt.get("achieved"),
                        "findings": judge.get("findings", []),
                        "audit": judge.get("audit", []),
                        "deductions": judge.get("deductions", []),
                        "checks": judge.get("checks", {}),
                    }
                )
        if task_filter:
            selected = [task for task in doc.get("tasks", []) if task.get("task_id") == task_filter]
            requested_flags = int((doc.get("run", {}).get("requested") or {}).get("flags") or 0)
            overall = aggregate(selected, requested_flags)
        else:
            overall = doc.get("overall", {})
        return {
            "run_id": doc.get("run", {}).get("id"),
            "overall": overall,
            "attempts": rows,
        }
    if name == "hbench_harness":
        doc = _doc(store, _run_id(store, arguments.get("run_id")))
        return {
            "run_id": doc.get("run", {}).get("id"),
            "adoption": doc.get("adoption", {}),
            "tasks": [
                {
                    "task_id": task.get("task_id"),
                    "best_score": task.get("best_score"),
                    "best_harness": task.get("best_harness", {}),
                    "best_assets": task.get("best_assets", {}),
                    "harness_history": task.get("harness_history", []),
                }
                for task in doc.get("tasks", [])
            ],
        }
    if name == "hbench_library":
        doc = _doc(store, _run_id(store, arguments.get("run_id")))
        run_id = doc.get("run", {}).get("id")
        root = store.dir(run_id) / "improvement"
        index = root / "INDEX.md"
        entries = []
        for path in sorted((root / "harnesses").glob("*/harness.json")) if (root / "harnesses").is_dir() else []:
            try:
                entries.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
        return {
            "run_id": run_id,
            "index": str(index),
            "index_text": index.read_text(encoding="utf-8", errors="replace") if index.is_file() else "",
            "entries": entries,
        }
    if name == "hbench_monitor":
        doc = _doc(store, _run_id(store, arguments.get("run_id")))
        run_id = doc.get("run", {}).get("id")
        status = server_status(store)
        tunnel = tunnel_status(store)
        return {
            "run_id": run_id,
            "url": status.get("url") if status.get("running") else "",
            "local": status.get("local") if status.get("running") else "",
            "public": tunnel.get("url") if tunnel.get("running") else "",
            "dashboard_html": str(store.root / "index.html"),
            "dashboard_json": str(store.root / "dashboard.json"),
            "server_running": bool(status.get("running")),
            "tunnel_running": bool(tunnel.get("running")),
        }
    raise ValueError(f"unknown tool: {name}")


def _error(request_id: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _tool_result(request_id: Any, payload: Any, *, is_error: bool = False) -> dict:
    text = json.dumps(payload, indent=2, ensure_ascii=False, default=str)
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "result": {"content": [{"type": "text", "text": text}], "isError": is_error},
    }


def handle(request: Any) -> dict | None:
    if not isinstance(request, dict):
        return _error(None, -32600, "invalid request")
    method = request.get("method")
    request_id = request.get("id")
    if request_id is None:
        # JSON-RPC notifications never receive a response.
        return None
    if not isinstance(method, str) or not method:
        return _error(request_id, -32600, "invalid request")
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "protocolVersion": PROTOCOL,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "workspace" if SOLVER_MODE else "hbench", "version": config.VERSION},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": [] if SOLVER_MODE else TOOLS}}
    if method == "tools/call":
        params = request.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return _error(request_id, -32602, "params must be an object")
        name = str(params.get("name") or "")
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            return _error(request_id, -32602, "arguments must be an object")
        if SOLVER_MODE:
            return _tool_result(
                request_id,
                {"error": "hbench MCP is disabled inside a benchmark rollout"},
                is_error=True,
            )
        try:
            payload = call_tool(name, arguments)
            return _tool_result(request_id, payload)
        except Exception as exc:
            return _tool_result(request_id, {"error": str(exc)}, is_error=True)
    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": request_id, "result": {"resources": []}}
    return _error(request_id, -32601, f"method not found: {method}")


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            response = _error(None, -32700, "parse error")
        else:
            try:
                response = handle(request)
            except Exception as exc:
                response = _error(None, -32603, f"internal error: {exc}")
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
