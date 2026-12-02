"""The installed CLI preserves the planner's task-specific handoff inputs."""

import json
from hashlib import sha256

import yaml

from cli_fixture import InstalledCliTestCase, checked, commit_repository


class ContextHandoffTests(InstalledCliTestCase):
    def test_new_increment_is_optional_notes_without_package(self):
        _, created = self.aidf('init', 'increment', 'I-TOOLS', '--title', 'Example')
        self.assertNotIn('package', created)
        self.aidf('note', 'I-TOOLS', 'Implemented A; B is next')
        self.aidf('init', 'increment', 'I-TOOLS')
        _, data = self.aidf('notes', 'I-TOOLS')
        self.assertEqual([x['text'] for x in data['entries']], ['Example', 'Implemented A; B is next'])
        self.assertFalse((self.project / '.agent-work/increments/I-TOOLS').exists())

    def test_legacy_increment_inherits_project_routing(self):
        config_path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(config_path.read_text())
        config["models"].update(default_worker="worker-weak", default_reasoning="low")
        config["workflow"].update(max_fix_attempts=1, default_review_policy="strict")
        self.write_yaml(config_path, config)
        _, created = self.aidf("init", "increment", "INC-DEFAULTS", "--legacy-package")
        manifest = yaml.safe_load((self.project / created["package"] / "manifest.yaml").read_text())
        self.assertEqual(manifest["workstreams"]["core"], {"worker": "worker-weak"})
        self.assertEqual(manifest["defaults"]["max_fix_attempts"], 1)
        self.assertEqual(manifest["defaults"]["review_policy"], "strict")

    def test_installed_templates_and_contract_references(self):
        _, created = self.aidf("init", "increment", "INC-TEMPLATE", "--legacy-package", "--title", "Fixture", "--small")
        template = self.project / created["task_template"]
        self.assertEqual(template.name, "task-implementation-plan.md")
        self.assertTrue(template.is_file())
        alias = template.with_name("local-task-specification.md")
        self.assertIn(template.name, alias.read_text(encoding="utf-8"))
        self.assertEqual(created["created"], ["implementation-plan.md", "context.md", "manifest.yaml"])
        package = self.project / created["package"]
        for path in created["created"]:
            self.assertTrue((package / path).is_file())
        planner_skill = self.project / ".agents/skills/plan-increment"
        for procedure, link in (
            ("SKILL.md", "../../../.ai-framework/docs/PLANNING.md"),
            ("references/draft-plan.md", "../../../../.ai-framework/docs/PLANNING.md"),
        ):
            path = planner_skill / procedure
            self.assertIn(link, path.read_text(encoding="utf-8"))
            self.assertTrue((path.parent / link).is_file())

    def parallel_handoff_plan(self):
        self.write_artifact("app.txt", "The existing consumer accepts the status key and ready value.\n")
        self.base_commit = commit_repository(self.project, self.env, "Record the existing consumer contract")
        execution_id, package = self.parallel_increment()
        contract = package / "output-format.md"
        contract.write_text(
            "# F's planned output format\n\n"
            "F records the format in src/contract.txt: one key=value line ending in a newline.\n",
            encoding="utf-8",
        )
        spec = package / "tasks/A.md"
        spec.write_text(
            "# A — Write the first result\n\n"
            "Read F's integrated src/contract.txt to confirm the format. "
            "Read app.txt for the existing consumer's accepted status. "
            "Write status=ready followed by a newline to src/a.txt. "
            "C consumes that exact line. The worker checks it with the test step.\n",
            encoding="utf-8",
        )
        private = package / "execution/results/B/1.md"
        private.parent.mkdir(parents=True)
        private.write_text("B's private result.\n", encoding="utf-8")
        manifest_path = package / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
        task_a = next(task for task in manifest["tasks"] if task["id"] == "A")
        task_a.update(required_context=[contract.name, "project:app.txt"], checks=["test"])
        manifest["source"].update(plan_revision="2", approval_ref="Fixture approver: INC-PAR revision 2")
        self.write_yaml(manifest_path, manifest)
        return execution_id, package, contract, spec, private

    def test_prepared_brief_selects_a_spec_f_contract_and_assigned_check(self):
        execution_id, package, contract, spec, private = self.parallel_handoff_plan()
        self.aidf("validate", execution_id)
        self.aidf("prepare", execution_id)
        _, brief = self.aidf("info", execution_id, "A")
        self.assertEqual((brief["execution_id"], brief["plan_revision"], brief["task"]),
                         (execution_id, "2", "A"))
        self.assertEqual(brief["depends_on"], ["F"])
        self.assertEqual(brief["scope"], ["src/a.txt"])
        self.assertEqual(self.project / brief["specification"], spec)
        self.assertEqual([self.project / ref for ref in brief["required_context"]],
                         [contract, self.project / "app.txt"])
        self.assertEqual(brief["optional_context"], [])
        self.assertNotIn(private.relative_to(self.project).as_posix(), json.dumps(brief))
        self.assertNotIn("B's private result", json.dumps(brief))
        skill = ".agents/skills/implement-task/SKILL.md"
        self.assertEqual(brief["skills"], [{"path": skill, "reason": "Read the task procedure"}])
        identities = {contract.name: f"sha256:{sha256(contract.read_bytes()).hexdigest()}"}
        for path in ("app.txt", skill):
            oid = checked(self.project, self.env, "git", "rev-parse", f"{self.base_commit}:{path}")
            identities[f"project:{path}"] = f"git-blob:{oid}"
        self.assertEqual(brief["context_identities"], identities)
        self.assertEqual(brief["validation_profile"], "default")
        self.assertEqual(brief["checks"], ["test"])
        self.assertEqual(brief["worker_validation_steps"], ["test"])

        state = json.loads((package / "execution/state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["plan_revision"], brief["plan_revision"])
        self.assertEqual(state["tasks"]["A"]["spec_sha256"], sha256(spec.read_bytes()).hexdigest())

    def test_missing_required_context_stops_preparation_and_dispatch(self):
        execution_id, package, contract, _, _ = self.parallel_handoff_plan()
        state_path = package / "execution/state.json"
        content = contract.read_bytes()
        contract.unlink()
        _, invalid = self.aidf("validate", execution_id, expected_code=1)
        self.assertTrue(any("tasks.A.required_context" in issue and contract.name in issue
                            for issue in invalid["errors"]), invalid)
        self.aidf("prepare", execution_id, expected_code=1)
        self.assertFalse(state_path.exists())

        contract.write_bytes(content)
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        prepared_state = state_path.read_bytes()
        contract.unlink()
        _, refused = self.aidf("task", execution_id, "A", "start", expected_code=1)
        self.assertTrue(any("tasks.A.required_context" in issue and contract.name in issue
                            for issue in refused["issues"]), refused)
        self.assertEqual(state_path.read_bytes(), prepared_state)

    def test_standalone_pinned_project_contract_cannot_change_during_implementation(self):
        execution, package = self.standalone()
        spec = package / "task.md"
        _, front, body = spec.read_text().split("---\n", 2)
        metadata = yaml.safe_load(front)
        metadata.update(required_context=["project:app.txt"], pinned_context=["project:app.txt"])
        spec.write_text(f"---\n{yaml.safe_dump(metadata, sort_keys=False)}---\n{body}")
        self.aidf("prepare", execution)
        self.aidf("package", execution, "start")
        _, worker = self.aidf("task", execution, "start")
        self.write_artifact(worker["result_ref"], "# Fixture result\n")
        self.aidf("session", execution, "--role", "worker", "--id", "fixture-worker")
        (self.project / "app.txt").write_text("Modified binding contract\n")
        _, refusal = self.aidf("task", execution, "submit", expected_code=1)
        self.assertIn("contract differs", refusal["error"])

    def test_standalone_worker_and_reviewer_receive_selected_context(self):
        execution_id, package = self.standalone()
        spec = package / "task.md"
        _, front, body = spec.read_text(encoding="utf-8").split("---\n", 2)
        metadata = yaml.safe_load(front)
        metadata.update(required_context=["contract.md"], optional_context=["diagnostics.md"], scope=["src/"])
        spec.write_text(f"---\n{yaml.safe_dump(metadata, sort_keys=False)}---\n{body}", encoding="utf-8")
        contract = package / "contract.md"
        diagnostics = package / "diagnostics.md"
        contract.write_text("Renderer returns invoice bytes.\n", encoding="utf-8")
        diagnostics.write_text("Renderer diagnostics.\n", encoding="utf-8")

        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, worker = self.aidf("task", execution_id, "start")
        self.write_artifact(worker["result_ref"], "# Fixture outcome\n")
        self.aidf("session", execution_id, "--role", "worker", "--id", "fixture-worker")
        (self.project / "app.txt").write_text("Support the invoice render contract\n", encoding="utf-8")
        _, submitted = self.aidf("task", execution_id, "submit")
        self.assertEqual(submitted["outside_suggested_paths"], ["app.txt"])
        _, reviewer = self.aidf("task", execution_id, "review-start", "--session", "R")
        for brief in (worker, reviewer):
            self.assertEqual(self.project / brief["specification"], spec)
            self.assertEqual([self.project / ref for ref in brief["required_context"]], [contract])
            self.assertEqual([self.project / ref for ref in brief["optional_context"]], [diagnostics])
        self.write_review(reviewer)
        self.aidf("task", execution_id, "review-pass")
