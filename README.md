# hbench

Harness2 style benchmark and harness loop for OpenCode.

hbench scans the directory where you launch OpenCode, picks a domain, builds a
task suite, runs real agent rollouts, judges the evidence, and carries the best
harness forward. It works for security work and for general work such as
frontend development, business analysis, finance, and legal review.

No LLM API key is stored or shipped. Rollouts use the OpenCode model that is
already configured. The model is locked to
`opencode-go/deepseek-v4.1-flash`.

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

Security:

```text
/hbench domain "Web Application and API Security Researcher" target http://127.0.0.1:3000 task: 5 goal: "find 5 flags" -k 0 --no-refine
```

Frontend:

```text
/hbench domain "Frontend Development" task: 3 goal: "build the pricing page and review accessibility" -k 2
```

Finance:

```text
/hbench domain "Finance and Accounting" task: 2 goal: "reconcile the ledger and explain every difference" -k 1
```

Legal:

```text
/hbench domain "Legal Review" task: 2 goal: "review the contract and quote each risk" -k 1
```

General:

```text
/hbench task: 1 goal: "write a report on the current project" --no-refine
```

If you omit `domain`, hbench uses the project scan. If you omit `target`, it
uses the project directory or the scanned target.

## Prompt syntax

- `domain "..."` sets the domain. It may be security, frontend, business,
  finance, legal, or a custom label.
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
- `--no-tunnel` keeps the dashboard private.

Task and goal mean the same thing in hbench. The domain tasks set the work
type. The goal hint describes what the user wants in their own words. A prompt
can ask for flags, a report, a prototype, a reconciliation, a review, or a
general accomplishment.

## What a run measures

- Security or delivery quality score from the strict judge.
- Prompt scorecard: requested tasks, flags, and reports versus delivered.
- Task accuracy, flag accuracy, report accuracy, and report quality.
- Unique findings, merged finding rows, and unique flags.
- Token efficiency: total tokens, tokens per attempt, tokens per passed task,
  tokens per finding, tokens per flag, score per 1k tokens, and a grade.
- Time per round and total agent time.
- OWASP distribution for security domains and general delivery categories for
  non-security domains.

The security score and the token efficiency are separate metrics. A fast run
that delivers weak evidence does not get a better security score. A high score
with a huge token bill does not get a better efficiency grade.

## Harness2 loop

Each round follows Propose, Probe, Compose:

1. Propose a fix candidate and an exploration candidate from the weakest judge
   dimension, prior scores, prior edits, and the improvement library.
2. Probe each candidate in a fresh workspace.
3. Judge the evidence.
4. Compose the best candidate and carry memory and assets forward.

The eight Harness2 components are represented:

- system prompt
- guardrails
- memory
- tool guidance
- subagents
- skills
- scripts
- plugins and MCP assets

Generated assets are written into the rollout, persisted with the run, and can
be adopted into the project or global OpenCode config. Adoption is explicit.
The solver sees sanitized prior steps and scores, never prior findings, flags,
raw responses, or other run directories.

## Domains and judge basis

Project scan signals select the starting domain:

- React, Vue, Svelte, Angular, CSS, HTML, and component files map to Frontend
  Development.
- Ledgers, invoices, budgets, and forecast files map to Finance.
- Contracts, policies, NDAs, and compliance files map to Legal.
- Business plans, strategy, marketing, and operations files map to Business.
- Web frameworks, OpenAPI, and app servers map to Web Application and API
  Security.
- LangChain, OpenAI, agent, RAG, and prompt files map to AI Security.
- CTF markers map to CTF.
- Cloud and network markers map to their security packs.
- An empty or unknown project maps to a general delivery pack, not to web
  security.

Security domains use OWASP top tens. Frontend, business, finance, legal, and
custom domains use the General Delivery and Evidence rubric. The strict judge
still requires raw evidence, a reproduction, a verified result, impact, and a
task specific check.

## Web dashboard

One global dashboard serves every run at:

```text
http://127.0.0.1:8787/index.html
```

Every run starts the dashboard and a Cloudflare quick tunnel with a random
`trycloudflare.com` URL unless `--no-tunnel` is set. The dashboard polls live
and updates without a manual reload.

Tabs: Overview, Tasks, Harness, Monitoring, All runs, Raw data.

The overview shows the score, prompt scorecard, flags, token efficiency, time,
per-round charts, token charts, global run comparison, OWASP or delivery
distribution, and the merged findings table. The All runs page has pause,
continue, stop, complete, delete, delete selected, delete completed, and stop
all controls.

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
- Active and paused runs require force to delete.
- Default runs have no time budget, rollout timeout, or output token cap.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The suite covers domain inference, goal parsing, strict judging, general
domains, token efficiency, prompt scorecards, MCP protocol and solver guard,
isolation, sandbox policy, delete safety, dashboard data, and the mock CLI.

## More

- [AUDIT.md](AUDIT.md): core logic audit and hardening notes.
- [experiments/flag_ab](experiments/flag_ab): controlled OpenCode versus
  hbench experiment, redacted report, and screenshots.

## License

MIT. See [LICENSE](LICENSE).
