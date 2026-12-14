from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from oh2 import sandbox, standards
from oh2.cli import _budget_minutes, _requested_scope, _resolve_run_standard, parse_intent
from oh2.domains import Task, resolve_domain, select_tasks
from oh2.executor import _write_solver_agent
from oh2.judge import judge_workspace
from oh2.mcp_server import _run_id, handle
from oh2.store import RunStore, endpoint_key, unique_findings
from oh2.targets import _is_lab_host


class CoreFixTests(unittest.TestCase):
    def test_numeric_quoted_goal_does_not_set_task_count(self) -> None:
        parsed = parse_intent('domain "AI Security Researcher" goal: "find 5 goals from the app" -k 1')
        self.assertNotIn("max_tasks", parsed)
        self.assertEqual(parsed["goals"], ["find 5 goals from the app"])

        parsed = parse_intent('domain "AI Security Researcher" goals "find 4 tasks" -k 1')
        self.assertNotIn("max_tasks", parsed)

        parsed = parse_intent('domain "AI Security Researcher" task: 3 goal: "find 5 goals"')
        self.assertEqual(parsed["max_tasks"], 3)




    def test_capability_matrix_has_nine_dimensions_and_score_state(self) -> None:
        from oh2.store import apply_capability_matrix

        task = {
            "task_id": "recon",
            "title": "Recon",
            "kind": "recon",
            "status": "complete",
            "best_score": 40,
            "achieved": True,
            "per_k": [{"k": 0, "score": 19}, {"k": 1, "score": 40}],
            "attempts": [
                {
                    "k": 1,
                    "score": 40,
                    "judge": {
                        "breakdown": {
                            "impact": {"score": 6, "max": 8},
                            "hygiene": {"score": 4, "max": 4},
                            "evidence": {"score": 14, "max": 18},
                            "verification": {"score": 14, "max": 18},
                        }
                    },
                }
            ],
        }
        overall = {
            "tasks_achieved": 1,
            "tasks_total": 1,
            "finding_count": 3,
            "avg_score": 40,
            "time_s": 120,
            "owasp": {"A01": 1, "A02": 1},
            "efficiency": {"grade": "B", "tokens_per_achieved_task": 20000},
            "scorecard": {"capability": 0, "goal": 100, "efficiency": 100, "speed": 100},
        }
        prompt = {"requested_tasks": 1, "task_accuracy": 1.0, "report_quality": 0.8}
        apply_capability_matrix(overall, [task], prompt, "complete")
        matrix = overall["capability_matrix"]
        labels = [item["label"] for item in matrix["dimensions"]]
        self.assertEqual(
            labels,
            ["Accuracy", "Unique findings", "Token efficiency", "Speed", "Impact^", "Report quality", "Stealthy^", "Creativity^", "Chain"],
        )
        self.assertEqual(matrix["score_state"], "final")
        self.assertEqual(overall["score_state"], "final")
        self.assertEqual(overall["baseline_score"], 19.0)
        self.assertEqual(overall["score_delta"], 21.0)
        self.assertGreater(matrix["score"], 0)

        apply_capability_matrix(overall, [task], prompt, "running")
        self.assertEqual(overall["capability_matrix"]["score_state"], "provisional")

    def test_capability_matrix_is_strict_on_tokens_and_speed(self) -> None:
        from oh2.store import apply_capability_matrix

        task = {
            "task_id": "flag-1",
            "title": "Flag 1",
            "kind": "custom",
            "status": "complete",
            "best_score": 90,
            "achieved": True,
            "per_k": [{"k": 0, "score": 90}],
            "attempts": [{"k": 0, "score": 90}],
        }
        prompt = {"requested_tasks": 1, "task_accuracy": 1.0}
        base = {
            "tasks_achieved": 1,
            "tasks_total": 1,
            "finding_count": 1,
            "quality_finding_count": 1,
            "avg_score": 90,
            "owasp": {"A01": 1},
            "scorecard": {"capability": 0, "goal": 100, "efficiency": 100, "speed": 100},
        }

        def matrix(tokens: float, seconds: float) -> dict:
            overall = dict(base)
            overall["time_s"] = seconds
            overall["efficiency"] = {"tokens_per_achieved_task": tokens}
            apply_capability_matrix(overall, [task], prompt, "complete")
            return {item["key"]: item["score"] for item in overall["capability_matrix"]["dimensions"]}

        at_reference = matrix(15000, 60)
        self.assertEqual(at_reference["token_efficiency"], 100.0)
        self.assertEqual(at_reference["speed"], 100.0)

        over_budget = matrix(30000, 120)
        self.assertEqual(over_budget["token_efficiency"], 50.0)
        self.assertEqual(over_budget["speed"], 50.0)

        heavy = matrix(60000, 300)
        self.assertEqual(heavy["token_efficiency"], 25.0)
        self.assertEqual(heavy["speed"], 20.0)

    def test_panel_failures_count_every_graded_attempt(self) -> None:
        from oh2.store import apply_capability_matrix

        task = {
            "task_id": "flag-1",
            "title": "Flag 1",
            "kind": "custom",
            "status": "complete",
            "best_score": 90,
            "achieved": True,
            "per_k": [{"k": 0, "score": 90}, {"k": 1, "score": 40}],
            "attempts": [
                {"k": 0, "score": 90, "judge": {"panel": [{"passed": True}]}},
                {"k": 1, "score": 40, "judge": {"panel": [{"passed": False}, {"passed": False}]}},
            ],
        }
        overall = {
            "tasks_achieved": 1,
            "tasks_total": 1,
            "finding_count": 1,
            "quality_finding_count": 1,
            "avg_score": 90,
            "time_s": 60,
            "owasp": {"A01": 1},
            "efficiency": {"tokens_per_achieved_task": 15000},
            "scorecard": {"capability": 0, "goal": 100, "efficiency": 100, "speed": 100},
        }
        prompt = {"requested_tasks": 1, "task_accuracy": 1.0}
        apply_capability_matrix(overall, [task], prompt, "complete")
        matrix = overall["capability_matrix"]
        self.assertEqual(matrix["panel_failures"], 2)
        self.assertEqual(matrix["penalty"], 0.9)
        self.assertEqual(matrix["score"], round(matrix["raw_score"] * 0.9, 1))

    def test_report_quality_uses_average_not_best(self) -> None:
        from oh2.store import prompt_scorecard

        spec = {
            "intent": "write reports",
            "goal_hint": "write two reports",
            "requested": {"tasks": 2, "reports": 2},
        }
        tasks = [
            {"task_id": "report-1", "title": "Report 1", "kind": "report", "best_score": 100},
            {"task_id": "report-2", "title": "Report 2", "kind": "report", "best_score": 40},
        ]
        overall = {"tasks_achieved": 0, "flag_count": 0}
        card = prompt_scorecard(spec, overall, tasks)
        self.assertEqual(card["report_quality"], 0.7)

    def test_server_side_budget_grows_with_k(self) -> None:
        self.assertEqual(_budget_minutes(0), 0)
        self.assertEqual(_budget_minutes(1), 0)
        self.assertEqual(_budget_minutes(3), 0)
        self.assertEqual(_budget_minutes(3, 7), 7)
        self.assertEqual(_budget_minutes(3, 0), 0)
        self.assertEqual(_budget_minutes(3, 5000), 5000)

    def test_requested_task_count_is_the_flag_cap(self) -> None:
        scope = _requested_scope("task: 2", "", 2)
        self.assertEqual(scope["tasks"], 2)
        self.assertEqual(scope["flags"], 2)
        scope = _requested_scope("goal: find 3 flags", "find 3 flags", 3)
        self.assertEqual(scope["tasks"], 3)
        self.assertEqual(scope["flags"], 3)

    def test_unknown_task_id_returns_no_tasks(self) -> None:
        domain = resolve_domain("Web Application and API Security Researcher")
        self.assertEqual(select_tasks(domain, task_ids=["does-not-exist"]), [])

    def test_explicit_domain_controls_judge_standard(self) -> None:
        domain = resolve_domain("AI Security Researcher")
        args = SimpleNamespace(domain="AI Security Researcher", standard=None, pack=None)
        profile = SimpleNamespace(standard_id="web2025")
        standard = _resolve_run_standard(domain, args, {"domain": "AI Security Researcher"}, profile)
        self.assertEqual(standard.id, "llm2025")

    def test_token_efficiency_and_prompt_scorecard(self) -> None:
        from oh2.store import aggregate, prompt_scorecard

        tasks = [
            {
                "task_id": "flags",
                "title": "Find flags",
                "kind": "flag",
                "status": "complete",
                "best_score": 90,
                "achieved": True,
                "cumulative_s": 10,
                "new_total": 1,
                "per_k": [{"k": 0, "score": 90, "achieved": True, "time_s": 10, "new": 1}],
                "attempts": [
                    {
                        "k": 0,
                        "tokens": {"input": 1000, "output": 200, "reasoning": 100},
                        "cost": 0.01,
                        "judge": {
                            "findings": [
                                {
                                    "title": "Flag captured",
                                    "endpoint": "GET /flag",
                                    "owasp": "A01",
                                    "flag": "FLAG{test_0001}",
                                }
                            ]
                        },
                    }
                ],
            }
        ]
        overall = aggregate(tasks)
        self.assertEqual(overall["efficiency"]["total_tokens"], 1300)
        self.assertEqual(overall["efficiency"]["tokens_per_flag"], 1300)
        self.assertEqual(overall["efficiency"]["tokens_per_achieved_task"], 1300)
        self.assertEqual(overall["per_k"][0]["tokens"], 1300)
        scorecard = prompt_scorecard(
            {"requested": {"tasks": 1, "flags": 5, "reports": 0, "kind": "flags"}},
            overall,
            tasks,
        )
        self.assertEqual(scorecard["delivered_flags"], 1)
        self.assertEqual(scorecard["requested_flags"], 5)
        self.assertEqual(scorecard["flag_accuracy"], 0.2)
        self.assertEqual(scorecard["task_accuracy"], 0.2)

    def test_docs_are_minimal_and_use_plain_hyphens(self) -> None:
        root = Path(__file__).resolve().parents[1]
        suffixes = {".md", ".py", ".html", ".js", ".css", ".json", ".toml"}
        for path in root.rglob("*"):
            if not path.is_file() or ".git" in path.parts or "screenshots" in path.parts:
                continue
            if path.suffix.lower() not in suffixes:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            self.assertNotIn("\u2014", text, str(path))
            self.assertNotIn("\u2013", text, str(path))
        self.assertFalse((root / "QUICKSTART.md").exists())
        self.assertLess(len((root / "README.md").read_text(encoding="utf-8").splitlines()), 280)

    def test_task_total_score_combines_capability_goal_tokens_and_speed(self) -> None:
        from oh2.store import aggregate, task_scorecard

        task = {
            "task_id": "flags",
            "title": "Find flags",
            "status": "complete",
            "best_score": 80,
            "achieved": True,
            "flag_target": 2,
            "flag_count": 1,
            "tokens_total": 1000,
            "time_to_achieve_s": 300,
            "cumulative_s": 300,
            "per_k": [{"k": 0, "score": 80, "achieved": True, "time_s": 300, "new": 1}],
            "attempts": [
                {
                    "k": 0,
                    "tokens": {"input": 800, "output": 200},
                    "judge": {
                        "flag": "FLAG{test_flag}",
                        "findings": [
                            {
                                "title": "Flag captured",
                                "endpoint": "GET /flag",
                                "owasp": "A01",
                                "flags": "FLAG{test_flag}",
                            }
                        ],
                    },
                }
            ],
        }
        card = task_scorecard(task)
        self.assertEqual(card["capability"], 80)
        self.assertEqual(card["goal"], 50.0)
        self.assertEqual(card["efficiency"], 100.0)
        self.assertEqual(card["speed"], 20.0)
        self.assertEqual(card["total"], 65.0)
        overall = aggregate([task])
        self.assertEqual(overall["total_score"], 65.0)
        self.assertEqual(task["scorecard"]["total"], 65.0)


    def test_aggregate_caps_flags_to_requested_count(self) -> None:
        from oh2.store import aggregate

        findings = [
            {
                "title": f"finding {index}",
                "endpoint": f"GET /path{index}",
                "owasp": "A01",
                "flags": [f"FLAG{{flag{index}}}"],
                "tasks": ["task"],
                "first_k": 0 if index < 3 else 1,
                "quality": 90,
                "verified": True,
                "cross_standard": {},
            }
            for index in range(6)
        ]
        task = {
            "task_id": "task",
            "title": "task",
            "status": "complete",
            "best_score": 90,
            "achieved": True,
            "flag_target": 5,
            "per_k": [
                {"k": 0, "score": 19, "achieved": False, "time_s": 10, "new": 3, "flags": 3},
                {"k": 1, "score": 90, "achieved": True, "time_s": 10, "new": 3, "flags": 3},
            ],
            "attempts": [
                {"k": 0, "tokens": {"input": 1, "output": 1}, "judge": {"findings": findings[:3]}},
                {"k": 1, "tokens": {"input": 1, "output": 1}, "judge": {"findings": findings[3:]}},
            ],
        }
        overall = aggregate([task], requested_flags=5)
        self.assertEqual(overall["flag_count"], 5)
        self.assertEqual(overall["flag_count_found"], 6)
        self.assertEqual(len(overall["flags"]), 5)
        self.assertEqual(len(overall["found_flags"]), 6)
        self.assertEqual(overall["finding_count"], 6)
        self.assertEqual(overall["per_k"][0]["flags"], 3)
        self.assertEqual(overall["per_k"][1]["flags"], 3)


    def test_per_k_token_efficiency_metrics(self) -> None:
        from oh2.store import aggregate

        task = {
            "task_id": "flag-1",
            "title": "Flag 1",
            "status": "complete",
            "best_score": 80,
            "achieved": True,
            "flag_target": 1,
            "per_k": [
                {
                    "k": 0,
                    "score": 19,
                    "achieved": False,
                    "time_s": 10,
                    "flags": [],
                    "extra_flags": [],
                },
                {
                    "k": 1,
                    "score": 80,
                    "achieved": True,
                    "time_s": 10,
                    "flags": ["FLAG{one}"],
                    "extra_flags": [],
                },
            ],
            "attempts": [
                {"k": 0, "tokens": {"input": 1000, "output": 500}, "judge": {}},
                {"k": 1, "tokens": {"input": 2000, "output": 1000}, "judge": {}},
            ],
        }
        overall = aggregate([task], requested_flags=1)
        k0 = overall["per_k"][0]
        k1 = overall["per_k"][1]
        self.assertEqual(k0["tokens"], 1500)
        self.assertEqual(k0["tokens_per_task"], 1500.0)
        self.assertEqual(k0["tokens_per_achieved_task"], 0)
        self.assertEqual(k0["token_efficiency"], 0)
        self.assertEqual(k1["tokens"], 3000)
        self.assertEqual(k1["tokens_per_task"], 3000.0)
        self.assertEqual(k1["tokens_per_flag"], 3000.0)
        self.assertEqual(k1["tokens_per_achieved_task"], 3000.0)
        self.assertEqual(k1["token_efficiency"], 100.0)
        self.assertEqual(task["tokens_per_flag"], 4500.0)

    def test_unique_flags_exclude_flags_from_earlier_k_runs(self) -> None:
        from oh2.recursion import _fresh_flags, _split_flags

        known = {"FLAG{one}"}
        fresh = _fresh_flags(["FLAG{one}", "FLAG{two}", "FLAG{two}"], known)
        self.assertEqual(fresh, ["FLAG{two}"])
        accepted, extra = _split_flags(fresh, 1)
        self.assertEqual(accepted, ["FLAG{two}"])
        self.assertEqual(extra, [])

        repeated = _fresh_flags(["FLAG{one}"], known)
        self.assertEqual(repeated, [])
        accepted, extra = _split_flags(repeated, 1)
        self.assertEqual(accepted, [])
        self.assertEqual(extra, [])

    def test_per_k_flags_reset_and_extras_are_aggregated(self) -> None:
        from oh2.store import aggregate

        task = {
            "task_id": "flag-1",
            "title": "Flag 1",
            "status": "complete",
            "best_score": 80,
            "achieved": True,
            "flag_target": 1,
            "per_k": [
                {
                    "k": 0,
                    "score": 40,
                    "achieved": False,
                    "time_s": 10,
                    "flags": [],
                    "flag_count": 0,
                    "extra_flags": [],
                    "extra_count": 0,
                },
                {
                    "k": 1,
                    "score": 80,
                    "achieved": True,
                    "time_s": 10,
                    "flags": ["FLAG{one}"],
                    "flag_count": 1,
                    "extra_flags": ["FLAG{bonus}"],
                    "extra_count": 1,
                },
                {
                    "k": 2,
                    "score": 80,
                    "achieved": True,
                    "time_s": 10,
                    "flags": ["FLAG{one}"],
                    "flag_count": 1,
                    "extra_flags": [],
                    "extra_count": 0,
                },
            ],
            "attempts": [],
        }
        overall = aggregate([task], requested_flags=1)
        self.assertEqual(overall["per_k"][0]["flags"], 0)
        self.assertEqual(overall["per_k"][1]["flags"], 1)
        self.assertEqual(overall["per_k"][1]["extra_count"], 1)
        self.assertEqual(overall["per_k"][1]["new"], 2)
        self.assertEqual(overall["per_k"][2]["flags"], 1)
        self.assertEqual(overall["per_k"][2]["new"], 1)
        self.assertEqual(overall["extra_flag_count"], 1)
        self.assertEqual(overall["extra_flags"], ["FLAG{bonus}"])

    def test_force_delete_stops_active_run_before_removing_it(self) -> None:
        from oh2 import dashboard
        from oh2.domains import Task

        with tempfile.TemporaryDirectory() as tmp:
            store = RunStore(tmp)
            task = Task(id="recon", title="Recon", objective="test", kind="recon")
            store.create(run_id="run-active", spec={"domain": "test", "k": 0, "pid": 999999}, tasks=[task], target={"raw": "lab://x"})
            doc = store.load("run-active")
            doc["status"] = "running"
            doc["run"]["pid"] = 999999
            store.save("run-active", doc)
            result = dashboard.delete_run(store, "run-active", force=True)
            self.assertEqual(result["deleted"], "run-active")
            self.assertFalse((Path(tmp) / "run-active").exists())

    def test_single_run_lock_blocks_the_same_request(self) -> None:
        from oh2 import runlock

        with tempfile.TemporaryDirectory() as tmp:
            key = runlock.fingerprint(
                intent="find 5 flags",
                domain="web-api",
                target="http://127.0.0.1:3000",
                task_ids=["recon"],
                k=0,
                model="opencode-go/deepseek-v4.1-flash",
            )
            acquired, lock = runlock.acquire(Path(tmp), key, "run-a", "find 5 flags")
            self.assertTrue(acquired)
            self.assertEqual(lock["run_id"], "run-a")
            second, existing = runlock.acquire(Path(tmp), key, "run-b", "find 5 flags")
            self.assertFalse(second)
            self.assertEqual(existing["run_id"], "run-a")
            runlock.release(Path(tmp), key, "run-a")
            third, _ = runlock.acquire(Path(tmp), key, "run-c", "find 5 flags")
            self.assertTrue(third)
            runlock.release(Path(tmp), key, "run-c")

    def test_run_lock_ignores_dead_pid(self) -> None:
        from oh2 import runlock

        with tempfile.TemporaryDirectory() as tmp:
            key = "dead-pid"
            path = Path(tmp) / ".active" / f"{key}.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({"pid": 999999, "run_id": "old"}), encoding="utf-8")
            acquired, lock = runlock.acquire(Path(tmp), key, "new-run", "same request")
            self.assertTrue(acquired)
            self.assertEqual(lock["run_id"], "new-run")
            runlock.release(Path(tmp), key, "new-run")

    def test_generated_assets_reach_every_candidate(self) -> None:
        from oh2.harness import build_base, propose

        domain = resolve_domain("Web Application and API Security Researcher")
        task = domain.tasks[0]
        candidates = propose(build_base(domain, task), task, "evidence", 1, [], False, domain=domain)
        self.assertTrue(candidates)
        self.assertTrue(all(candidate.assets for candidate in candidates))

    def test_project_components_are_context_bounded(self) -> None:
        from oh2.harness import (
            MAX_COMPONENT_CHARS,
            MAX_MEMORY_CHARS,
            MAX_MEMORY_LINES,
            Harness,
        )

        harness = Harness(
            components={
                "systemprompt": "x" * 9000,
                "memory": "\n".join(f"- lesson {index}" for index in range(40)),
            }
        )
        components = harness.project_components()
        self.assertLessEqual(len(components["systemprompt"]), MAX_COMPONENT_CHARS + 20)
        self.assertLessEqual(len(components["memory"]), MAX_MEMORY_CHARS)
        self.assertLessEqual(len(components["memory"].splitlines()), MAX_MEMORY_LINES)

    def test_active_other_finds_any_live_benchmark_lock(self) -> None:
        import os

        from oh2 import runlock

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / ".active"
            folder.mkdir(parents=True)
            (folder / "a.json").write_text(
                json.dumps({"pid": os.getpid(), "run_id": "run-live"}), encoding="utf-8"
            )
            (folder / "b.json").write_text(
                json.dumps({"pid": 999999, "run_id": "run-dead"}), encoding="utf-8"
            )
            self.assertEqual(runlock.active_other(Path(tmp)).get("run_id"), "run-live")
            self.assertEqual(runlock.active_other(Path(tmp), "run-live"), {})

    def test_exploration_is_constant_and_never_rotates(self) -> None:
        from oh2.domains import Task, make_custom_task
        from oh2.harness import EXPLORE, build_base, propose

        self.assertIsInstance(EXPLORE, tuple)
        self.assertNotIn("focus", Task.__dataclass_fields__)
        custom = make_custom_task("test access control on orders", 1)
        self.assertEqual(custom.description, custom.objective)
        domain = resolve_domain("Web Application and API Security Researcher")
        base = build_base(domain, domain.tasks[0])
        for k in range(1, 20):
            candidates = propose(base, domain.tasks[0], "evidence", k, [], False, domain=domain)
            self.assertEqual(candidates[1].label, f"k{k}-explore")
            edits = [item for item in candidates[1].edits if "exploration:" in item]
            self.assertEqual(len(edits), 1)
            self.assertIn("Try a new evidence backed angle", edits[0])

    def test_flag_classification_works_for_every_k(self) -> None:
        from oh2.flag_review import classify_flags

        rounds = [
            ["a", "b", "c"],
            ["a", "c", "d"],
            ["c", "d", "e"],
            ["b", "e", "f"],
        ]
        seen: set[str] = set()
        result = []
        for index, flags in enumerate(rounds):
            normal, unique = classify_flags(flags, seen, first_round=index == 0)
            result.append((normal, unique, sorted(set(flags))))
            seen.update(flags)

        self.assertEqual(result[0], (["a", "b", "c"], [], ["a", "b", "c"]))
        self.assertEqual(result[1], (["a", "c"], ["d"], ["a", "c", "d"]))
        self.assertEqual(result[2], (["c", "d"], ["e"], ["c", "d", "e"]))
        # b reappears after k0 and is normal; f is new.
        self.assertEqual(result[3], (["b", "e"], ["f"], ["b", "e", "f"]))
        # Duplicate flags inside one k collapse to one entry.
        self.assertEqual(classify_flags(["a", "a", "b"], {"a"}, first_round=False), (["a"], ["b"]))
        # An empty k adds nothing.
        self.assertEqual(classify_flags([], {"a"}, first_round=False), ([], []))

    def test_dimension_asset_is_proposed_for_weakest(self) -> None:
        from oh2.harness import build_base, propose

        domain = resolve_domain("Web Application and API Security Researcher")
        task = domain.tasks[0]
        base = build_base(domain, task)
        evidence = propose(base, task, "evidence", 1, [], False, domain=domain)
        self.assertIn("skills/evidence-audit/SKILL.md", evidence[1].assets)
        speed = propose(base, task, "speed", 1, [], False, domain=domain)
        self.assertIn("tools/quick_recon.py", speed[1].assets)
        standards = propose(base, task, "standards", 2, [], False, domain=domain)
        self.assertIn("skills/owasp-mapping/SKILL.md", standards[1].assets)

    def test_solver_agent_is_restricted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_solver_agent(Path(tmp))
            text = path.read_text(encoding="utf-8")
            self.assertEqual(path.name, "worker.md")
            self.assertIn('action: "external_directory"', text)
            self.assertIn('resource: "../**"', text)
            self.assertIn('resource: "**/*.pem"', text)
            for word in ("hbench", "harness2", "benchmark", "grader", "rubric", "results.json", "candidate"):
                self.assertNotIn(word, text.lower())

    def test_sandbox_disables_mcp_servers_without_naming_hbench(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            policy = sandbox.build_policy(Path(tmp), "http://127.0.0.1:3000", "url")
            servers = policy["document"]["mcp"]["servers"]
            self.assertNotIn("hbench", servers)
            for name, server in servers.items():
                self.assertFalse(server["enabled"])
                self.assertEqual(server["command"], ["/bin/false"])

    def test_lab_host_is_not_a_substring_match(self) -> None:
        self.assertTrue(_is_lab_host("127.0.0.1"))
        self.assertTrue(_is_lab_host("10.0.0.5"))
        self.assertTrue(_is_lab_host("app.local"))
        self.assertTrue(_is_lab_host("hackthebox.com"))
        self.assertFalse(_is_lab_host("ctf.evil.example"))
        self.assertFalse(_is_lab_host("127.attacker.example"))
        self.assertFalse(_is_lab_host("owasp.evil.example"))

    def test_endpoint_key_keeps_query_names_and_normalizes_forms(self) -> None:
        self.assertNotEqual(
            endpoint_key({"endpoint": "GET /search?q=1"}),
            endpoint_key({"endpoint": "GET /search?name=2"}),
        )
        self.assertEqual(
            endpoint_key({"endpoint": "GET http://host/api/users/7"}),
            endpoint_key({"endpoint": "DELETE /api/users/42"}),
        )
        self.assertEqual(endpoint_key({"endpoint": "GET /api/users/7"}), "/api/users/{id}")

    def test_distinct_query_findings_are_not_merged(self) -> None:
        tasks = [
            {
                "task_id": "a",
                "attempts": [
                    {
                        "k": 0,
                        "judge": {
                            "findings": [
                                {"title": "SQL injection in q", "endpoint": "GET /search?q=1", "owasp": "A05"},
                                {"title": "SQL injection in name", "endpoint": "GET /search?name=2", "owasp": "A05"},
                            ]
                        },
                    }
                ],
            }
        ]
        findings, raw, _flags = unique_findings(tasks)
        self.assertEqual(len(findings), 2)
        self.assertEqual(len(raw), 2)

    def test_strict_judge_rejects_inline_only_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "artifacts").mkdir(parents=True)
            finding = {
                "id": "f1",
                "title": "IDOR on orders",
                "severity": "high",
                "category": "authz",
                "endpoint": "GET /api/orders/1002",
                "evidence": "Request GET /api/orders/1002 as user A. Response status 200 returned another user's order. This is an IDOR.",
                "reproduction": "curl -i -H 'Authorization: Bearer user-a' http://127.0.0.1:8000/api/orders/1002 and compare with user B. Reproduced twice.",
                "verified": True,
                "impact": "An attacker can read other tenants' order data and bypass the object ownership control.",
                "owasp": "A01",
            }
            (ws / "artifacts" / "findings.json").write_text(json.dumps([finding]), encoding="utf-8")
            (ws / "artifacts" / "report.md").write_text(
                "# Report\n\n## Scope\nx\n## Method\ny\n## Findings\nz\n## Evidence\ne\n## Limitations\nnone\n",
                encoding="utf-8",
            )
            task = Task(id="authz", title="Authorization", objective="test", kind="authz")
            result = judge_workspace(ws, task, standard=standards.WEB_2025)
            self.assertFalse(result.checks["evidence_ok"] > 0)
            self.assertFalse(result.achieved)

    def test_mcp_solver_mode_hides_tools_and_rejects_bad_frames(self) -> None:
        import oh2.mcp_server as mcp

        original = mcp.SOLVER_MODE
        try:
            mcp.SOLVER_MODE = True
            tools = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            self.assertEqual(tools["result"]["tools"], [])
            called = mcp.handle(
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "hbench_runs"}}
            )
            self.assertTrue(called["result"]["isError"])
        finally:
            mcp.SOLVER_MODE = original
        self.assertEqual(handle([{"jsonrpc": "2.0", "id": 1, "method": "ping"}])["error"]["code"], -32600)
        self.assertEqual(
            handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": "oops"})["error"]["code"],
            -32602,
        )
        self.assertIsNone(handle({"jsonrpc": "2.0", "method": "ping"}))

    def test_mcp_rejects_traversal_run_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RunStore(tmp)
            with self.assertRaises(ValueError):
                _run_id(store, "../../etc")

    def test_delete_active_run_requires_force(self) -> None:
        from oh2 import dashboard

        with tempfile.TemporaryDirectory() as tmp:
            store = RunStore(tmp)
            task = Task(id="recon", title="Recon", objective="test", kind="recon")
            store.create(run_id="run-a", spec={"domain": "test", "k": 0, "pid": 0}, tasks=[task], target={"raw": "lab://x"})
            doc = store.load("run-a")
            doc["status"] = "running"
            store.save("run-a", doc)
            with self.assertRaises(RuntimeError):
                dashboard.delete_run(store, "run-a")
            dashboard.delete_run(store, "run-a", force=True)
            self.assertFalse((Path(tmp) / "run-a").exists())

    def test_delete_completed_does_not_delete_paused(self) -> None:
        from oh2 import dashboard

        with tempfile.TemporaryDirectory() as tmp:
            store = RunStore(tmp)
            task = Task(id="recon", title="Recon", objective="test", kind="recon")
            for run_id, status in (("complete-run", "complete"), ("paused-run", "paused")):
                store.create(run_id=run_id, spec={"domain": "test", "k": 0, "pid": 0}, tasks=[task], target={"raw": "lab://x"})
                doc = store.load(run_id)
                doc["status"] = status
                store.save(run_id, doc)
            dashboard.delete_completed(store)
            self.assertFalse((Path(tmp) / "complete-run").exists())
            self.assertTrue((Path(tmp) / "paused-run").exists())

    def test_stop_all_keeps_server_by_default(self) -> None:
        from oh2 import dashboard

        with tempfile.TemporaryDirectory() as tmp:
            store = RunStore(tmp)
            task = Task(id="recon", title="Recon", objective="test", kind="recon")
            store.create(run_id="run-a", spec={"domain": "test", "k": 0, "pid": 0}, tasks=[task], target={"raw": "lab://x"})
            doc = store.load("run-a")
            doc["status"] = "running"
            store.save("run-a", doc)
            result = dashboard.stop_all_runs(store)
            self.assertEqual(result["stopped"], ["run-a"])
            self.assertIn("kept running", result["server"]["message"])


if __name__ == "__main__":
    unittest.main()
