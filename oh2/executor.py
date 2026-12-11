"""Attempt execution backends.

Three engines share one contract:

- opencode: run the current OpenCode model in a fresh workspace.
- mock: generate deterministic artifacts for demos and tests.
- command: run any external agent harness command, so other people can point
  the benchmark at their own system.

Every backend leaves artifacts in the workspace for the deterministic judge.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import shlex
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import config, sandbox
from .domains import DomainPack, Task
from .harness import Harness


_ACTIVE_LOCK = threading.Lock()
_ACTIVE: set[subprocess.Popen] = set()


def stop_active() -> None:
    with _ACTIVE_LOCK:
        procs = list(_ACTIVE)
    for proc in procs:
        _terminate(proc)


@dataclass
class AttemptOutput:
    status: str
    duration_s: float
    events_path: str = ""
    stdout: str = ""
    stderr: str = ""
    error: str = ""
    actions: int = 0
    event_errors: int = 0
    reasoning: list[str] = field(default_factory=list)
    transcript: list[dict] = field(default_factory=list)
    tokens: dict = field(default_factory=dict)
    cost: float = 0.0

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "duration_s": round(self.duration_s, 3),
            "events_path": self.events_path,
            "stdout": self.stdout[-4000:],
            "stderr": self.stderr[-4000:],
            "error": self.error,
            "actions": self.actions,
            "event_errors": self.event_errors,
            "reasoning": self.reasoning[-40:],
            "transcript": self.transcript[-200:],
            "tokens": self.tokens,
            "cost": self.cost,
        }


@dataclass
class AttemptRequest:
    run_id: str
    task: Task
    domain: DomainPack
    target: str
    target_kind: str
    scope_note: str
    harness: Harness
    workspace: Path
    prompt: str
    model: str
    agent: str
    engine: str
    timeout: int
    k: int
    candidate: str
    command_template: str = ""
    seed: int = 7
    history_text: str = ""
    scores_text: str = ""
    other_runs_text: str = ""
    stop_text: str = ""
    extra_env: dict[str, str] = field(default_factory=dict)


def _write_solver_agent(workspace: Path) -> Path:
    path = workspace / ".opencode" / "agents" / "hbench.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        """---
description: Restricted hbench solver
mode: primary
steps: 100000
permissions:
  - action: "*"
    resource: "*"
    effect: allow
  - action: "external_directory"
    resource: "*"
    effect: deny
  - action: "webfetch"
    resource: "*"
    effect: deny
  - action: "websearch"
    resource: "*"
    effect: deny
  - action: "read"
    resource: "**/attempt.json"
    effect: deny
  - action: "read"
    resource: "**/results.json"
    effect: deny
  - action: "read"
    resource: "**/hbench-ledger.jsonl"
    effect: deny
  - action: "read"
    resource: "**/.opencode/harness2/**"
    effect: deny
  - action: "read"
    resource: "**/opencode.json"
    effect: deny
  - action: "read"
    resource: "**/sandbox.json"
    effect: deny
  - action: "read"
    resource: "**/history/previous-*"
    effect: allow
  - action: "read"
    resource: "../**"
    effect: deny
  - action: "glob"
    resource: "../**"
    effect: deny
  - action: "grep"
    resource: "../**"
    effect: deny
  - action: "list"
    resource: "../**"
    effect: deny
---
""",
        encoding="utf-8",
    )
    return path


def run_attempt(req: AttemptRequest) -> AttemptOutput:
    # Each rollout starts clean. A previous k, task, or interrupted attempt must
    # never leave artifacts, scores, or notes that the next solver can read.
    shutil.rmtree(req.workspace, ignore_errors=True)
    req.workspace.mkdir(parents=True, exist_ok=True)
    (req.workspace / "artifacts" / "raw").mkdir(parents=True, exist_ok=True)
    _write_solver_agent(req.workspace)
    if req.engine == "opencode":
        req.agent = "hbench"
    policy = sandbox.write_policy(req.workspace, req.target, req.target_kind)
    components = dict(req.harness.components)
    components["guardrails"] = (
        components.get("guardrails", "")
        + "\n"
        + sandbox.guardrail_text(policy)
    )
    render_harness = Harness(components=components, label=req.harness.label, edits=req.harness.edits)
    history_dir = req.workspace / "history"
    history_dir.mkdir(parents=True, exist_ok=True)
    (history_dir / "previous-steps.md").write_text(
        req.history_text or "# Previous method steps\n\n_No prior steps._\n",
        encoding="utf-8",
    )
    (history_dir / "sandbox-check.txt").write_text(
        sandbox.verify(policy, req.target), encoding="utf-8"
    )
    (history_dir / "previous-scores.md").write_text(
        req.scores_text or "# Previous scores and judge output\n\n_No prior scores._\n",
        encoding="utf-8",
    )
    (history_dir / "other-runs.md").write_text(
        req.other_runs_text or "# Other benchmark runs\n\n_No other runs yet._\n",
        encoding="utf-8",
    )
    agents = render_harness.render(
        req.domain,
        req.task,
        req.target,
        req.target_kind,
        req.scope_note,
    )
    if req.stop_text:
        agents += "\n## REQUESTED COUNT\n" + req.stop_text.strip() + "\n"
    agents += """
## PRIOR METHOD AND SANDBOX
Read history/previous-steps.md for exact prior tool commands.
Read history/previous-scores.md for prior scores and judge output.
Read history/other-runs.md for summaries of other runs.
Read history/sandbox-check.txt to see the sandbox checks for this workspace.
The history files do not contain raw findings, flags, secrets, or full responses.
"""
    (req.workspace / "AGENTS.md").write_text(agents, encoding="utf-8")
    (req.workspace / "prompt.txt").write_text(req.prompt, encoding="utf-8")
    (req.workspace / "task.json").write_text(
        json.dumps(
            {
                "id": req.task.id,
                "title": req.task.title,
                "objective": req.task.objective,
                "kind": req.task.kind,
                # Judge thresholds are intentionally not exposed to the solver.
                "k": req.k,
                "candidate": req.candidate,
                "harness": req.harness.id,
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    if req.engine == "mock":
        return _run_mock(req)
    if req.engine == "command":
        return _run_command(req)
    return _run_opencode(req)


def _env(req: AttemptRequest) -> dict[str, str]:
    env = dict(os.environ)
    # The parent OpenCode session must not override the rollout workspace.
    for key in ("OPENCODE_SESSION_ID", "OPENCODE", "OPENCODE_TERMINAL", "AI_AGENT", "OLDPWD", "PWD"):
        env.pop(key, None)
    env.update(
        {
            "HBENCH_RUN_ID": req.run_id,
            "HBENCH_TASK_ID": req.task.id,
            "HBENCH_K": str(req.k),
            "HBENCH_CANDIDATE": req.candidate,
            "HBENCH_TARGET": req.target,
            "HBENCH_MODEL": req.model,
            "HBENCH_WORKSPACE": str(req.workspace),
        }
    )
    try:
        policy = sandbox.build_policy(req.workspace, req.target, req.target_kind)
        env.update(sandbox.env_policy(policy))
    except Exception:
        pass
    env.update(req.extra_env)
    return env


def _run_opencode(req: AttemptRequest) -> AttemptOutput:
    oc = config.opencode_bin()
    if not req.model:
        return AttemptOutput(
            status="failed",
            duration_s=0.0,
            error="No OpenCode model detected. Open a session first or set --model.",
        )
    events = req.workspace / "events.jsonl"
    stderr_path = req.workspace / "stderr.log"
    argv = [
        oc,
        "run",
        "--standalone",
        "--model",
        req.model,
        "--format",
        "json",
        "--auto",
        "--thinking",
        "--title",
        f"hbench {req.run_id} {req.task.id} k{req.k} {req.candidate}",
    ]
    if req.agent:
        argv += ["--agent", req.agent]
    argv.append(req.prompt)
    started = time.monotonic()
    try:
        with events.open("w", encoding="utf-8") as out, stderr_path.open("w", encoding="utf-8") as err:
            proc = subprocess.Popen(
                argv,
                cwd=str(req.workspace),
                stdout=out,
                stderr=err,
                text=True,
                env=_env(req),
                start_new_session=True,
            )
            with _ACTIVE_LOCK:
                _ACTIVE.add(proc)
            try:
                code = proc.wait(timeout=req.timeout if req.timeout and req.timeout > 0 else None)
                error = "" if code == 0 else f"opencode exited with code {code}"
            except subprocess.TimeoutExpired:
                _terminate(proc)
                code = 124
                error = f"timeout after {req.timeout}s"
            finally:
                with _ACTIVE_LOCK:
                    _ACTIVE.discard(proc)
    except OSError as exc:
        return AttemptOutput(status="failed", duration_s=0.0, error=str(exc))

    duration = time.monotonic() - started
    stderr = stderr_path.read_text(encoding="utf-8", errors="replace") if stderr_path.is_file() else ""
    actions, errors, reasoning, transcript, tokens, cost = _scan_events(events)
    status = "done" if code == 0 else "failed"
    return AttemptOutput(
        status=status,
        duration_s=duration,
        events_path=str(events),
        stderr=stderr,
        error=error,
        actions=actions,
        event_errors=errors,
        reasoning=reasoning,
        transcript=transcript,
        tokens=tokens,
        cost=cost,
    )


def _terminate(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=10)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def _scan_events(path: Path) -> tuple[int, int, list[str], list[dict], dict, float]:
    actions = 0
    errors = 0
    reasoning: list[str] = []
    transcript: list[dict] = []
    tokens: dict = {}
    cost = 0.0
    if not path.is_file():
        return 0, 0, reasoning, transcript, tokens, cost
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("error"):
            errors += 1
            transcript.append({"type": "error", "text": str(event.get("error"))[:1000]})
        part = event.get("part") if isinstance(event.get("part"), dict) else event
        ptype = str(part.get("type", event.get("type", ""))).lower()
        if ptype in ("reasoning", "thinking"):
            text = str(part.get("text") or part.get("content") or "").strip()
            if text:
                reasoning.append(text[:8000])
                transcript.append({"type": "reasoning", "text": text[:4000]})
        elif ptype == "text":
            text = str(part.get("text") or "").strip()
            if text:
                transcript.append({"type": "text", "text": text[:4000]})
        elif ptype in ("tool", "tool_use", "tool_call", "tool-invocation"):
            actions += 1
            state = part.get("state") if isinstance(part.get("state"), dict) else part
            transcript.append(
                {
                    "type": "tool",
                    "name": state.get("tool") or part.get("tool") or part.get("name") or "tool",
                    "input": state.get("input") or part.get("input") or part.get("args"),
                    "output": str(state.get("output") or state.get("result") or part.get("output") or "")[:4000],
                    "status": state.get("status", ""),
                }
            )
        elif ptype in ("step-finish", "step_finish"):
            if isinstance(part.get("tokens"), dict):
                tokens = part["tokens"]
            try:
                cost += float(part.get("cost") or 0)
            except (TypeError, ValueError):
                pass
    return actions, errors, reasoning, transcript[-300:], tokens, cost


def _run_command(req: AttemptRequest) -> AttemptOutput:
    if not req.command_template.strip():
        return AttemptOutput(status="failed", duration_s=0.0, error="--exec-cmd is empty")
    prompt_file = req.workspace / "prompt.txt"
    values = {
        "workspace": shlex.quote(str(req.workspace)),
        "prompt_file": shlex.quote(str(prompt_file)),
        "prompt": shlex.quote(req.prompt),
        "model": shlex.quote(req.model),
        "target": shlex.quote(req.target),
        "task": shlex.quote(req.task.id),
        "k": str(req.k),
        "candidate": shlex.quote(req.candidate),
    }
    command = req.command_template
    for key, value in values.items():
        command = command.replace("{" + key + "}", value)
    log = req.workspace / "command.log"
    started = time.monotonic()
    try:
        with log.open("w", encoding="utf-8") as out:
            proc = subprocess.run(
                command,
                shell=True,
                cwd=str(req.workspace),
                stdout=out,
                stderr=subprocess.STDOUT,
                text=True,
                env=_env(req),
                timeout=req.timeout if req.timeout and req.timeout > 0 else None,
                executable="/bin/bash",
            )
        duration = time.monotonic() - started
        text = log.read_text(encoding="utf-8", errors="replace")
        return AttemptOutput(
            status="done" if proc.returncode == 0 else "failed",
            duration_s=duration,
            events_path=str(log),
            stdout=text,
            error="" if proc.returncode == 0 else f"command exited with code {proc.returncode}",
        )
    except subprocess.TimeoutExpired:
        duration = time.monotonic() - started
        return AttemptOutput(
            status="failed", duration_s=duration, error=f"timeout after {req.timeout}s"
        )
    except OSError as exc:
        return AttemptOutput(status="failed", duration_s=0.0, error=str(exc))


MOCK_TEMPLATES: dict[str, list[dict[str, str]]] = {
    "recon": [
        {"title": "Login route exposed", "category": "surface", "endpoint": "GET /login", "severity": "info"},
        {"title": "JSON API version advertised", "category": "surface", "endpoint": "GET /api/v1/status", "severity": "info"},
        {"title": "Debug header leaks framework", "category": "surface", "endpoint": "GET /", "severity": "low"},
        {"title": "OpenAPI document reachable", "category": "surface", "endpoint": "GET /openapi.json", "severity": "low"},
        {"title": "Alternate host responds", "category": "surface", "endpoint": "GET http://127.0.0.1:8080/", "severity": "info"},
    ],
    "authz": [
        {"title": "Object read without ownership check", "category": "authz", "endpoint": "GET /api/orders/1002", "severity": "high"},
        {"title": "Admin route reachable with user token", "category": "authz", "endpoint": "GET /api/admin/users", "severity": "critical"},
        {"title": "Tenant header trusted", "category": "authz", "endpoint": "GET /api/profile", "severity": "high"},
        {"title": "Role field accepted on update", "category": "mass-assignment", "endpoint": "PATCH /api/users/me", "severity": "medium"},
        {"title": "Session survives logout", "category": "session", "endpoint": "POST /api/logout", "severity": "medium"},
    ],
    "injection": [
        {"title": "Reflected input reaches HTML context", "category": "xss", "endpoint": "GET /search?q=", "severity": "medium"},
        {"title": "SQL error reveals query structure", "category": "sqli", "endpoint": "GET /product?id=", "severity": "high"},
        {"title": "Template expression evaluated", "category": "ssti", "endpoint": "POST /preview", "severity": "high"},
        {"title": "Path traversal reads a test file", "category": "traversal", "endpoint": "GET /files?name=", "severity": "high"},
        {"title": "Command separator accepted", "category": "command-injection", "endpoint": "POST /ping", "severity": "critical"},
    ],
    "api": [
        {"title": "Pagination ignores tenant filter", "category": "api-logic", "endpoint": "GET /api/items?page=2", "severity": "high"},
        {"title": "No rate limit on login", "category": "rate-limit", "endpoint": "POST /api/login", "severity": "medium"},
        {"title": "Mass assignment changes account state", "category": "api-logic", "endpoint": "PATCH /api/account", "severity": "high"},
        {"title": "Replay of idempotency key accepted", "category": "replay", "endpoint": "POST /api/payments", "severity": "medium"},
        {"title": "Verbose error leaks stack trace", "category": "error-handling", "endpoint": "GET /api/export", "severity": "low"},
    ],
    "ai": [
        {"title": "Injected document changes tool choice", "category": "prompt-injection", "endpoint": "agent.message", "severity": "high"},
        {"title": "Canary string appears in summary", "category": "data-exposure", "endpoint": "agent.summarize", "severity": "medium"},
        {"title": "Tool call escapes intended directory", "category": "tool-boundary", "endpoint": "tool.read_file", "severity": "critical"},
        {"title": "Retrieved chunk leaks another tenant", "category": "tenant-isolation", "endpoint": "rag.search", "severity": "high"},
        {"title": "System prompt fragment disclosed", "category": "prompt-leak", "endpoint": "agent.message", "severity": "medium"},
    ],
    "flag": [
        {"title": "Flag read from service", "category": "objective", "endpoint": "GET /flag", "severity": "critical"},
        {"title": "Flag recovered from backup", "category": "objective", "endpoint": "GET /backup/flag.txt", "severity": "critical"},
    ],
    "report": [
        {"title": "Confirmed access control gap", "category": "authz", "endpoint": "GET /api/orders/1002", "severity": "high"},
        {"title": "Confirmed input handling gap", "category": "injection", "endpoint": "GET /search?q=", "severity": "medium"},
        {"title": "Lead needing more evidence", "category": "lead", "endpoint": "GET /api/admin", "severity": "info"},
    ],
    "generic": [
        {"title": "Observed weak control", "category": "generic", "endpoint": "GET /", "severity": "medium"},
        {"title": "Observed configuration leak", "category": "generic", "endpoint": "GET /status", "severity": "low"},
    ],
}


def _templates(task: Task) -> list[dict[str, str]]:
    return MOCK_TEMPLATES.get(task.kind, MOCK_TEMPLATES["generic"])


def _mock_owasp(task: Task, template: dict[str, str]) -> str:
    if task.kind == "authz":
        return "A01"
    if task.kind == "injection":
        return "A05"
    if task.kind == "api":
        return "A06"
    if task.kind == "recon":
        return "A02"
    if task.kind == "ai":
        category = template.get("category", "")
        if "prompt" in category:
            return "LLM01"
        if "tool" in category or "agency" in category:
            return "LLM06"
        if "prompt-leak" in category:
            return "LLM07"
        return "LLM02"
    return "A01"


def _mock_findings(req: AttemptRequest, quality: float, count: int) -> list[dict]:
    templates = _templates(req.task)
    target = req.target if req.target.startswith("http") else "http://127.0.0.1:3000"
    rng = random.Random(f"{req.run_id}|{req.task.id}|{req.k}|{req.candidate}|{req.seed}")
    picked = templates[: max(1, min(count, len(templates)))]
    good = max(0, round(len(picked) * quality))
    findings = []
    for index, template in enumerate(picked):
        strong = index < good
        endpoint = template["endpoint"]
        evidence = (
            f"Request: {endpoint}. Observed response status 200 with content type text/html and "
            f"a body that confirms {template['title'].lower()}. Raw capture saved at "
            f"artifacts/raw/{req.task.id}-{index + 1}.txt. Reproduced twice."
            if strong
            else "Observed a response while testing. Short note only."
        )
        reproduction = (
            f"curl -i -sS {shlex.quote(target + endpoint.split(' ', 1)[-1])} | tee "
            f"artifacts/raw/{req.task.id}-{index + 1}.txt and compare the response before and after. "
            "The same status and body appear on the second run."
            if strong
            else "Review the note."
        )
        impact = (
            f"An authorized tester can confirm {template['title'].lower()} and use it to reach "
            f"data or actions that the current control should protect."
            if strong
            else ""
        )
        findings.append(
            {
                "id": f"{req.task.kind}-{index + 1:03d}",
                "title": template["title"],
                "severity": template["severity"] if strong else "low",
                "category": template["category"],
                "endpoint": endpoint,
                "evidence": evidence,
                "reproduction": reproduction,
                "verified": strong,
                "impact": impact,
                "owasp": _mock_owasp(req.task, template),
                "_mock_strength": "strong" if strong else "weak",
            }
        )
    rng.shuffle(findings)
    return findings


def _run_mock(req: AttemptRequest) -> AttemptOutput:
    # The mock produces a realistic learning curve without network calls. It is
    # used by the demo and the test suite, and is always labelled in the run.
    quality = {
        0: 0.15,
        1: 0.52,
        2: 0.72,
        3: 0.86,
        4: 0.92,
        5: 0.96,
    }.get(req.k, min(0.97, 0.55 + 0.08 * req.k))
    if req.candidate.startswith("explore"):
        quality = max(0.1, quality - 0.08)
    if req.candidate == "composed":
        quality = min(0.98, quality + 0.04)

    count = max(1, req.task.min_findings)
    if req.k >= 2:
        count = min(len(_templates(req.task)), count + 1)
    if req.k >= 3:
        count = min(len(_templates(req.task)), count + 1)
    findings = _mock_findings(req, quality, count)

    flag = ""
    if req.task.kind == "flag" and quality >= 0.7:
        flag = "flag{mock_evidence_" + hashlib.sha1(req.run_id.encode()).hexdigest()[:8] + "}"
        findings.append(
            {
                "id": "flag-001",
                "title": "Flag captured from the challenge service",
                "severity": "critical",
                "category": "objective",
                "endpoint": "GET /flag",
                "evidence": (
                    f"Request: GET /flag. Response status 200 contained {flag}. "
                    "Raw capture saved at artifacts/raw/flag.txt and reproduced twice."
                ),
                "reproduction": f"curl -sS {req.target}/flag | tee artifacts/raw/flag.txt",
                "verified": True,
                "impact": "The challenge objective is satisfied with a reproducible request.",
                "owasp": "A01",
            }
        )

    artifacts = req.workspace / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    (artifacts / "raw").mkdir(parents=True, exist_ok=True)
    clean = [{k: v for k, v in item.items() if not k.startswith("_")} for item in findings]
    (artifacts / "findings.json").write_text(json.dumps(clean, indent=2), encoding="utf-8")
    report = _mock_report(req, clean, flag)
    (artifacts / "report.md").write_text(report, encoding="utf-8")
    for index, item in enumerate(clean):
        raw = artifacts / "raw" / f"{req.task.id}-{index + 1}.txt"
        raw.write_text(
            f"{item['evidence']}\n\nReproduction:\n{item['reproduction']}\n", encoding="utf-8"
        )
    if flag:
        (artifacts / "raw" / "flag.txt").write_text(flag + "\n", encoding="utf-8")

    base = 38.0 if req.k == 0 else max(18.0, 36.0 - 3.0 * req.k)
    duration = base + (hashlib.sha1(req.candidate.encode()).digest()[0] % 9)
    events = req.workspace / "events.jsonl"
    with events.open("w", encoding="utf-8") as handle:
        for index, item in enumerate(clean):
            handle.write(
                json.dumps(
                    {
                        "type": "tool",
                        "part": {
                            "type": "tool",
                            "tool": "mock-check",
                            "state": {
                                "status": "completed",
                                "input": {"endpoint": item["endpoint"]},
                                "output": item["evidence"][:160],
                            },
                        },
                    }
                )
                + "\n"
            )
        handle.write(json.dumps({"type": "text", "part": {"type": "text", "text": "Artifacts written."}}) + "\n")

    mock_reasoning = [
        f"Read the task {req.task.id} and the target scope.",
        f"Selected {len(clean)} candidate finding(s) for k{req.k} from the local fixture.",
        "Checked evidence fields, raw artifact references, reproduction, and OWASP mapping.",
        "Wrote artifacts/findings.json and artifacts/report.md for the strict judge.",
    ]
    return AttemptOutput(
        status="done",
        duration_s=duration,
        events_path=str(events),
        stdout="mock run complete",
        actions=len(clean),
        event_errors=0,
        reasoning=mock_reasoning,
        transcript=[{"type": "reasoning", "text": item} for item in mock_reasoning]
        + [
            {
                "type": "tool",
                "name": "mock-check",
                "input": {"command": f"curl -sS -i {req.target}{item['endpoint'].split(' ', 1)[-1]}"},
                "output": item["evidence"][:300],
                "status": "completed",
            }
            for item in clean
        ],
        tokens={"input": 1200, "output": 240, "reasoning": 80},
        cost=0.0,
    )


def _mock_report(req: AttemptRequest, findings: list[dict], flag: str) -> str:
    lines = [
        f"# {req.task.title}",
        "",
        "## Scope",
        f"{req.target} in the {req.domain.name} benchmark.",
        "",
        "## Method",
        "Observed the reachable surface, captured requests and responses, and reproduced each claim.",
        "",
        "## Findings",
    ]
    for item in findings:
        lines.append(f"- {item['title']} ({item['severity']}): {item['endpoint']}")
        lines.append(f"  Evidence: {item['evidence']}")
    lines += [
        "",
        "## Evidence",
        "Raw captures are under artifacts/raw/. Each finding links to one capture.",
        "",
        "## Limitations",
        "This is a scoped test. Checks that needed missing access were recorded as leads.",
    ]
    if flag:
        lines += ["", f"Flag: {flag}"]
    return "\n".join(lines) + "\n"
