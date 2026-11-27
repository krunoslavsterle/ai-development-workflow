"""Execution must follow the prepared plan and its required local context."""

import json

import yaml

from cli_fixture import InstalledCliTestCase


class PreparedPlanTests(InstalledCliTestCase):
    def test_draft_previews_effective_routing_and_final_checks_without_approval(self):
        execution_id, package = self.increment(approved=False)
        config_path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(config_path.read_text())
        config["models"]["profiles"] = {"worker-strong": {"model": "fixture", "reasoning": ["high"]}}
        self.write_yaml(config_path, config)
        path = package / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text())
        manifest["integration"] = {"validation_profile": "default"}
        manifest["tasks"][0].update(worker="worker-strong", reasoning="medium")
        self.write_yaml(path, manifest)
        _, preview = self.aidf("validate", execution_id, "--draft")
        self.assertTrue(any("requested medium, resolves to high" in w for w in preview["warnings"]))
        route = next(item for item in preview["assignments"] if "T01" in item["uses"]
                     and item["agent_type"] == "worker-strong")
        self.assertEqual((route["requested_reasoning"], route["reasoning_effort"]), ("medium", "high"))
        self.assertEqual([s["name"] for s in preview["final_validation"]["steps"]], ["build", "test"])
        self.aidf("validate", execution_id, expected_code=1)
        self.aidf("prepare", execution_id, expected_code=1)
        self.assertFalse((package / "execution/state.json").exists())
        manifest["tasks"][0]["specification"] = "missing.md"
        self.write_yaml(path, manifest)
        self.aidf("validate", execution_id, "--draft", expected_code=1)

    def test_fixed_profiles_resolve_before_dispatch_and_reject_planned_escalation(self):
        execution_id, package = self.increment()
        path = package / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text())
        _, preview = self.aidf("validate", execution_id, "--draft")
        workers = {entry["agent_type"]: (entry["model"], entry["reasoning_effort"])
                   for entry in preview["assignments"] if entry["agent_type"].startswith("worker-")}
        self.assertEqual(workers, {"worker-weak": ("gpt-6.2-sol", "low"),
                                   "worker-strong": ("gpt-6.2-sol", "medium")})
        for task in manifest["tasks"]:
            task["reasoning"] = "high"
        self.write_yaml(path, manifest)
        _, result = self.aidf("prepare", execution_id, expected_code=1)
        self.assertEqual(len([e for e in result["errors"] if "remove the worker reasoning" in e]), 2)

    def test_standalone_worker_change_uses_target_profile_and_audits_escalation(self):
        execution_id, package = self.standalone()
        spec = package / "task.md"
        text = spec.read_text()
        self.assertNotIn("\nreasoning:", text)
        spec.write_text(text.replace("worker: worker-strong", "worker: worker-weak"))
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, first = self.aidf("task", execution_id, "start")
        self.assertEqual(first["spawn"]["reasoning_effort"], "low")
        self.aidf("task", execution_id, "escalate", "--worker", "worker-strong", "--reason", "Complexity")
        _, handover = self.aidf("task", execution_id, "escalate", "--worker", "worker-strong",
                                "--reasoning", "high", "--reason", "Repeated capability failure")
        self.assertEqual(handover["previous"]["reasoning"], "medium")
        self.assertEqual(handover["spawn"]["reasoning_effort"], "high")
        state = json.loads((package / "execution/state.json").read_text())
        self.assertEqual(state["history"][-1]["reason"], "Repeated capability failure")

    def revise(self, manifest_path, *, approval=True):
        manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
        manifest["source"]["plan_revision"] = "2"
        if approval:
            manifest["source"]["approval_ref"] = "Fixture approver: revision 2"
        self.write_yaml(manifest_path, manifest)

    def test_manifest_edit_cannot_bypass_dependency_until_approved_refresh(self):
        execution_id, package = self.increment()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        self.aidf("task", execution_id, "T02", "start", expected_code=1)
        manifest_path = package / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
        manifest["tasks"][1]["depends_on"] = []
        self.write_yaml(manifest_path, manifest)
        _, resume = self.aidf("resume", execution_id, expected_code=1)
        self.assertIn("manifest changed since prepare", resume["issues"])
        self.aidf("next", execution_id, expected_code=1)
        self.aidf("task", execution_id, "T02", "start", expected_code=1)
        self.aidf("prepare", execution_id, "--refresh", expected_code=1)
        self.revise(manifest_path, approval=False)
        self.aidf("prepare", execution_id, "--refresh", expected_code=1)
        self.revise(manifest_path)
        self.aidf("prepare", execution_id, "--refresh")
        self.aidf("task", execution_id, "T02", "start")

    def test_specification_or_required_context_drift_refuses_execution(self):
        execution_id, package = self.increment()
        self.aidf("prepare", execution_id)
        for path in (package / "tasks/T02.md", package / "context.md"):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                try:
                    path.write_bytes(original + b"\nRevised contract.\n")
                    _, resume = self.aidf("resume", execution_id, expected_code=1)
                    self.assertTrue(any("required context or routing changed" in x for x in resume["issues"]))
                    self.aidf("package", execution_id, "start", expected_code=1)
                    self.aidf("prepare", execution_id, "--refresh", expected_code=1)
                finally:
                    path.write_bytes(original)
        self.aidf("resume", execution_id)

    def test_refresh_keeps_unaffected_task_completed(self):
        execution_id, package = self.increment()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, brief = self.aidf("task", execution_id, "T01", "start")
        self.write_artifact("app.txt", "first increment change\n")
        self.write_artifact(brief["result_ref"], "# Worker result\n")
        self.aidf("session", execution_id, "--task", "T01", "--role", "worker", "--id", "fixture-worker")
        self.aidf("task", execution_id, "T01", "submit")
        _, review = self.aidf("task", execution_id, "T01", "review-start")
        self.aidf("session", execution_id, "--task", "T01", "--role", "reviewer", "--id", "fixture-reviewer")
        self.write_review(review)
        self.aidf("task", execution_id, "T01", "review-pass")
        self.aidf("run-validation", execution_id, "T01")
        self.aidf("task", execution_id, "T01", "complete")
        with (package / "tasks/T02.md").open("a", encoding="utf-8") as spec:
            spec.write("\nRevised T02 only.\n")
        self.revise(package / "manifest.yaml")
        self.aidf("prepare", execution_id, "--refresh")
        _, status = self.aidf("status", execution_id)
        self.assertEqual(status["tasks"]["T01"]["phase"], "completed")
        self.aidf("task", execution_id, "T02", "start")

    def test_older_state_can_be_diagnosed_and_refreshed(self):
        execution_id, package = self.increment()
        self.aidf("prepare", execution_id)
        state_path = package / "execution/state.json"
        # Model an older state by removing the contract fields introduced in T03.
        state = json.loads(state_path.read_text(encoding="utf-8"))
        del state["package_contract_sha256"]
        for task in state["tasks"].values():
            del task["plan_contract_sha256"]
        state_path.write_text(json.dumps(state), encoding="utf-8")

        self.assertEqual(self.aidf("status", execution_id)[1]["status"], "prepared")
        _, resume = self.aidf("resume", execution_id, expected_code=1)
        self.assertTrue(any("prepare --refresh" in x for x in resume["issues"]))
        self.revise(package / "manifest.yaml")
        self.aidf("prepare", execution_id, "--refresh")
        self.aidf("package", execution_id, "start")

    def test_overview_revision_reopens_completed_work(self):
        execution_id, package = self.increment()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, brief = self.aidf("task", execution_id, "T01", "start")
        self.aidf("session", execution_id, "--task", "T01", "--role", "worker", "--id", "W")
        self.write_artifact(brief["result_ref"], "Done")
        self.aidf("task", execution_id, "T01", "submit")
        _, review = self.aidf("task", execution_id, "T01", "review-start", "--session", "R")
        self.write_review(review)
        self.aidf("task", execution_id, "T01", "review-pass")
        self.aidf("run-validation", execution_id, "T01")
        self.aidf("task", execution_id, "T01", "complete")
        with (package / "implementation-plan.md").open("a") as overview:
            overview.write("New package requirement.")
        self.revise(package / "manifest.yaml")
        _, result = self.aidf("prepare", execution_id, "--refresh")
        self.assertEqual(result["changes"]["reopened"], ["T01"])
        self.aidf("task", execution_id, "T02", "start", expected_code=1)

    def test_refresh_can_reduce_unused_budget(self):
        execution_id, package = self.increment()
        self.aidf("prepare", execution_id)
        path = package / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text())
        manifest["tasks"][0]["max_fix_attempts"] = 0
        self.write_yaml(path, manifest)
        self.revise(path)
        self.aidf("prepare", execution_id, "--refresh")
        self.assertEqual(self.aidf("status", execution_id)[1]["tasks"]["T01"]["fix"], "0/0")
