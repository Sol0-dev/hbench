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

    def test_goal_hint_is_read_from_quoted_intent(self) -> None:
        self.assertEqual(
            intent_goal('domain "Web" target http://x 5 task goals "find 5 flags" -k 0'),
            "find 5 flags",
        )
        self.assertEqual(intent_goal("no goal here"), "")


if __name__ == "__main__":
    unittest.main()
