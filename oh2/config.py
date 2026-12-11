"""Runtime discovery for Harness2 for OpenCode.

The runner never asks for an LLM API key. It discovers the model that the
current OpenCode session is already using and shells out to the installed
OpenCode CLI for every agent rollout.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

APP = "harness2-opencode"
VERSION = "0.1.0"
SCHEMA = 1

PKG_DIR = Path(__file__).resolve().parent
REPO_DIR = PKG_DIR.parent
ASSETS = PKG_DIR / "assets"
PACKS = PKG_DIR / "packs"


def _xdg(name: str, default: Path) -> Path:
    raw = os.environ.get(name, "").strip()
    return Path(raw).expanduser() if raw else default


DATA_HOME = _xdg("XDG_DATA_HOME", Path.home() / ".local" / "share")
CONFIG_HOME = _xdg("XDG_CONFIG_HOME", Path.home() / ".config")
STATE_HOME = _xdg("XDG_STATE_HOME", Path.home() / ".local" / "state")

DEFAULT_RUNS_DIR = Path(
    os.environ.get("HBENCH_RUNS_DIR", DATA_HOME / APP / "runs")
).expanduser()
# Solver workspaces use a neutral path so the agent never sees benchmark names,
# run ids, task ids, k values, or candidate labels in its working directory.
WORKSPACE_ROOT = Path(
    os.environ.get("AGENT_WORKSPACE_ROOT", STATE_HOME / "agent-work")
).expanduser()
COMMAND_DIR = CONFIG_HOME / "opencode" / "commands"
COMMAND_PATH = COMMAND_DIR / "hbench.md"
LAUNCHER_PATH = Path.home() / ".local" / "bin" / "hbench"


@dataclass(frozen=True)
class ModelChoice:
    model: str
    source: str
    variant: str = ""

    @property
    def cli_value(self) -> str:
        return f"{self.model}#{self.variant}" if self.variant and self.variant != "default" else self.model


def opencode_bin() -> str:
    found = shutil.which("opencode")
    if found:
        return found
    fallback = Path.home() / ".opencode" / "bin" / "opencode"
    return str(fallback) if fallback.is_file() else "opencode"


def _run_json(argv: list[str], timeout: int = 30) -> dict | list | None:
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None


def detect_model(explicit: str | None = None) -> ModelChoice:
    """Use the model the current OpenCode user is using.

    Detection order:
    1. explicit --model
    2. the current OpenCode session model
    3. the OpenCode default model
    4. the project or global config model
    5. the first installed model
    """
    if explicit and str(explicit).strip():
        return ModelChoice(model=str(explicit).strip(), source="explicit --model")

    oc = opencode_bin()
    session = os.environ.get("OPENCODE_SESSION_ID", "").strip()
    if session:
        payload = _run_json([oc, "api", "get", f"/api/session/{session}"])
        if isinstance(payload, dict):
            data = payload.get("data", payload)
            model = data.get("model") if isinstance(data, dict) else None
            if isinstance(model, dict) and model.get("providerID") and model.get("id"):
                return ModelChoice(
                    model=f"{model['providerID']}/{model['id']}",
                    source=f"session {session}",
                    variant=str(model.get("variant") or ""),
                )

    payload = _run_json([oc, "api", "get", "/api/model/default"])
    if isinstance(payload, dict):
        data = payload.get("data", payload)
        if isinstance(data, dict) and data.get("providerID") and data.get("id"):
            return ModelChoice(
                model=f"{data['providerID']}/{data['id']}",
                source="opencode default",
                variant=str(data.get("variant") or ""),
            )

    for path in (
        CONFIG_HOME / "opencode" / "opencode.json",
        CONFIG_HOME / "opencode" / "opencode.jsonc",
        Path.cwd() / "opencode.json",
        Path.cwd() / ".opencode" / "opencode.json",
    ):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
            text = _strip_jsonc(text)
            doc = json.loads(text)
        except (OSError, json.JSONDecodeError):
            continue
        model = doc.get("model")
        if isinstance(model, str) and model.strip():
            return ModelChoice(model=model.strip(), source=str(path))

    try:
        proc = subprocess.run(
            [oc, "models"], capture_output=True, text=True, timeout=30, check=False
        )
        lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        if lines:
            return ModelChoice(model=lines[0], source="first installed model")
    except (OSError, subprocess.TimeoutExpired):
        pass

    return ModelChoice(model="", source="not detected")


def _strip_jsonc(text: str) -> str:
    out: list[str] = []
    in_string = False
    escape = False
    i = 0
    while i < len(text):
        ch = text[i]
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if in_string:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and nxt == "/":
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and nxt == "*":
            i += 2
            while i + 1 < len(text) and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def detect_agent(configured: str | None = None) -> str:
    if configured:
        return configured
    oc = opencode_bin()
    payload = _run_json([oc, "api", "get", "/api/agent"])
    names: set[str] = set()
    if isinstance(payload, dict):
        data = payload.get("data", [])
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and item.get("name"):
                    names.add(str(item["name"]).lower())
    agent_dir = CONFIG_HOME / "opencode" / "agents"
    if agent_dir.is_dir():
        names.update(p.stem for p in agent_dir.glob("*.md"))
    if "auto" in names:
        return "auto"
    if "build" in names:
        return "build"
    return ""


def detect_bench_agent(configured: str | None = None) -> str:
    """Pick an agent that does not carry an allow-all policy.

    The outer /hbench command can use an auto agent. Inner rollouts must use a
    restricted agent so the workspace permission policy is not overridden.
    """
    if configured:
        return configured
    oc = opencode_bin()
    payload = _run_json([oc, "api", "get", "/api/agent"])
    names: set[str] = set()
    if isinstance(payload, dict):
        data = payload.get("data", [])
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and item.get("name"):
                    names.add(str(item["name"]).lower())
    agent_dir = CONFIG_HOME / "opencode" / "agents"
    if agent_dir.is_dir():
        names.update(p.stem for p in agent_dir.glob("*.md"))
    for candidate in ("hbench", "build"):
        if candidate in names:
            return candidate
    # The rollout workspace gets a generated hbench agent. Never fall back to
    # an allow-all auto agent; that would override the workspace policy.
    return "hbench"


def runs_dir(raw: str | None = None) -> Path:
    path = Path(raw).expanduser() if raw else DEFAULT_RUNS_DIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def command_installed() -> bool:
    return COMMAND_PATH.is_file()


def launcher_installed() -> bool:
    return LAUNCHER_PATH.is_file()


def opencode_version() -> str:
    try:
        proc = subprocess.run(
            [opencode_bin(), "--version"], capture_output=True, text=True, timeout=20, check=False
        )
        return (proc.stdout or proc.stderr).strip() or "unknown"
    except (OSError, subprocess.TimeoutExpired):
        return "not found"
