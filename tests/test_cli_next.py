"""Follow next's routing through the installed CLI."""

import yaml

from cli_fixture import InstalledCliTestCase


class NextTests(InstalledCliTestCase):
    def next(self, execution_id):
        return self.aidf("next", execution_id)[1]

    def drive_task(self, execution_id, expected_task, *, remaining=None):
        entry = self.next(execution_id)["next"]
        self.assertEqual((entry["action"], entry["task"]), ("start", expected_task))
        _, brief = self.aidf("task", execution_id, entry["task"], entry["action"])
        self.write_artifact(brief["result_ref"], "# Fixture implementation\n")
        self.aidf("session", execution_id, "--task", expected_task, "--role", "worker", "--id", "fixture-worker")
        self.aidf("task", execution_id, expected_task, "submit")
        self.aidf("run-validation", execution_id, expected_task, "--owner", "worker")
        entry = self.next(execution_id)["next"]
        self.assertEqual(entry["action"], "review-start")
        _, review = self.aidf("task", execution_id, entry["task"], entry["action"], "--session", "R")
        self.write_review(review)
        self.aidf("task", execution_id, expected_task, "review-pass")
        entry = self.next(execution_id)["next"]
        if remaining:
            self.assertEqual(entry["action"], "run-validation")
            self.assertEqual(entry["steps"], [{"name": remaining, "owner": "orchestrator"}])
            self.aidf(entry["action"], execution_id, expected_task, "--step", remaining)
            entry = self.next(execution_id)["next"]
        self.assertEqual(entry["action"], "complete")
        self.aidf("task", execution_id, entry["task"], entry["action"])

    def test_default_standalone_routes_directly_to_complete_then_acceptance(self):
        execution_id, _ = self.standalone()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        self.drive_task(execution_id, execution_id)
        action = self.next(execution_id)["action"]
        self.assertEqual(action, "await-acceptance")
        self.aidf("package", execution_id, action)
        action = self.next(execution_id)["action"]
        self.assertEqual(action, "accept")
        self.aidf("package", execution_id, action, "--ref", "fixture-user")
        action = self.next(execution_id)["action"]
        self.assertEqual(action, "closeout")
        self.aidf(action, execution_id, "--architecture", "unchanged")

    def test_increment_routes_missing_checks_then_sync_without_acceptance(self):
        config_path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["workflow"]["require_manual_acceptance"] = False
        validation = config["validation"]
        validation["profiles"]["default"]["steps"].append(
            {"name": "verify", "owner": "orchestrator", "run": ["true"]}
        )
        validation["profiles"]["integration"] = {
            "steps": [{"name": "combined", "owner": "orchestrator", "run": ["true"]}]
        }
        validation["integration_profile"] = "integration"
        self.write_yaml(config_path, config)
        execution_id, package = self.increment()
        path = package / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
        manifest["integration"] = {"review": {"reviewer": "reviewer"}}
        self.write_yaml(path, manifest)
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        self.drive_task(execution_id, "T01", remaining="verify")
        self.drive_task(execution_id, "T02", remaining="verify")
        step = self.next(execution_id)
        self.assertEqual(step["action"], "integration-validation")
        self.aidf("run-validation", execution_id, "--integration", "--step", step["steps"][0]["name"])
        self.assertEqual(self.next(execution_id)["action"], "integration-review-start")
        _, review = self.aidf("integration", execution_id, "start")
        self.assertEqual(self.next(execution_id)["action"], "integration-review-verdict")
        self.write_review(review)
        self.aidf("session", execution_id, "--role", "integration-reviewer", "--id", "IR")
        self.aidf("integration", execution_id, "pass")
        _, sync = self.aidf("sync", execution_id, "add", "--item", "Update issue")
        self.assertEqual(self.next(execution_id)["action"], "sync")
        self.aidf("sync", execution_id, "done", "--id", sync["item"]["id"], "--ref", "fixture")
        action = self.next(execution_id)["action"]
        self.assertEqual(action, "closeout")
        self.aidf(action, execution_id, "--architecture", "unchanged")

    def test_batch_next_starts_remaining_members_then_reviews_once(self):
        execution_id, package = self.increment()
        path = package / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
        for task in manifest["tasks"]:
            task.update(depends_on=[], review_policy="batch", review_batch="fixture")
        self.write_yaml(path, manifest)
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")

        for task_id in ("T01", "T02"):
            entry = self.next(execution_id)["next"]
            self.assertEqual((entry["action"], entry["task"]), ("start", task_id))
            _, brief = self.aidf("task", execution_id, entry["task"], entry["action"])
            self.write_artifact(brief["result_ref"], "# Fixture implementation\n")
            self.aidf("session", execution_id, "--task", task_id, "--role", "worker", "--id", "fixture-worker")
            self.aidf("task", execution_id, task_id, "submit")
            self.aidf("run-validation", execution_id, task_id, "--owner", "worker")

        entry = self.next(execution_id)["next"]
        self.assertEqual(entry["action"], "batch review-start")
        members = ",".join(entry["tasks"])
        _, review = self.aidf("task", execution_id, members, "review-start", "--session", "R")
        self.assertEqual(self.next(execution_id)["next"]["action"], "review-verdict")
        self.write_review(review["tasks"][0])
        self.aidf("task", execution_id, members, "review-pass")
        for task_id in ("T01", "T02"):
            entry = self.next(execution_id)["next"]
            self.assertEqual((entry["action"], entry["task"]), ("complete", task_id))
            self.aidf("task", execution_id, entry["task"], entry["action"])
        self.assertEqual(self.next(execution_id)["action"], "await-acceptance")

    def test_validate_refuses_direct_and_transitive_batch_dependencies(self):
        execution_id, package = self.increment()
        path = package / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
        for task in manifest["tasks"]:
            task.update(review_policy="batch", review_batch="fixture")
        self.write_yaml(path, manifest)
        _, validation = self.aidf("validate", execution_id, expected_code=1)
        self.assertTrue(any("review batch dependency cycle" in error for error in validation["errors"]))

        manifest["tasks"][1]["depends_on"] = ["T03"]
        manifest["tasks"].append({
            "id": "T03", "workstream": "export", "specification": "tasks/T03.md", "depends_on": ["T01"],
        })
        (package / "tasks/T03.md").write_text("# Fixture intermediary\n", encoding="utf-8")
        self.write_yaml(path, manifest)
        _, validation = self.aidf("validate", execution_id, expected_code=1)
        self.assertTrue(any("review batch dependency cycle" in error for error in validation["errors"]))

    def test_next_reports_missing_worker_and_reviewer_checks_by_owner(self):
        config_path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["workflow"]["reviewer_runs_validation"] = True
        config["validation"]["profiles"]["default"]["steps"].append(
            {"name": "review-check", "owner": "reviewer", "run": ["true"]},
        )
        self.write_yaml(config_path, config)
        execution_id, _ = self.standalone()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, brief = self.aidf("task", execution_id, "start")
        self.write_artifact(brief["result_ref"], "# Fixture implementation\n")
        self.aidf("session", execution_id, "--role", "worker", "--id", "fixture-worker")
        self.aidf("task", execution_id, "submit")
        _, review = self.aidf("task", execution_id, "review-start", "--session", "R")
        self.write_review(review)
        self.aidf("task", execution_id, "review-pass")
        entry = self.next(execution_id)["next"]
        self.assertEqual(entry["action"], "run-validation")
        self.assertEqual(entry["steps"], [
            {"name": "build", "owner": "worker"},
            {"name": "test", "owner": "worker"},
            {"name": "review-check", "owner": "reviewer"},
        ])
        _, error = self.aidf("run-validation", execution_id, "--owner", "orchestrator", expected_code=1)
        self.assertIn("no validation steps selected", error["error"])
