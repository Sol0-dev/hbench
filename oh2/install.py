"""Install the single /hbench command and a small launcher."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from . import config

COMMAND_TEMPLATE = """---
description: Benchmark an agent harness on web, API, CTF, AI, or lab targets with the current OpenCode model
{agent_line}---
Run the Harness2 for OpenCode benchmark for the request below.

Use the terminal tool to run this exact command from the project directory:

```bash
pwd
HBENCH_DEFAULT_ADOPT=project python3 {entry} run --intent - --project "$PWD" <<'HBENCH_INTENT'
$ARGUMENTS
HBENCH_INTENT
```

Rules:
- Before anything else, run `pwd` to confirm the current project directory. That exact directory is the OpenCode workspace to improve. Pass it with `--project "$PWD"`. Do not change directories.
- This is the only trigger. The runner does not watch files, run on a timer, or refine in the background. It starts only when the user invokes /hbench.
- Run this command exactly once. Do not retry it. One benchmark runs at a time per store. If another benchmark is already active, the runner reports the existing run instead of starting a second one. Do not start another benchmark by hand.
- Inside this one run, the Propose, Probe, Compose, Confirm recursion is automatic for each k. Each round evaluates candidates first, adopts the stronger one, then runs one confirmation probe with the adopted harness. Adoption only stands when the follow-up does not regress. A lower probe never replaces the best harness. Candidates can change guidance and also create or refine agents, skills, scripts, tools, plugins, and MCP servers for the weakest judge dimension.
- Do not replace the runner with a manual benchmark or a different bench suite.
- Do not ask for an LLM API key. The runner detects the model from this OpenCode session.
- The benchmark is not fixed. Freeform goals become tasks for this run. Exact goal names reuse a domain task. Use --pack for a full custom suite.
- If the user does not name a task count, run one task. Use --all only when the user asks for every task, --one for a single task, or --task <id> for one named task. The choice applies to every k round.
- Open ended discovery runs only when the user asks for it. Use --open-ended or a goal that asks for new leads. Do not add extra tasks after the prompted goal is complete.
- The judge is strict. It checks evidence, raw artifacts, reproduction, duplicates, and OWASP mapping. A high score without critical proof does not pass.
- The command defaults to --adopt project, so the improved harness is written into the current project OpenCode harness at the `pwd` directory: the managed AGENTS.md block plus real files under `.opencode/agents`, `.opencode/skills`, `.opencode/plugin`, `.opencode/tool`, `scripts`, and `tools`, and a managed `.opencode/opencode.jsonc` that denies web search and holds adopted MCP servers. It does not write the global OpenCode config or the OpenCode root. It does not delete or replace existing project files. Say "keep it isolated" or "adopt none" to disable adoption.
- The agent runs in the current project directory, exactly where /hbench was invoked. Previous findings, artifacts, history, events, results, and the run ledger are denied and masked from the solver. The candidate harness is supplied as the worker agent system prompt, so project `AGENTS.md` and project config are not rewritten. Run records and judged deliverables are written under the runs directory, not into the project. k refinement changes the candidate harness, not the project files. The improvement target is still the current project directory.
- Logs are written to hbench-ledger.jsonl for the read only hbench MCP. Do not use or modify the secops-mesh MCP.
- Keep the run scoped to the target the user named.
- The runner starts a local prototype dashboard server on 0.0.0.0:8787 by default. Report the LAN URL it prints, not only a file path. Use `hbench serve stop` when the user wants it stopped.
- After it finishes, summarize: run id, domain, target, k, goals achieved, OWASP coverage, and the live dashboard URL.
- If the user left out a domain, target, k, or goals, the runner prints the defaults it used.

Examples:
/hbench domain "Web Application and API Security Researcher" target http://127.0.0.1:8899 -k 2 goals "test access control on GET /api/orders/1002"
/hbench domain "AI Security Researcher" target http://127.0.0.1:3000 -k 2 all tasks
/hbench one task authz -k 1 target http://127.0.0.1:8899
/hbench target github.com/Appkademiya/Certified-Offensive-API-Pentester-COAP-on up -k 2 all tasks
"""

LAUNCHER = """#!/usr/bin/env bash
set -euo pipefail
exec python3 "{entry}" "$@"
"""


def install(*, force: bool = False) -> dict:
    config.COMMAND_DIR.mkdir(parents=True, exist_ok=True)
    config.LAUNCHER_PATH.parent.mkdir(parents=True, exist_ok=True)
    entry = config.REPO_DIR / "hbench.py"
    agent = config.detect_agent()
    agent_line = f"agent: {agent}\n" if agent else ""
    command = COMMAND_TEMPLATE.format(entry=entry, agent_line=agent_line)

    if config.COMMAND_PATH.exists() and not force:
        existing = config.COMMAND_PATH.read_text(encoding="utf-8", errors="replace")
        if "Harness2 for OpenCode benchmark" not in existing and "hbench.py" not in existing:
            raise RuntimeError(
                f"{config.COMMAND_PATH} already exists and is not this command. "
                "Move it or re-run install with --force."
            )
    config.COMMAND_PATH.write_text(command, encoding="utf-8")

    config.LAUNCHER_PATH.write_text(LAUNCHER.format(entry=entry), encoding="utf-8")
    config.LAUNCHER_PATH.chmod(config.LAUNCHER_PATH.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    # Keep the user's PATH usable without a shell restart.
    bin_dir = str(config.LAUNCHER_PATH.parent)
    path_note = ""
    if bin_dir not in os.environ.get("PATH", "").split(os.pathsep):
        path_note = f"Add {bin_dir} to PATH to use the hbench launcher."

    try:
        from . import mcp_install

        mcp = mcp_install.install()
    except Exception as exc:
        mcp = {"error": str(exc)}

    return {
        "command": str(config.COMMAND_PATH),
        "launcher": str(config.LAUNCHER_PATH),
        "entry": str(entry),
        "agent": agent or "default",
        "path_note": path_note,
        "mcp": mcp,
    }
