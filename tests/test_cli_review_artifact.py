"""A review verdict must agree with the active round and its artifact."""

from cli_fixture import InstalledCliTestCase


class ReviewArtifactTests(InstalledCliTestCase):
    def test_mismatches_leave_round_open_for_correction(self):
        execution_id, _ = self.standalone()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, brief = self.aidf("task", execution_id, "start")
        self.write_artifact(brief["result_ref"], "# Worker result\n")
        self.aidf("session", execution_id, "--role", "worker", "--id", "fixture-worker")
        self.aidf("task", execution_id, "submit")
        _, review = self.aidf("task", execution_id, "review-start", "--session", "R")
        self.write_artifact(review["review_ref"], "# Review\n\nDecision: FAIL\n")
        _, refusal = self.aidf("task", execution_id, "review-pass", expected_code=1)
        self.assertIn("front matter", refusal["error"])
        for field, invalid in (
            ("execution_id", "INC-999"), ("review_id", "R99"),
            ("tasks", ["different-task"]), ("reviewed_snapshot", "different-snapshot"),
            ("verdict", "FAIL"), ("blocking_finding_ids", ["R01-F01"]),
        ):
            with self.subTest(field=field):
                self.write_review(review, **{field: invalid})
                _, refusal = self.aidf("task", execution_id, "review-pass", expected_code=1)
                self.assertIn(field, refusal["error"])
        self.write_review(review, verdict="FAIL")
        _, refusal = self.aidf("task", execution_id, "review-fail", expected_code=1)
        self.assertIn("blocking_finding_ids", refusal["error"])
        self.write_review(review, verdict="FAIL", blocking_finding_ids=["R01-F01"])
        _, refusal = self.aidf("task", execution_id, "review-fail", "--findings", "R01-F02", expected_code=1)
        self.assertIn("--findings", refusal["error"])
        self.assertEqual(self.aidf("status", execution_id)[1]["tasks"][execution_id]["phase"], "reviewing")
        self.write_review(review)
        _, passed = self.aidf("task", execution_id, "review-pass")
        self.assertEqual(passed["review"], review["review_id"])
