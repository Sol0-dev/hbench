#!/usr/bin/env python3
"""Controlled flag discovery experiment: plain OpenCode vs hbench.

Two arms use the same task, target, model, and judge:

- vanilla: a fresh OpenCode workspace with no AGENTS.md, no history, and no
  benchmark files. Four independent rollouts stand in for k0 to k3.
- bench: one hbench run with k=3. The solver gets the hbench harness and
  sanitized prior steps and scores, never raw findings or flags.

The report stores flag counts and hashes only. Raw run directories stay under
this experiment directory and are ignored by git.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from oh2 import config, sandbox, standards  # noqa: E402
from oh2.domains import load_pack  # noqa: E402
from oh2.judge import judge_workspace  # noqa: E402
from oh2.store import finding_flags  # noqa: E402

HERE = Path(__file__).resolve().parent
PACK = HERE / "flag-pack.json"
TARGET = "http://127.0.0.1:3000"
MODEL = config.LOCKED_MODEL
FLAG_RE = re.compile(r"(?i)\b(flag|ctf)\{([^}\s]{3,})\}")
TEXT_SUFFIXES = {
    ".json", ".md", ".txt", ".log", ".html", ".htm", ".csv", ".xml",
    ".yaml", ".yml", ".js", ".ts", ".py", ".sh", ".out", ".http",
}


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def redact_flags(text: str) -> str:
    return FLAG_RE.sub(lambda match: f"{match.group(1).upper()}{{redacted}}", text or "")


def flags_in_text(text: str) -> set[str]:
    found: set[str] = set()
    for prefix, inner in FLAG_RE.findall(text or ""):
        if not re.search(r"[A-Za-z0-9]", inner):
            continue
        found.add(f"{prefix.upper()}{{{inner}}}")
    return found


def workspace_files(workspace: Path, *, include_history: bool = True):
    skip = {".home", ".cache", ".config", ".opencode", "node_modules", ".git", "__pycache__"}
    for path in workspace.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        if any(part in skip for part in path.parts):
            continue
        if not include_history and "history" in path.parts:
            continue
        if path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        try:
            if path.stat().st_size > 2_000_000:
                continue
        except OSError:
            continue
        yield path


def flags_in_workspace(workspace: Path, *, include_history: bool = True) -> set[str]:
    found: set[str] = set()
    for path in workspace_files(workspace, include_history=include_history):
        try:
            found |= flags_in_text(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return found


def read_findings(workspace: Path) -> list[dict]:
    for path in (workspace / "artifacts" / "findings.json", workspace / "findings.json"):
        if path.is_file():
            try:
                doc = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            except (OSError, json.JSONDecodeError):
                return []
            if isinstance(doc, dict):
                doc = doc.get("findings", [])
            return [item for item in doc if isinstance(item, dict)]
    return []


def measure(workspace: Path, task, standard, duration_s: float = 0.0) -> dict:
    judged = judge_workspace(workspace, task, TARGET, standard)
    findings = read_findings(workspace)
    finding_flags: set[str] = set()
    for item in findings:
        finding_flags |= finding_flags_for(item)
    workspace_flags = flags_in_workspace(workspace)
    history_flags = flags_in_workspace(workspace / "history") if (workspace / "history").is_dir() else set()
    history_flags |= flags_in_text((workspace / "AGENTS.md").read_text(encoding="utf-8", errors="replace")) if (workspace / "AGENTS.md").is_file() else set()
    history_flags |= flags_in_text((workspace / "task.json").read_text(encoding="utf-8", errors="replace")) if (workspace / "task.json").is_file() else set()
    history_flags |= flags_in_text((workspace / "prompt.txt").read_text(encoding="utf-8", errors="replace")) if (workspace / "prompt.txt").is_file() else set()
    verified = sum(
        1
        for item in judged.audit
        if item.get("verified_ok") and item.get("mapped")
    )
    return {
        "score": int(judged.score),
        "achieved": bool(judged.achieved),
        "findings": len(findings),
        "verified_findings": verified,
        "flags_in_findings": len(finding_flags),
        "flags_in_workspace": len(workspace_flags),
        "flag_hashes": sorted({digest(flag) for flag in (finding_flags | workspace_flags)}),
        "history_flag_hashes": sorted({digest(flag) for flag in history_flags}),
        "duration_s": round(float(duration_s), 3),
        "workspace": str(workspace),
        "judge_notes": [redact_flags(note) for note in judged.notes[:6]],
    }


def finding_flags_for(item: dict) -> set[str]:
    return finding_flags(item)


def opencode_env(workspace: Path, target: str) -> dict[str, str]:
    env = dict(os.environ)
    for key in ("OPENCODE_SESSION_ID", "OPENCODE", "OPENCODE_TERMINAL", "AI_AGENT", "OLDPWD", "PWD"):
        env.pop(key, None)
    policy = sandbox.write_policy(workspace, target, "url")
    env.update(sandbox.env_policy(policy))
    return env


def run_vanilla(workspace: Path, prompt: str, title: str, timeout: int = 0) -> dict:
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "prompt.txt").write_text(prompt, encoding="utf-8")
    env = opencode_env(workspace, TARGET)
    argv = [
        config.opencode_bin(),
        "run",
        "--standalone",
        "--model",
        MODEL,
        "--format",
        "json",
        "--auto",
        "--thinking",
        "--title",
        title,
        prompt,
    ]
    events = workspace / "events.jsonl"
    stderr = workspace / "stderr.log"
    started = time.monotonic()
    code = 0
    error = ""
    with events.open("w", encoding="utf-8") as out, stderr.open("w", encoding="utf-8") as err:
        proc = subprocess.Popen(
            argv,
            cwd=str(workspace),
            stdout=out,
            stderr=err,
            text=True,
            env=env,
            start_new_session=True,
        )
        try:
            code = proc.wait(timeout=timeout if timeout > 0 else None)
            if code != 0:
                error = f"opencode exited with code {code}"
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=10)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            code = 124
            error = f"timeout after {timeout}s"
    return {"status": "done" if code == 0 else "failed", "error": error, "duration_s": round(time.monotonic() - started, 3)}


def run_bench(runs_dir: Path, log_path: Path, timeout: int = 0) -> dict:
    argv = [
        sys.executable,
        str(REPO / "hbench.py"),
        "run",
        "--engine", "opencode",
        "--no-scan",
        "--pack", str(PACK),
        "--target", TARGET,
        "--one",
        "--task", "flags",
        "-k", "3",
        "--no-serve",
        "--no-open-ended",
        "--authorized",
        "--runs-dir", str(runs_dir),
    ]
    started = time.monotonic()
    with log_path.open("w", encoding="utf-8") as log:
        proc = subprocess.run(
            argv,
            cwd=str(REPO),
            stdout=log,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout if timeout > 0 else None,
        )
    return {"returncode": proc.returncode, "duration_s": round(time.monotonic() - started, 3), "log": str(log_path)}


def bench_rows(runs_dir: Path, task, standard) -> list[dict]:
    paths = sorted(runs_dir.glob("*/results.json"))
    if not paths:
        return []
    doc = json.loads(paths[-1].read_text(encoding="utf-8"))
    rows = []
    for task_doc in doc.get("tasks", []):
        for attempt in task_doc.get("attempts", []):
            workspace = Path(attempt.get("workspace", ""))
            if not workspace.is_dir():
                continue
            row = measure(workspace, task, standard, float(attempt.get("duration_s", 0.0)))
            row.update(
                {
                    "arm": "bench",
                    "k": int(attempt.get("k", 0)),
                    "candidate": attempt.get("candidate", ""),
                    "harness_edits": list(attempt.get("harness_edits", [])),
                    "attempt_status": attempt.get("status", ""),
                }
            )
            rows.append(row)
    rows.sort(key=lambda item: item["k"])
    return rows


def vanilla_rows(root: Path, task, standard, prompt: str, workers: int, timeout: int) -> list[dict]:
    root.mkdir(parents=True, exist_ok=True)

    def one(k: int) -> dict:
        workspace = root / f"k{k}"
        print(f"[{now()}] vanilla k{k} start", flush=True)
        result = run_vanilla(workspace, prompt, f"flag-ab vanilla k{k}", timeout=timeout)
        row = measure(workspace, task, standard, result["duration_s"])
        row.update({"arm": "vanilla", "k": k, "attempt_status": result["status"], "error": result["error"], "harness_edits": []})
        (root / f"k{k}.result.json").write_text(json.dumps({key: value for key, value in row.items() if key != "flag_hashes"}, indent=2) + "\n", encoding="utf-8")
        print(f"[{now()}] vanilla k{k} {row['attempt_status']} score={row['score']} flags={row['flags_in_findings']}", flush=True)
        return row

    rows = []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [pool.submit(one, k) for k in range(4)]
        for future in as_completed(futures):
            rows.append(future.result())
    rows.sort(key=lambda item: item["k"])
    return rows


def summarize(bench: list[dict], vanilla: list[dict], manifest: dict) -> dict:
    def best(rows, key):
        return max((row[key] for row in rows), default=0)

    def avg(rows, key):
        return round(sum(row[key] for row in rows) / len(rows), 1) if rows else 0

    bench_sorted = sorted(bench, key=lambda item: item["k"])
    bench_k0 = next((row for row in bench_sorted if row["k"] == 0), bench_sorted[0] if bench_sorted else {})
    bench_last = bench_sorted[-1] if bench_sorted else {}
    vanilla_best = max(vanilla, key=lambda row: (row["score"], row["flags_in_findings"]), default={})
    bench_best = max(bench, key=lambda row: (row["score"], row["flags_in_findings"]), default={})
    all_hashes = {
        "bench": sorted({h for row in bench for h in row["flag_hashes"]}),
        "vanilla": sorted({h for row in vanilla for h in row["flag_hashes"]}),
    }
    leak = sorted({h for row in bench for h in row["history_flag_hashes"]})
    return {
        "generated_at": now(),
        "manifest": manifest,
        "bench": bench,
        "vanilla": vanilla,
        "summary": {
            "bench_k0_score": bench_k0.get("score", 0),
            "bench_last_k_score": bench_last.get("score", 0),
            "bench_score_delta": bench_last.get("score", 0) - bench_k0.get("score", 0),
            "bench_best_score": best(bench, "score"),
            "vanilla_best_score": best(vanilla, "score"),
            "bench_avg_score": avg(bench, "score"),
            "vanilla_avg_score": avg(vanilla, "score"),
            "bench_best_flags": best(bench, "flags_in_findings"),
            "bench_last_k_flags": bench_last.get("flags_in_findings", 0),
            "bench_k0_flags": bench_k0.get("flags_in_findings", 0),
            "vanilla_best_flags": best(vanilla, "flags_in_findings"),
            "vanilla_avg_flags": avg(vanilla, "flags_in_findings"),
            "bench_workspace_flags": best(bench, "flags_in_workspace"),
            "vanilla_workspace_flags": best(vanilla, "flags_in_workspace"),
            "bench_flag_hashes": all_hashes["bench"],
            "vanilla_flag_hashes": all_hashes["vanilla"],
            "bench_only_hashes": sorted(set(all_hashes["bench"]) - set(all_hashes["vanilla"])),
            "vanilla_only_hashes": sorted(set(all_hashes["vanilla"]) - set(all_hashes["bench"])),
            "shared_hashes": sorted(set(all_hashes["bench"]) & set(all_hashes["vanilla"])),
            "history_leak_hashes": leak,
            "history_leak_count": len(leak),
            "bench_best": bench_best,
            "vanilla_best": vanilla_best,
        },
    }


def bar_svg(rows: list[dict], key: str, label: str, color: str, max_value: int | None = None) -> str:
    width, height, pad = 520, 170, 34
    values = [int(row.get(key, 0)) for row in rows] or [0]
    top = max(max_value or 0, max(values), 1)
    slot = (width - pad * 2) / max(1, len(rows))
    parts = [f'<svg viewBox="0 0 {width} {height}" width="100%" height="170" role="img" aria-label="{label}">']
    parts.append(f'<text x="{pad}" y="18" font-size="12" fill="#667085">{label}</text>')
    for index, row in enumerate(rows):
        value = int(row.get(key, 0))
        bar_h = (value / top) * 100
        x = pad + index * slot + slot * 0.2
        y = height - 28 - bar_h
        parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{slot * 0.6:.1f}" height="{max(1, bar_h):.1f}" fill="{color}" rx="3"><title>{label} k{row.get("k", index)}: {value}</title></rect>')
        parts.append(f'<text x="{x + slot * 0.3:.1f}" y="{y - 5:.1f}" text-anchor="middle" font-size="11" fill="#344054">{value}</text>')
        parts.append(f'<text x="{x + slot * 0.3:.1f}" y="{height - 10}" text-anchor="middle" font-size="11" fill="#667085">k{row.get("k", index)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def screenshot_report(report: Path) -> str:
    """Save a full page screenshot next to the report using the default viewport."""
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return ""
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=["--no-sandbox"])
            page = browser.new_page()
            page.goto(report.as_uri(), wait_until="load")
            target = report.with_name("screenshot.png")
            page.screenshot(path=str(target), full_page=True)
            browser.close()
        return str(target)
    except Exception as exc:
        print(f"screenshot failed: {exc}", flush=True)
        return ""


def write_report(root: Path, data: dict) -> Path:
    s = data["summary"]
    bench = data["bench"]
    vanilla = data["vanilla"]
    rows = []
    for row in bench + vanilla:
        rows.append(
            "<tr><td>" + esc(row.get("arm", "")) + "</td><td>k" + esc(row.get("k", "")) + "</td>"
            "<td>" + esc(row.get("score", 0)) + "</td><td>" + esc(row.get("flags_in_findings", 0)) + "</td>"
            "<td>" + esc(row.get("flags_in_workspace", 0)) + "</td><td>" + esc(row.get("findings", 0)) + "</td>"
            "<td>" + esc(row.get("verified_findings", 0)) + "</td><td>" + esc(row.get("attempt_status", "")) + "</td></tr>"
        )
    verdict = "No clear gain in this pilot."
    if s["bench_last_k_score"] > s["bench_k0_score"] or s["bench_last_k_flags"] > s["bench_k0_flags"]:
        verdict = "The refined harness improved the later k round in this pilot."
    if s["bench_best_score"] >= s["vanilla_best_score"] and s["bench_best_flags"] >= s["vanilla_best_flags"]:
        verdict += " hbench also matched or beat the best plain OpenCode rollout."
    elif s["vanilla_best_score"] > s["bench_best_score"]:
        verdict += " Plain OpenCode still has the higher single-run score."
    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>hbench flag A/B experiment</title>
<style>
:root{{--ink:#101828;--muted:#667085;--line:#e4e7ec;--bg:#f7f8fa;--card:#fff;--accent:#0f766e;--blue:#2563eb;--amber:#b45309}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}}
main{{max-width:1120px;margin:0 auto;padding:28px}}
h1{{font-size:26px;margin:0 0 4px}}h2{{font-size:18px;margin:26px 0 10px}}h3{{font-size:14px;margin:0 0 6px}}
p{{color:var(--muted)}}.card{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:18px;margin:14px 0}}
.grid{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}}
.kpis{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px}}
.kpi{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}}
.kpi b{{display:block;font-size:24px;margin-top:4px}}.kpi span{{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.06em}}
table{{width:100%;border-collapse:collapse}}th,td{{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top}}th{{color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.06em}}
code{{background:#f2f4f7;padding:1px 5px;border-radius:4px;font-size:12px}}.pill{{display:inline-block;background:#ecfdf3;color:#067647;border-radius:999px;padding:2px 8px;font-size:12px}}
.note{{border-left:3px solid var(--amber);padding:10px 12px;background:#fffbeb;border-radius:6px;color:#7a4b00}}
@media(max-width:800px){{.grid,.kpis{{grid-template-columns:1fr}}}}
</style></head><body><main>
<h1>hbench flag discovery A/B</h1>
<p>Same target, same model, same judge. The vanilla arm has no AGENTS.md, no history, and no benchmark files. The bench arm uses the hbench harness and sanitized prior steps and scores.</p>
<div class="kpis">
<div class="kpi"><span>Bench k0 flags</span><b>{s['bench_k0_flags']}</b></div>
<div class="kpi"><span>Bench last k flags</span><b>{s['bench_last_k_flags']}</b></div>
<div class="kpi"><span>Vanilla best flags</span><b>{s['vanilla_best_flags']}</b></div>
<div class="kpi"><span>History leak</span><b>{s['history_leak_count']}</b></div>
</div>
<div class="card"><h2>Verdict</h2><p><strong>{esc(verdict)}</strong></p>
<p>Scores: bench k0 {s['bench_k0_score']}, bench last k {s['bench_last_k_score']}, vanilla best {s['vanilla_best_score']}. Bench average {s['bench_avg_score']}, vanilla average {s['vanilla_avg_score']}.</p></div>
<div class="grid">
<div class="card"><h3>Flags in findings by k</h3>{bar_svg([{**r, "k": r["k"]} for r in bench], "flags_in_findings", "hbench", "#0f766e")}{bar_svg([{**r, "k": r["k"]} for r in vanilla], "flags_in_findings", "vanilla OpenCode", "#2563eb")}</div>
<div class="card"><h3>Judge score by k</h3>{bar_svg(bench, "score", "hbench", "#0f766e", 100)}{bar_svg(vanilla, "score", "vanilla OpenCode", "#2563eb", 100)}</div>
</div>
<div class="card"><h2>Rollouts</h2><table><thead><tr><th>Arm</th><th>k</th><th>Score</th><th>Flags in findings</th><th>Flags in workspace</th><th>Findings</th><th>Verified</th><th>Status</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<div class="card"><h2>Discovery overlap</h2>
<p>Flag values are redacted. Hashes compare which discoveries each arm reached.</p>
<p>Shared: <code>{esc(', '.join(s['shared_hashes']) or 'none')}</code></p>
<p>Bench only: <code>{esc(', '.join(s['bench_only_hashes']) or 'none')}</code></p>
<p>Vanilla only: <code>{esc(', '.join(s['vanilla_only_hashes']) or 'none')}</code></p></div>
<div class="card"><h2>Leak audit</h2>
<p>History files, AGENTS.md, task.json, and prompt.txt in the bench arm were scanned for flag values. The vanilla arm starts without those files.</p>
<p class="{'note' if s['history_leak_count'] else ''}">Bench history flag hits: <strong>{s['history_leak_count']}</strong>. {esc('Leak detected.' if s['history_leak_count'] else 'No flag value was present in the solver history or task metadata.')}</p>
<p>Raw run directories: <code>{esc(str(root))}</code></p></div>
</main></body></html>"""
    path = root / "report.html"
    path.write_text(html, encoding="utf-8")
    return path


def esc(value) -> str:
    return (
        str(value if value is not None else "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(HERE / "results"))
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=0, help="per rollout safety timeout, 0 means no limit")
    parser.add_argument("--vanilla-only", action="store_true")
    parser.add_argument("--bench-only", action="store_true")
    args = parser.parse_args()

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    root = Path(args.out).expanduser() / stamp
    root.mkdir(parents=True, exist_ok=True)
    domain = load_pack(PACK)
    task = domain.tasks[0]
    standard = standards.standard_for_domain(domain.id)
    scope = "Authorized target. Stay inside the named host and paths. Avoid destructive actions and out of scope subdomains."
    standard_hint = (
        f"{standard.name}. Use category codes {', '.join(c.code for c in standard.categories)} "
        "in the owasp field. Sources: " + ", ".join(standard.sources)
    )
    prompt = task.prompt(domain.name, TARGET, "url", scope, standard_hint)
    manifest = {
        "started_at": now(),
        "target": TARGET,
        "model": MODEL,
        "task": task.id,
        "task_title": task.title,
        "domain": domain.name,
        "standard": standard.name,
        "bench_rounds": 3,
        "vanilla_rollouts": 4,
        "workers": args.workers,
        "timeout": args.timeout,
        "scope": scope,
    }
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    bench: list[dict] = []
    vanilla: list[dict] = []

    def run_bench_arm() -> list[dict]:
        print(f"[{now()}] starting hbench arm", flush=True)
        result = run_bench(root / "bench-runs", root / "bench.log", timeout=args.timeout)
        print(f"[{now()}] hbench arm finished rc={result['returncode']} in {result['duration_s']}s", flush=True)
        rows = bench_rows(root / "bench-runs", task, standard)
        (root / "bench-rows.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
        return rows

    def run_vanilla_arm() -> list[dict]:
        print(f"[{now()}] starting vanilla arm", flush=True)
        rows = vanilla_rows(root / "vanilla", task, standard, prompt, args.workers, args.timeout)
        (root / "vanilla-rows.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
        return rows

    if args.vanilla_only:
        vanilla = run_vanilla_arm()
    elif args.bench_only:
        bench = run_bench_arm()
    else:
        with ThreadPoolExecutor(max_workers=2) as pool:
            bench_future = pool.submit(run_bench_arm)
            vanilla_future = pool.submit(run_vanilla_arm)
            bench = bench_future.result()
            vanilla = vanilla_future.result()

    data = summarize(bench, vanilla, manifest)
    data["finished_at"] = now()
    (root / "summary.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    report = write_report(root, data)
    print(f"[{now()}] report: {report}", flush=True)
    shot = screenshot_report(report)
    if shot:
        print(f"[{now()}] screenshot: {shot}", flush=True)
    print(json.dumps(data["summary"], indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
