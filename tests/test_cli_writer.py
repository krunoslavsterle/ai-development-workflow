"""Single-writer ownership across package lifecycle transitions."""

from concurrent.futures import ThreadPoolExecutor
import json

import yaml

from cli_fixture import InstalledCliTestCase, commit_repository, diagnostics, run


class WriterTests(InstalledCliTestCase):
    def prepare_standalone(self):
        execution_id, _ = self.standalone()
        self.aidf("prepare", execution_id)
        return execution_id

    def assert_writer(self, expected):
        _, status = self.aidf("status")
        self.assertEqual(status["writer"], expected)

    def test_repeated_start_cannot_release_running_writer(self):
        first, second = self.prepare_standalone(), self.prepare_standalone()
        self.aidf("package", first, "start")
        self.aidf("package", second, "start", expected_code=1)
        _, refused = self.aidf("package", first, "start", expected_code=1)
        self.assertIn("invalid package transition", refused["error"])
        self.aidf("package", second, "start", expected_code=1)
        self.assert_writer(first)
        self.assertEqual(self.aidf("status", first)[1]["status"], "running")
        self.assertEqual(self.aidf("status", second)[1]["status"], "prepared")

    def test_parallel_start_grants_exactly_one_writer(self):
        packages = self.prepare_standalone(), self.prepare_standalone()

        def start(execution_id):
            return run(self.project, self.env, ".ai-framework/scripts/aidf",
                       "--json", "package", execution_id, "start")

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(start, packages))
        self.assertEqual(sorted(result.returncode for result in results), [0, 1],
                         "\n".join(map(diagnostics, results)))
        for execution_id, result in zip(packages, results):
            payload = json.loads(result.stdout)
            if result.returncode == 0:
                self.assertEqual(payload["status"], "running")
                self.assert_writer(execution_id)
            else:
                self.assertIn("working tree is owned", payload["error"])
                self.assertEqual(self.aidf("status", execution_id)[1]["status"], "prepared")

    def test_pause_resume_and_repeated_resume_preserve_ownership(self):
        first, second = self.prepare_standalone(), self.prepare_standalone()
        self.aidf("package", first, "start")
        self.aidf("package", first, "pause")
        self.assert_writer(None)
        self.aidf("package", second, "start")
        self.aidf("package", first, "resume", expected_code=1)
        self.assert_writer(second)
        self.aidf("package", second, "block", "--reason", "fixture", "--next-action", "resume")
        self.assert_writer(None)
        self.aidf("package", first, "resume")
        self.aidf("package", first, "resume", expected_code=1)
        self.assert_writer(first)
        self.aidf("package", second, "resume", expected_code=1)

    def test_single_writer_can_be_disabled(self):
        config_path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["workflow"]["single_writer"] = False
        self.write_yaml(config_path, config)
        first, second = self.prepare_standalone(), self.prepare_standalone()
        self.aidf("package", first, "start")
        self.aidf("package", second, "start")
        self.assert_writer(None)

    def test_awaiting_acceptance_and_reopen_keep_writer(self):
        first, second = self.prepare_standalone(), self.prepare_standalone()
        self.aidf("package", first, "start")
        _, brief = self.aidf("task", first, "start")
        self.write_artifact("app.txt", "fixture change\n")
        self.write_artifact(brief["result_ref"], "# Worker result\n")
        self.aidf("session", first, "--role", "worker", "--id", "fixture-worker")
        self.aidf("task", first, "submit")
        _, review = self.aidf("task", first, "review-start")
        self.aidf("session", first, "--role", "reviewer", "--id", "fixture-reviewer")
        self.write_review(review)
        self.aidf("task", first, "review-pass")
        self.aidf("run-validation", first)
        self.aidf("task", first, "complete")
        commit_repository(self.project, self.env, "Commit fixture change")

        self.aidf("package", first, "await-acceptance")
        self.assert_writer(first)
        _, refused = self.aidf("package", second, "start", expected_code=1)
        self.assertIn("awaiting_acceptance", refused["error"])
        self.aidf("package", first, "reopen", "--reason", "fixture rework")
        self.assert_writer(first)
        self.aidf("package", second, "start", expected_code=1)

    def test_interrupted_claim_can_be_replaced_when_state_remains_prepared(self):
        first, second = self.prepare_standalone(), self.prepare_standalone()
        # Inject a failure after claiming the tree, before the running state is saved.
        fail_save = """
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(".ai-framework/scripts").resolve()))
from aidf_lib.packages import make_ctx, package_event

with patch("aidf_lib.state.save_state", side_effect=OSError("fixture state write failed")):
    try:
        package_event(make_ctx(Path.cwd()), sys.argv[1], "start")
    except OSError as exc:
        if str(exc) != "fixture state write failed":
            raise
    else:
        raise AssertionError("state save should have failed")
"""
        result = run(self.project, self.env, "python3", "-c", fail_save, first)
        self.assertEqual(result.returncode, 0, diagnostics(result))
        self.assertEqual(self.aidf("status", first)[1]["status"], "prepared")
        self.aidf("package", second, "start")
        self.assert_writer(second)
