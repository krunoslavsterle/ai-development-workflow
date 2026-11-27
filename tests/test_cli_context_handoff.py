"""Worker and reviewer get the exact context references selected by the planner."""

import yaml

from cli_fixture import InstalledCliTestCase


class ContextHandoffTests(InstalledCliTestCase):
    def test_new_increment_inherits_project_routing(self):
        config_path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(config_path.read_text())
        config["models"].update(default_worker="worker-weak", default_reasoning="low")
        config["workflow"].update(max_fix_attempts=1, default_review_policy="strict")
        self.write_yaml(config_path, config)
        _, created = self.aidf("init", "increment", "INC-DEFAULTS")
        manifest = yaml.safe_load((self.project / created["package"] / "manifest.yaml").read_text())
        self.assertEqual(manifest["workstreams"]["core"], {"worker": "worker-weak", "reasoning": "low"})
        self.assertEqual(manifest["defaults"]["max_fix_attempts"], 1)
        self.assertEqual(manifest["defaults"]["review_policy"], "strict")

    def test_installed_templates_and_contract_references(self):
        _, created = self.aidf("init", "increment", "INC-TEMPLATE", "--title", "Fixture", "--small")
        template = self.project / created["task_template"]
        self.assertTrue(template.is_file())
        alias = template.with_name("local-task-specification.md")
        self.assertIn(template.name, alias.read_text(encoding="utf-8"))

        execution_id, package = self.increment()
        shared = package / "context.md"
        shared.write_text("# Shared contract\n\nRenderer returns invoice bytes.\n", encoding="utf-8")
        optional = package / "diagnostics.md"
        optional.write_text("# Diagnostics\n", encoding="utf-8")
        manifest_path = package / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
        manifest["tasks"][0]["optional_context"] = ["diagnostics.md"]
        self.write_yaml(manifest_path, manifest)
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, worker = self.aidf("task", execution_id, "T01", "start")
        self.write_artifact(worker["result_ref"], "# Fixture outcome\n")
        self.aidf("session", execution_id, "--task", "T01", "--role", "worker", "--id", "fixture-worker")
        self.aidf("task", execution_id, "T01", "submit")
        _, reviewer = self.aidf("task", execution_id, "T01", "review-start", "--session", "R")
        for brief in (worker, reviewer):
            self.assertEqual(brief["required_context"], [shared.relative_to(self.project).as_posix()])
            self.assertEqual(brief["optional_context"], [optional.relative_to(self.project).as_posix()])
            self.assertTrue((self.project / brief["specification"]).is_file())
        self.write_review(reviewer)
        self.aidf("task", execution_id, "T01", "review-pass")
