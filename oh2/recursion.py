"""Task level recursion: Propose, Probe, Compose, Confirm.

Round 0 is the base harness. Each later round proposes two contrastive
candidates, probes them on the same task, and adopts the stronger evidence.
After adoption, one confirmation probe runs with the adopted harness. The
adoption only stands when that follow-up does not regress, so the benchmark
cannot improve on paper and regress in practice.
"""

from __future__ import annotations

import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import harness as H
from . import control
from . import history as history_mod
from . import improvement, standards, workspace_updates
from .domains import DomainPack, Task
from .executor import AttemptOutput, AttemptRequest, run_attempt
from .flag_review import classify_flags
from .judge import JudgeResult, judge_workspace, review_flags, weakest_dimension
from .store import finding_flags, now_iso


@dataclass
class AttemptRecord:
    k: int
    candidate: str
    harness_id: str
    harness_label: str
    harness_edits: list[str]
    workspace: str
    status: str
    score: int
    achieved: bool
    judge: dict
    duration_s: float
    error: str = ""
    actions: int = 0
    event_errors: int = 0
    reasoning: list[str] = field(default_factory=list)
    transcript: list[dict] = field(default_factory=list)
    tokens: dict = field(default_factory=dict)
    cost: float = 0.0
    new_ids: list[str] = field(default_factory=list)
    adopted: bool = False

    def to_dict(self) -> dict:
        return {
            "k": self.k,
            "candidate": self.candidate,
            "harness_id": self.harness_id,
            "harness_label": self.harness_label,
            "harness_edits": self.harness_edits,
            "workspace": self.workspace,
            "status": self.status,
            "score": self.score,
            "achieved": self.achieved,
            "judge": self.judge,
            "duration_s": round(self.duration_s, 3),
            "error": self.error,
            "actions": self.actions,
            "event_errors": self.event_errors,
            "reasoning": self.reasoning[-40:],
            "transcript": self.transcript[-300:],
            "tokens": self.tokens,
            "cost": self.cost,
            "new_ids": self.new_ids,
            "adopted": self.adopted,
        }


@dataclass
class TaskRun:
    task_id: str
    title: str
    min_score: int
    objective: str = ""
    description: str = ""
    mode: str = "task"
    kind: str = ""
    flag_target: int = 0
    attempts: list[AttemptRecord] = field(default_factory=list)
    per_k: list[dict] = field(default_factory=list)
    best_score: int = 0
    achieved: bool = False
    best_k: int = 0
    achieved_k: int | None = None
    time_to_achieve_s: float | None = None
    cumulative_s: float = 0.0
    finding_ids: list[str] = field(default_factory=list)
    new_total: int = 0
    owasp: dict[str, int] = field(default_factory=dict)
    best_harness: dict = field(default_factory=dict)
    best_assets: dict = field(default_factory=dict)
    harness_history: list[dict] = field(default_factory=list)
    status: str = "pending"
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "task_id": self.task_id,
            "title": self.title,
            "min_score": self.min_score,
            "objective": self.objective,
            "description": self.description,
            "mode": self.mode,
            "kind": self.kind,
            "flag_target": self.flag_target,
            "attempts": [a.to_dict() for a in self.attempts],
            "per_k": self.per_k,
            "best_score": self.best_score,
            "achieved": self.achieved,
            "best_k": self.best_k,
            "achieved_k": self.achieved_k,
            "time_to_achieve_s": self.time_to_achieve_s,
            "cumulative_s": round(self.cumulative_s, 3),
            "finding_ids": self.finding_ids,
            "new_total": self.new_total,
            "owasp": self.owasp,
            "best_harness": self.best_harness,
            "best_assets": self.best_assets,
            "harness_history": self.harness_history,
            "status": self.status,
            "notes": self.notes,
        }


def _new_workspace(root: Path) -> Path:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="agent-", dir=str(root)))


def _execute(
    *,
    run_id: str,
    task: Task,
    domain: DomainPack,
    target: str,
    target_kind: str,
    scope_note: str,
    harness: H.Harness,
    k: int,
    candidate: str,
    workspace: Path,
    model: str,
    agent: str,
    engine: str,
    timeout: int,
    command_template: str,
    seed: int,
    standard: standards.Standard,
    persist: Callable[[AttemptRecord, H.Harness], None],
    history_text: str = "",
    scores_text: str = "",
    other_runs_text: str = "",
    stop_text: str = "",
    deadline: float | None = None,
    emit: Callable[[dict], None] | None = None,
    project_root: Path | None = None,
    harness_scope: str = "project",
    known_finding_ids: set[str] | None = None,
) -> tuple[AttemptRecord, JudgeResult, H.Harness, float]:
    standard_hint = (
        f"{standard.name}. Use category codes {', '.join(c.code for c in standard.categories)} "
        "in the owasp field. Sources: " + ", ".join(standard.sources)
    )
    if deadline is not None:
        remaining = max(1, int(deadline - time.monotonic()))
        timeout = min(timeout, remaining) if timeout > 0 else remaining
    prompt = task.prompt(domain.name, target, target_kind, scope_note, standard_hint)
    def live_event(event: dict) -> None:
        if emit:
            payload = dict(event)
            payload.update({"type": "agent_event", "task": task.id, "k": k, "candidate": candidate, "at": now_iso()})
            try:
                emit(payload)
            except Exception:
                pass

    req = AttemptRequest(
        run_id=run_id,
        task=task,
        domain=domain,
        target=target,
        target_kind=target_kind,
        scope_note=scope_note,
        harness=harness,
        workspace=workspace,
        prompt=prompt,
        model=model,
        agent=agent,
        engine=engine,
        timeout=timeout,
        k=k,
        candidate=candidate,
        command_template=command_template,
        seed=seed,
        history_text=history_text,
        scores_text=scores_text,
        other_runs_text=other_runs_text,
        stop_text=stop_text,
        project_root=project_root,
        harness_scope=harness_scope,
        on_event=live_event,
        cwd=Path(project_root) if engine == "opencode" and project_root else None,
    )
    if emit:
        emit({"type": "attempt_start", "task": task.id, "k": k, "candidate": candidate, "harness": harness.id})
    started = time.monotonic()
    output: AttemptOutput = run_attempt(req)
    duration = output.duration_s or (time.monotonic() - started)
    judged = judge_workspace(
        workspace,
        task,
        target,
        standard,
        context={
            "k": k,
            "tokens": output.tokens or {},
            "duration_s": duration,
            "reasoning": output.reasoning or [],
            "transcript": output.transcript or [],
            "known_finding_ids": sorted(known_finding_ids or []),
        },
    )
    record = AttemptRecord(
        k=k,
        candidate=candidate,
        harness_id=harness.id,
        harness_label=harness.label,
        harness_edits=list(harness.edits),
        workspace=str(workspace),
        status=output.status,
        score=judged.score,
        achieved=judged.achieved,
        judge=judged.to_dict(),
        duration_s=duration,
        error=output.error,
        actions=output.actions,
        event_errors=output.event_errors,
        reasoning=list(output.reasoning),
        transcript=list(output.transcript),
        tokens=dict(output.tokens),
        cost=float(output.cost or 0.0),
        adopted=False,
    )
    persist(record, harness)
    if emit:
        emit(
            {
                "type": "attempt",
                "task": task.id,
                "k": k,
                "candidate": candidate,
                "score": judged.score,
                "achieved": judged.achieved,
                "duration_s": duration,
                "reasoning": output.reasoning,
                "actions": output.actions,
                "tokens": output.tokens,
                "owasp": judged.owasp,
                "status": output.status,
            }
        )
    return record, judged, harness, duration


def _task_flag_count(attempts: list[AttemptRecord]) -> int:
    flags: set[str] = set()
    for attempt in attempts:
        judge = attempt.judge or {}
        for finding in judge.get("findings") or []:
            if isinstance(finding, dict):
                flags.update(finding_flags(finding))
        if isinstance(judge.get("flag"), str) and judge["flag"].strip():
            flags.update(finding_flags({"flag": judge["flag"]}))
    return len(flags)


@dataclass
class TaskSession:
    """State carried across staged k rounds for one task."""

    run: TaskRun
    best_harness: H.Harness
    base_harness: H.Harness
    best_record: AttemptRecord | None = None
    best_judged: JudgeResult | None = None
    seen_ids: set[str] = field(default_factory=set)
    known_flags: set[str] = field(default_factory=set)
    known_findings: dict[str, str] = field(default_factory=dict)
    adopted_k: list[int] = field(default_factory=list)
    time_to_achieve: float | None = None


def _flags_for_records(records: list[AttemptRecord]) -> list[str]:
    found: set[str] = set()
    for record in records:
        found.update(finding_flags(record.judge or {}))
    return sorted(found)


def _findings_for_records(records: list[AttemptRecord]) -> list[dict]:
    """Return evidence-backed finding ids and titles from this k round."""
    rows: dict[str, str] = {}
    for record in records:
        judged = record.judge or {}
        for finding in judged.get("findings") or []:
            if not isinstance(finding, dict):
                continue
            if finding.get("_evidence_ok") is False:
                continue
            key = str(
                finding.get("id")
                or finding.get("finding_id")
                or finding.get("title")
                or ""
            ).strip()
            if not key:
                continue
            rows.setdefault(key, str(finding.get("title") or key))
    return [
        {"id": key, "title": title}
        for key, title in sorted(rows.items(), key=lambda item: (item[1].lower(), item[0]))
    ]


def _matrix_signal(records: list[AttemptRecord]) -> dict:
    try:
        return improvement.build_signals([record.to_dict() for record in records]).get("latest") or {}
    except Exception:
        return {}


def _fresh_flags(flags: list[str], known: set[str]) -> list[str]:
    """Return only flags not submitted or found in an earlier k run."""
    return sorted({str(flag) for flag in flags if flag and str(flag) not in known})


def _split_flags(flags: list[str], flag_target: int) -> tuple[list[str], list[str]]:
    unique = sorted({str(flag) for flag in flags if flag})
    if flag_target > 0:
        return unique[:flag_target], unique[flag_target:]
    return [], unique


def _split_flags_prioritized(
    flags: list[str], flag_target: int, known: set[str]
) -> tuple[list[str], list[str]]:
    """Fill the target with repeats first, then new flags; the rest are extra."""
    unique = sorted({str(flag) for flag in flags if flag})
    repeats = [flag for flag in unique if flag in known]
    new = [flag for flag in unique if flag not in known]
    ordered = repeats + new
    if flag_target > 0:
        return ordered[:flag_target], ordered[flag_target:]
    return [], ordered


def _stop_text(flag_target: int) -> str:
    if flag_target > 0:
        return (
            f"Requested count: exactly {flag_target} unique flag(s). "
            f"Stop as soon as you have {flag_target}. Do not collect extra flags."
        )
    return "Stop as soon as this task is achieved. Do not do extra work after success."


def start_task(
    *,
    run_id: str,
    task: Task,
    domain: DomainPack,
    target: str,
    target_kind: str,
    scope_note: str,
    base_harness: H.Harness,
    k_budget: int,
    mode: str,
    max_probes: int,
    workspaces: Path,
    work_root: Path | None = None,
    model: str,
    agent: str,
    engine: str,
    timeout: int,
    command_template: str,
    seed: int,
    standard: standards.Standard,
    persist: Callable[[AttemptRecord, H.Harness], None],
    other_runs_text: str = "",
    flag_target: int = 0,
    stop_when_achieved: bool = True,
    on_round: Callable[[TaskRun], None] | None = None,
    emit: Callable[[dict], None] | None = None,
    library: improvement.ImprovementLibrary | None = None,
    proposer_mode: str = "rules",
    prior_lessons: list[str] | None = None,
    deadline: float | None = None,
    run_dir: Path | None = None,
    project_root: Path | None = None,
    harness_scope: str = "project",
) -> TaskSession:
    """Run the k0 baseline only and return the reusable task session."""
    run = TaskRun(
        task_id=task.id,
        title=task.title,
        min_score=task.min_score,
        objective=task.objective,
        description=task.description,
        mode=task.mode,
        kind=task.kind,
        flag_target=flag_target,
    )
    stop_text = _stop_text(flag_target)
    if work_root is None:
        work_root = workspaces / ".work"
    baseline_ws = _new_workspace(work_root)
    record, judged, used_harness, duration = _execute(
        run_id=run_id,
        task=task,
        domain=domain,
        target=target,
        target_kind=target_kind,
        scope_note=scope_note,
        harness=base_harness,
        k=0,
        candidate="base",
        workspace=baseline_ws,
        model=model,
        agent=agent,
        engine=engine,
        timeout=timeout,
        command_template=command_template,
        seed=seed,
        standard=standard,
        persist=persist,
        history_text="",
        scores_text="",
        other_runs_text=other_runs_text,
        stop_text=stop_text,
        deadline=deadline,
        emit=emit,
        project_root=project_root,
        harness_scope=harness_scope,
        known_finding_ids=set(),
    )
    run.attempts.append(record)
    run.cumulative_s += duration
    seen_ids = set(judged.finding_ids)
    baseline_flags = _flags_for_records([record])
    baseline_findings = _findings_for_records([record])
    review = review_flags(baseline_flags, flag_target, set())
    # Baseline findings are normal. They are never unique or extra.
    accepted_flags = sorted(baseline_flags)
    extra_flags: list[str] = []
    new_flags: list[str] = []
    repeat_flags: list[str] = []
    new_extra_flags: list[str] = []
    accepted_new_flags: list[str] = []
    accepted_repeat_flags: list[str] = []
    stage_achieved = (
        review.achieved if flag_target > 0 else bool(judged.achieved)
    )
    run.finding_ids = sorted(seen_ids)
    run.new_total = len(seen_ids)
    run.best_score = judged.score
    run.achieved = stage_achieved
    run.achieved_k = 0 if stage_achieved else None
    run.owasp = dict(judged.owasp)
    run.best_harness = dict(base_harness.components)
    run.best_assets = dict(base_harness.assets)
    run.best_k = 0
    time_to_achieve = run.cumulative_s if stage_achieved else None
    if time_to_achieve is not None:
        run.time_to_achieve_s = time_to_achieve
    baseline_note = (
        f"Baseline scored {judged.score}. "
        + (judged.notes[0] if judged.notes else "No judge notes.")
    )
    baseline_signal = _matrix_signal([record])
    run.per_k.append(
        {
            "k": 0,
            "score": judged.score,
            "best_score": judged.score,
            "achieved": stage_achieved,
            "probe_scores": [judged.score],
            "candidate_probe_scores": [judged.score],
            "confirm_delta": None,
            "adopted_candidate": "base",
            "improved": 0,
            "new": 0,
            "refined": 0,
            "time_s": round(duration, 3),
            "cumulative_s": round(run.cumulative_s, 3),
            "notes": [baseline_note],
            "edits": [],
            "status": "baseline",
            "role": "baseline",
            "harness_from": "project-base",
            "harness_from_k": None,
            "adopted_from": [],
            "findings": baseline_findings,
            "normal_findings": baseline_findings,
            "unique_findings": [],
            "round_findings": baseline_findings,
            "finding_count": len(baseline_findings),
            "normal_finding_count": len(baseline_findings),
            "unique_finding_count": 0,
            "matrix": baseline_signal.get("matrix") or {},
            "reasoning_effort": baseline_signal.get("reasoning_effort"),
            "cheat_flags": baseline_signal.get("cheat_flags") or [],
            "cheat_penalty": baseline_signal.get("cheat_penalty", 0),
            "judge_score": baseline_signal.get("judge_score"),
            "speed_score": (baseline_signal.get("matrix") or {}).get("components", {}).get("speed"),
            "flags": accepted_flags,
            "flag_count": len(accepted_flags),
            "flag_target": int(run.flag_target or 0),
            "submitted": len(accepted_flags),
            "normal_flags": accepted_flags,
            "unique_flags": [],
            "normal_count": len(accepted_flags),
            "unique_count": 0,
            "extra_flags": [],
            "extra_count": 0,
            "new_flags": [],
            "repeat_flags": [],
            "unique_new": 0,
            "repeat_count": 0,
            "new_extra_flags": [],
            "new_extra_count": 0,
        }
    )
    run.harness_history.append(
        {
            "k": 0,
            "label": base_harness.label,
            "harness_id": base_harness.id,
            "edits": [],
            "adopted": True,
            "score": judged.score,
        }
    )
    run.status = "running"
    if on_round:
        on_round(run)
    return TaskSession(
        run=run,
        best_harness=used_harness,
        base_harness=base_harness,
        best_record=record,
        best_judged=judged,
        seen_ids=seen_ids,
        known_flags=set(baseline_flags),
        known_findings={row["id"]: row["title"] for row in baseline_findings},
        time_to_achieve=time_to_achieve,
    )


def refine_round(
    session: TaskSession,
    *,
    k: int,
    run_id: str,
    task: Task,
    domain: DomainPack,
    target: str,
    target_kind: str,
    scope_note: str,
    mode: str,
    max_probes: int,
    workspaces: Path,
    work_root: Path | None = None,
    model: str,
    agent: str,
    engine: str,
    timeout: int,
    command_template: str,
    seed: int,
    standard: standards.Standard,
    persist: Callable[[AttemptRecord, H.Harness], None],
    other_runs_text: str = "",
    flag_target: int = 0,
    on_round: Callable[[TaskRun], None] | None = None,
    emit: Callable[[dict], None] | None = None,
    library: improvement.ImprovementLibrary | None = None,
    proposer_mode: str = "rules",
    prior_lessons: list[str] | None = None,
    deadline: float | None = None,
    project_root: Path | None = None,
    harness_scope: str = "project",
) -> TaskRun:
    """Run one k round for a task, starting from a fresh flag and score count."""
    run = session.run
    previous_adopted = list(session.adopted_k)
    if work_root is None:
        work_root = workspaces / ".work"
    best_harness = session.best_harness
    best_record = session.best_record
    best_judged = session.best_judged
    seen_ids = session.seen_ids

    # User-selected updates from the previous k are the only carried guidance.
    selected_edits: list[str] = []
    if project_root is not None:
        selected = workspace_updates.load(project_root).get("updates", [])
        selected_edits = [
            str(item.get("summary") or item.get("title") or "").strip()
            for item in selected
        ]
        selected_edits = [edit for edit in selected_edits if edit]
        if selected_edits:
            best_harness = best_harness.with_edits(
                selected_edits,
                label=f"k{k}-selected-updates",
            )
            session.best_harness = best_harness

    history_text_now = ""
    scores_text_now = ""
    weakest = weakest_dimension(best_judged) if best_judged else "evidence"
    history_labels = [
        {"label": h.get("label", ""), "k": h.get("k")} for h in run.harness_history
    ]
    candidates = None
    if proposer_mode in ("model", "auto") and engine == "opencode" and model:
        context_dir = workspaces / "context" / f"k{k}"
        try:
            improvement.build_context(
                context_dir,
                task=task,
                domain=domain,
                target=target,
                target_kind=target_kind,
                scope_note=scope_note,
                harness=best_harness,
                rollouts=[attempt.to_dict() for attempt in run.attempts],
                library=library or improvement.ImprovementLibrary(workspaces / "improvement", domain),
                prior_lessons=prior_lessons,
            )
            proposed = improvement.model_candidates(
                context_dir,
                model=model,
                agent=agent,
                timeout=0 if timeout <= 0 else min(300, max(60, timeout)),
                base=best_harness,
            )
            if proposed:
                candidates = proposed
                if emit:
                    emit(
                        {
                            "type": "propose",
                            "task": task.id,
                            "k": k,
                            "context": str(context_dir),
                            "candidates": [item.label for item in proposed],
                        }
                    )
        except Exception as exc:
            if emit:
                emit({"type": "propose_error", "task": task.id, "k": k, "error": str(exc)})
    if not candidates:
        candidates = H.propose(
            best_harness,
            task,
            weakest,
            k,
            history_labels,
            bool(best_record and best_record.achieved),
            library_lessons=(list(prior_lessons or []) + ([entry.lesson for entry in library.entries()] if library else [])),
            domain=domain,
        )
    candidates = candidates[: max(1, max_probes)]
    started = time.monotonic()
    existing_edits = set(best_harness.edits)

    def probe(candidate: H.Harness) -> tuple[AttemptRecord, JudgeResult, H.Harness, float]:
        ws = _new_workspace(work_root)
        current_history = history_mod.render_current_k([item[0].to_dict() for item in round_attempts])
        result = _execute(
            run_id=run_id,
            task=task,
            domain=domain,
            target=target,
            target_kind=target_kind,
            scope_note=scope_note,
            harness=candidate,
            k=k,
            candidate=candidate.label,
            workspace=ws,
            model=model,
            agent=agent,
            engine=engine,
            timeout=timeout,
            command_template=command_template,
            seed=seed + k,
            standard=standard,
            persist=persist,
            history_text=current_history,
            scores_text="",
            other_runs_text=other_runs_text,
            stop_text=_stop_text(flag_target),
            deadline=deadline,
            emit=emit,
            project_root=project_root,
            harness_scope=harness_scope,
            known_finding_ids=set(seen_ids),
        )
        round_attempts.append(result)
        return result

    round_attempts: list[tuple[AttemptRecord, JudgeResult, H.Harness, float]] = []
    results = [probe(c) for c in candidates]

    round_duration = max((item[3] for item in results), default=time.monotonic() - started)
    for rec, _judged, _harness, _duration in results:
        run.attempts.append(rec)

    winner_rec, winner_judged, winner_harness, winner_duration = max(
        results,
        key=lambda item: (item[0].score, len(item[0].new_ids), -item[3]),
    )
    previous_score = run.best_score
    previous_edits = len(best_harness.edits)
    prior_state = (
        best_harness,
        best_record,
        best_judged,
        run.best_score,
        run.best_k,
        dict(run.owasp),
        dict(run.best_harness),
        dict(run.best_assets),
    )
    adopted = winner_rec.score >= previous_score
    confirmed = False
    confirm_rec = None
    confirm_judged = None
    confirm_duration = 0.0
    if adopted:
        loser = next((r[2] for r in results if r[2] is not winner_harness), None)
        best_harness = H.compose(best_harness, winner_harness, loser, k)
        best_record = winner_rec
        best_judged = winner_judged
        run.best_score = winner_rec.score
        run.best_k = k
        run.owasp = dict(winner_judged.owasp)
        run.best_harness = dict(best_harness.components)
        run.best_assets = dict(best_harness.assets)
        winner_rec.adopted = True

        # Probe the adopted harness a second time. Adoption only stands when the
        # follow-up run does not regress against the previous best score.
        confirm_harness = H.Harness(
            components=dict(best_harness.components),
            label=f"k{k}-confirm",
            edits=tuple(best_harness.edits),
            assets=dict(best_harness.assets),
        )
        confirm_rec, confirm_judged, _confirm_harness, confirm_duration = probe(confirm_harness)
        run.attempts.append(confirm_rec)
        round_duration = max(round_duration, confirm_duration)
        confirmed = confirm_rec.score >= previous_score
        if confirmed:
            confirm_rec.adopted = True
            if confirm_rec.score > run.best_score:
                run.best_score = confirm_rec.score
                run.best_k = k
                best_record = confirm_rec
                best_judged = confirm_judged
                run.owasp = dict(confirm_judged.owasp)
            run.notes.append(
                f"Round {k} adoption confirmed by follow-up probe ({confirm_rec.score})."
            )
        else:
            (
                best_harness,
                best_record,
                best_judged,
                run.best_score,
                run.best_k,
                run.owasp,
                run.best_harness,
                run.best_assets,
            ) = prior_state
            winner_rec.adopted = False
            run.notes.append(
                f"Round {k} adoption rejected: confirmation probe scored "
                f"{confirm_rec.score}, below {previous_score}."
            )
    else:
        run.notes.append(
            f"Round {k} kept the prior harness because the best probe scored "
            f"{winner_rec.score}, below {previous_score}."
        )

    all_results = list(results)
    if confirm_rec is not None:
        all_results.append((confirm_rec, confirm_judged, confirm_harness, confirm_duration))
    round_flags = _flags_for_records([item[0] for item in all_results])
    # Reviewer subagents decide acceptance and uniqueness. The solver only
    # submitted flags. Each k resets its target; repeats fill it first and a
    # different flag beyond the target is a new extra finding.
    review = review_flags(round_flags, flag_target, session.known_flags)
    accepted_flags = review.accepted
    extra_flags = review.extra
    new_flags = review.new_flags
    repeat_flags = review.repeat_flags
    new_extra_flags = review.new_extra_flags
    accepted_new_flags = review.accepted_new_flags
    accepted_repeat_flags = review.accepted_repeat_flags
    stage_achieved = (
        review.achieved
        if flag_target > 0
        else any(item[0].achieved for item in all_results)
    )
    round_findings = _findings_for_records([item[0] for item in all_results])
    known_findings = dict(session.known_findings)
    unique_finding_rows = [
        row for row in round_findings if row["id"] not in known_findings
    ]
    unique_finding_ids = {row["id"] for row in unique_finding_rows}
    finding_map = dict(known_findings)
    finding_map.update({row["id"]: row["title"] for row in round_findings})
    finding_rows = [
        {"id": key, "title": title}
        for key, title in sorted(finding_map.items(), key=lambda item: (item[1].lower(), item[0]))
    ]
    normal_finding_rows = [
        row for row in finding_rows if row["id"] not in unique_finding_ids
    ]

    normal_flags, unique_flags = classify_flags(round_flags, session.known_flags)
    for rec, judged_probe, _h, _d in all_results:
        rec.new_ids = sorted(set(judged_probe.finding_ids) - seen_ids)
    seen_ids.update(
        flag_id
        for rec, judged_probe, _h, _d in all_results
        for flag_id in judged_probe.finding_ids
    )
    run.finding_ids = sorted(seen_ids)
    run.new_total = len(seen_ids)

    adopted_ok = adopted and confirmed
    for rec, _judged_probe, _h, _d in all_results:
        persist(
            rec,
            best_harness
            if adopted_ok and (rec is winner_rec or rec is confirm_rec)
            else session.base_harness,
        )

    run.cumulative_s += round_duration
    improved = run.best_score - previous_score
    refined = max(0, len(best_harness.edits) - previous_edits) if adopted_ok else 0
    proposed_edits = [
        edit for edit in (winner_rec.harness_edits if adopted_ok else [])
        if edit not in existing_edits
    ]
    notes = list((confirm_judged if confirmed and confirm_judged else winner_judged).notes)
    if adopted_ok and proposed_edits:
        notes.insert(0, "Adopted: " + proposed_edits[0])
    if adopted and not confirmed and confirm_rec is not None:
        notes.insert(0, "Confirmation rejected: prior best kept.")
    if not adopted:
        notes.insert(0, "No regression: prior best kept.")
    current_signal = _matrix_signal(run.attempts)
    run.per_k.append(
        {
            "k": k,
            "score": run.best_score,
            "best_score": run.best_score,
            "achieved": stage_achieved,
            "probe_scores": [r[0].score for r in all_results],
            "candidate_probe_scores": [r[0].score for r in results],
            "confirm_delta": (
                round(max(0.0, confirm_rec.score - winner_rec.score), 1)
                if confirm_rec is not None
                else None
            ),
            "confirm_score": confirm_rec.score if confirm_rec is not None else None,
            "confirmed": bool(confirmed),
            "adopted_candidate": winner_rec.candidate if adopted_ok else "kept-best",
            "improved": improved,
            "new": len(unique_flags),
            "refined": refined,
            "time_s": round(round_duration, 3),
            "cumulative_s": round(run.cumulative_s, 3),
            "notes": notes[:6],
            "edits": list(proposed_edits),
            "status": "adopted" if adopted_ok else "rejected",
            "role": "first-improvement" if k == 1 else "improvement",
            "harness_from": "project-base",
            "harness_from_k": None,
            "adopted_from": list(previous_adopted),
            "findings": finding_rows,
            "normal_findings": normal_finding_rows,
            "unique_findings": unique_finding_rows,
            "round_findings": round_findings,
            "finding_count": len(finding_rows),
            "normal_finding_count": len(normal_finding_rows),
            "unique_finding_count": len(unique_finding_rows),
            "matrix": current_signal.get("matrix") or {},
            "reasoning_effort": current_signal.get("reasoning_effort"),
            "cheat_flags": current_signal.get("cheat_flags") or [],
            "cheat_penalty": current_signal.get("cheat_penalty", 0),
            "judge_score": current_signal.get("judge_score"),
            "speed_score": (current_signal.get("matrix") or {}).get("components", {}).get("speed"),
            "flags": accepted_flags,
            "flag_count": len(accepted_flags),
            "flag_target": int(run.flag_target or 0),
            "submitted": len(accepted_flags),
            "normal_flags": normal_flags,
            "unique_flags": unique_flags,
            "normal_count": len(normal_flags),
            "unique_count": len(unique_flags),
            "extra_flags": extra_flags,
            "extra_count": len(extra_flags),
            "new_flags": new_flags,
            "repeat_flags": repeat_flags,
            "unique_new": len(unique_flags),
            "repeat_count": len(repeat_flags),
            "new_extra_flags": new_extra_flags,
            "new_extra_count": len(new_extra_flags),
            "accepted_new_flags": accepted_new_flags,
            "accepted_repeat_flags": accepted_repeat_flags,
        }
    )
    run.harness_history.append(
        {
            "k": k,
            "label": best_harness.label,
            "harness_id": best_harness.id,
            "edits": list(proposed_edits),
            "adopted": adopted_ok,
            "score": run.best_score,
        }
    )
    if adopted_ok and k not in session.adopted_k:
        session.adopted_k.append(k)
    if emit:
        emit(
            {
                "type": "round",
                "task": task.id,
                "k": k,
                "adopted": adopted_ok,
                "confirmed": bool(confirmed),
                "confirm_score": confirm_rec.score if confirm_rec is not None else None,
                "winner": winner_rec.candidate if adopted_ok else "kept-best",
                "score": run.best_score,
                "probe_scores": [r[0].score for r in all_results],
                "improved": improved,
                "new": len(round_flags),
                "refined": refined,
                "flags": accepted_flags,
                "extra_flags": extra_flags,
                "reasoning": (confirm_rec or winner_rec).reasoning,
            }
        )
    if stage_achieved:
        run.achieved = True
        if run.achieved_k is None:
            run.achieved_k = k
        if session.time_to_achieve is None:
            session.time_to_achieve = run.cumulative_s
            run.time_to_achieve_s = session.time_to_achieve
    if on_round:
        on_round(run)
    session.best_harness = best_harness
    session.best_record = best_record
    session.best_judged = best_judged
    session.seen_ids = seen_ids
    session.known_flags.update(round_flags)
    session.known_findings = finding_map
    return run


def finish_task(
    session: TaskSession,
    *,
    task: Task,
    target: str,
    library: improvement.ImprovementLibrary | None = None,
) -> TaskRun:
    run = session.run
    if run.status not in ("stopped", "budget_exhausted", "cancelled", "failed"):
        run.status = "complete"
    if run.time_to_achieve_s is None:
        run.time_to_achieve_s = None
    if library is not None and session.best_harness.components:
        try:
            library.add(
                task=task,
                harness=session.best_harness,
                score=run.best_score,
                edits=list(session.best_harness.edits),
                notes=list(session.best_judged.notes) if session.best_judged else list(run.notes),
                target=target,
                methods=[
                    step
                    for attempt in run.attempts
                    for step in [
                        f"{item.get('name')}: {item.get('input')}"
                        for item in (attempt.transcript or [])
                        if item.get("type") == "tool"
                    ]
                ][:80],
            )
        except Exception:
            pass
    return run


def run_task(
    *,
    run_id: str,
    task: Task,
    domain: DomainPack,
    target: str,
    target_kind: str,
    scope_note: str,
    base_harness: H.Harness,
    k_budget: int,
    mode: str,
    max_probes: int,
    workspaces: Path,
    work_root: Path | None = None,
    model: str,
    agent: str,
    engine: str,
    timeout: int,
    command_template: str,
    seed: int,
    standard: standards.Standard,
    persist: Callable[[AttemptRecord, H.Harness], None],
    other_runs_text: str = "",
    flag_target: int = 0,
    stop_when_achieved: bool = True,
    on_round: Callable[[TaskRun], None] | None = None,
    emit: Callable[[dict], None] | None = None,
    library: improvement.ImprovementLibrary | None = None,
    proposer_mode: str = "rules",
    prior_lessons: list[str] | None = None,
    deadline: float | None = None,
    run_dir: Path | None = None,
    project_root: Path | None = None,
    harness_scope: str = "project",
    pause_for_updates: bool = False,
) -> TaskRun:
    """Compatibility wrapper that runs k0 and every later round for one task."""
    session = start_task(
        run_id=run_id, task=task, domain=domain, target=target,
        target_kind=target_kind, scope_note=scope_note, base_harness=base_harness,
        k_budget=k_budget, mode=mode, max_probes=max_probes, workspaces=workspaces,
        work_root=work_root, model=model, agent=agent, engine=engine, timeout=timeout,
        command_template=command_template, seed=seed, standard=standard, persist=persist,
        other_runs_text=other_runs_text, flag_target=flag_target,
        stop_when_achieved=stop_when_achieved, on_round=on_round, emit=emit,
        library=library, proposer_mode=proposer_mode, prior_lessons=prior_lessons,
        deadline=deadline, run_dir=run_dir, project_root=project_root,
        harness_scope=harness_scope,
    )
    for k in range(1, k_budget + 1):
        if run_dir is not None:
            def _paused():
                session.run.status = "paused"
                if emit:
                    emit({"type": "run_paused", "task": task.id, "k": k})

            def _resumed():
                session.run.status = "running"
                if emit:
                    emit({"type": "run_resumed", "task": task.id, "k": k})

            action = control.wait_if_paused(run_dir, _paused, _resumed)
            if action == "stop":
                session.run.status = "stopped"
                break
            if action == "complete":
                session.run.status = "complete"
                break
        if deadline is not None and time.monotonic() >= deadline:
            session.run.status = "budget_exhausted"
            break
        refine_round(
            session, k=k, run_id=run_id, task=task, domain=domain, target=target,
            target_kind=target_kind, scope_note=scope_note, mode=mode,
            max_probes=max_probes, workspaces=workspaces, work_root=work_root,
            model=model, agent=agent, engine=engine, timeout=timeout,
            command_template=command_template, seed=seed, standard=standard,
            persist=persist, other_runs_text=other_runs_text, flag_target=flag_target,
            on_round=on_round, emit=emit, library=library,
            proposer_mode=proposer_mode, prior_lessons=prior_lessons, deadline=deadline,
            project_root=project_root, harness_scope=harness_scope,
        )
        if pause_for_updates and run_dir is not None and k >= 1 and k < k_budget:
            control.write(run_dir, "pause")
            session.run.notes.append(
                f"k{k} complete; waiting for update selection before k{k + 1}."
            )
            if emit:
                emit({"type": "awaiting_updates", "task": task.id, "k": k, "next_k": k + 1})
    return finish_task(session, task=task, target=target, library=library)
