"""Single-writer ownership across package lifecycle transitions."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import yaml

from cli_fixture import InstalledCliTestCase, checked, commit_repository, diagnostics, run


from test_cli_next import IncrementFixture


class WriterTests(IncrementFixture, InstalledCliTestCase):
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

    def test_competing_increment_reservations_share_one_project_slot(self):
        execution_id, package = self.start_parallel(max_parallel_agents=1)
        self.submit_and_merge(execution_id, package, self.reserve(execution_id, "F"), "src/contract.txt")

        def start_task(task):
            return run(self.project, self.env, ".ai-framework/scripts/aidf", "--json",
                       "task", execution_id, task, "start")

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(start_task, ("A", "B")))
        self.assertEqual(sorted(result.returncode for result in results), [0, 1],
                         "\n".join(map(diagnostics, results)))
        rejected = json.loads(next(result.stdout for result in results if result.returncode))
        self.assertEqual(rejected["capacity"], 1)
        self.assertIn("slots are occupied", rejected["error"])

    def test_distinct_coordinating_worktrees_share_project_slot_lock(self):
        path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        config["execution"]["max_parallel_agents"] = 1
        self.write_yaml(path, config)
        self.base_commit = commit_repository(self.project, self.env, "Enable one shared slot")
        execution_id, package = self.start_parallel(max_parallel_agents=1)
        self.reserve(execution_id, "F")
        peer = self.project.parent / "peer"
        checked(self.project, self.env, "git", "worktree", "add", "-b", "peer", str(peer))
        peer_package = peer / ".agent-work/increments/INC-PEER"
        peer_package.mkdir(parents=True)
        for name in ("manifest.yaml", "implementation-plan.md", "context.md"):
            (peer_package / name).write_text((package / name).read_text().replace("INC-PAR", "INC-PEER"))
        (peer_package / "tasks").mkdir()
        for task in (package / "tasks").iterdir():
            (peer_package / "tasks" / task.name).write_bytes(task.read_bytes())

        def peer_cli(*args):
            return run(peer, self.env, ".ai-framework/scripts/aidf", "--json", *args)

        for args in (("prepare", "INC-PEER"), ("package", "INC-PEER", "start")):
            result = peer_cli(*args)
            self.assertEqual(result.returncode, 0, diagnostics(result))
        blocked = peer_cli("task", "INC-PEER", "F", "start")
        self.assertEqual(blocked.returncode, 1, diagnostics(blocked))
        self.assertEqual(json.loads(blocked.stdout)["active"], 1)
        self.assertEqual(self.read_state(peer_package)["tasks"]["F"]["phase"], "pending")

    def test_occupied_runtime_preserves_pending_task_and_pause_preserves_dirty_checkout(self):
        execution_id, package = self.start_parallel()
        _, busy = self.aidf("task", execution_id, "F", "start", "--runtime-limit", "2", "--open-sessions", "2",
                            expected_code=1)
        self.assertIn("runtime sessions are occupied", busy["error"])
        self.assertEqual(self.read_state(package)["tasks"]["F"]["phase"], "pending")
        brief = self.reserve(execution_id, "F", "--runtime-limit", "2", "--open-sessions", "1")
        dirty = Path(brief["cwd"]) / "local.txt"
        dirty.write_text("keep me\n", encoding="utf-8")
        self.aidf("package", execution_id, "pause")
        self.aidf("task", execution_id, "F", "start", expected_code=1)
        _, refused = self.aidf("cleanup", execution_id, "--abandon", "--confirm", execution_id, expected_code=1)
        self.assertIn("reconcile active", refused["error"])
        self.aidf("task", execution_id, "F", "block", "--attempt", "1", "--reason", "spawn uncertain",
                  "--next-action", "check runtime")
        self.aidf("task", execution_id, "F", "unblock", "--attempt", "1", expected_code=1)
        self.aidf("task", execution_id, "F", "unblock", "--attempt", "1", "--writer-stopped")
        _, refused = self.aidf("cleanup", execution_id, "--abandon", "--confirm", execution_id, expected_code=1)
        self.assertIn("contains local changes", refused["error"])
        self.assertEqual(dirty.read_text(encoding="utf-8"), "keep me\n")
