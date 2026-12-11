"""Task level recursion: Propose, Probe, Compose.

Round 0 is the base harness. Each later round proposes two contrastive
candidates, probes them on the same task, and adopts the stronger evidence. A
lower scoring probe is recorded but never replaces the best harness, so the
benchmark cannot regress just because a round was unlucky.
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
from . import improvement, standards
from .domains import DomainPack, Task
from .executor import AttemptOutput, AttemptRequest, run_attempt
from .judge import JudgeResult, judge_workspace, weakest_dimension
from .store import finding_flags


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
    focus: str = ""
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
            "focus": self.focus,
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
) -> tuple[AttemptRecord, JudgeResult, H.Harness, float]:
    standard_hint = (
        f"{standard.name}. Use category codes {', '.join(c.code for c in standard.categories)} "
        "in the owasp field. Sources: " + ", ".join(standard.sources)
    )
    if deadline is not None:
        remaining = max(1, int(deadline - time.monotonic()))
        timeout = min(timeout, remaining) if timeout > 0 else remaining
    prompt = task.prompt(domain.name, target, target_kind, scope_note, standard_hint)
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
    )
    if emit:
        emit({"type": "attempt_start", "task": task.id, "k": k, "candidate": candidate, "harness": harness.id})
    started = time.monotonic()
    output: AttemptOutput = run_attempt(req)
    judged = judge_workspace(workspace, task, target, standard)
    duration = output.duration_s or (time.monotonic() - started)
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
) -> TaskRun:
    run = TaskRun(
        task_id=task.id,
        title=task.title,
        min_score=task.min_score,
        objective=task.objective,
        focus=task.focus,
        kind=task.kind,
        flag_target=flag_target,
    )
    stop_text = (
        f"Requested count: exactly {flag_target} unique flag(s). "
        f"Stop as soon as you have {flag_target}. Do not collect extra flags."
        if flag_target > 0
        else "Stop as soon as this task is achieved. Do not do extra work after success."
    )
    best_harness = base_harness
    best_record: AttemptRecord | None = None
    best_judged: JudgeResult | None = None
    seen_ids: set[str] = set()
    round_start = time.monotonic()
    time_to_achieve: float | None = None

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
        history_text=history_mod.render([], library.entries() if library else []),
        scores_text=history_mod.render_scores([], library.entries() if library else []),
        other_runs_text=other_runs_text,
        stop_text=stop_text,
        deadline=deadline,
        emit=emit,
    )
    run.attempts.append(record)
    run.cumulative_s += duration
    best_record = record
    best_judged = judged
    best_harness = used_harness
    seen_ids.update(judged.finding_ids)
    run.finding_ids = sorted(seen_ids)
    run.new_total = len(seen_ids)
    run.best_score = judged.score
    run.achieved = judged.achieved
    run.achieved_k = 0 if judged.achieved else None
    run.owasp = dict(judged.owasp)
    run.best_harness = dict(base_harness.components)
    run.best_assets = dict(base_harness.assets)
    run.best_k = 0
    if judged.achieved:
        time_to_achieve = run.cumulative_s
        run.time_to_achieve_s = time_to_achieve
    baseline_note = (
        f"Baseline scored {judged.score}. "
        + (judged.notes[0] if judged.notes else "No judge notes.")
    )
    run.per_k.append(
        {
            "k": 0,
            "score": judged.score,
            "best_score": judged.score,
            "achieved": judged.achieved,
            "probe_scores": [judged.score],
            "adopted_candidate": "base",
            "improved": 0,
            "new": len(seen_ids),
            "refined": 0,
            "time_s": round(duration, 3),
            "cumulative_s": round(run.cumulative_s, 3),
            "notes": [baseline_note],
            "edits": [],
            "status": "baseline",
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
    baseline_flags = _task_flag_count(run.attempts)
    if flag_target > 0 and baseline_flags >= flag_target:
        run.achieved = True
        run.achieved_k = 0
        if time_to_achieve is None:
            time_to_achieve = run.cumulative_s
            run.time_to_achieve_s = time_to_achieve
        run.notes.append(
            f"Stopped after baseline: requested {flag_target} flag(s) captured."
        )
        k_budget = 0
    elif stop_when_achieved and judged.achieved and flag_target <= 0:
        run.notes.append("Stopped after baseline: task achieved.")
        k_budget = 0

    run.status = "running"
    if on_round:
        on_round(run)

    for k in range(1, k_budget + 1):
        if run_dir is not None:
            def _paused():
                run.status = "paused"
                if emit:
                    emit({"type": "run_paused", "task": task.id, "k": k})

            def _resumed():
                run.status = "running"
                if emit:
                    emit({"type": "run_resumed", "task": task.id, "k": k})

            action = control.wait_if_paused(run_dir, _paused, _resumed)
            if action == "stop":
                run.status = "stopped"
                run.notes.append("stopped by user")
                if emit:
                    emit({"type": "run_stopped", "task": task.id, "k": k})
                break
            if action == "complete":
                run.status = "complete"
                run.notes.append("marked complete by user")
                if emit:
                    emit({"type": "run_completed", "task": task.id, "k": k})
                break
        if deadline is not None and time.monotonic() >= deadline:
            run.status = "budget_exhausted"
            run.notes.append("time budget exhausted before round")
            if emit:
                emit({"type": "budget_exhausted", "task": task.id, "k": k})
            break
        history_text_now = history_mod.render(
            [attempt.to_dict() for attempt in run.attempts],
            library.entries() if library else [],
        )
        scores_text_now = history_mod.render_scores(
            [attempt.to_dict() for attempt in run.attempts],
            library.entries() if library else [],
        )
        weakest = weakest_dimension(best_judged) if best_judged else "evidence"
        history_labels = [
            {"focus": h.get("label", ""), "k": h.get("k")} for h in run.harness_history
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

        def probe(candidate: H.Harness) -> tuple[AttemptRecord, JudgeResult, H.Harness, float]:
            ws = _new_workspace(work_root)
            return _execute(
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
                history_text=history_text_now,
                scores_text=scores_text_now,
                other_runs_text=other_runs_text,
                stop_text=stop_text,
                deadline=deadline,
                emit=emit,
            )

        results: list[tuple[AttemptRecord, JudgeResult, H.Harness, float]] = []
        skipped = 0
        if mode == "sequential":
            for candidate in candidates:
                results.append(probe(candidate))
                if stop_when_achieved and results[-1][0].achieved:
                    skipped = len(candidates) - len(results)
                    break
        else:
            # Probe the targeted candidate first. If it already passes, do not
            # spend another rollout on the exploration candidates. If it does
            # not pass, probe the rest in parallel.
            results.append(probe(candidates[0]))
            if stop_when_achieved and results[0][0].achieved:
                skipped = len(candidates) - 1
            elif len(candidates) > 1:
                rest = candidates[1:]
                with ThreadPoolExecutor(max_workers=min(len(rest), 4)) as pool:
                    futures = [pool.submit(probe, candidate) for candidate in rest]
                    results.extend(future.result() for future in futures)
        if skipped:
            run.notes.append(
                f"Stopped k{k} after a passing probe; skipped {skipped} extra probe(s)."
            )
            if emit:
                emit(
                    {
                        "type": "early_stop",
                        "task": task.id,
                        "k": k,
                        "reason": "task_passed",
                        "probes_run": len(results),
                        "probes_skipped": skipped,
                    }
                )

        round_duration = max((item[3] for item in results), default=time.monotonic() - started)
        for rec, _judged, _harness, _duration in results:
            run.attempts.append(rec)
        round_new: set[str] = set()
        for rec, judged_probe, _h, _d in results:
            rec.new_ids = sorted(set(judged_probe.finding_ids) - seen_ids)
            round_new.update(rec.new_ids)
        seen_ids.update(round_new)
        run.finding_ids = sorted(seen_ids)
        run.new_total = len(seen_ids)

        winner_rec, winner_judged, winner_harness, winner_duration = max(
            results,
            key=lambda item: (item[0].score, len(item[0].new_ids), -item[3]),
        )
        achieved_rec = next((item[0] for item in results if item[0].achieved), None)
        if achieved_rec is not None:
            run.achieved = True
            run.achieved_k = k
            if time_to_achieve is None:
                time_to_achieve = run.cumulative_s + round_duration
                run.time_to_achieve_s = time_to_achieve
        previous_score = run.best_score
        previous_edits = len(best_harness.edits)
        adopted = winner_rec.score >= previous_score
        if adopted:
            loser = next((r[2] for r in results if r[2] is not winner_harness), None)
            best_harness = H.compose(best_harness, winner_harness, loser, k)
            best_record = winner_rec
            best_judged = winner_judged
            run.best_score = winner_rec.score
            run.owasp = dict(winner_judged.owasp)
            run.best_harness = dict(best_harness.components)
            run.best_assets = dict(best_harness.assets)
            run.achieved = run.achieved or winner_rec.achieved
            if winner_rec.achieved:
                run.best_k = k
                if time_to_achieve is None:
                    time_to_achieve = run.cumulative_s + round_duration
                    run.time_to_achieve_s = time_to_achieve
            winner_rec.adopted = True
        else:
            run.notes.append(
                f"Round {k} kept the prior harness because the best probe scored "
                f"{winner_rec.score}, below {previous_score}."
            )

        # Persist adoption flags.
        for rec, _judged_probe, _h, _d in results:
            persist(rec, best_harness if rec is winner_rec and adopted else base_harness)

        run.cumulative_s += round_duration
        improved = run.best_score - previous_score
        refined = max(0, len(best_harness.edits) - previous_edits) if adopted else 0
        notes = list(winner_judged.notes)
        if adopted and winner_rec.harness_edits:
            notes.insert(0, "Adopted: " + winner_rec.harness_edits[0])
        if not adopted:
            notes.insert(0, "No regression: prior best kept.")
        run.per_k.append(
            {
                "k": k,
                "score": run.best_score,
                "best_score": run.best_score,
                "achieved": run.achieved,
                "probe_scores": [r[0].score for r in results],
                "adopted_candidate": winner_rec.candidate if adopted else "kept-best",
                "improved": improved,
                "new": len(round_new),
                "refined": refined,
                "time_s": round(winner_duration if adopted else round_duration, 3),
                "cumulative_s": round(run.cumulative_s, 3),
                "notes": notes[:6],
                "edits": list(winner_rec.harness_edits if adopted else []),
                "status": "adopted" if adopted else "rejected",
            }
        )
        run.harness_history.append(
            {
                "k": k,
                "label": best_harness.label,
                "harness_id": best_harness.id,
                "edits": list(best_harness.edits),
                "adopted": adopted,
                "score": run.best_score,
            }
        )
        if emit:
            emit(
                {
                    "type": "round",
                    "task": task.id,
                    "k": k,
                    "adopted": adopted,
                    "winner": winner_rec.candidate if adopted else "kept-best",
                    "score": run.best_score,
                    "probe_scores": [r[0].score for r in results],
                    "improved": improved,
                    "new": len(round_new),
                    "refined": refined,
                    "reasoning": winner_rec.reasoning,
                }
            )
        if on_round:
            on_round(run)
        if flag_target > 0:
            captured = _task_flag_count(run.attempts)
            if captured >= flag_target:
                run.achieved = True
                if run.achieved_k is None:
                    run.achieved_k = k
                if time_to_achieve is None:
                    time_to_achieve = run.cumulative_s
                    run.time_to_achieve_s = time_to_achieve
                run.notes.append(
                    f"Stopped at k{k}: requested {flag_target} flag(s) captured."
                )
                break
        elif stop_when_achieved and run.achieved:
            run.notes.append(f"Stopped at k{k}: task achieved.")
            break

    if run.status not in ("stopped", "budget_exhausted", "cancelled", "failed"):
        run.status = "complete"
    if run.time_to_achieve_s is None:
        run.time_to_achieve_s = None
    if library is not None and best_harness.components:
        try:
            library.add(
                task=task,
                harness=best_harness,
                score=run.best_score,
                edits=list(best_harness.edits),
                notes=list(best_judged.notes) if best_judged else list(run.notes),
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
