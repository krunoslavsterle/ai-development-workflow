"""Baseline lifecycle contracts exercised through the installed CLI."""

import json
from pathlib import Path

import yaml

from cli_fixture import InstalledCliTestCase, checked, commit_repository, diagnostics, run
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

    def test_closeout_trims_generated_outputs_and_preserves_unclassified_files(self):
        self.write_artifact("package.json", "{}\n")
        gitignore = self.project / ".gitignore"
        with gitignore.open("a", encoding="utf-8") as file:
            file.write("\nnode_modules/\n.env.local\n")
        self.base_commit = commit_repository(self.project, self.env, "Recognize npm-generated files")
        execution_id, package = self.increment()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        for task, file in (("T01", "app.txt"), ("T02", "src/endpoint.py")):
            worker = self.reserve(execution_id, task)
            worktree = Path(worker["worktree"])
            output = worktree / "node_modules"
            output.mkdir()
            (output / "dependency.js").write_text("disposable")
            self.submit_and_merge(execution_id, package, worker, file)
        direct = run(worktree, self.env, ".ai-framework/scripts/aidf", "--json", "run-validation")
        self.assertEqual(direct.returncode, 1, diagnostics(direct))
        self.assertIn("use bound validation", direct.stdout)
        private_file = worktree / ".env.local"
        private_file.write_text("preserve")
        sidecar = Path(worker["result_ref"]).with_name("1-logs") / "probe.log"
        sidecar.parent.mkdir()
        sidecar.write_text("review evidence")
        self.approve_candidate(package)
        self.aidf("package", execution_id, "await-acceptance")
        self.aidf("package", execution_id, "accept", "--ref", "fixture")
        _, closed = self.aidf("closeout", execution_id, "--architecture", "unchanged")
        self.assertEqual(closed["cleanup"]["status"], "partial")
        self.assertEqual(closed["cleanup"]["removed_worktrees"], 2)
        self.assertEqual(closed["cleanup"]["removed_generated_directories"], 2)
        self.assertEqual(private_file.read_text(), "preserve")
        self.assertFalse(output.exists())
        archive = self.project / closed["evidence_ref"]
        retained = archive.with_suffix("") / sidecar.relative_to(package)
        self.assertEqual(retained.read_text(), "review evidence")
        branches = checked(self.project, self.env, "git", "branch", "--list", "aidf/INC-007/*")
        self.assertIn("aidf/INC-007/T01/1", branches)
        _, preview = self.aidf("cleanup", execution_id, "--dry-run")
        self.assertEqual(preview["protected_worktrees"], [
            {"worktree": "T02-1", "paths": [".env.local"], "path_count": 1}
        ])
        self.assertTrue(private_file.exists())
        private_file.unlink()
        self.aidf("cleanup", execution_id)
        self.assertFalse(package.exists())
        _, archived = self.aidf("status", execution_id)
        self.assertEqual((archived["status"], archived["evidence_ref"]), ("completed", closed["evidence_ref"]))

    def test_manual_closeout_preserves_open_tasks_assignments_and_pending_sync(self):
        execution_id, package = self.start_parallel()
        worker = self.reserve(execution_id, "F")
        self.assertIs(worker["write_e2e_tests"], False)
        self.bind_worker(execution_id, worker, "fixture-writer")
        uncommitted = Path(worker["worktree"]) / "work-in-progress.txt"
        uncommitted.write_text("Preserve me\n", encoding="utf-8")
        _, sync = self.aidf("sync", execution_id, "add", "--item", "Pending status update")
        close = ("closeout", execution_id, "--architecture", "unchanged")
        self.aidf(*close, expected_code=1)
        self.aidf(*close, "--override", expected_code=1)
        self.assertEqual(self.read_state(package)["status"], "running")

        _, closed = self.aidf(*close, "--override", "--reason", "Fixture user requested closure")
        self.assertEqual(closed["status"], "completed")
        self.assertEqual(closed["active_assignments"], 1)
        self.assertEqual(closed["close_sessions"], [])
        self.assertIn("unfinished tasks", closed["override"]["unmet"][0])
        self.assertTrue(any(sync["item"]["id"] in item for item in closed["override"]["unmet"]))
        state = self.read_state(package)
        self.assertEqual(state["tasks"]["F"]["phase"], "running")
        self.assertIsNone(state["acceptance"]["ref"])
        self.assertEqual(state["integration"]["reviews"], [])
        self.assertIsNone(self.aidf("status")[1]["writer"])
        self.assertEqual(self.aidf("next", execution_id)[1]["action"], "preserve-closed-package")
        self.aidf("cleanup", execution_id, expected_code=1)
        self.assertEqual(uncommitted.read_text(), "Preserve me\n")
        self.assertEqual(self.aidf("status", execution_id)[1]["closeout_override"], closed["override"])
        for key in ("evidence_ref", "metrics_ref"):
            record = json.loads((self.project / closed[key]).read_text())
            self.assertEqual(record["closeout_override"], closed["override"])

    def test_manual_closeout_can_close_a_prepared_increment_and_e2e_policy_can_be_overridden(self):
        config_path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(config_path.read_text())
        config["workflow"]["write_e2e_tests"] = True
        self.write_yaml(config_path, config)
        execution_id, package = self.increment()
        self.aidf("prepare", execution_id)
        _, closed = self.aidf("closeout", execution_id, "--architecture", "unchanged", "--override",
                              "--reason", "Fixture user cancelled the planned release")
        self.assertIsNone(closed["commit"])
        self.assertEqual(closed["override"]["previous_status"], "prepared")
        self.assertEqual(self.read_state(package)["tasks"]["T01"]["phase"], "pending")
        parallel, _ = self.start_parallel()
        self.assertIs(self.reserve(parallel, "F")["write_e2e_tests"], True)

    def test_manual_closeout_repairs_completed_marker_without_closeout(self):
        execution_id, package = self.start_parallel()
        state_path = package / "execution/state.json"
        state = self.read_state(package)
        state.update(status="completed", closeout=None)
        state_path.write_text(json.dumps(state), encoding="utf-8")
        self.aidf("status", execution_id, expected_code=1)
        args = ("closeout", execution_id, "--architecture", "unchanged")
        self.aidf(*args, expected_code=1)
        _, closed = self.aidf(*args, "--override", "--reason", "Fixture user confirmed administrative closure")
        self.assertIn("existing completed status has no closeout record", closed["override"]["unmet"])
        self.assertEqual(self.aidf("status", execution_id)[1]["tasks"]["F"]["phase"], "pending")
        self.aidf(*args, "--override", "--reason", "Repeat the closure", expected_code=1)

    def test_increment_dependency_requires_integrated_predecessor(self):
        execution_id, package = self.start_parallel()
        _, refused = self.aidf("task", execution_id, "A", "start", expected_code=1)
        self.assertEqual(refused["waiting_for"], ["F"])
        first = self.reserve(execution_id, "F")
        integrated = self.submit_and_merge(execution_id, package, first, "src/contract.txt")
        _, brief = self.aidf("task", execution_id, "A", "start")
        self.assertEqual(brief["base_commit"], integrated["commit"])
        self.assertNotEqual(first["worktree"], brief["worktree"])

    def start_gate_fixture(self, *, audit=False, independent=False):
        config_path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["workflow"]["reviewer_runs_validation"] = audit
        steps = [{"name": "build", "owner": "worker", "run": ["bash", "-c", 'exit "${BUILD_EXIT:-0}"']}]
        if audit:
            steps.append({"name": "audit", "owner": "reviewer", "required": True,
                          "run": ["bash", "-c", 'exit "${AUDIT_EXIT:-0}"']})
        config["validation"]["profiles"]["default"]["steps"] = steps
        self.write_yaml(config_path, config)
        checks = [step["name"] for step in steps]
        tasks = [self._task("F", "Contract", ["src/contract.txt"], {}, checks=checks)]
        if independent:
            tasks.append(self._task("B", "Independent result", ["src/b.txt"], {}, checks=checks))
        execution_id, package = self._increment("INC-GATE", tasks)
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        brief = self.reserve(execution_id, "F")
        self.bind_worker(execution_id, brief, "W")
        worker = self.worker_commit(brief, "src/contract.txt")
        self.aidf("run-validation", execution_id, "F", "--attempt", "1", "--step", "build")
        return execution_id, package, worker

    def test_submit_requires_latest_assigned_reviewer_check(self):
        execution_id, package, worker = self.start_gate_fixture(audit=True)
        self.env["AUDIT_EXIT"] = "17"
        _, failed = self.aidf("run-validation", execution_id, "F", "--attempt", "1", "--step", "audit",
                              expected_code=1)
        self.assertEqual((failed["commit"], failed["steps"][0]["exit_code"]), (worker, 17))
        _, refused = self.aidf("task", execution_id, "F", "submit", "--attempt", "1", expected_code=1)
        self.assertTrue(any("audit" in issue and "latest: failed" in issue for issue in refused["unmet"]))
        self.assertEqual(self.read_state(package)["tasks"]["F"]["phase"], "running")
        del self.env["AUDIT_EXIT"]
        self.aidf("run-validation", execution_id, "F", "--attempt", "1", "--step", "audit")
        self.aidf("task", execution_id, "F", "submit", "--attempt", "1")
        self.aidf("task", execution_id, "F", "integrate", "--attempt", "1")

    def test_integrate_refuses_failed_rerun_on_submitted_worker_commit(self):
        execution_id, package, worker = self.start_gate_fixture()
        self.aidf("task", execution_id, "F", "submit", "--attempt", "1")
        self.env["BUILD_EXIT"] = "19"
        _, failed = self.aidf("run-validation", execution_id, "F", "--attempt", "1", "--step", "build",
                              expected_code=1)
        self.assertEqual((failed["commit"], failed["steps"][0]["exit_code"]), (worker, 19))
        observed = self.read_state(package)
        _, refused = self.aidf("task", execution_id, "F", "integrate", "--attempt", "1", expected_code=1)
        self.assertTrue(any("build" in issue and "latest: failed" in issue for issue in refused["unmet"]))
        self.assertEqual(self.read_state(package), observed)
        self.assertIsNone(observed["integration"]["intent"])
        root = Path(observed["integration"]["worktree"])
        self.assertEqual(checked(root, self.env, "git", "rev-parse", "HEAD"), observed["integration"]["commit"])
        del self.env["BUILD_EXIT"]
        self.aidf("run-validation", execution_id, "F", "--attempt", "1", "--step", "build")
        self.aidf("task", execution_id, "F", "integrate", "--attempt", "1")

    def test_disabling_approved_reviewer_policy_requires_plan_refresh(self):
        execution_id, package, _ = self.start_gate_fixture(audit=True)
        self.env["AUDIT_EXIT"] = "17"
        self.aidf("run-validation", execution_id, "F", "--attempt", "1", "--step", "audit", expected_code=1)
        config_path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["workflow"]["reviewer_runs_validation"] = False
        self.write_yaml(config_path, config)

        original = self.read_state(package)
        _, refused = self.aidf("task", execution_id, "F", "submit", "--attempt", "1", expected_code=1)
        self.assertIn("prepared plan", refused["error"])
        self.assertTrue(any("routing changed: F" in issue for issue in refused["issues"]))
        self.assertEqual(self.read_state(package), original)
        _, refused = self.aidf("prepare", execution_id, "--refresh", expected_code=1)
        self.assertIn("plan_revision was not incremented", refused["error"])

        self.aidf("task", execution_id, "F", "block", "--attempt", "1", "--writer-stopped",
                  "--reason", "policy change proposed", "--next-action", "refresh approved plan")
        self.aidf("task", execution_id, "F", "unblock", "--attempt", "1")
        path = package / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
        manifest["source"]["plan_revision"] = "2"
        self.write_yaml(path, manifest)
        _, refused = self.aidf("prepare", execution_id, "--refresh", expected_code=1)
        self.assertIn("approval reference", refused["error"])
        manifest["source"]["approval_ref"] = "fixture approval for removing reviewer validation"
        self.write_yaml(path, manifest)
        self.aidf("prepare", execution_id, "--refresh")
        brief = self.reserve(execution_id, "F")
        self.assertEqual((brief["attempt"], brief["plan_revision"]), (2, "2"))
        self.bind_worker(execution_id, brief, "replacement")
        self.worker_commit(brief, "src/contract.txt")
        self.aidf("run-validation", execution_id, "F", "--attempt", "2", "--step", "build")
        self.aidf("task", execution_id, "F", "submit", "--attempt", "2")
        self.assertEqual(self.read_state(package)["tasks"]["F"]["evidence"][1]["exit_code"], 17)

    def interrupt_attempt_integration(self, execution_id):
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

    def test_recovery_checkpoints_exact_candidate_once_after_git_advance(self):
        execution_id, package, worker = self.start_gate_fixture()
        self.aidf("task", execution_id, "F", "submit", "--attempt", "1")
        self.interrupt_attempt_integration(execution_id)
        state = self.read_state(package)
        intent = state["integration"]["intent"]
        self.assertEqual(intent["status"], "pending")
        root = Path(state["integration"]["worktree"])
        self.env["BUILD_EXIT"] = "19"
        self.aidf("run-validation", execution_id, "F", "--attempt", "1", "--step", "build", expected_code=1)
        _, refused = self.aidf("resume", execution_id, expected_code=1)
        self.assertTrue(any("build" in issue and "latest: failed" in issue for issue in refused["details"]["unmet"]))
        self.assertEqual(checked(root, self.env, "git", "rev-parse", "HEAD"), intent["before"])
        checked(root, self.env, "git", "merge", "--ff-only", intent["candidate_commit"])
        observed = self.read_state(package)
        _, blocked = self.aidf("task", execution_id, "F", "block", "--attempt", "1", "--cancel-intent",
                               "--reason", "failed rerun", "--next-action", "replace attempt", expected_code=1)
        self.assertIn("already applied", blocked["error"])
        self.assertEqual(self.read_state(package), observed)
        _, recovered = self.aidf("resume", execution_id)
        self.assertEqual(recovered["recovered_integration"]["commit"], intent["candidate_commit"])
        self.assertEqual(checked(root, self.env, "git", "rev-parse", "HEAD^2"), worker)
        _, second = self.aidf("resume", execution_id)
        self.assertNotIn("recovered_integration", second)
        _, repeated = self.aidf("task", execution_id, "F", "integrate", "--attempt", "1")
        self.assertEqual(repeated["commit"], intent["candidate_commit"])
        events = self.read_state(package)["history"]
        self.assertEqual(sum(entry["event"] == "integrate" for entry in events), 1)
        self.approve_candidate(package)
        _, refused = self.aidf("package", execution_id, "await-acceptance", expected_code=1)
        self.assertTrue(any("task F" in issue and "latest: failed" in issue for issue in refused["unmet"]))
        self.assertEqual(self.aidf("next", execution_id)[1]["action"], "reopen-task")

    def test_cancel_pending_intent_releases_integration_and_retains_failed_attempt(self):
        execution_id, package, worker = self.start_gate_fixture(independent=True)
        self.aidf("task", execution_id, "F", "submit", "--attempt", "1")
        self.interrupt_attempt_integration(execution_id)
        self.env["BUILD_EXIT"] = "19"
        self.aidf("run-validation", execution_id, "F", "--attempt", "1", "--step", "build", expected_code=1)
        self.aidf("resume", execution_id, expected_code=1)
        pending = self.read_state(package)
        intent = pending["integration"]["intent"]
        integration = Path(pending["integration"]["worktree"])
        attempt = pending["tasks"]["F"]["attempt_history"][0]
        local = Path(attempt["worktree"]) / "local.txt"
        local.write_text("preserve private work", encoding="utf-8")
        block = ("task", execution_id, "F", "block", "--attempt", "1", "--reason", "failed rerun",
                 "--next-action", "replace failed attempt")
        self.aidf(*block, expected_code=1)

        # A different HEAD must leave both the pending record and the Git ref intact.
        checked(integration, self.env, "git", "commit", "--quiet", "--allow-empty", "-m", "Different HEAD")
        unexpected = checked(integration, self.env, "git", "rev-parse", "HEAD")
        _, divergent = self.aidf(*block, "--cancel-intent", expected_code=1)
        self.assertIn("HEAD diverged", divergent["error"])
        self.assertEqual(checked(integration, self.env, "git", "rev-parse", "HEAD"), unexpected)
        self.assertEqual(self.read_state(package), pending)
        checked(integration, self.env, "git", "reset", "--keep", intent["before"])
        dirty = integration / "local.txt"
        dirty.write_text("keep checkout contents", encoding="utf-8")
        _, refused = self.aidf(*block, "--cancel-intent", expected_code=1)
        self.assertEqual(refused["changes"], ["local.txt"])
        self.assertEqual(self.read_state(package), pending)
        dirty.unlink()

        _, cancelled = self.aidf(*block, "--cancel-intent")
        self.assertEqual(cancelled["cancelled_intent"], intent)
        self.assertEqual(cancelled["uncommitted_paths"], ["local.txt"])
        state = self.read_state(package)
        self.assertIsNone(state["integration"]["intent"])
        self.assertEqual(state["tasks"]["F"]["phase"], "blocked")
        self.assertEqual(state["tasks"]["F"]["evidence"], pending["tasks"]["F"]["evidence"])
        self.assertEqual(state["tasks"]["F"]["attempt_history"][0]["worker_commit"], worker)
        history = [event for event in state["history"] if event["event"] == "integration-intent-cancelled"]
        self.assertEqual([event["intent"] for event in history], [intent])
        self.assertEqual(local.read_text(encoding="utf-8"), "preserve private work")
        self.assertEqual(checked(integration, self.env, "git", "rev-parse",
                                 f"refs/aidf/merge-candidates/{intent['candidate_commit']}"), intent["candidate_commit"])

        self.aidf("task", execution_id, "F", "unblock", "--attempt", "1")
        del self.env["BUILD_EXIT"]
        independent = self.reserve(execution_id, "B")
        self.bind_worker(execution_id, independent, "B-worker")
        self.worker_commit(independent, "src/b.txt")
        self.aidf("run-validation", execution_id, "B", "--attempt", "1")
        self.aidf("task", execution_id, "B", "submit", "--attempt", "1")
        _, integrated = self.aidf("task", execution_id, "B", "integrate", "--attempt", "1")

        replacement = self.reserve(execution_id, "F")
        self.assertEqual((replacement["attempt"], replacement["base_commit"]), (2, integrated["commit"]))
        self.bind_worker(execution_id, replacement, "F-replacement")
        self.worker_commit(replacement, "src/contract.txt")
        self.aidf("run-validation", execution_id, "F", "--attempt", "2")
        self.aidf("task", execution_id, "F", "submit", "--attempt", "2")
        self.aidf("task", execution_id, "F", "integrate", "--attempt", "2")
        self.approve_candidate(package)
        self.aidf("package", execution_id, "await-acceptance")
        self.aidf("package", execution_id, "accept", "--ref", "fixture")
        _, closed = self.aidf("closeout", execution_id, "--architecture", "unchanged")
        retained = json.loads((self.project / closed["evidence_ref"]).read_text(encoding="utf-8"))
        self.assertEqual(retained["cancelled_merge_intents"], history)

    def test_submit_rejects_protected_history_and_stale_attempt(self):
        execution_id, package = self.start_parallel()
        first = self.reserve(execution_id, "F")
        self.bind_worker(execution_id, first, "W1")
        self.worker_commit(first, ".ai-framework/changed-policy.txt")
        _, refused = self.aidf("task", execution_id, "F", "submit", "--attempt", "1", expected_code=1)
        self.assertEqual(refused["paths"], [".ai-framework/changed-policy.txt"])
        self.aidf("run-validation", execution_id, "F", "--attempt", "1", expected_code=1)
        self.aidf("task", execution_id, "F", "block", "--attempt", "1", "--reason", "protected policy",
                  "--next-action", "replace writer", "--writer-stopped")
        self.aidf("task", execution_id, "F", "unblock", "--attempt", "1")
        second = self.reserve(execution_id, "F")
        self.assertEqual(second["attempt"], 2)
        state_path = package / "execution/state.json"
        observed = state_path.read_bytes()
        _, refused = self.aidf("task", execution_id, "F", "submit", "--attempt", "1", expected_code=1)
        self.assertIn("stale", refused["error"])
        self.assertEqual(state_path.read_bytes(), observed)
        self.assertTrue((Path(first["cwd"]) / ".ai-framework/changed-policy.txt").exists())

    def test_task_oriented_increment_can_change_unlisted_source_and_move_context(self):
        execution_id, package = self.parallel_increment()
        manifest_path = package / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text())
        observer = next(task for task in manifest["tasks"] if task["id"] == "B")
        observer.update(read_only=True, scope=[])
        self.write_yaml(manifest_path, manifest)
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        first = self.reserve(execution_id, "F")
        self.bind_worker(execution_id, first, "W1")
        root = Path(first["cwd"])
        (root / "app.txt").rename(root / "renamed.txt")
        commit = self.worker_commit(first, "src/contract.txt")
        self.aidf("run-validation", execution_id, "F", "--attempt", "1")
        self.aidf("task", execution_id, "F", "submit", "--attempt", "1")
        self.aidf("task", execution_id, "F", "integrate", "--attempt", "1")
        dependent = self.reserve(execution_id, "A")
        self.assertEqual(dependent["unavailable_project_context"], ["project:app.txt"])
        self.assertTrue((Path(dependent["cwd"]) / "renamed.txt").is_file())
        state = self.read_state(package)
        self.assertEqual(state["plan_revision"], "1")
        self.assertEqual(state["tasks"]["F"]["attempt_history"][0]["worker_commit"], commit)
        self.assertEqual(state["tasks"]["F"]["worker_session"], "W1")
        observation = self.reserve(execution_id, "B")
        self.assertTrue(observation["read_only"])
        self.bind_worker(execution_id, observation, "observer")
        self.worker_commit(observation, "unexpected.txt")
        _, refused = self.aidf("task", execution_id, "B", "submit", "--attempt", "1", expected_code=1)
        self.assertIn("read-only", refused["error"])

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
