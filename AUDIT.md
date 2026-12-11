# hbench audit and hardening

This audit covered the core benchmark, the hbench MCP server, and the web
interface. It combined a full code read with targeted function-level checks and
a real OpenCode rollout.

## Outcome

The core logic failures below are fixed and covered by tests. The suite now has
58 tests, including strict judge, isolation, MCP protocol, delete safety, goal
parsing, target scope, and dashboard data tests.

Latest verification:

```text
Ran 58 tests in 57.995s
OK
```

## Fixed core logic failures

### Isolation and memory separation

- Inner rollouts used to fall back to the allow-all `auto` agent. Every
  rollout now writes `.opencode/agents/hbench.md` and runs with
  `--agent hbench`. The agent denies external directories, sibling paths,
  `attempt.json`, `results.json`, the ledger, and adopted harness internals.
  `oh2/executor.py`, `oh2/config.py`
- Every MCP server is disabled by name in the rollout `opencode.json` without
  copying provider secrets. `oh2/sandbox.py`
- The hbench MCP has a second guard: when `HBENCH_WORKSPACE` or
  `HBENCH_RUN_ID` is present it returns an empty tool list and rejects tool
  calls. `oh2/mcp_server.py`

### Strict judge

- Strict mode now requires a real `artifacts/raw/` reference. Inline prose
  alone no longer passes evidence.
- Raw references are resolved under the workspace. Absolute paths, `..`, and
  symlinks are rejected. `oh2/judge.py`
- `critical_ok` now requires a non-zero task-specific check and at least one
  valid raw reference. A high score cannot pass without them.
- Flag tasks require the flag in a raw artifact. `oh2/judge.py`
- Low-quality and unmapped findings are kept as raw rows but are not counted
  as evidence findings or flags. `oh2/store.py`

### Task and goal parsing

- A number inside `goal: "find 5 goals"` no longer sets the task count.
  `oh2/cli.py`
- Unknown `--task` ids now select no tasks instead of silently running the
  whole domain. `oh2/domains.py`
- An explicit domain or pack now controls the judge standard; the project scan
  only supplies the standard for an inferred domain. `oh2/cli.py`

### Run state and control

- A stop or budget-exhausted task is no longer overwritten to `complete`.
  `oh2/recursion.py`
- `mark complete` is cooperative. It writes a `complete` control action
  instead of sending SIGTERM, so the runner cannot overwrite it with
  `stopped`. `oh2/dashboard.py`, `oh2/control.py`
- SIGTERM reconciliation marks pending and running tasks stopped or complete.
  `oh2/cli.py`

### Delete and path safety

- Active, paused, pausing, and stopping runs require force for deletion.
  `oh2/dashboard.py`
- `delete completed` only deletes runs whose status is complete.
- Run ids are validated at the store boundary and in the CLI and MCP.
  `oh2/store.py`, `oh2/cli.py`, `oh2/mcp_server.py`
- A local target path that contains the run store or workspace is no longer
  mounted into the sandbox. `oh2/sandbox.py`

### Target scope

- Lab host detection no longer uses substring matching. Deceptive public hosts
  such as `ctf.evil.example` and `127.attacker.example` require explicit
  authorization. `oh2/targets.py`

### Discovery counting

- Findings merge by endpoint, OWASP category, title signature, and shared flag.
- Query parameter names and object IDs stay distinct, so two SQL injection
  parameters or two IDOR objects do not collapse into one. Method and URL
  forms normalize to the same endpoint. `oh2/store.py`
- `finding_count` is evidence backed. `raw_finding_count` keeps the raw total.
  `flags` are counted once and placeholders such as `FLAG{...}` are ignored.

### MCP server

- Invalid JSON returns `-32700`; non-object requests return `-32600`; bad
  params return `-32602`; notifications get no response; one bad frame no
  longer kills the process. `oh2/mcp_server.py`
- `run_id` traversal is rejected.
- A task-filtered `hbench_findings` call returns a task-scoped aggregate, not
  every task's findings.
- The MCP store does not create the runs directory on read.
- `hbench_monitor` includes the public tunnel URL.

### Web interface

- The server no longer serves the whole runs directory. Only `/index.html` and
  `/dashboard.json` are readable. `results.json`, attempt records, artifacts,
  logs, and metadata return 404. `oh2/dashboard.py`
- Admin POSTs require a per-process localhost admin cookie, no forwarded
  header, `application/json`, and a body size limit. The tunnel cannot obtain
  the cookie.
- `--no-tunnel` is forwarded to the background server.
- `stop all runs` no longer kills the dashboard server before responding.
- The All runs table has per-run Pause, Continue, Stop, Complete, and Delete
  buttons.
- Polling preserves checked rows, refreshes the run selector, respects manual
  selection, and no longer reloads on a transient write race.
- Dashboard and data writes are atomic and use one snapshot.
- Redaction mode masks flags in the findings table, summary, and raw JSON.

## Remaining known limits

- The public tunnel is still read-only for normal data. Anyone with the random
  URL can read evidence findings and captured flags. Use `--no-tunnel` or
  `?redact=1` when that matters.
- Stale PID checks use `os.kill(pid, 0)` without process-start identity checks.
  A reused PID could still be signaled by a control action.
- The MCP reads `HBENCH_RUNS_DIR` or the default runs directory. A run created
  with a custom `--runs-dir` is only visible when that path is exported to the
  MCP.
- The admin cookie is per server process, so restarting the server requires
  reloading the dashboard before admin actions work again.
- The flag A/B experiment is a pilot. The model is stochastic and the target
  can rate limit.
