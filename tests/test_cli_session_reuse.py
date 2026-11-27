"""Reuse uses the effective assignment and recorded runtime details."""

import yaml

from cli_fixture import InstalledCliTestCase


class SessionReuseTests(InstalledCliTestCase):
    def configure_model(self, name):
        path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        config["models"]["profiles"]["worker-strong"] = {"model": name, "reasoning": ["high"]}
        self.write_yaml(path, config)

    def prepare_workers(self):
        execution_id, package = self.increment()
        path = package / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
        for task in manifest["tasks"]:
            task.update(depends_on=[], worker="worker-strong", reasoning="medium")
        self.write_yaml(path, manifest)
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        self.aidf("task", execution_id, "T01", "start")
        return execution_id

    def test_next_and_start_reuse_only_a_confirmed_effective_assignment(self):
        self.configure_model("fixture-a")
        execution_id = self.prepare_workers()
        self.aidf("session", execution_id, "--task", "T01", "--role", "worker", "--id", "W")
        _, listing = self.aidf("next", execution_id, "--all")
        self.assertNotIn("reuse_session", listing["next"][-1])
        self.aidf("session", execution_id, "--task", "T01", "--role", "worker", "--id", "W",
                  "--model", "fixture-a", "--reasoning", "high")
        self.aidf("session", execution_id, "--task", "T01", "--role", "worker", "--id", "W")
        _, listing = self.aidf("next", execution_id, "--all")
        self.assertEqual(listing["next"][-1]["reuse_session"], "W")
        self.configure_model("fixture-b")
        _, listing = self.aidf("next", execution_id, "--all")
        self.assertNotIn("reuse_session", listing["next"][-1])
        _, brief = self.aidf("task", execution_id, "T02", "start")
        self.assertEqual(brief["spawn"]["model"], "fixture-b")
        self.assertEqual(brief["spawn"]["reasoning_effort"], "high")

    def test_replacement_worker_gets_full_fix_brief_and_checkpoint(self):
        execution_id = self.prepare_workers()
        self.aidf("session", execution_id, "--task", "T01", "--role", "worker", "--id", "W",
                  "--reasoning", "medium", "--model", "gpt-6.2-sol")
        _, info = self.aidf("info", execution_id, "T01")
        self.write_artifact(info["result_ref"], "# Worker result\n")
        self.aidf("task", execution_id, "T01", "submit")
        _, review = self.aidf("task", execution_id, "T01", "review-start", "--session", "R")
        self.write_review(review, verdict="FAIL", blocking_finding_ids=["R01-F01"])
        self.aidf("task", execution_id, "T01", "review-fail")

        _, fix = self.aidf("task", execution_id, "T01", "fix-start")
        self.assertEqual(fix["reuse_session"], "W")
        self.assertNotIn("specification", fix)
        self.assertEqual(fix["fix_attempt"], "1/2")

        self.aidf("session", execution_id, "--close", "W")
        _, resume = self.aidf("resume", execution_id)
        self.assertNotIn("W", resume["recorded_sessions"].values())
        self.assertEqual(resume["recorded_reviewers"]["T01"], "R")
        _, handover = self.aidf("checkpoint", execution_id, "T01")
        self.assertEqual(handover["worker_validation_steps"], ["build", "test"])
        self.assertEqual(handover["review_ref"], review["review_ref"])
        self.assertEqual(handover["findings"], ["R01-F01"])
        checkpoint = yaml.safe_load((self.project / handover["checkpoint_ref"]).read_text(encoding="utf-8"))
        self.assertTrue((self.project / checkpoint["specification"]).is_file())
        self.assertEqual(checkpoint["attempts"]["fix"], 1)

        self.aidf("task", execution_id, "T01", "escalate", "--worker", "worker-strong",
                  "--reasoning", "high", expected_code=1)
        self.aidf("task", execution_id, "T01", "escalate", "--worker", "worker-weak",
                  "--reasoning", "high", "--reason", "Capability gap", expected_code=1)
        _, escalation = self.aidf("task", execution_id, "T01", "escalate", "--reason", "Capability gap",
                                  "--worker", "worker-strong", "--reasoning", "high")
        self.assertEqual(escalation["fix_attempts_used"], "1/2")
        self.assertEqual(escalation["specification"], handover["specification"])
        _, fix = self.aidf("task", execution_id, "T01", "fix-start")
        self.assertEqual(fix["fix_attempt"], "2/2")
        self.assertEqual(fix["spawn"]["reasoning_effort"], "high")
        self.assertEqual(fix["required_context"], handover["required_context"])
        self.assertEqual(fix["result_ref"], info["result_ref"])
        self.write_artifact("app.txt", "fixed implementation\n")
        self.aidf("session", execution_id, "--task", "T01", "--role", "worker", "--id", "fixture-worker")
        self.aidf("task", execution_id, "T01", "submit")
        _, delta = self.aidf("task", execution_id, "T01", "review-start")
        self.assertEqual(delta["review_type"], "delta")
        self.assertEqual(delta["reuse_session"], "R")
        self.aidf("session", execution_id, "--close", "R")
        self.aidf("task", execution_id, "T01", "resubmit")
        _, replacement = self.aidf("task", execution_id, "T01", "review-start")
        self.assertIn("spawn", replacement)
        self.assertEqual(replacement["review_type"], "delta")
        self.assertEqual(replacement["previous_review_ref"], review["review_ref"])
        self.aidf("session", execution_id, "--task", "T01", "--role", "reviewer", "--id", "R2")
        self.write_review(replacement)
        self.aidf("task", execution_id, "T01", "review-pass")

    def test_reasoning_mismatch_prevents_reuse_even_with_matching_model(self):
        self.configure_model("fixture-a")
        execution_id = self.prepare_workers()
        self.aidf("session", execution_id, "--task", "T01", "--role", "worker", "--id", "W",
                  "--model", "fixture-a", "--reasoning", "medium")
        _, listing = self.aidf("next", execution_id, "--all")
        self.assertNotIn("reuse_session", listing["next"][-1])
        _, brief = self.aidf("task", execution_id, "T02", "start")
        self.assertEqual(brief["spawn"]["reasoning_effort"], "high")

    def test_project_agent_model_override_conflict_is_reported(self):
        self.configure_model("fixture-a")
        # Simulate a project editing its own agent configuration.
        path = self.project / ".codex/agents/worker-strong.toml"
        path.write_text(path.read_text(encoding="utf-8") + '\nmodel = "fixture-locked"\n', encoding="utf-8")
        _, result = self.aidf("model", "worker-strong", expected_code=1)
        self.assertIn("locks model to 'fixture-locked'", result["error"])
