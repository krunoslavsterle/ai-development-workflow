"""Baseline lifecycle contracts exercised through the installed CLI."""

from cli_fixture import InstalledCliTestCase


class LifecycleTests(InstalledCliTestCase):
    def validate_task(self, execution_id, *task):
        _, validation = self.aidf("run-validation", execution_id, *task)
        self.assertEqual(validation["status"], "passed")
        self.assertEqual([step["step"] for step in validation["steps"]], ["build", "test"])
        for step in validation["steps"]:
            self.assertEqual(step["exit_code"], 0)
            log = (self.project / step["log_ref"]).read_text(encoding="utf-8")
            self.assertIn(f"fixture-{step['step']}", log)

    def start_review(self, execution_id, brief, *task):
        self.write_artifact(brief["result_ref"], "# Fixture worker result\n\nUpdated app.txt.\n")
        self.aidf("session", execution_id, *(("--task", task[0]) if task else ()), "--role", "worker", "--id", "fixture-worker")
        self.aidf("task", execution_id, *task, "submit")
        _, review = self.aidf("task", execution_id, *task, "review-start")
        self.aidf("session", execution_id, *(("--task", task[0]) if task else ()), "--role", "reviewer", "--id", "fixture-reviewer")
        self.write_review(review)

    def test_standalone_gates_and_closeout(self):
        execution_id, package = self.standalone()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, brief = self.aidf("task", execution_id, "start")
        (self.project / "app.txt").write_text("accepted fixture content\n", encoding="utf-8")

        self.start_review(execution_id, brief)
        _, refused = self.aidf("task", execution_id, "complete", expected_code=1)
        self.assertIn("invalid transition", refused["error"])
        self.aidf("task", execution_id, "review-pass")
        _, refused = self.aidf("task", execution_id, "complete", expected_code=1)
        self.assertTrue(any("no passing evidence" in reason for reason in refused["unmet"]))
        self.validate_task(execution_id)
        self.aidf("task", execution_id, "complete")

        self.aidf("package", execution_id, "await-acceptance")
        _, refused = self.aidf("closeout", execution_id, "--architecture", "unchanged", expected_code=1)
        self.assertTrue(any("acceptance" in reason for reason in refused["unmet"]))
        self.aidf("package", execution_id, "accept", "--ref", "fixture-user")
        _, sync = self.aidf("sync", execution_id, "add", "--item", "Fixture status update")
        sync_id = sync["item"]["id"]
        _, refused = self.aidf("closeout", execution_id, "--architecture", "unchanged", expected_code=1)
        self.assertTrue(any(sync_id in reason for reason in refused["unmet"]))
        self.aidf("sync", execution_id, "done", "--id", sync_id, "--ref", "fixture-record")

        _, closeout = self.aidf("closeout", execution_id, "--architecture", "unchanged")
        self.assertEqual(closeout["status"], "completed")
        _, cleanup = self.aidf("cleanup", execution_id)
        self.assertEqual(cleanup["status"], "removed")
        self.assertFalse(package.exists())
        for key in ("evidence_ref", "metrics_ref"):
            self.assertTrue((self.project / closeout[key]).is_file(), closeout[key])
        _, cleanup = self.aidf("cleanup", execution_id)
        self.assertEqual(cleanup["status"], "already_removed")

    def test_increment_requires_approval(self):
        execution_id, _ = self.increment(approved=False)
        _, refused = self.aidf("prepare", execution_id, expected_code=1)
        self.assertTrue(any("approval_ref" in reason for reason in refused["errors"]))

    def test_increment_dependency_requires_completed_predecessor(self):
        execution_id, _ = self.increment()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, refused = self.aidf("task", execution_id, "T02", "start", expected_code=1)
        self.assertIn("unfinished dependencies: T01", refused["error"])
        _, brief = self.aidf("task", execution_id, "T01", "start")
        (self.project / "app.txt").write_text("first increment change\n", encoding="utf-8")
        self.start_review(execution_id, brief, "T01")
        self.aidf("task", execution_id, "T01", "review-pass")
        self.validate_task(execution_id, "T01")
        self.aidf("task", execution_id, "T01", "complete")
        _, brief = self.aidf("task", execution_id, "T02", "start")
        self.assertEqual(brief["task"], "T02")

    def test_cleanup_refuses_unfinished_package_and_wrong_abandon_confirmation(self):
        execution_id, package = self.standalone()
        self.aidf("prepare", execution_id)
        _, refused = self.aidf("cleanup", execution_id, expected_code=1)
        self.assertIn("only closed-out completed packages", refused["error"])
        _, refused = self.aidf("cleanup", execution_id, "--abandon", "--confirm", "INC-999", expected_code=1)
        self.assertIn("requires --confirm", refused["error"])
        self.assertTrue(package.is_dir())
        _, status = self.aidf("status", execution_id)
        self.assertEqual(status["status"], "prepared")
