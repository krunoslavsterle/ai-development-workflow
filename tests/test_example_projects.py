"""Drive the distributed examples through their installed CLI and report wrappers."""

import json
import os
import shutil
from pathlib import Path

import yaml

from cli_fixture import InstalledCliTestCase, SOURCE_ROOT, commit_repository
from test_cli_next import IncrementFixture


DOTNET = """#!/usr/bin/env python3
import sys
from pathlib import Path
args = sys.argv[1:]
if "--results-directory" in args:
    root = Path(args[args.index("--results-directory") + 1])
    root.joinpath("integration.trx").write_text(
        "<TestRun><ResultSummary><Counters total='1' executed='1' passed='1'/>"
        "</ResultSummary></TestRun>"
    )
elif args[0] == "test":
    root = Path("TestResults/unit")
    root.mkdir(parents=True)
    root.joinpath("unit.xml").write_text("<testsuite><testcase name='unit'/></testsuite>")
"""


UNITY = """#!/usr/bin/env python3
import sys
from pathlib import Path
args = sys.argv[1:]
assert Path(args[args.index("-projectPath") + 1]) == Path.cwd()
if "-testResults" in args:
    report = Path(args[args.index("-testResults") + 1])
    report.write_text("<test-run result='Passed' passed='1' failed='0' skipped='0' inconclusive='0'/>")
"""


class ExampleProjectTests(IncrementFixture, InstalledCliTestCase):
    def load_example(self, directory, execution_id):
        source = SOURCE_ROOT / "examples" / directory
        for path in (".ai-framework/project.yaml", ".codex", ".agents", "scripts", "docs", ".gitignore"):
            item = source / path
            target = self.project / path
            if item.is_dir():
                shutil.copytree(item, target, dirs_exist_ok=True)
            elif item.is_file():
                shutil.copy2(item, target)
        binary_dir = self.project.parent / "fixture-bin"
        binary_dir.mkdir()
        for name, contents in (("dotnet", DOTNET), ("unity-editor", UNITY)):
            target = binary_dir / name
            target.write_text(contents, encoding="utf-8")
            target.chmod(0o755)
        self.env["PATH"] = f"{binary_dir}{os.pathsep}{self.env['PATH']}"
        self.env["UNITY_PATH"] = str(binary_dir / "unity-editor")

        self.aidf("config", "validate")
        commit = commit_repository(self.project, self.env, "Configure illustrative project")
        reference = source / "agent-work-example/increments" / execution_id
        destination = self.project / ".agent-work/increments" / execution_id
        shutil.copytree(reference, destination)
        manifest_path = destination / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text())
        self.assertEqual(manifest["framework_version"], (self.project / ".ai-framework/VERSION").read_text().strip())
        manifest["repository"]["base_commit"] = commit
        self.write_yaml(manifest_path, manifest)
        self.aidf("validate", execution_id)
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        schema = json.loads((self.project / ".ai-framework/schemas/execution-state.schema.json").read_text())
        state = self.read_state(destination)
        self.assertEqual(set(schema["required"]) - state.keys(), set())
        for task in state["tasks"].values():
            self.assertEqual(set(schema["$defs"]["task"]["required"]) - task.keys(), set())
        return destination, commit

    def integrate_with_checks(self, execution_id, brief, path):
        self.bind_worker(execution_id, brief, f"W-{brief['task']}")
        self.worker_commit(brief, path)
        attempt = str(brief["attempt"])
        _, checked = self.aidf("run-validation", execution_id, brief["task"], "--attempt", attempt)
        self.aidf("task", execution_id, brief["task"], "submit", "--attempt", attempt)
        _, merged = self.aidf("task", execution_id, brief["task"], "integrate", "--attempt", attempt)
        return merged["commit"], checked

    def validate_and_approve(self, execution_id, commit, reviewer):
        _, validation = self.aidf("run-validation", execution_id, "--integration", "--candidate", commit)
        _, brief = self.aidf("integration", execution_id, "start")
        self.assertEqual(brief["target_commit"], commit)
        self.assertEqual(brief["spawn"]["agent_type"], reviewer)
        _, registered = self.aidf("session", execution_id, "--role", "integration-reviewer", "--id", "IR",
                                  "--review-id", brief["review_id"], "--model", brief["spawn"]["model"],
                                  "--reasoning", brief["spawn"]["reasoning_effort"])
        artifact = {**registered["review_metadata"], "verdict": "APPROVED", "findings": [], "resolutions": {}}
        front = yaml.safe_dump(artifact, sort_keys=False)
        Path(brief["artifact"]).write_text(f"---\n{front}---\n# Example review\n", encoding="utf-8")
        _, approved = self.aidf("integration", execution_id, "pass")
        self.assertEqual(approved["verdict"], "APPROVED")
        return validation, brief

    def cleanup_example_reports(self, execution_id, package, directory):
        state = self.read_state(package)
        checkouts = [state["integration"]["worktree"]]
        checkouts.extend(attempt["worktree"] for task in state["tasks"].values() for attempt in task["attempt_history"])
        outputs = [Path(checkout) / directory for checkout in checkouts if (Path(checkout) / directory).is_dir()]
        self.assertTrue(outputs)
        _, refusal = self.aidf("cleanup", execution_id, expected_code=1)
        self.assertIn("worktree contains local changes or files", refusal["error"])
        for output in outputs:
            self.assertTrue(output.is_dir())
            shutil.rmtree(output)
        self.aidf("cleanup", execution_id)

    def test_dotnet_local_project_resolves_worker_and_integration_profiles(self):
        execution_id = "INC-007"
        package, base = self.load_example("dotnet-service", execution_id)
        first = self.reserve(execution_id, "T01")
        self.assertEqual(first["spawn"]["agent_type"], "worker-strong")
        self.assertEqual(first["checks"], ["build", "unit-tests"])
        _, second = self.aidf("info", execution_id, "T02")
        self.assertEqual(second["worker"], "worker-weak")
        self.assertEqual(second["waiting_for"], ["T01"])
        renderer, check = self.integrate_with_checks(execution_id, first, "src/Billing/Renderer.cs")
        self.assertEqual([step["step"] for step in check["steps"]], ["build", "unit-tests"])
        self.assertEqual(check["steps"][1]["tests_total"], 1)

        second = self.reserve(execution_id, "T02")
        self.assertEqual(second["base_commit"], renderer)
        candidate, _ = self.integrate_with_checks(execution_id, second, "src/Billing.Api/Endpoints.cs")
        final, _ = self.validate_and_approve(execution_id, candidate, "reviewer")
        self.assertEqual(final["steps"][0]["step"], "integration-tests")
        self.assertEqual(final["steps"][0]["tests_total"], 1)
        self.aidf("closeout", execution_id, "--architecture", "unchanged")
        self.cleanup_example_reports(execution_id, package, "TestResults")

        source = SOURCE_ROOT / "examples/dotnet-service/agent-work-example/standalone"
        package = next(source.iterdir())
        dest = self.project / ".agent-work/standalone" / package.name
        shutil.copytree(package, dest)
        task = dest / "task.md"
        task.write_text(task.read_text().replace("89abcdef0123456789abcdef0123456789abcdef", base), encoding="utf-8")
        self.aidf("validate", "S-20260115-3f9a")
        self.aidf("prepare", "S-20260115-3f9a")

    def test_unity_external_project_resolves_custom_worker_reviewer_and_skills(self):
        execution_id = "INC-014"
        package, _ = self.load_example("unity-game", execution_id)
        asset = self.reserve(execution_id, "T03")
        gameplay = self.reserve(execution_id, "T01")
        self.assertNotEqual(asset["worktree"], gameplay["worktree"])
        self.assertEqual(asset["spawn"]["agent_type"], "asset-generator")
        skill = next(item["path"] for item in asset["skills"] if "generate-game-assets" in item["path"])
        self.assertTrue(Path(skill).is_relative_to(asset["worktree"]))
        self.assertTrue(Path(skill).is_file())
        self.assertEqual(asset["checks"], ["asset-import"])
        _, check = self.integrate_with_checks(execution_id, asset, "Assets/Art/UI/Upgrades/Tower.png.meta")
        self.assertEqual(check["profile"], "visual-assets")
        self.integrate_with_checks(execution_id, gameplay, "Assets/Scripts/Upgrades/UpgradeService.cs")
        persistence = self.reserve(execution_id, "T02")
        candidate, _ = self.integrate_with_checks(execution_id, persistence, "Assets/Scripts/Save/SaveService.cs")
        final, brief = self.validate_and_approve(execution_id, candidate, "asset-reviewer")
        self.assertEqual([entry["step"] for entry in final["steps"]], ["editmode-tests", "player-build"])
        self.assertEqual(final["steps"][0]["tests_total"], 1)
        self.assertTrue(any("review-game-assets/SKILL.md" in path and Path(path).is_file() for path in brief["focus"]))
        self.aidf("package", execution_id, "await-acceptance")
        self.aidf("package", execution_id, "accept", "--ref", "fixture-art-and-gameplay",
                  "--manual-check", "Play the changed level in the editor and confirm visuals and input feel.",
                  "--manual-check", "Art direction check of generated assets.")
        self.aidf("closeout", execution_id, "--architecture", "unchanged")
        self.cleanup_example_reports(execution_id, package, "Logs")
