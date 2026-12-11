# hbench start here

hbench is a Harness2 style benchmark command for OpenCode. It is locked to
`opencode-go/deepseek-v4.1-flash` (DeepSeek V4.1 Flash 1017 on OpenCode Go).
It does not ask for an LLM API key and does not set an output token cap.

## 1. Install

```bash
git clone https://github.com/Sol0-dev/hbench.git
cd hbench
python3 hbench.py install
```

That writes:

```text
~/.config/opencode/commands/hbench.md
~/.local/bin/hbench
```

and adds one MCP server named `hbench` to your OpenCode config. Existing MCP
servers are preserved.

## 2. Reload OpenCode

Run:

```text
/reload
```

or:

```bash
opencode reload
```

## 3. Verify

```bash
hbench doctor
opencode api get /api/command
opencode api get /api/mcp
```

You should see `hbench` in the command list and in the MCP list.

## 4. Run your first benchmark

Prompt forms:

```text
/hbench domain "Custom Domain" target: http://127.0.0.1:3000 task: 3 goal: "anything here" -k 2
```

```text
/hbench domain "Custom Domain" target: http://127.0.0.1:3000 all task goal: "anything here" -k 1
```


```text
/hbench domain "Web Application and API Security Researcher" target http://127.0.0.1:8899 one task authz -k 1
```

Start with one task and `-k 1`. Increase `k` after the first run works.

Run every task:

```text
/hbench domain "AI Security Researcher" target http://127.0.0.1:3000 all tasks -k 1
```

Run a baseline only:

```text
/hbench domain "AI Security Researcher" target http://127.0.0.1:3000 -k 0 --no-refine
```

## 5. Open the dashboard

Every run starts a local prototype server plus a Cloudflare quick tunnel with a
random `trycloudflare.com` domain. It prints local, LAN, and public URLs.

```text
http://127.0.0.1:8787/index.html
http://<lan-ip>:8787/index.html
```

There is one global dashboard template. It compares every run in the runs
directory. It does not create a new web page per benchmark.

Findings are deduplicated across tasks before they are counted. The overview
shows unique findings, captured flags, and the tasks that found each
discovery. Add `?redact=1` to the dashboard URL to mask flag values for a
screenshot or screen share.

To start or stop it manually:

```bash
hbench dashboard latest --serve
hbench serve status
hbench serve stop
hbench tunnel status
```

Use `--no-tunnel` if you want the dashboard private.

## 6. Use the hbench MCP

The MCP is installed by `hbench install`. In any OpenCode session, ask:

```text
Call hbench_runs and hbench_status for the latest run.
```

```text
Call hbench_reasoning and show the model reasoning for the last task.
```

```text
Call hbench_library and list the adopted harness lessons.
```

Available tools:

```text
hbench_runs
hbench_status
hbench_events
hbench_ledger
hbench_reasoning
hbench_findings
hbench_harness
hbench_library
hbench_monitor
```

If the MCP is missing:

```bash
hbench mcp install
```

Then reload OpenCode.

## 7. Adopt the improved harness

The `/hbench` command adopts the current project by default:

```text
<current-project>/AGENTS.md
<current-project>/.opencode/harness2/<run>/
```

Choose another scope:

```text
/hbench ... adopt project
/hbench ... adopt global
/hbench ... keep it isolated
```

`adopt global` updates global OpenCode settings, agents, plugins, and MCP
servers. It does not write `~/.config/opencode/AGENTS.md`.

Generated assets can include:

```text
subagents
scripts
plugins
MCP servers
```

## 8. Test with the local lab

```bash
cd hbench
python3 examples/vuln_lab.py 8899
```

In another terminal:

```text
/hbench domain "Web Application and API Security Researcher" target http://127.0.0.1:8899 one task authz -k 1
```

## 9. Update

```bash
cd hbench
git pull
python3 hbench.py install
```

Then run `/reload` in OpenCode.

## 10. Delete runs

Open the web interface, go to All runs, and select the runs you want with the
checkboxes. Use Delete selected runs, Delete, or Delete completed runs.

Same operations from the CLI:

```bash
hbench delete <run-id> --yes
hbench delete --completed --yes
hbench delete --all --yes
```

Control a run:

```bash
hbench control <run-id> pause
hbench control <run-id> resume
hbench control <run-id> stop
hbench control <run-id> complete
```

List running runs:

```bash
hbench running
hbench list --running
```

Stop everything:

```bash
hbench stop
```

Deletion is available from localhost only. The `/hbench` prompt command does
not delete runs.

## 11. Remove

```bash
hbench mcp uninstall
rm ~/.config/opencode/commands/hbench.md
rm ~/.local/bin/hbench
```

Remove generated project or global harness directories only if you no longer
want the adopted harness.
