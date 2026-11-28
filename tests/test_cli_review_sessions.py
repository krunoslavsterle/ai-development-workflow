"""Independent reviewer assignment through the installed CLI."""

from test_cli_review_artifact import bind, candidate_fixture
from scripts.aidf_lib import review
from scripts.aidf_lib.common import AidfError
from scripts.aidf_lib.state import load_state, mutate

from cli_fixture import InstalledCliTestCase


class ReviewSessionTests(InstalledCliTestCase):
    def test_current_worker_cannot_start_review_and_verdict_requires_registration(self):
        execution_id, _ = self.standalone()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, brief = self.aidf("task", execution_id, "start")
        self.write_artifact(brief["result_ref"], "# Worker result\n")
        _, error = self.aidf("task", execution_id, "submit", expected_code=1)
        self.assertIn("register the worker session", error["error"])
        self.aidf("session", execution_id, "--role", "worker", "--id", "W")
        self.write_artifact(brief["result_ref"], "# Worker result\n")
        self.aidf("task", execution_id, "submit")
        self.aidf("session", execution_id, "--role", "reviewer", "--id", "W", expected_code=1)
        self.aidf("task", execution_id, "review-start", "--session", "W", expected_code=1)
        _, review = self.aidf("task", execution_id, "review-start")
        self.write_review(review)
        self.aidf("task", execution_id, "review-pass", expected_code=1)
        self.aidf("session", execution_id, "--role", "reviewer", "--id", "R")
        self.aidf("session", execution_id, "--role", "worker", "--id", "R", expected_code=1)
        self.aidf("task", execution_id, "review-pass")

    def test_previous_worker_stays_ineligible_after_escalation_close_and_resume(self):
        execution_id, _ = self.standalone()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, brief = self.aidf("task", execution_id, "start")
        self.aidf("session", execution_id, "--role", "worker", "--id", "W1")
        self.write_artifact(brief["result_ref"], "# Worker result\n")
        self.aidf("task", execution_id, "submit")
        _, review = self.aidf("task", execution_id, "review-start", "--session", "R")
        self.write_review(review, verdict="FAIL", blocking_finding_ids=["R01-F01"])
        _, failure = self.aidf("task", execution_id, "review-fail")
        self.assertEqual(failure["blocking_finding_ids"], ["R01-F01"])
        self.aidf("task", execution_id, "escalate", "--reason", "Capability gap", "--reasoning", "high", "--worker", "worker-strong")
        self.aidf("session", execution_id, "--role", "worker", "--id", "W2")
        self.aidf("session", execution_id, "--close", "W1")
        self.aidf("package", execution_id, "pause")
        self.aidf("resume", execution_id)
        self.aidf("package", execution_id, "resume")
        self.aidf("session", execution_id, "--role", "reviewer", "--id", "W1", expected_code=1)
        self.aidf("task", execution_id, "fix-start")
        self.write_artifact("app.txt", "fixed\n")
        self.aidf("session", execution_id, "--role", "worker", "--id", "fixture-worker")
        self.aidf("task", execution_id, "submit")
        self.aidf("task", execution_id, "review-start", "--session", "W1", expected_code=1)
        _, review = self.aidf("task", execution_id, "review-start")
        self.assertEqual(review["review_type"], "delta")
        self.assertEqual(review["reuse_session"], "R")
        self.write_review(review)
        self.aidf("task", execution_id, "review-pass")

    def test_candidate_review_rejects_authors_of_any_attempt(self):
        ctx, execution_id, pkg, _ = candidate_fixture(self)
        with mutate(pkg) as state:
            task = state["tasks"]["B"]
            historical = {**task["attempt_history"][0], "attempt_id": 2, "session_id": "old-fix-worker",
                          "phase": "blocked"}
            task["attempt_history"].append(historical)
        opened = review.integration_review(ctx, execution_id, "start", {})
        for session in ("fixture-worker-A-1", "fixture-worker-C-1", "old-fix-worker"):
            with self.subTest(session=session):
                with self.assertRaisesRegex(AidfError, "independent"):
                    bind(ctx, execution_id, opened, session)
        self.assertIsNone(load_state(pkg)["integration"]["reviews"][-1]["reviewer_session"])
        bound = bind(ctx, execution_id, opened, "independent")
        self.assertEqual(bound["review_metadata"]["session_id"], "independent")
        with self.assertRaisesRegex(AidfError, "already bound"):
            bind(ctx, execution_id, opened, "another-reviewer")
