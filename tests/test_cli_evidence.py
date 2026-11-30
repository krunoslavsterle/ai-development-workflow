"""Validation results must match the package's configured checks."""

import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

import yaml

from cli_fixture import InstalledCliTestCase
from test_cli_review_artifact import attempt_record, candidate_fixture, git, worktree
from scripts.aidf_lib import review, validation
from scripts.aidf_lib.common import AidfError
from scripts.aidf_lib.state import evidence_gate, load_state, mutate


class ValidationEvidenceTests(InstalledCliTestCase):
    def configure(self, update):
        path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        update(config["validation"])
        self.write_yaml(path, config)

    def validating_task(self):
        execution_id, package = self.standalone()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, brief = self.aidf("task", execution_id, "start")
        self.write_artifact(brief["result_ref"], "# Worker result\n")
        self.aidf("session", execution_id, "--role", "worker", "--id", "fixture-worker")
        self.aidf("task", execution_id, "submit")
        _, review = self.aidf("task", execution_id, "review-start")
        self.aidf("session", execution_id, "--role", "reviewer", "--id", "fixture-reviewer")
        self.write_review(review)
        self.aidf("task", execution_id, "review-pass")
        return execution_id, package

    def test_alternate_profile_cannot_replace_assigned_failure(self):
        def profiles(validation):
            validation["profiles"] = {
                "default": {"steps": [{"name": "test", "run": ["false"]}]},
                "quick": {"steps": [{"name": "test", "run": ["true"]}]},
            }

        self.configure(profiles)
        execution_id, package = self.validating_task()
        _, result = self.aidf("run-validation", execution_id, "--profile", "default", expected_code=1)
        self.assertEqual(result["steps"][0]["exit_code"], 1)
        logs = list((package / "execution/logs").iterdir())
        _, refused = self.aidf("run-validation", execution_id, "--profile", "quick", expected_code=1)
        self.assertIn("assigned validation profile", refused["error"])
        self.assertEqual(list((package / "execution/logs").iterdir()), logs)
        self.aidf("task", execution_id, "complete", expected_code=1)
        self.aidf("run-validation", "--profile", "quick")

    def test_later_failure_for_same_snapshot_cancels_pass(self):
        def profile(validation):
            validation["profiles"]["default"]["steps"] = [
                {"name": "test", "run": ["bash", "-c", "test ! -e .agent-work/fail"]}
            ]

        self.configure(profile)
        execution_id, _ = self.validating_task()
        _, passed = self.aidf("run-validation", execution_id)
        self.write_artifact(".agent-work/fail", "")
        _, failed = self.aidf("run-validation", execution_id, expected_code=1)
        self.assertEqual(passed["snapshot_ref"], failed["snapshot_ref"])
        self.assertEqual(failed["steps"][0]["exit_code"], 1)
        self.aidf("task", execution_id, "complete", expected_code=1)

    def test_integration_evidence_uses_configured_timeout_and_is_retained(self):
        def profile(validation):
            validation["integration_profile"] = "integration"
            validation["profiles"]["integration"] = {
                "steps": [{"name": "test", "run": ["true"], "timeout_seconds": 20}]
            }

        self.configure(profile)
        execution_id, _ = self.validating_task()
        self.aidf("run-validation", execution_id, "--profile", "default")
        self.aidf("task", execution_id, "complete")
        self.aidf("run-validation", execution_id, "--integration", "--timeout", "10")
        self.aidf("package", execution_id, "await-acceptance", expected_code=1)
        self.aidf("run-validation", execution_id, "--integration", "--timeout", "20")
        self.aidf("package", execution_id, "await-acceptance")
        self.aidf("package", execution_id, "accept", "--ref", "fixture-user")
        _, closeout = self.aidf("closeout", execution_id, "--architecture", "unchanged")
        self.aidf("cleanup", execution_id)
        evidence = json.loads((self.project / closeout["evidence_ref"]).read_text(encoding="utf-8"))
        integration = evidence["integration"]["evidence"]
        self.assertEqual(integration[-1]["profile"], "integration")
        self.assertNotEqual(integration[0]["step_sha256"], integration[-1]["step_sha256"])
        for entry in evidence["tasks"][execution_id]["evidence"]:
            self.assertEqual(entry["profile"], "default")
            self.assertRegex(entry["step_sha256"], r"^[0-9a-f]{64}$")

    def test_validation_changing_worktree_does_not_record_evidence(self):
        def profile(validation):
            validation["profiles"]["default"]["steps"] = [
                {"name": "test", "run": ["bash", "-c", "echo changed > app.txt"]}
            ]

        self.configure(profile)
        execution_id, package = self.validating_task()
        _, result = self.aidf("run-validation", execution_id, expected_code=1)
        self.assertIn("changed the working tree", result["warning"])
        self.assertEqual(result["steps"][0]["exit_code"], 0)
        state = json.loads((package / "execution/state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["tasks"][execution_id]["evidence"], [])

    def test_completion_waits_for_pending_rerun(self):
        def profile(validation):
            validation["profiles"]["default"]["steps"] = [{
                "name": "test", "run": "if test -f .agent-work/hold; then touch .agent-work/started; "
                "while test -f .agent-work/hold; do sleep .05; done; exit 1; fi",
            }]
        self.configure(profile)
        execution_id, _ = self.validating_task()
        self.aidf("run-validation", execution_id)
        hold = self.project / ".agent-work/hold"
        hold.touch()
        cli = [".ai-framework/scripts/aidf", "--json"]
        with subprocess.Popen(cli + ["run-validation", execution_id], cwd=self.project,
                              env=self.env, stdout=subprocess.PIPE) as validation:
            try:
                for _ in range(100):
                    if hold.with_name("started").exists():
                        break
                    time.sleep(.05)
                self.assertTrue(hold.with_name("started").exists())
                with subprocess.Popen(cli + ["task", execution_id, "complete"], cwd=self.project,
                                      env=self.env, stdout=subprocess.PIPE) as completion:
                    try:
                        with self.assertRaises(subprocess.TimeoutExpired):
                            completion.wait(timeout=.3)
                    finally:
                        hold.unlink(missing_ok=True)
                    output = json.loads(completion.communicate(timeout=10)[0])
                    self.assertIn("latest: failed", str(output["unmet"]))
            finally:
                hold.unlink(missing_ok=True)
            self.assertEqual(validation.wait(timeout=10), 1)

    def test_fixed_validation_finding_without_review(self):
        path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(path.read_text())
        config["workflow"].update(require_independent_review=False, default_review_policy="none")
        config["validation"]["profiles"]["default"]["steps"] = [{"name": "check", "run": "test -f fixed.txt"}]
        self.write_yaml(path, config)
        execution_id, _ = self.standalone()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, brief = self.aidf("task", execution_id, "start")
        self.write_artifact(brief["result_ref"], "Initial result")
        self.aidf("task", execution_id, "submit")
        self.aidf("run-validation", execution_id, expected_code=1)
        self.aidf("task", execution_id, "fail", "--cause", "implementation_defect", "--evidence", "check")
        self.aidf("task", execution_id, "fix-start")
        self.write_artifact("fixed.txt", "fixed")
        self.aidf("task", execution_id, "submit")
        self.aidf("run-validation", execution_id)
        self.assertEqual(self.aidf("next", execution_id)[1]["next"]["action"], "complete")
        self.aidf("task", execution_id, "complete")


    def test_bound_validation_records_checkout_report_and_refuses_stale_evidence(self):
        exclude = self.project / git(self, self.project, "rev-parse", "--git-path", "info/exclude")
        exclude.parent.mkdir(exist_ok=True)
        with exclude.open("a", encoding="utf-8") as handle:
            handle.write("\n.agent-work/\n")

        def configure():
            def profiles(config):
                config["integration_profile"] = "integration"
                config["profiles"]["integration"] = {"steps": [{
                    "name": "integration-test", "owner": "orchestrator",
                    "run": [sys.executable, "-c",
                            "import os; from pathlib import Path; "
                            "assert Path.cwd() == Path(os.environ['AIDF_PROJECT_ROOT']); "
                            "assert (Path.cwd() / 'src/c.txt').is_file(); "
                            "p = Path('.agent-work/latest.xml'); "
                            "p.parent.mkdir(exist_ok=True); "
                            "p.write_text('<testsuite><testcase name=\"fixture\"/></testsuite>')"],
                    "report": {"format": "junit", "path": ".agent-work/latest.xml"},
                }]}
            self.configure(profiles)

        ctx, execution_id, pkg, checkout = candidate_fixture(self, configure=configure)
        target = load_state(pkg)["integration"]["commit"]
        common = dict(profile=None, steps=None, owner=None, keep_going=False, timeout=None)
        opened = review.integration_review(ctx, execution_id, "start", {})
        self.assertEqual(opened["target_commit"], target)
        with self.assertRaisesRegex(AidfError, "not the current"):
            validation.run_validation(ctx, execution_id, None, integration=True, candidate=self.base_commit, **common)
        accepted = validation.run_validation(ctx, execution_id, None, integration=True, candidate=target, **common)
        self.assertTrue(accepted["ok"], accepted)
        integrated_step = accepted["steps"][0]
        self.assertEqual((integrated_step["tests_total"], integrated_step["tests_failed"],
                          integrated_step["tests_skipped"]), (1, 0, 0))
        self.assertTrue((pkg / integrated_step["log_ref"]).is_file())
        self.assertFalse((self.project / ".agent-work/latest.xml").exists())

        actual_run = validation.run_step

        def move_after_run(*args, **kwargs):
            result = actual_run(*args, **kwargs)
            git(self, checkout, "commit", "--quiet", "--allow-empty", "-m", "Move target without altering tree")
            return result

        with patch.object(validation, "run_step", side_effect=move_after_run):
            stale = validation.run_validation(ctx, execution_id, None, integration=True, candidate=target,
                                              **{**common, "steps": ["integration-test"]})
        self.assertEqual(stale["status"], "stale")
        self.assertTrue((pkg / stale["steps"][0]["log_ref"]).is_file())
        state = load_state(pkg)
        evidence = state["integration"]["evidence"][-1]
        self.assertEqual((evidence["commit"], evidence["plan_revision"], evidence["status"]),
                         (target, state["plan_revision"], "interrupted"))
        self.assertEqual(evidence["observed_status"], "passed")
        step = ctx.cfg["validation"]["profiles"]["integration"]["steps"][0]
        self.assertTrue(evidence_gate(state["integration"], "integration", [step], evidence["snapshot"],
                                      plan_revision=state["plan_revision"], commit=target))
        with self.assertRaisesRegex(AidfError, "no longer matches"):
            review.integration_review(ctx, execution_id, "start", {})

    def test_worker_validation_is_bound_to_reserved_checkout_and_attempt(self):
        ctx, execution_id, pkg, _ = candidate_fixture(self)
        base = load_state(pkg)["integration"]["commit"]
        checkout, branch = worktree(self, "worker-A", base)
        with mutate(pkg) as state:
            task = state["tasks"]["A"]
            task["attempt_history"].append(attempt_record(state, "A", 2, checkout=checkout, branch=branch,
                                                           base=base, worker=None, phase="running"))
            task.update(phase="running", current_attempt=2)
        common = dict(profile=None, steps=["build"], owner=None, integration=False, keep_going=False, timeout=None)
        with self.assertRaisesRegex(AidfError, "not the current"):
            validation.run_validation(ctx, execution_id, "A", attempt=1, **common)
        actual = validation.run_step

        def inspect_cwd(*args, **kwargs):
            self.assertEqual(kwargs["checkout"], checkout)
            return actual(*args, **kwargs)

        with patch.object(validation, "run_step", side_effect=inspect_cwd):
            result = validation.run_validation(ctx, execution_id, "A", attempt=2, **common)
        self.assertTrue(result["ok"], result)
        task = load_state(pkg)["tasks"]["A"]
        self.assertEqual((task["evidence"][-1]["attempt_id"], task["evidence"][-1]["commit"]), (2, base))
        self.assertEqual(task["attempt_history"][1]["evidence_refs"], [result["steps"][0]["log_ref"]])

    def test_bound_step_cannot_pass_using_stale_or_incomplete_junit_reports(self):
        self.project.joinpath("report.xml").write_text("<testsuite><testcase name='previous'/></testsuite>")
        ctx = validation.make_ctx(self.project)
        step = {"name": "test", "owner": "worker", "timeout_seconds": 1, "run": ["true"],
                "report": {"format": "junit", "path": "report.xml"}}
        log = self.project.parent / "evidence.log"
        stale = validation.run_step(ctx, step, log, {}, None, checkout=self.project)
        self.assertEqual(stale["status"], "failed")
        self.assertIn("fresh report not found", stale["warnings"][0])
        for outcome in ("skipped", "failure"):
            with self.subTest(outcome=outcome):
                report = f"<testsuite><testcase name='fixture'><{outcome}/></testcase></testsuite>"
                run = [sys.executable, "-c", f"from pathlib import Path; Path('report.xml').write_text({report!r})"]
                result = validation.run_step(ctx, {**step, "run": run}, log, {}, None, checkout=self.project)
                self.assertEqual(result["status"], "failed")
                key = "tests_skipped" if outcome == "skipped" else "tests_failed"
                self.assertEqual(result[key], 1)
        timeout = validation.run_step(ctx, {**step, "run": ["sleep", "2"]}, log, {}, 1, checkout=self.project)
        self.assertEqual(timeout["status"], "timeout")


    def test_physical_resource_guard_coordinates_independent_checkouts(self):
        waiting, acquired = Event(), Event()

        def validate_in_second_checkout():
            waiting.set()
            with validation._resource_guard("fixture-editor:local"):
                acquired.set()

        with patch.object(validation.Path, "home", return_value=self.project.parent), ThreadPoolExecutor() as pool:
            with validation._resource_guard("fixture-editor:local"):
                delayed = pool.submit(validate_in_second_checkout)
                self.assertTrue(waiting.wait(2))
                self.assertFalse(acquired.wait(0.1))
                with validation._resource_guard("fixture-editor:other"):
                    self.assertFalse(acquired.is_set())
            delayed.result(timeout=2)
            self.assertTrue(acquired.is_set())
