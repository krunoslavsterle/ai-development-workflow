"""Validation results must match the package's configured checks."""

import json
import subprocess
import time

import yaml

from cli_fixture import InstalledCliTestCase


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
