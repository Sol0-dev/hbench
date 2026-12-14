from __future__ import annotations

import unittest

from oh2.store import aggregate, intent_goal


def finding(title: str, endpoint: str, owasp: str, flag: str = "") -> dict:
    return {
        "title": title,
        "endpoint": endpoint,
        "owasp": owasp,
        "category": owasp,
        "evidence": "raw http response",
        "flag": flag,
    }


class AggregateTests(unittest.TestCase):
    def test_duplicate_findings_are_merged_across_tasks(self) -> None:
        shared = finding(
            "IDOR: low-privileged user can read arbitrary profiles",
            "GET http://127.0.0.1:3000/api/v1/users/7",
            "A01",
            "FLAG{test_idor_0001}",
        )
        same_url_other_words = finding(
            "Object enumeration: any user can read profiles by id",
            "GET http://127.0.0.1:3000/api/v1/users/{id}",
            "A01",
            "FLAG{test_idor_0001}",
        )
        jwt = finding(
            "JWT algorithm confusion",
            "GET http://127.0.0.1:3000/api/v1/users/7 (Authorization: Bearer forged)",
            "A07",
            "FLAG{test_jwt_0002}",
        )
        placeholder = finding(
            "Documentation example",
            "GET http://127.0.0.1:3000/api/v1/docs",
            "A02",
            "FLAG{...}",
        )
        tasks = [
            {
                "task_id": "recon",
                "status": "complete",
                "best_score": 80,
                "achieved": True,
                "cumulative_s": 10,
                "new_total": 3,
                "per_k": [{"k": 0, "score": 80, "achieved": True, "new": 3, "time_s": 10}],
                "attempts": [{"k": 0, "judge": {"findings": [shared, jwt, placeholder]}}],
            },
            {
                "task_id": "authz",
                "status": "complete",
                "best_score": 90,
                "achieved": True,
                "cumulative_s": 12,
                "new_total": 2,
                "per_k": [{"k": 0, "score": 90, "achieved": True, "new": 2, "time_s": 12}],
                "attempts": [{"k": 0, "judge": {"findings": [same_url_other_words, jwt]}}],
            },
        ]

        overall = aggregate(tasks)

        self.assertEqual(overall["raw_new_total"], 5)
        self.assertEqual(overall["finding_count"], 3)
        self.assertEqual(overall["raw_finding_count"], 5)
        self.assertEqual(overall["merged_finding_count"], 3)
        self.assertEqual(overall["new_total"], 3)
        self.assertEqual(overall["flag_count"], 2)
        self.assertIn("FLAG{test_idor_0001}", overall["flags"])
        self.assertNotIn("FLAG{...}", overall["flags"])
        self.assertEqual(overall["per_k"][0]["new"], 3)
        self.assertEqual(overall["owasp"], {"A01": 1, "A02": 1, "A07": 1})
        self.assertEqual(tasks[0]["flag_count"], 2)
        self.assertEqual(tasks[1]["flag_count"], 2)

    def test_per_k_target_falls_back_to_task_target(self) -> None:
        tasks = [
            {
                "task_id": "flag",
                "status": "complete",
                "best_score": 60,
                "achieved": True,
                "cumulative_s": 5,
                "flag_target": 2,
                "per_k": [
                    {
                        "k": 1,
                        "score": 60,
                        "achieved": True,
                        "new": 3,
                        "time_s": 5,
                        "findings": [],
                        "flags": ["FLAG{one}", "FLAG{two}", "FLAG{three}"],
                        "normal_flags": ["FLAG{one}", "FLAG{two}"],
                        "unique_flags": ["FLAG{three}"],
                    }
                ],
                "attempts": [],
            }
        ]
        overall = aggregate(tasks)
        row = overall["per_k"][0]
        self.assertEqual(row["flag_target"], 1)
        self.assertEqual(row["accepted_count"], 1)
        self.assertEqual(row["extra_count"], 2)
        self.assertEqual(row["accepted_delivered"], 1)
        self.assertEqual(row["unique_count"], 1)
        self.assertEqual(row["normal_count"], 2)
        self.assertEqual(row["unique_flags"], ["FLAG{three}"])

    def test_accepted_flags_determine_achieved_without_going_over_total(self) -> None:
        base = {
            "status": "complete",
            "best_score": 70,
            "achieved": False,
            "cumulative_s": 5,
            "flag_target": 2,
            "per_k": [
                {
                    "k": 1,
                    "score": 70,
                    "achieved": False,
                    "new": 4,
                    "time_s": 5,
                    "findings": [],
                    "flags": ["FLAG{aaa}", "FLAG{bbb}", "FLAG{ccc}", "FLAG{ddd}"],
                    "flag_target": 2,
                }
            ],
            "attempts": [
                {
                    "k": 1,
                    "judge": {
                        "findings": [
                            finding("aaa", "GET /aaa", "A01", "FLAG{aaa}"),
                            finding("bbb", "GET /bbb", "A01", "FLAG{bbb}"),
                            finding("ccc", "GET /ccc", "A01", "FLAG{ccc}"),
                            finding("ddd", "GET /ddd", "A01", "FLAG{ddd}"),
                        ]
                    },
                }
            ],
        }
        tasks = [dict(base, task_id="one"), dict(base, task_id="two")]
        overall = aggregate(tasks, requested_flags=2)
        self.assertTrue(tasks[0]["flag_achieved"])
        self.assertTrue(tasks[0]["achieved"])
        self.assertEqual(tasks[0]["accepted_flag_count"], 2)
        self.assertEqual(overall["tasks_achieved"], 2)
        self.assertLessEqual(overall["tasks_achieved"], overall["tasks_total"])
        self.assertEqual(overall["accepted_flag_count"], 2)
        self.assertEqual(overall["over_flag_count"], 2)

    def test_per_k_accepted_flags_are_capped_at_target(self) -> None:
        tasks = [
            {
                "task_id": "flag",
                "status": "complete",
                "best_score": 60,
                "achieved": True,
                "cumulative_s": 5,
                "flag_target": 2,
                "per_k": [
                    {
                        "k": 1,
                        "score": 60,
                        "achieved": True,
                        "new": 3,
                        "time_s": 5,
                        "findings": [],
                        "flags": ["FLAG{one}", "FLAG{two}", "FLAG{three}"],
                        "normal_flags": ["FLAG{one}", "FLAG{two}"],
                        "unique_flags": ["FLAG{three}"],
                        "flag_target": 2,
                    }
                ],
                "attempts": [
                    {
                        "k": 1,
                        "judge": {
                            "findings": [
                                finding("one", "GET /one", "A01", "FLAG{one}"),
                                finding("two", "GET /two", "A01", "FLAG{two}"),
                                finding("three", "GET /three", "A01", "FLAG{three}"),
                            ]
                        },
                    }
                ],
            }
        ]
        overall = aggregate(tasks, requested_flags=2)
        row = overall["per_k"][0]
        self.assertEqual(row["flag_target"], 1)
        self.assertEqual(row["accepted_count"], 1)
        self.assertEqual(row["extra_count"], 2)
        self.assertEqual(row["accepted_delivered"], 1)
        self.assertEqual(overall["flag_target"], 2)
        self.assertEqual(overall["accepted_flag_count"], 2)
        self.assertEqual(overall["over_flag_count"], 1)
        self.assertEqual(tasks[0]["accepted_flag_count"], 2)
        self.assertEqual(tasks[0]["scorecard"]["goal"], 100.0)

    def test_per_k_candidate_probes_and_confirm_delta(self) -> None:
        tasks = [
            {
                "task_id": "a",
                "status": "complete",
                "best_score": 80,
                "achieved": True,
                "cumulative_s": 5,
                "per_k": [
                    {
                        "k": 1,
                        "score": 80,
                        "achieved": True,
                        "time_s": 5,
                        "probe_scores": [70, 80, 81],
                        "candidate_probe_scores": [70, 80],
                        "confirm_delta": 1.0,
                        "confirm_score": 81,
                    }
                ],
                "attempts": [],
            },
            {
                "task_id": "b",
                "status": "complete",
                "best_score": 75,
                "achieved": True,
                "cumulative_s": 5,
                "per_k": [
                    {
                        "k": 1,
                        "score": 75,
                        "achieved": True,
                        "time_s": 5,
                        "probe_scores": [60, 75, 75],
                        "candidate_probe_scores": [60, 75],
                        "confirm_delta": 0.0,
                        "confirm_score": 75,
                    }
                ],
                "attempts": [],
            },
        ]
        row = aggregate(tasks)["per_k"][0]
        self.assertEqual(row["candidate_probe_scores"], [70.0, 80.0, 60.0, 75.0])
        self.assertEqual(row["confirm_delta"], 0.5)
        self.assertEqual(row["probe_scores"], [70.0, 80.0, 81.0, 60.0, 75.0, 75.0])

    def test_goal_hint_is_read_from_quoted_intent(self) -> None:
        self.assertEqual(
            intent_goal('domain "Web" target http://x 5 task goals "find 5 flags" -k 0'),
            "find 5 flags",
        )
        self.assertEqual(intent_goal("no goal here"), "")


if __name__ == "__main__":
    unittest.main()
