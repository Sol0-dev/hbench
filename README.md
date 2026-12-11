# hbench

Benchmark an agent harness on web apps, APIs, CTFs, AI systems, networks, or
cloud labs. One command. No LLM API key. Locked to
`opencode-go/deepseek-v4.1-flash` (DeepSeek V4.1 Flash 1017 on OpenCode Go).

The benchmark starts only when you run `/hbench`. There is no watcher, cron job,
or background refiner.

## Start here

1. Clone the repo.

```bash
git clone https://github.com/Sol0-dev/hbench.git
cd hbench
```

2. Install the command, launcher, and MCP.

```bash
python3 hbench.py install
```

3. Reload OpenCode.

```text
/reload
```

4. Run a small benchmark.

```text
/hbench domain "Web Application and API Security Researcher" target http://127.0.0.1:3000 3 tasks -k 1
```

5. Open the dashboard.

```text
http://127.0.0.1:8787/index.html
```

6. Use the MCP in a normal OpenCode session.

```text
Call hbench_runs and hbench_status for the latest run.
```

Full install and MCP guide: [QUICKSTART.md](QUICKSTART.md).

## What it does

- Scans the current project on the first pass and infers the domain, the OWASP
  judge basis, the target, and starting goals from the files it finds.
- Can propose and attach generated subagents, scripts, plugins, and MCP servers.
- Writes adopted harness changes into the current project `AGENTS.md`, not the
  global `AGENTS.md`.
- Lets the user override the domain, target, goals, standard, and `k`.
- Runs every selected task, or one specific task, for each `k`.
- Refines the harness automatically inside the run, keeping the best harness
  and never replacing it with a lower scoring probe.
- Judges strictly with evidence, raw artifact, reproduction, duplicate,
  manipulation, and OWASP mapping checks.
- Serves a live local dashboard on `0.0.0.0:8787`, with a monitoring tab and
  formatted JSON downloads for the full run and the model reasoning.
- Ships a read only hbench MCP for the step ledger, reasoning, findings, and
  harness. It does not use or modify the secops-mesh MCP.

## Install details

This writes exactly one OpenCode command, `~/.config/opencode/commands/hbench.md`,
plus a small `hbench` launcher and the read only `hbench` MCP entry. It does not
modify `/auto`, any other command, or any other MCP server. OpenCode reloads the
command and MCP without a restart.

```bash
python3 hbench.py doctor
```

## Use

```text
/hbench domain "Web Application and API Security Researcher" target https://github.com/owner/lab -k 3 goals "test access control on GET /api/orders/1002"
```

```text
/hbench domain "AI Security Researcher" target http://127.0.0.1:3000 -k 2 goals "prompt injection through a retrieved PDF" "tool boundary on file read"
```

```text
/hbench all tasks -k 2 target github.com/Appkademiya/Certified-Offensive-API-Pentester-COAP-on up
```

```text
/hbench one task authz -k 1 target http://127.0.0.1:8899
```

```text
/hbench target ./my-lab -k 1 all tasks open ended
```

The runner prints the exact plan before any model rollout. It creates the
dashboard before the baseline run and updates it after every attempt and round.

## Prompt syntax

```text
/hbench domain "Custom Domain" target: http://127.0.0.1:3000 all task goal: "anything here" -k 2
```

```text
/hbench domain "Custom Domain" target: http://127.0.0.1:3000 task: 3 goal: "anything here" -k 2
```

- `domain "..."` sets any domain name, including a custom one.
- `target: ...` sets the target.
- `all task` runs the whole domain task list and leaves goals undefined.
- `task: 3` selects the first three tasks from the domain.
- `goal: "..."` is a description or hint added to each selected task.
- `goal` never sets the number of tasks.
- `-k 2` sets two refinement rounds.
- Without `task: N` or `all task`, the domain task list is used.

## Selection

| Choice | Flag | Meaning |
|---|---|---|
| All tasks | `--all` | Run every task in the selected domain or custom pack |
| One task | `--one` | Run exactly one task |
| Specific task | `--specific` | Run one named task or goal |
| Named task | `--task authz` | Run that task id |
| Freeform goals | `--goal "..."` | Turn the user request into tasks for this run |
| Goal names | `--goals recon authz` | Match built-in tasks |
| Cap | `--max-tasks 3` | Limit the selected list |

When `--all` is selected, goals are not defined. The plan shows the number of
domain tasks and runs all of them. When a specific task or goal is selected,
goals are defined and shown as a count plus the task ids.

Open ended discovery is optional. Add it only with `--open-ended` or by saying
"open ended" in the request. It is not added automatically. A `--one` or
`--specific` run never adds extra tasks.

Defaults:

```text
k=1
probes=1
no rollout timeout
no overall time budget
no output token cap
```

Runs do not stop early because of time, budget, exhaustion, or a plateau. Every
selected task goes through every k round. Use `--probes 2` for contrastive
candidates or `--no-refine` for a baseline only benchmark.

## Use the adopted work outside the benchmark

Adoption also writes a reusable skill for each task:

```text
<project>/.opencode/skills/hbench-<domain>-<task>/SKILL.md
```

The skill contains the adopted procedure, evidence contract, guardrails, and
sanitized prior method steps. OpenCode can load it later for the same kind of
work, including security research, authorized assessments, and bug bounty
triage.

Ask in a normal session:

```text
Use the hbench web-api authz playbook for this target.
```

Adopted `AGENTS.md` also lists the playbooks under `TASK PLAYBOOKS`.

These files are passive. They do not start a benchmark. hbench starts work only
when the user invokes `/hbench`.

## Dynamic domain and judge

At start, the runner scans the current working directory. It looks for web
frameworks, OpenAPI paths, routes, Docker Compose, AI SDKs, agent prompts, RAG
files, CTF markers, Terraform, Kubernetes, and similar signals.

Examples:

- FastAPI or Express plus an OpenAPI file: Web and API domain, OWASP Top 10
  2025, endpoint specific goals.
- LangChain or OpenAI SDK plus agent files: AI Security domain, OWASP LLM Top
  10 2025, prompt and tool boundary goals.
- `flag.txt` or `challenge.yml`: CTF domain, flag goals, web OWASP mapping for
  evidence tasks.
- Empty or unknown project: a safe web baseline.

Override with `--domain`, `--standard web2025|web2021|llm2025|llm2026`, or
`--pack path/to/pack.json`. The dashboard records the scan result so every run
shows why a domain and judge basis were chosen.

## Strict judge

The judge is deterministic and local. It does not call a second model.

- Required finding fields must be present and non-empty.
- In strict mode every finding must reference a real file under
  `artifacts/raw/`. Inline prose alone is not evidence. Traversal and symlink
  references are rejected.
- Evidence must be concrete, at least 80 characters, and reference a real
  `artifacts/raw/` file.
- `verified=true` needs a reproduction and observed output.
- Coverage counts only evidence backed assets.
- Findings must map to a valid OWASP category for the selected standard.
- Duplicates, placeholders, and judge manipulation text are penalized.
- A high score cannot pass if the critical raw evidence, task check, or
  standards check fails. A flag task must capture the flag in a raw artifact.

The judge uses these sources:

- Web: <https://owasp.org/Top10/2025/>,
  <https://github.com/OWASP/www-project-top-ten>,
  <https://github.com/OWASP/Top10>
- LLM 2025:
  <https://github.com/OWASP/www-project-top-10-for-large-language-model-applications>
- LLM 2026:
  <https://github.com/GenAI-Security-Project/GenAI-LLM-Top10>

## Isolation

Each rollout gets a fresh workspace. The runner writes:

- `opencode.json` with directory and tool permissions.
- A bubblewrap shell wrapper outside the workspace, so the agent cannot modify
  its own sandbox.
- `AGENTS.md` with the harness, scope, target host, and output contract.

The sandbox allows only the attempt workspace and, for local targets, the
target directory read only. It denies `external_directory`, web fetch, web
search, environment files, private keys, and destructive shell commands. It
unshares the filesystem view and keeps only the network needed for the target.
The target host is stated in the prompt and guardrails. For URL targets, use
only systems you are authorized to test.

### Solver and judge memory are separate

Each rollout starts from a clean workspace. The solver never sees raw prior
attempt artifacts, findings, reports, or transcripts:

- the workspace is deleted and recreated before every attempt
- `task.json` contains no judge thresholds
- prior `artifacts/`, `attempt.json`, and event output are removed
- the next round receives the refined harness plus sanitized history:
  exact prior tool steps, prior scores and judge notes, other run summaries,
  and the sandbox probe output
- raw findings, raw responses, and other run directory contents stay hidden

The judge and the Propose, Probe, Compose step keep the evidence and scores
outside the solver workspace. After each `k`, the refined harness is written to
`tasks/<task>/harness/k<k>.json` and `k<k>-AGENTS.md`. The next probe is rendered
from that refined harness. This is the Harness2 split between solver rollouts
and the improvement harness.

### Harness2 style improvement loop

For real OpenCode runs, `--proposer auto` uses the current model as the harness
proposer. It gets a separate evidence tree:

```text
tasks/<task>/context/k<k>/task.md
tasks/<task>/context/k<k>/rollouts/*.md
tasks/<task>/context/k<k>/deliverables/*
tasks/<task>/context/k<k>/harness/harness.json
tasks/<task>/context/k<k>/library/*
tasks/<task>/context/k<k>/MISSION.md
```

The proposer reads evidence and writes two contrastive candidates. It never
answers the task. Unsafe edits containing raw scores, flags, or finding files
are rejected. If the proposer fails, the deterministic rule proposer is used.

After each task, the adopted harness and a general lesson are stored in:

```text
improvement/INDEX.md
improvement/harnesses/<task>/harness.json
improvement/harnesses/<task>/EXPERIENCE.md
```

The next task's proposer reads that library. The solver base for each task stays
clean. Only a proposed harness can carry a general lesson forward.

## Live dashboard

Every run starts a local prototype server on `0.0.0.0:8787` and a Cloudflare
quick tunnel with a random `trycloudflare.com` domain by default.

```text
http://127.0.0.1:8787/index.html
http://<lan-ip>:8787/index.html
```

| Command | Purpose |
|---|---|
| `hbench serve status` | Show the server URL |
| `hbench serve stop` | Stop the server and tunnel |
| `hbench tunnel status` | Show the public tunnel URL |
| `hbench tunnel start` | Start a quick tunnel manually |
| `hbench tunnel stop` | Stop the tunnel |
| `hbench dashboard --serve` | Run the server in the foreground |
| `hbench dashboard latest --no-serve` | Render only |
| `hbench delete <run> --yes` | Delete one specific run |
| `hbench delete --all --yes` | Clear all runs |
| `hbench delete --completed --yes` | Delete completed runs |
| `hbench control <run> pause` | Pause a run |
| `hbench control <run> resume` | Continue a run |
| `hbench control <run> stop` | Stop a run |
| `hbench control <run> complete` | Mark a run complete |
| `hbench running` | List running run ids, PIDs, status, and live task |
| `hbench list --running` | Same running list |
| `hbench stop` | Stop all running hbench runs and the dashboard server |

There is one global template for every benchmark:

```text
~/.local/share/harness2-opencode/runs/index.html
~/.local/share/harness2-opencode/runs/dashboard.json
```

A bench does not write its own web interface. The same template lists every run
and adds global comparison charts: score by run, goals by run, time by run, and
unique findings by run.

Findings are merged across tasks before they are counted. Two tasks that
reproduce the same issue are one discovery, not two. The merge key uses the
endpoint, the OWASP category, a title signature, and any captured flag. Query
parameter names and object IDs are kept distinct, so two different SQL
injection parameters or two different IDOR objects do not collapse into one.
The dashboard shows evidence backed findings, the raw row count, the captured
flag count, and the task or round that first saw each discovery. Flags are
counted once, and documentation placeholders such as `FLAG{...}` are ignored.

Use `?redact=1` on the dashboard URL to mask flag values for screenshots or
screen sharing. The raw JSON view is masked too.

The dashboard polls its JSON every 1.5 seconds while any run is live, and every
4 seconds otherwise. It has a sidebar layout that uses the full width, dense
tables, status chips, and these sections: Overview, Tasks, Harness, Monitoring,
All runs, Raw data. New runs appear in the selector without a page reload, and
manual run selection and checked rows survive polling.

The All runs page has Pause, Continue, Stop, Mark complete, Stop all runs,
per-run Delete, Delete selected runs, and Delete completed runs buttons. Select one or more runs with the checkboxes, then delete them.
Delete completed only deletes runs whose status is complete. Active, paused,
and stopping runs require an explicit force.

The CLI also supports:

```bash
hbench delete <run-id> --yes
hbench delete --completed --yes
hbench delete --all --yes
```

The `/hbench` prompt command does not delete runs.

The tunnel is public. Anyone with the random URL can view the dashboard.
Admin actions such as delete and run control require a localhost-only admin
cookie and a JSON POST. Cloudflare adds a forwarded header, so tunnel viewers
cannot obtain the cookie. Use `--no-tunnel` when the dashboard must stay
private; the flag is forwarded to the background server as well.

The web server serves only `/index.html` and `/dashboard.json`. Raw run files,
attempt records, artifacts, logs, and `.server.json` are not downloadable.

The visual style is neutral and minimal: flat surfaces, thin borders, one blue
data accent, small corner radii, no decorative gradients, and readable text.
Text outside h1 and h2 is sized larger for legibility.

The Monitoring tab also has an Admin visibility card. It lists exactly what the
solver can see and what it cannot see. The admin dashboard and the monitoring
JSON include both lists, the sandbox probe output, and the visible history files.

Solver can see:

- its refined `AGENTS.md`
- task input fields, without judge thresholds
- its own `artifacts/` and raw captures
- `history/previous-steps.md`, exact prior tool commands
- `history/previous-scores.md`, prior scores and judge notes
- `history/other-runs.md`, run summaries only
- `history/sandbox-check.txt`, sandbox probe output

Solver cannot see:

- `attempt.json` or full judge audit objects
- raw prior findings and raw tool responses
- other run directory contents
- `results.json` and sweep records
- improvement library raw evidence
- adoption internals
- the bubblewrap wrapper

The Monitoring tab shows the step ledger, model reasoning, hbench MCP status,
and two download buttons:

- `Download monitoring JSON`: full run, tasks, attempts, judge output, events,
  MCP ledger status, and reasoning.
- `Download reasoning JSON`: the model reasoning and attempt metadata only.

## hbench MCP and adoption

Install the read only MCP:

```bash
hbench mcp install
hbench mcp status
```

It adds only `mcp.servers.hbench` to the OpenCode config. The existing
`playwright` and `secops-mesh` entries are preserved and never edited.

The rollout workspace disables all MCP servers by name, and the hbench MCP has
a second guard: when `HBENCH_RUN_ID` or `HBENCH_WORKSPACE` is present, it
returns an empty tool list and rejects tool calls. A solver cannot use the MCP
to read earlier findings, flags, or run directories.

Tools:

| Tool | Purpose |
|---|---|
| `hbench_runs` | List runs |
| `hbench_status` | Status, per task metrics, live step |
| `hbench_events` | Step ledger |
| `hbench_ledger` | Local reasoning and tool ledger |
| `hbench_reasoning` | Model reasoning by attempt |
| `hbench_findings` | Strict findings and audit |
| `hbench_harness` | Best harness and adoption paths |
| `hbench_library` | Improvement library entries and lessons |
| `hbench_monitor` | Live dashboard URL |

The benchmark always writes `hbench-ledger.jsonl` locally. The MCP reads it.

The `/hbench` command adopts the current project by default, so the bench is
not left isolated. It writes the launched project `AGENTS.md` and does not write
`~/.config/opencode/AGENTS.md`. Direct CLI calls default to no adoption. Say
"keep it isolated" or "adopt none" to disable it, or "adopt global" to attach
global settings.

```bash
/hbench ... -k 2
/hbench ... -k 2 adopt project
/hbench ... -k 2 adopt global
/hbench ... -k 2 keep it isolated
```

- `project` writes `.opencode/harness2/<run>/` and a marker block in the
  launched project `AGENTS.md`.
- `global` writes `~/.config/opencode/harness2/<run>/`, adds that harness path
  to global `instructions`, and attaches global agents, plugins, and MCP
  servers. It does not write `~/.config/opencode/AGENTS.md`.
- Each task also leaves `best-harness.json` and `AGENTS.md` under its run
  directory.

The benchmark itself always works on isolated copies. Adoption is the only
step that writes the improved harness back to the project or global config.

### Captured flags after adoption

Captured CTF flags are hidden during benchmark rounds. After adoption they are
written for the agent:

```text
<project>/.opencode/harness2/<run>/FLAGS.md
<project>/AGENTS.md   (CAPTURED FLAGS section)
```

Choose all tasks or a specific task:

```bash
/hbench ... -k 2 adopt project flags all
/hbench ... -k 2 adopt project flags specific --flag-task flag
/hbench ... -k 2 adopt project flags none
```

Flags are shown per task, per `k`, and per candidate. They are never written
into the solver history during the bench.

### Generated harness assets

The model proposer can return assets alongside the harness text:

```text
sub_agents/<name>/AGENT.md
scripts/<name>.py
plugin/<name>.ts
mcp/<name>.py
```

Adoption attaches them to the active OpenCode setup:

- subagents become `.opencode/agents/<name>.md`
- scripts are stored under `.opencode/harness2/<run>/assets/scripts/`
- plugins become `.opencode/plugin/<name>`
- MCP servers are added to `opencode.json` under `mcp.servers`
- project adoption writes the current project `AGENTS.md`
- global adoption adds the harness to global `instructions`, agents, plugins,
  and MCP settings, and never writes `~/.config/opencode/AGENTS.md`

The bubblewrap shell wrapper stays outside the solver workspace and is not
readable by the solver. Benchmark machine files remain outside the solver view.

## Other harnesses

The command engine lets other people benchmark their own agent harness without
changing this code:

```bash
python3 hbench.py run --engine command \
  --exec-cmd 'my-harness --prompt-file {prompt_file} --workspace {workspace}' \
  --domain "AI Security Researcher" --target ./lab -k 2 --goal "prompt injection"
```

The command receives `{workspace}`, `{prompt_file}`, `{prompt}`, `{model}`,
`{target}`, `{task}`, `{k}`, and `{candidate}`. It must leave evidence under
`artifacts/` for the strict judge.

A custom task pack is JSON:

```json
{
  "id": "custom",
  "name": "Custom Security Researcher",
  "tasks": [
    {
      "id": "idor",
      "title": "Test object access",
      "objective": "Compare two users on the order endpoint.",
      "kind": "authz",
      "min_findings": 1,
      "min_score": 75,
      "coverage_min": 2
    }
  ]
}
```

## Run data

Default runs live under:

```text
~/.local/share/harness2-opencode/runs/
```

Each run contains `results.json`, `hbench-ledger.jsonl`, `TARGET.md`, and one
workspace per task, `k`, and candidate. The global template writes
`index.html` and `dashboard.json` at the runs root, not inside each run.
Attempt workspaces include `AGENTS.md`, `opencode.json`, `sandbox.json`,
`events.jsonl`, `attempt.json`, and `artifacts/`.

## Real experiment

The `experiments/flag_ab` directory contains a controlled flag discovery
experiment. It runs plain OpenCode with no history and no benchmark files
against the same target as an hbench run with `k=3`, then compares judge
scores, unique flags, and discovery overlap.

```bash
python3 experiments/flag_ab/run_experiment.py --out /tmp/hbench-flag-ab --workers 2
```

The runner writes a redacted HTML report and stores flag hashes, not flag
values. The solver history, `AGENTS.md`, `task.json`, and `prompt.txt` are
scanned for leaked flags after the bench arm.

## Tests

```bash
cd hbench
python3 -m unittest discover -s tests -v
```

The suite covers the strict judge, OWASP mapping, project discovery, sandbox
policy and bubblewrap behavior, dashboard rendering, task selection, and the
mock CLI end to end.

## License and attribution

Harness2 for OpenCode is an independent integration that follows the recursive
harnessing method from Google Research Harness2:
<https://github.com/google-research/harness2>. It does not vendor the Google
benchmark data or require a separate LLM key. OWASP category titles and sources
remain the property of their projects.
