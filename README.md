# hbench

Harness2 style benchmark and harness loop for OpenCode.

hbench scans the directory where you launch OpenCode, picks a security domain,
builds a task suite, runs real agent rollouts, judges the evidence, and carries
the best harness forward. It is built for web applications, APIs, AI systems,
CTF labs, cloud, and network targets.

No LLM API key is stored or shipped. Rollouts use the model in the current
OpenCode session. If you pass `--model provider/model`, that model is used
instead. Different users can use different models, including free or locally
configured models.

Verified model paths:

- `opencode-go/deepseek-v4.1-flash`
- `opencode/deepseek-v4.1-flash-free`
- `opencode/big-pickle`

Run `hbench doctor` to see the detected model and its source.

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

Reload OpenCode after installing. The `hbench` command and the `hbench` MCP
appear in the session.

## Quick start

Web application:

```text
/hbench domain "Web Application and API Security Researcher" target http://127.0.0.1:3000 task: 5 goal: "find 5 flags" -k 0 --no-refine
```

AI application:

```text
/hbench domain "AI Security Researcher" target http://127.0.0.1:8080 task: 3 goal: "test prompt injection" -k 2
```

CTF:

```text
/hbench domain "CTF and Offensive Security Researcher" target http://127.0.0.1:9000 task: 2 goal: "capture the flag" -k 1
```

If you omit `domain`, hbench uses the project scan. If you omit `target`, it
uses the project directory or the scanned target.

## Prompt syntax

- `domain "..."` sets the security domain. It may be web, AI, CTF, cloud,
  network, or a custom security label.
- `target ...` sets the URL, path, repo, or lab.
- `task: N` selects N tasks from the domain suite.
- `all task` selects the whole suite.
- `one task` selects one task.
- `goal: "find 5 flags"` means five tasks or goals. The number in the goal is
  the task or goal count. `goal: "find only one flag"` means one task or goal.
- `goals "a", "b", "c"` means one task or goal per listed item.
- An explicit `task: N` wins over the number in the goal.
- `-k N` sets the number of refinement rounds. `-k 0 --no-refine` runs the
  baseline only.
- `--model provider/model` overrides the model detected from the current
  OpenCode session.
- `--no-tunnel` keeps the dashboard private.

Task and goal mean the same thing in hbench. The domain tasks set the work
type. The goal hint describes what the user wants in their own words. A prompt
can ask for flags, a report, or a specific security objective.

## What a run measures

- Capability score from the strict parallel judge panel.
- Capability score for each flag found and for the whole run:
  - 40% capability.
  - 30% goal completion, including flags found or task achieved.
  - 15% token efficiency.
  - 15% speed.
- Flag scorecard: prompted flags only, with task, first k, judge quality,
  verification, and the domain's OWASP mapping.
- Task detail: prompted tasks only, with flag, report, and actual
  request and response.
- Prompt scorecard: requested tasks, flags, and reports versus delivered.
- Task accuracy, flag accuracy, report accuracy, and report quality.
- Unique findings, merged finding rows, and unique flags.
- Token efficiency: total tokens, tokens per attempt, tokens per passed task,
  tokens per finding/flag, and per-k tokens per task, per flag, and efficiency.
- Time per round and total agent time.
- OWASP distribution for the selected security standard.

The capability score is the weighted result of five strict judge profiles:

- Evidence auditor: no raw file, no proof.
- Reproducibility auditor: if it cannot be repeated, it did not happen.
- Standards auditor: the finding must map to the selected standard.
- Impact auditor: a harmless observation is not a finding.
- Skeptic: assume the claim is false until the weakest check passes.

k0 is always the unrefined baseline. k1 through the prompted k run even when a
task already passed. Each k starts with a fresh flag and accomplishment count,
carries only user-selected harness updates, and caps accepted flags at the
prompted count. A flag is new only when no earlier k submitted or found it.

Capability is strict: token efficiency reaches 100 only at 15k tokens per
accomplished task, speed only at 60s, and judge panel failures multiply the
final score down.

## Harness2 loop

Each round follows Propose, Probe, Compose, Confirm: propose two candidates,
probe both, judge the evidence, compose the best with reusable memory, then
probe the adopted harness once more. Adoption stands only if it does not regress.

The eight Harness2 components are system prompt, guardrails, memory, tool
guidance, subagents, skills, scripts, and plugins. The task-level loop is
contrastive and uses no ground truth: two candidates are probed on the same
task, the stronger evidence wins, and the loser's reusable lesson carries
forward.

The harnessing-level loop is persistent and project local. After each adopted
round it merges sanitized guidance into the current project OpenCode harness:
`AGENTS.md` keeps user text and replaces only the marked block,
`.opencode/agents/` and `.opencode/skills/` get generic helpers,
`.opencode/agent-harness/lessons.md` stores reusable lessons, and
`.opencode/agent-harness/harness.json` stores the sanitized harness.

The next `/hbench` run in that project loads those lessons before proposing.
Update requests appear once per completed k, not per task or flag; submitting
locks that k, clears the cards, and keeps accepted updates in the workspace panel.
Global OpenCode config and the OpenCode root are not changed, and existing user files are not overwritten or deleted. The solver
sees only the goal, target, evidence contract, prior method steps, and its
workspace. It does not see benchmark hints, run ids, task ids, k values, candidate labels, scores, judge output, domains, standards, or flags.

## Domains and judge basis

Project scan signals select the starting security domain:

- Web frameworks, OpenAPI, and app servers map to Web Application and API
  Security.
- LangChain, OpenAI, agent, RAG, and prompt files map to AI Security.
- CTF markers map to CTF.
- Cloud markers map to Cloud Security.
- Network markers map to Network and Infrastructure Security.
- An empty or unknown project uses the web security baseline at low
  confidence.

Security domains use the OWASP web or LLM top ten. The strict judge still
requires raw evidence, a reproduction, a verified result, impact, and a task
specific check.

## Web dashboard

One global dashboard serves every run at:

```text
http://127.0.0.1:8787/index.html
```

Every run starts the dashboard and a Cloudflare quick tunnel with a random
`trycloudflare.com` URL unless `--no-tunnel` is set. The dashboard polls live
and updates without a manual reload.

Tabs: Overview, Tasks, All runs.

The overview shows the capability score, requested tasks, flags, token
efficiency, and four charts:

- Speed per k.
- Token efficiency per k.
- Tasks completed per k.
- Points gained by the adopted round per k.

It also shows the agent trace and the harness updates:

- Agent trace: formatted reasoning JSON and formatted trace JSON with the
  exact commands and tool calls used during each task.
- Harness updates: the specific changes the agent made to its own harness, with
  a title, a short summary, and the detailed parts of the change.

The All runs page has pause, continue, stop, complete, delete, delete selected,
delete completed, and stop all controls.

Admin actions require a localhost admin cookie and a JSON POST. Tunnel viewers
are read only. The server exposes only `/index.html` and `/dashboard.json`.
Raw run files, attempt records, artifacts, and logs are not downloadable.

Use `?redact=1` to mask flag values in screenshots.

## CLI

```bash
hbench run --intent '...'
hbench list
hbench list --running
hbench summary latest
hbench summary latest --write
hbench dashboard latest --serve
hbench dashboard latest --serve --no-tunnel
hbench tunnel status
hbench serve stop
hbench control <run-id> pause
hbench control <run-id> resume
hbench control <run-id> stop
hbench control <run-id> complete
hbench delete <run-id> --yes
hbench delete --completed --yes
hbench delete --all --yes
hbench stop
```

`hbench summary` uses the same aggregate as the dashboard, so the Markdown
summary and the web interface agree.

## MCP

The MCP exposes:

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
and rejects calls, so the solver cannot use it to read earlier results.

## Safety

- Fresh workspace per attempt and per k.
- Bubblewrap wrapper outside the workspace.
- Host files and benchmark files are blocked.
- The solver agent denies external directories, sibling attempts, results,
  ledgers, and adopted harness internals.
- Strict judge raw evidence is checked for traversal and symlinks.
- Run ids are validated.
- One benchmark prompt creates one run. A single-run lock blocks duplicate
  invocations of the same request and reports the existing run id instead.
- A task stops after the exact requested count and then moves to the next task.
- Active and paused runs require force to delete.
- Default runs have no time limit. An explicit --max-minutes can set one.
- Rollout timeout and output token cap remain unset unless the user passes them.
## Tests

```bash
python3 -m unittest discover -s tests -v
```

The suite covers domain inference, goal parsing, strict judging, token
efficiency, prompt scorecards, MCP protocol and solver guard, isolation,
sandbox policy, delete safety, dashboard data, and the mock CLI.

## More

- [AUDIT.md](AUDIT.md): core logic audit and hardening notes.

## License

MIT. See [LICENSE](LICENSE).
