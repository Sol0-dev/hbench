# Flag discovery A/B experiment

This experiment checks whether the hbench harness actually improves an
OpenCode agent's flag discovery, instead of only making the dashboard look
better.

## Problem

The previous run exposed three separate issues:

1. `goal: "find 5 flags"` was parsed as a task count in some forms, so the
   selected tasks did not match the request.
2. The same discovery was repeated by several tasks. The dashboard summed
   those rows and showed 34 findings even though the run had far fewer
   distinct discoveries.
3. Flags were visible in text but were not counted, so the dashboard could not
   answer the one question the goal asked: how many flags were found.

The dashboard was therefore not a faithful representation of what the agent
actually discovered.

## Fixes under test

- Quoted goals are parsed first. `goal` and `goals` are hints and never set the
  task count. `task: N`, `all task`, and `--task` set the count.
- Findings are deduplicated across tasks by endpoint, OWASP category, and
  captured flag. The merged list is the discovery list.
- Flag values are counted once, with documentation placeholders such as
  `FLAG{...}` ignored.
- Per-round charts use first-seen unique findings.
- The task table reports task-local findings and flags.
- The dashboard has a unique findings table and a redacted screenshot mode
  (`?redact=1`).
- MCP summaries expose `goal_hint`, `finding_count`, and `flag_count`.

## Core logic fixes under test

The experiment also exercises the hardening work:

- inner rollouts use a generated restricted `hbench` agent, never the
  allow-all `auto` agent
- every MCP server is disabled by name in the rollout workspace, and the
  hbench MCP refuses tool calls when `HBENCH_WORKSPACE` or `HBENCH_RUN_ID` is
  present
- strict judging requires a real `artifacts/raw/` reference and a non-zero
  task-specific check
- path traversal, symlinked evidence, and forged flags are rejected
- admin dashboard actions require a localhost-only admin cookie and JSON POST
- `--no-tunnel` is forwarded to the background server
- active and paused runs cannot be deleted without force

## Hypothesis

If harness refinement is real, the later hbench rounds should score higher
and discover at least as many flags as the k0 baseline, while a plain
OpenCode agent with the same task and no history should not improve simply
because it was run four times.

## Arms

Both arms use:

- Target: `http://127.0.0.1:3000`
- Model: `opencode-go/deepseek-v4.1-flash`
- Task: `flag-pack.json` (`Find distinct flags`)
- Judge: the strict hbench web judge
- Scope: authorized local lab

### `vanilla`

Four independent OpenCode rollouts. Each rollout gets a fresh workspace with:

- no `AGENTS.md`
- no `history/` directory
- no prior findings, flags, scores, or other-run summaries
- only the task prompt and a sandbox policy

### `bench`

One hbench run with `k=3`. The solver gets:

- the hbench `AGENTS.md` harness
- sanitized prior method steps and scores
- no raw prior findings or flags
- no prior run directories

The judge writes a score and audit for each round.

## Controls

- The same task prompt is used in both arms.
- The same model and target are used.
- Each workspace starts clean.
- The bench history is scanned for flag values after the run.
- The vanilla workspace never has a `history/` directory.
- Raw run directories stay outside git. The report stores flag counts and
  SHA-256 hashes only, never flag values.

## Metrics

- Judge score per round
- Distinct flags in `findings.json`
- Distinct flags anywhere in the workspace
- Findings and verified findings
- Score and flag delta from k0 to the last k
- Flag overlap between arms
- History leak count

## Run

```bash
python3 experiments/flag_ab/run_experiment.py --out /tmp/hbench-flag-ab --workers 2
```

Use `--vanilla-only` or `--bench-only` to run one arm. The runner writes a
redacted HTML report to the output directory. It also saves a full page
screenshot next to the report using the default browser viewport.

## Screenshots

Each experiment directory contains `report.html` and `screenshot.png` together.
The reference dashboard screenshots live in `screenshots/`. They use
`?redact=1`, so real flag values are not shown.

## Limitations

This is a pilot. Four rollouts are enough to catch gross regressions, not to
make a statistical claim. The model is stochastic, the target may rate limit,
and the judge measures evidence quality as well as flag count.
