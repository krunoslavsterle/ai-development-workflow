"""Baseline lifecycle contracts exercised through the installed CLI."""

from pathlib import Path

from cli_fixture import InstalledCliTestCase, checked, diagnostics, run
from test_cli_next import IncrementFixture


class LifecycleTests(IncrementFixture, InstalledCliTestCase):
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

    def test_increment_dependency_requires_integrated_predecessor(self):
        execution_id, package = self.start_parallel()
        _, refused = self.aidf("task", execution_id, "A", "start", expected_code=1)
        self.assertEqual(refused["waiting_for"], ["F"])
        first = self.reserve(execution_id, "F")
        integrated = self.submit_and_merge(execution_id, package, first, "src/contract.txt")
        _, brief = self.aidf("task", execution_id, "A", "start")
        self.assertEqual(brief["base_commit"], integrated["commit"])
        self.assertNotEqual(first["worktree"], brief["worktree"])

    def test_recovery_checkpoints_exact_candidate_once_after_git_advance(self):
        execution_id, package = self.start_parallel()
        brief = self.reserve(execution_id, "F")
        self.bind_worker(execution_id, brief, "W")
        worker = self.worker_commit(brief, "src/contract.txt")
        self.validation_receipt(package, "F", brief["cwd"], attempt=1)
        self.aidf("task", execution_id, "F", "submit", "--attempt", "1")
        fail_checkpoint = """
import sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(".ai-framework/scripts").resolve()))
from aidf_lib import tasks
from aidf_lib.packages import make_ctx
with patch("aidf_lib.tasks._finish_intent", side_effect=RuntimeError("fixture stop after intent")):
    try:
        tasks.task_event(make_ctx(Path.cwd()), sys.argv[1], ["F"], "integrate", {"attempt": 1})
    except RuntimeError as exc:
        if str(exc) != "fixture stop after intent":
            raise
    else:
        raise AssertionError("expected interrupted intent")
"""
        call = run(self.project, self.env, "python", "-c", fail_checkpoint, execution_id)
        self.assertEqual(call.returncode, 0, diagnostics(call))
        state = self.read_state(package)
        intent = state["integration"]["intent"]
        self.assertEqual(intent["status"], "pending")
        root = Path(state["integration"]["worktree"])
        checked(root, self.env, "git", "merge", "--ff-only", intent["candidate_commit"])
        _, recovered = self.aidf("resume", execution_id)
        self.assertEqual(recovered["recovered_integration"]["commit"], intent["candidate_commit"])
        self.assertEqual(checked(root, self.env, "git", "rev-parse", "HEAD^2"), worker)
        _, second = self.aidf("resume", execution_id)
        self.assertNotIn("recovered_integration", second)
        _, repeated = self.aidf("task", execution_id, "F", "integrate", "--attempt", "1")
        self.assertEqual(repeated["commit"], intent["candidate_commit"])
        events = self.read_state(package)["history"]
        self.assertEqual(sum(entry["event"] == "integrate" for entry in events), 1)

    def test_submit_rejects_out_of_scope_history_and_stale_attempt(self):
        execution_id, package = self.start_parallel()
        first = self.reserve(execution_id, "F")
        self.bind_worker(execution_id, first, "W1")
        self.worker_commit(first, "outside.txt")
        self.validation_receipt(package, "F", first["cwd"], attempt=1)
        _, refused = self.aidf("task", execution_id, "F", "submit", "--attempt", "1", expected_code=1)
        self.assertEqual(refused["paths"], ["outside.txt"])
        self.aidf("task", execution_id, "F", "block", "--attempt", "1", "--reason", "scope",
                  "--next-action", "replace writer", "--writer-stopped")
        self.aidf("task", execution_id, "F", "unblock", "--attempt", "1")
        second = self.reserve(execution_id, "F")
        self.assertEqual(second["attempt"], 2)
        state_path = package / "execution/state.json"
        observed = state_path.read_bytes()
        _, refused = self.aidf("task", execution_id, "F", "submit", "--attempt", "1", expected_code=1)
        self.assertIn("stale", refused["error"])
        self.assertEqual(state_path.read_bytes(), observed)
        self.assertTrue((Path(first["cwd"]) / "outside.txt").exists())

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
