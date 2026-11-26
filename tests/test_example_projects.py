"""Check the distributed examples against the installed helper's contracts."""

import json
import shutil

import yaml

from cli_fixture import InstalledCliTestCase, SOURCE_ROOT, commit_repository


class ExampleProjectTests(InstalledCliTestCase):
    def load_example(self, directory, execution_id):
        source = SOURCE_ROOT / "examples" / directory
        for path in (".ai-framework/project.yaml", ".codex", ".agents", "scripts", "docs"):
            item = source / path
            target = self.project / path
            if item.is_dir():
                shutil.copytree(item, target, dirs_exist_ok=True)
            elif item.is_file():
                shutil.copy2(item, target)
        self.aidf("config", "validate")
        config_path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(config_path.read_text())
        for profile in config["validation"]["profiles"].values():
            for step in profile["steps"]:
                step["run"] = ["true"]
        self.write_yaml(config_path, config)
        commit = commit_repository(self.project, self.env, "Configure illustrative project")
        reference = source / "agent-work-example/increments" / execution_id
        destination = self.project / ".agent-work/increments" / execution_id
        shutil.copytree(reference, destination)
        manifest_path = destination / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text())
        manifest["repository"]["base_commit"] = commit
        self.write_yaml(manifest_path, manifest)
        self.aidf("validate", execution_id)
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        schema = json.loads((self.project / ".ai-framework/schemas/execution-state.schema.json").read_text())
        state = json.loads((destination / "execution/state.json").read_text())
        self.assertEqual(set(schema["required"]) - state.keys(), set())
        for task in state["tasks"].values():
            self.assertEqual(set(schema["$defs"]["task"]["required"]) - task.keys(), set())

    def test_dotnet_local_project_resolves_worker_and_integration_profiles(self):
        execution_id = "INC-007"
        self.load_example("dotnet-service", execution_id)
        _, first = self.aidf("task", execution_id, "T01", "start")
        self.assertEqual(first["spawn"]["agent_type"], "worker-strong")
        self.assertEqual(first["worker_validation_steps"], ["build", "unit-tests"])
        _, second = self.aidf("info", execution_id, "T02")
        self.assertEqual(second["worker"], "worker-weak")
        self.assertEqual(second["waiting_for"], ["T01"])
        _, result = self.aidf("run-validation", execution_id, "T01", "--owner", "worker")
        self.assertEqual([step["step"] for step in result["steps"]], ["build", "unit-tests"])
        _, integration = self.aidf("run-validation", "--profile", "integration")
        self.assertEqual(integration["steps"][0]["step"], "integration-tests")

    def test_unity_external_project_resolves_custom_worker_reviewer_and_skills(self):
        execution_id = "INC-014"
        self.load_example("unity-game", execution_id)
        _, brief = self.aidf("task", execution_id, "T03", "start")
        self.assertEqual(brief["spawn"]["agent_type"], "asset-generator")
        self.assertEqual(brief["skill"], "generate-game-assets")
        self.assertEqual(brief["worker_validation_steps"], ["asset-import"])
        _, validation = self.aidf("run-validation", execution_id, "T03", "--owner", "worker")
        self.assertEqual(validation["profile"], "visual-assets")
        self.assertEqual(validation["steps"][0]["step"], "asset-import")
        self.write_artifact(brief["result_ref"], "# Fixture asset result\n")
        self.aidf("session", execution_id, "--task", "T03", "--role", "worker", "--id", "fixture-worker")
        self.aidf("task", execution_id, "T03", "submit")
        _, review = self.aidf("task", execution_id, "T03", "review-start")
        self.assertEqual(review["spawn"]["agent_type"], "asset-reviewer")
        self.assertEqual(review["skill"], "review-game-assets")
        self.assertTrue((self.project / review["required_context"][0]).is_file())
