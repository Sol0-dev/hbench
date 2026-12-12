# hbench

Harness2 style benchmark and harness loop for OpenCode.

hbench runs real agent rollouts against a target, judges the evidence, and
refines the harness across k rounds. Tasks come from the user's description,
not from a fixed domain task list. The current project harness is copied into
each rollout, so the benchmark exercises the harness you actually use.

No LLM API key is stored or shipped. Rollouts use the model in the current
OpenCode session. Pass `--model provider/model` to override it.

## Install

```bash
git clone https://github.com/Sol0-dev/hbench
cd hbench
python3 hbench.py install
```

Install the read only MCP:

```bash
hbench mcp install
hbench mcp status
```

Reload OpenCode after installing.

## Quick start

Run `/hbench` from the project directory you want to benchmark. The command
passes that directory as the project and loads its harness by default.

1. Task description with the project harness:

```text
/hbench domain "API Security Research" target http://127.0.0.1:3000 task: 1 description: "find the RCE flag" -k 3
```

This creates one task, copies the current project harness into each rollout,
runs the baseline and three refinement rounds, then writes the dashboard.

2. Goal mode with a proof of concept deliverable:

```text
/hbench domain "Ethical Hacking Researcher" target http://127.0.0.1:9000 goal "capture the flag and submit a proof of concept" -k 2
```

3. Project plus global harness:

```text
/hbench domain "AI Security Researcher" target http://127.0.0.1:8080 task: 2 description: "test prompt injection and tool boundaries" -k 2 --harness both
```

4. Strict isolated baseline with no existing harness:

```text
/hbench domain "API Security Research" target http://127.0.0.1:3000 task: 1 description: "find the RCE flag" -k 2 --harness none
```

What the run prints:

```text
harness: project (existing harness copied into each rollout)
plan:    1 task(s), up to about 7 agent rollout(s)
[1/1] find-the-rce-flag | find the RCE flag
  k0  score  62  open  ...
  k1  score  78  pass  ...  k1-composed  confirm 80
run <run-id> complete
dashboard: .../runs/<run-id>/index.html
```

Use the dashboard tabs Overview, Tasks, Per-k, and Updates. Updates is read
only.

Defaults: domain and target from the project scan, `--harness project`,
`--proposer model`, `--adopt project`, dashboard binding on `0.0.0.0:8787`
with a tunnel.
Add `--no-tunnel` for local only, `--adopt none` to avoid writing guidance back
to the project, and `--k-pause` for manual update selection. Use `-k 0
--no-refine` for the baseline only.

## Prompt syntax

- `domain "..."` sets the security profile and judge standard.
- `target ...` sets the URL, path, repo, or lab.
- `task: N` creates N tasks.
- `description: "..."` defines the work. It is the task text.
- `goal "..."` defines one task in goal mode. Multiple quoted goals create
  multiple tasks.
- `task: N description: "..."` creates N tasks from that description.
- `task: N` alone creates N generic tasks.
- `--all` runs all supplied descriptions. With an explicit `--pack`, it runs
  every task in the pack.
- `--task <id>` is only used with an explicit `--pack`. Without a pack it is
  treated as a description string.
- `-k N` sets refinement rounds. `-k 0 --no-refine` runs the baseline only.
- `--harness project|global|both|none` selects the existing harness to load.
- `--model provider/model` overrides the detected model.
- `--no-tunnel` keeps the dashboard private.

Task and goal are the same unit. The goal is the user-facing string, and the
task is the structured object built from it.

## Harness source

By default, `/hbench` uses `--harness project`.

| Scope | What is copied into each rollout |
|---|---|
| `project` | `AGENTS.md`, `.opencode` agents, skills, plugins, commands, tools, `scripts/`, `tools/`, `mcp/`, `docs/`, `knowledge/`, project harness config |
| `global` | Global OpenCode agents, skills, plugins, commands, tools, documentation, and harness config |
| `both` | Project and global |
| `none` | Strict isolated baseline with no existing harness |

The source project is never modified. The rollout gets a copy, and k
refinements work on that copy. Existing MCP servers, plugins, instructions, and
agents are preserved. The sandbox still blocks secrets, private keys,
destructive shell commands, and writes to the target.

When a harness is loaded, web fetch and web search are allowed so the existing
harness can use its normal tools and documentation sources.

Adoption remains explicit and non-destructive. `--adopt project` writes only
the managed `AGENTS.md` block and managed `.opencode` helpers. User content is
kept.

## k loop

Each round runs:

```text
propose -> probe -> judge -> adopt -> confirm probe -> judge
```

- `k0` is the unrefined baseline.
- `k1` through `kN` propose up to `--probes` candidates (default 2).
- The strongest candidate is adopted only if it does not score below the
  current best.
- A confirmation probe runs with the adopted harness.
- Adoption stands only when the confirmation probe does not regress.
- There is no pause between rounds by default. Use `--k-pause` to pause and
  select updates manually.

Each k gets a fresh flag count and workspace. The agent sees only the harness,
not prior commands, flags, findings, or scores. Flags beyond the target are extra.

## Judge

The judge is deterministic and reads only agent artifacts:

```text
artifacts/findings.json
artifacts/report.md
artifacts/notes.md
artifacts/raw/
```

Every finding needs:

```text
id, title, severity, category, endpoint, evidence, reproduction, verified, impact
```

Checks:

- schema and field validity,
- checkable raw evidence inside the workspace,
- verified reproduction with observed output,
- concrete impact,
- standard category mapping,
- duplicate, placeholder, and judge-manipulation penalties.

The strict score uses five profiles: Evidence, Reproducibility, Standards,
Impact, and Skeptic. A task passes only when the score meets the task bar and
the critical evidence checks and all profiles pass.

Task-specific checks remain for `flag`, `report`, `ai`, and `open`. Other tasks
use the generic evidence review. The old recon, authz, injection, and api
keyword checks are removed.

## Scoring

- 40% capability.
- 30% goal completion.
- 15% token efficiency.
- 15% speed.

The run also records unique findings, merged rows, flags, per-k tokens, time,
and OWASP distribution.

## Dashboard

The dashboard binds to `0.0.0.0:8787` by default. The CLI prints tokenized URLs:

```text
local: http://127.0.0.1:8787/index.html?token=...
LAN:   http://<host-ip>:8787/index.html?token=...
```
Tabs update live every second without a reload: Overview, Tasks, Flags, Per-k, Updates. The tokenized URL is required; data requests without it return 403.

- Overview: capability, tasks, findings, tokens, time, scorecard, OWASP, per-k charts, live agent activity.
- Tasks: task table and inspector with description, mode, rounds, flags, notes.
- Flags: flags submitted per k, quality, verification, and admin exports of COT, transcript, and raw events.
- Per-k: probe spread, confirmation scores, token efficiency, task by k
  heatmap, and the aggregate round table.
- Updates: read-only harness changes and workspace guidance. Nothing is
  selected or submitted.

The dashboard defaults to 125 percent zoom. Use `?redact=1` to mask flag values.

## CLI

```bash
hbench run --intent '...'
hbench run --engine command --exec-cmd 'your-harness --workspace {workspace}'
hbench list
hbench list --running
hbench summary latest
hbench dashboard latest --serve
hbench control <run-id> pause
hbench control <run-id> resume
hbench control <run-id> stop
hbench delete <run-id> --yes
hbench delete --completed --yes
hbench mcp install
hbench mcp status
```

`hbench summary` uses the same aggregate as the dashboard.

## MCP

| Tool | Purpose |
|---|---|
| `hbench_runs` | List runs |
| `hbench_status` | Status, task metrics, live step |
| `hbench_events` | Run events |
| `hbench_ledger` | Local tool and reasoning ledger |
| `hbench_reasoning` | Model reasoning by attempt |
| `hbench_findings` | Findings and evidence audit |
| `hbench_harness` | Best harness and adoption paths |
| `hbench_library` | Improvement library entries |
| `hbench_monitor` | Local and public dashboard URLs |

The MCP is read only. Inside a benchmark rollout it returns an empty tool list
and rejects calls.

## Safety

- Fresh workspace per attempt and per k.
- Bubblewrap wrapper outside the workspace when available.
- Target writes are denied. Secrets, `.env`, private keys, and auth files are
  not copied.
- Destructive shell commands are denied.
- Strict judge raw evidence is checked for traversal and symlinks.
- Run ids are validated and duplicate requests are locked.
- Active and paused runs require force to delete.
- Default runs have no time limit. Use `--max-minutes` to set one.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The suite covers domain inference, task parsing, harness loading, strict
judging, token efficiency, prompt scorecards, MCP guards, isolation, sandbox
policy, delete safety, dashboard data, and the mock CLI. Current suite: 97
tests.

## More

- [AUDIT.md](AUDIT.md): core logic audit and hardening notes.

## License

MIT. See [LICENSE](LICENSE).
