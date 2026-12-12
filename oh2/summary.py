"""Markdown run summary generated from the same aggregate as the dashboard."""

from __future__ import annotations

from pathlib import Path

from .store import RunStore, aggregate, prompt_scorecard


def _flag_count(task: dict) -> int:
    return int(task.get("flag_count") or len(task.get("flags") or []))


def render_summary(doc: dict) -> str:
    run = doc.get("run", {}) if isinstance(doc.get("run"), dict) else {}
    tasks = doc.get("tasks", []) if isinstance(doc.get("tasks"), list) else []
    requested_flags = int((run.get("requested") or {}).get("flags") or 0)
    overall = doc.get("overall") or aggregate(tasks, requested_flags)
    prompt = overall.get("prompt") or prompt_scorecard(run, overall, tasks)
    efficiency = overall.get("efficiency") or {}
    flags = overall.get("flags") or []
    findings = overall.get("findings") or []

    def value(name, default="n/a"):
        raw = overall.get(name)
        return default if raw is None else raw

    def show(raw):
        return "n/a" if raw is None else raw

    def plural(count, singular, plural_form):
        return singular if int(count or 0) == 1 else plural_form

    lines = [
        "# hbench run summary",
        "",
        "| Field | Result |",
        "|---|---|",
        f"| Run ID | `{run.get('id', '')}` |",
        f"| Status | {doc.get('status', 'unknown')} |",
        f"| Domain | {run.get('domain', '')} |",
        f"| Target | {run.get('target', '')} |",
        f"| Model | {run.get('model', '')} |",
        f"| Engine | {run.get('engine', '')} |",
        f"| Standard | {run.get('standard_name', '')} |",
        f"| k | {run.get('k', 0)} |",
        f"| Task count | {value('tasks_total')} |",
        f"| Tasks passed | {value('tasks_achieved')} |",
        f"| Total score | {value('total_score', value('avg_score'))} / 100 |",
        f"| Capability score | {value('capability_score', value('avg_score'))} / 100 |",
        f"| Unique findings | {value('finding_count')} |",
        f"| Raw finding rows | {value('raw_finding_count')} |",
        f"| Unique flags | {value('flag_count')} |",
        f"| Runtime | {value('time_s')} s |",
        f"| Total tokens | {efficiency.get('total_tokens', 0)} |",
        f"| Cost | {efficiency.get('cost_total', 0)} |",
        "",
        "## Prompt scorecard",
        "",
        "| Requested | Delivered | Accuracy |",
        "|---|---|---|",
        f"| {prompt.get('requested_tasks', 0)} {plural(prompt.get('requested_tasks'), 'task / goal', 'tasks / goals')} | {prompt.get('delivered_tasks', 0)} passed | {show(prompt.get('task_accuracy'))} |",
        f"| {prompt.get('requested_flags', 0)} {plural(prompt.get('requested_flags'), 'flag', 'flags')} | {prompt.get('delivered_flags', 0)} unique | {show(prompt.get('flag_accuracy'))} |",
        f"| {prompt.get('requested_reports', 0)} {plural(prompt.get('requested_reports'), 'report', 'reports')} | {prompt.get('delivered_reports', 0)} present | {show(prompt.get('report_accuracy'))} |",
        "",
        f"Task / goal hint: {prompt.get('goal') or 'none'}",
        f"Report quality: {show(prompt.get('report_quality'))}",
        f"Task / goal accuracy: {show(prompt.get('goal_accuracy'))}",
        "",
        "## Token efficiency",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Total tokens | {efficiency.get('total_tokens', 0)} |",
        f"| Input tokens | {efficiency.get('input_tokens', 0)} |",
        f"| Output tokens | {efficiency.get('output_tokens', 0)} |",
        f"| Reasoning tokens | {efficiency.get('reasoning_tokens', 0)} |",
        f"| Tokens per attempt | {efficiency.get('tokens_per_attempt', 0)} |",
        f"| Tokens per passed task | {efficiency.get('tokens_per_achieved_task', 0)} |",
        f"| Tokens per finding | {efficiency.get('tokens_per_finding', 0)} |",
        f"| Tokens per flag | {efficiency.get('tokens_per_flag', 0)} |",
        f"| Score per 1k tokens | {efficiency.get('score_per_1k_tokens', 0)} |",
        f"| Efficiency grade | {efficiency.get('grade', 'n/a')} |",
        "",
        "## Per task",
        "",
        "Counts in this table are local to the task. The unique counts above merge duplicates across tasks.",
        "",
        "| Task | Title | Capability | Goal | Efficiency | Speed | Total | Result | Time | Tokens | Local findings | Flags | Report quality |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for task in tasks:
        report_quality = task.get("report_quality")
        if report_quality is None and str(task.get("kind") or "") == "report":
            report_quality = round(int(task.get("best_score") or 0) / 100, 3)
        card = task.get("scorecard") or {}
        lines.append(
            "| {task_id} | {title} | {capability} | {goal} | {efficiency} | {speed} | {total} | {result} | {time} s | {tokens} | {findings} | {flags} | {report} |".format(
                task_id=task.get("task_id", ""),
                title=str(task.get("title", "")).replace("|", "/"),
                capability=card.get("capability", task.get("best_score", 0)),
                goal=card.get("goal", 0),
                efficiency=card.get("efficiency", 0),
                speed=card.get("speed", 0),
                total=card.get("total", task.get("best_score", 0)),
                result="pass" if task.get("achieved") else "open",
                time=task.get("cumulative_s", 0),
                tokens=task.get("tokens_total", 0),
                findings=task.get("new_total", 0),
                flags=_flag_count(task),
                report=report_quality if report_quality is not None else "n/a",
            )
        )

    lines += [
        "",
        "## Unique findings",
        "",
    ]
    if findings:
        lines += [
            "| OWASP | Finding | Endpoint | Flags | First k |",
            "|---|---|---|---|---|",
        ]
        for finding in findings:
            lines.append(
                "| {owasp} | {title} | {endpoint} | {flags} | k{first_k} |".format(
                    owasp=finding.get("owasp", ""),
                    title=str(finding.get("title", "")).replace("|", "/"),
                    endpoint=str(finding.get("endpoint", "")).replace("|", "/"),
                    flags=len(finding.get("flags") or []),
                    first_k=finding.get("first_k", 0),
                )
            )
    else:
        lines.append("No evidence findings were recorded.")

    lines += [
        "",
        "## Unique flags",
        "",
    ]
    if flags:
        lines.extend(f"- `{flag}`" for flag in flags)
    else:
        lines.append("No flags were recorded.")

    lines += [
        "",
        "## OWASP distribution",
        "",
        "| Category | Unique findings |",
        "|---|---|",
    ]
    for code, count in (overall.get("owasp") or {}).items():
        lines.append(f"| {code} | {count} |")

    adoption = doc.get("adoption") or {}
    if adoption.get("paths"):
        lines += ["", "## Adopted harness", ""]
        lines.extend(f"- `{path}`" for path in adoption.get("paths", []))

    lines += [
        "",
        "## Notes",
        "",
        "- The capability score and the token efficiency are separate metrics.",
        "- Findings are merged across tasks before they are counted.",
        "- Flag count is unique. Repeated discoveries are not counted twice.",
        "- Raw finding rows are kept for audit and are not the discovery count.",
        "",
    ]
    return "\n".join(lines)


def write_summary(store: RunStore, run_id: str, path: str | Path | None = None) -> Path:
    doc = store.load(run_id)
    text = render_summary(doc)
    target = Path(path).expanduser() if path else store.dir(run_id) / "summary.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target
