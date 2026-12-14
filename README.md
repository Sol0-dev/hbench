# hbench

Harness2 style benchmark and harness loop for OpenCode.

hbench runs real agent rollouts against a target, judges the evidence, and
improves the harness across k rounds. Tasks come from your description, not a
fixed list. The current project harness is the base, so the benchmark exercises
the setup you actually run.

No LLM API key is stored or shipped. Rollouts use the model in the current
OpenCode session. Pass `--model provider/model` to override it.

## Requirements

- Python 3
- OpenCode installed and signed in
- MySQL or MariaDB running locally
- Optional: bubblewrap for the filesystem sandbox

## Install

```bash
git clone https://github.com/Sol0-dev/hbench
cd hbench
python3 hbench.py install
hbench mcp install
```

Reload OpenCode after installing.

## Automatic setup

The setup script starts the database, creates the hbench account, initializes
the schema, runs the safe demo, starts the dashboard without a tunnel, and opens
it with `xdg-open`:

```bash
./scripts/hbench-setup.sh
```

Useful flags:

```bash
./scripts/hbench-setup.sh --no-demo
./scripts/hbench-setup.sh --no-open
```

The account password is written to
`~/.config/harness2-opencode/mysql.env` with mode 600. It is not printed.

## Quick start from zero

### 1. Start and prepare MySQL

Start the service:

```bash
sudo systemctl start mysql
```

On Debian or Kali:

```bash
sudo systemctl start mariadb
```

Create a dedicated database user:

```bash
hbench db bootstrap
sudo mysql
```

Paste the SQL printed by `bootstrap` into the MySQL prompt, then exit. Set the
same password in the DSN:

```bash
export HBENCH_MYSQL_URL='mysql://hbench:YOUR_PASSWORD@127.0.0.1:3306/hbench'
```

Do not use an empty root password outside a local test machine.

### 2. Initialize hbench

```bash
hbench db init
hbench doctor
```

`db init` creates the database and tables. `doctor` should show a `mysql: ready`
line.

### 3. Run the safe demo

```bash
hbench demo --no-tunnel
```

This uses the mock engine, writes a real run to MySQL, and prints a dashboard
URL. Open the tokenized URL it prints.

### 4. Run a real benchmark

Go to the project you want to benchmark:

```bash
cd /path/to/your/project
```

Then run this inside OpenCode:

```text
/hbench domain "API Security Research" target http://127.0.0.1:3000 description: "find the RCE flag" -k 3
```

Goal mode:

```text
/hbench domain "Ethical Hacking Researcher" target http://127.0.0.1:9000 goal "capture the flag and submit a proof of concept" -k 2
```

Defaults: `--harness project`, `--proposer model`, `--adopt project`, dashboard
on `0.0.0.0:8787`, tunnel enabled. Use `--no-tunnel` for local only, `--adopt
none` to avoid writing guidance back to the project, and `--k-pause` to select
updates between rounds.

## How it works

Each k round runs `propose -> probe -> judge -> adopt -> confirm -> judge`.

- `k0` is the baseline.
- `k1` and above propose up to `--probes` candidates.
- A candidate can refine guidance or add an agent, skill, script, tool, plugin, or MCP server for the weakest dimension.
- The best candidate is adopted only if it does not regress.
- Each k gets a fresh flag target and fresh run state.
- The agent sees the current harness, not earlier flags, findings, or scores.

## Common options

| Option | Meaning |
|---|---|
| `domain "..."` | Security profile and judge standard |
| `target ...` | URL, path, repository, or lab |
| `description: "..."` | Task text |
| `goal "..."` | One task in goal mode |
| `task: N` | Create N tasks |
| `-k N` | Refinement rounds |
| `--harness project\|global\|both\|none` | Harness base |
| `--model provider/model` | Override the detected model |
| `--max-minutes N` | Overall run budget |
| `--no-tunnel` | Keep the dashboard private |

`-k 0 --no-refine` runs the baseline only.

## Harness

The default is `--harness project`.

The agent runs in the current project directory, not a copy. The candidate
harness is supplied as the worker agent system prompt, so hbench never rewrites
the project `AGENTS.md` or project config. Run records and judged deliverables
(`findings.json`, `report.md`, `artifacts/`) are written under the runs
directory. The target is read only. Secrets, `.env` files, private keys, and
auth files are not read. Destructive shell commands are denied.

Adoption is explicit and non-destructive. `--adopt project` writes the managed
`AGENTS.md` block plus real managed files in the project: agents, skills,
scripts, plugins, tools, a managed `.opencode/opencode.jsonc` that denies web
search and holds adopted MCP servers, lessons, and the harness record. User
files are kept.

Candidates stay bounded: each component is capped, memory keeps only the latest
lessons, and proposals preserve open-ended research instead of one fixed path.

## Dashboard

The dashboard binds to `0.0.0.0:8787`. The CLI prints tokenized URLs. Data
requests without the token return 403.

Restart the database and dashboard with `scripts/hbench-restart.sh`. Add
`--no-db` to skip the database restart.

Tabs: Overview, Tasks, Flags, Per-k, Activity, and Updates. The dashboard
refreshes every second. Updates is read only.

## MySQL backend

MySQL is part of the default setup. The default DSN is:

```text
mysql://root@127.0.0.1:3306/hbench
```

Set `HBENCH_MYSQL_URL` to use another server:

```bash
export HBENCH_MYSQL_URL='mysql://user:password@127.0.0.1:3306/hbench'
hbench db init
hbench db sync --all
```

```bash
hbench db stats
hbench db runs
hbench db show <run-id>
hbench db show <run-id> --collection per_k
hbench db put path/to/results.json
hbench db export <run-id> path/to/results.json
hbench db list flags --run <run-id>
hbench db update tasks 1 file.json
hbench db delete-run <run-id>
```

Set `HBENCH_DB_SYNC=off` only for a file-only development run. Change
`HBENCH_DB_INTERVAL` to control live mirror frequency.

If MySQL is unavailable, hbench exits with a clear error instead of silently
running without the database.

The JSON run store remains the live source of truth. MySQL is a synchronized
backend. Row level CRUD edits MySQL directly. Use `db put` or `db sync` to
update a full run and its related tables together. Artifacts are stored only
while the attempt run state still exists.

### MySQL login error

If `hbench db init` says `Access denied` with code 1698 or 1045, run
`hbench db bootstrap`, paste the printed SQL into `sudo mysql`, and export the
DSN shown in step 1.

If the error names a user you did not expect, check and clear the override:

```bash
echo "$HBENCH_MYSQL_URL"
unset HBENCH_MYSQL_URL
```

Never commit or share the password.

## Secrets and support

Do not share secrets anywhere public. That includes API keys, tokens, cookies,
flags, private keys, `.env` values, customer data, and target credentials.

- Discord is for questions and discussion. Use the community invite linked from
  the repository. Never post secrets there.
- Bugs and fixes belong on GitHub:
  `https://github.com/Sol0-dev/hbench/issues` and
  `https://github.com/Sol0-dev/hbench/pulls`.
- Report security problems through a private GitHub security advisory.
- Redact flags and credentials before sharing screenshots or logs.

## Safety

- Fresh run state for each attempt and k round.
- One active benchmark per store, so a second request reports the running one.
- The solver cannot read past findings, artifacts, history, events, results, or the run ledger.
- Target writes denied.
- Destructive shell commands denied.
- Judge evidence checked for traversal and symlinks.
- Force required to delete active or paused runs.

## Tests

MySQL is required by default. For a file-only test run:

```bash
HBENCH_DB_SYNC=off python3 -m unittest discover -s tests -v
```

With MySQL running:

```bash
python3 -m unittest discover -s tests -v
```

Current suite: 102 tests.

## License

MIT. See [LICENSE](LICENSE).
