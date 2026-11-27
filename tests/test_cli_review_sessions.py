"""Independent reviewer assignment through the installed CLI."""

import yaml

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

    def test_batch_and_integration_reject_authors_of_any_member(self):
        execution_id, package = self.increment()
        path = package / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
        for task in manifest["tasks"]:
            task.update(depends_on=[], review_policy="batch", review_batch="fixture",
                        worker="worker-strong", reasoning="medium")
        manifest["integration"] = {"review": {"reviewer": "reviewer"}}
        self.write_yaml(path, manifest)
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        for task_id, author in (("T01", "W1"), ("T02", "W2")):
            _, brief = self.aidf("task", execution_id, task_id, "start")
            if task_id == "T02":
                self.assertEqual(brief["reuse_session"], "W1")
            self.aidf("session", execution_id, "--task", task_id, "--role", "worker", "--id", author, "--reasoning", "medium", "--model", "gpt-6.2-sol")
            self.write_artifact(brief["result_ref"], "# Batch worker result\n")
            self.aidf("task", execution_id, task_id, "submit")
        self.aidf("session", execution_id, "--close", "W1")
        self.aidf("session", execution_id, "--close", "W2")
        self.aidf("session", execution_id, "--task", "T02", "--role", "reviewer", "--id", "W1", expected_code=1)
        self.aidf("task", execution_id, "T01,T02", "review-start", "--session", "W2", expected_code=1)
        _, review = self.aidf("task", execution_id, "T01,T02", "review-start")
        self.write_review(review["tasks"][0], tasks=["T01"])
        self.aidf("session", execution_id, "--task", "T01", "--role", "reviewer", "--id", "W2", expected_code=1)
        self.aidf("session", execution_id, "--task", "T01", "--role", "reviewer", "--id", "R")
        self.aidf("task", execution_id, "T01,T02", "review-pass", expected_code=1)
        _, status = self.aidf("status", execution_id)
        self.assertEqual([task["phase"] for task in status["tasks"].values()], ["reviewing", "reviewing"])
        self.write_review(review["tasks"][0], tasks=["T02", "T01"])
        self.aidf("task", execution_id, "T01,T02", "review-pass")
        for task_id in ("T01", "T02"):
            self.aidf("run-validation", execution_id, task_id)
            self.aidf("task", execution_id, task_id, "complete")

        _, review = self.aidf("integration", execution_id, "start")
        self.write_review(review)
        self.aidf("integration", execution_id, "pass", expected_code=1)
        self.aidf("session", execution_id, "--role", "integration-reviewer", "--id", "W2", expected_code=1)
        self.aidf("session", execution_id, "--role", "integration-reviewer", "--id", "IR")
        self.write_review(review, tasks=["T01", "T02"])
        self.aidf("integration", execution_id, "pass", expected_code=1)
        self.write_review(review)
        self.aidf("integration", execution_id, "pass")
