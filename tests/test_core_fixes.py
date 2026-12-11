from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from oh2 import sandbox, standards
from oh2.cli import _resolve_run_standard, parse_intent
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

    def test_unknown_task_id_returns_no_tasks(self) -> None:
        domain = resolve_domain("Web Application and API Security Researcher")
        self.assertEqual(select_tasks(domain, task_ids=["does-not-exist"]), [])

    def test_prompt_can_set_general_domains(self) -> None:
        for name, domain_id, task_kind, standard_id in (
            ("Frontend Development", "frontend", "build", "general"),
            ("Finance and Accounting", "finance", "reconcile", "general"),
            ("Legal Review", "legal", "review", "general"),
            ("Business Analysis", "business", "analysis", "general"),
        ):
            parsed = parse_intent(f'domain "{name}" task: 2 goal: "do the work" -k 1')
            domain = resolve_domain(parsed["domain"])
            self.assertEqual(domain.id, domain_id)
            self.assertEqual(domain.tasks[0].kind, task_kind)
            self.assertEqual(standards.standard_for_domain(domain.id).id, standard_id)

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
        self.assertEqual(scorecard["task_accuracy"], 1.0)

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
        self.assertLess(len((root / "README.md").read_text(encoding="utf-8").splitlines()), 260)

    def test_generated_assets_reach_every_candidate(self) -> None:
        from oh2.harness import build_base, propose

        domain = resolve_domain("Web Application and API Security Researcher")
        task = domain.tasks[0]
        candidates = propose(build_base(domain, task), task, "evidence", 1, [], False, domain=domain)
        self.assertTrue(candidates)
        self.assertTrue(all(candidate.assets for candidate in candidates))

    def test_solver_agent_is_restricted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_solver_agent(Path(tmp))
            text = path.read_text(encoding="utf-8")
            self.assertIn('action: "external_directory"', text)
            self.assertIn('resource: "../**"', text)
            self.assertIn('resource: "**/results.json"', text)

    def test_sandbox_disables_mcp_servers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            policy = sandbox.build_policy(Path(tmp), "http://127.0.0.1:3000", "url")
            servers = policy["document"]["mcp"]["servers"]
            self.assertFalse(servers["hbench"]["enabled"])
            self.assertEqual(policy["document"]["mcp"]["servers"]["hbench"]["command"], ["/bin/false"])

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

    def test_general_domain_judge_accepts_legal_review(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "artifacts" / "raw").mkdir(parents=True)
            (ws / "artifacts" / "raw" / "review.txt").write_text(
                "contract.md line 12: the supplier may terminate without notice.\n",
                encoding="utf-8",
            )
            finding = {
                "id": "legal-1",
                "title": "Termination clause has no notice period",
                "severity": "high",
                "category": "G5 Risk and Impact",
                "endpoint": "contract.md line 12",
                "evidence": (
                    "Quote from contract.md line 12: the supplier may terminate without notice. "
                    "Raw capture at artifacts/raw/review.txt. This creates an operational risk."
                ),
                "reproduction": "Open contract.md line 12 and compare it with the service level section. The clause is present on the second read.",
                "verified": True,
                "impact": "The customer can lose service without notice, which creates a material operational and financial risk.",
                "owasp": "G5",
            }
            (ws / "artifacts" / "findings.json").write_text(json.dumps([finding]), encoding="utf-8")
            (ws / "artifacts" / "report.md").write_text(
                "# Report\n\n## Scope\ncontract\n## Method\nclause review\n## Findings\none\n## Evidence\nline 12\n## Limitations\nsingle document\n",
                encoding="utf-8",
            )
            task = Task(id="review", title="Review", objective="test", focus="review", kind="review")
            result = judge_workspace(ws, task, standard=standards.GENERAL)
            self.assertGreaterEqual(result.score, 70, result.to_dict())
            self.assertTrue(result.achieved)
            self.assertEqual(result.checks["mapped_good"], 1)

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
            task = Task(id="authz", title="Authorization", objective="test", focus="access-control", kind="authz")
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
            task = Task(id="recon", title="Recon", objective="test", focus="surface", kind="recon")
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
            task = Task(id="recon", title="Recon", objective="test", focus="surface", kind="recon")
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
            task = Task(id="recon", title="Recon", objective="test", focus="surface", kind="recon")
            store.create(run_id="run-a", spec={"domain": "test", "k": 0, "pid": 0}, tasks=[task], target={"raw": "lab://x"})
            doc = store.load("run-a")
            doc["status"] = "running"
            store.save("run-a", doc)
            result = dashboard.stop_all_runs(store)
            self.assertEqual(result["stopped"], ["run-a"])
            self.assertIn("kept running", result["server"]["message"])


if __name__ == "__main__":
    unittest.main()
