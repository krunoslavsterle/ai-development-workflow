"""Reuse uses the effective assignment and recorded runtime details."""

import yaml

from cli_fixture import InstalledCliTestCase
from test_cli_next import IncrementFixture


class SessionReuseTests(IncrementFixture, InstalledCliTestCase):
    def configure_model(self, name):
        path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        config["models"]["profiles"]["worker-strong"] = {"model": name, "reasoning": ["high"]}
        self.write_yaml(path, config)

    def test_session_requires_exact_runtime_cwd_and_effective_assignment(self):
        execution_id, package = self.start_parallel()
        brief = self.reserve(execution_id, "F")
        mismatch = self.bind_worker(execution_id, brief, "W", expected_code=1, cwd=str(self.project))
        self.assertIn("runtime-confirmed absolute --cwd", mismatch["error"])
        mismatch = self.bind_worker(execution_id, brief, "W", expected_code=1, model="wrong-model")
        self.assertIn("differs from the reserved worker profile", mismatch["error"])
        mismatch = self.bind_worker(execution_id, brief, "W", expected_code=1, reasoning="medium")
        self.assertIn("differs from the reserved worker profile", mismatch["error"])
        self.assertEqual(self.read_state(package)["tasks"]["F"]["phase"], "reserved")
        self.bind_worker(execution_id, brief, "W")
        self.bind_worker(execution_id, brief, "W")
        self.assertEqual(self.read_state(package)["tasks"]["F"]["phase"], "running")

    def test_reuse_requires_confirmed_idle_session_and_new_worktree_receipt(self):
        execution_id, package = self.start_parallel(max_parallel_agents=2)
        first = self.reserve(execution_id, "F")
        self.submit_and_merge(execution_id, package, first, "src/contract.txt")
        a = self.reserve(execution_id, "A", "--reuse-session", "W-F", "--runtime-limit", "2", "--open-sessions", "2")
        self.assertEqual(a["reuse_session"], "W-F")
        self.assertNotEqual(a["cwd"], first["cwd"])
        refused = self.bind_worker(execution_id, a, "W-F", expected_code=1, cwd=first["cwd"])
        self.assertIn("runtime-confirmed absolute --cwd", refused["error"])
        refused = self.bind_worker(execution_id, a, "W-other", expected_code=1)
        self.assertIn("differs from the reserved idle session", refused["error"])
        _, refusal = self.aidf("task", execution_id, "B", "start", "--reuse-session", "W-F", expected_code=1)
        self.assertIn("incompatible", refusal["error"])
        self.bind_worker(execution_id, a, "W-F")
        state = self.read_state(package)
        self.assertEqual(state["tasks"]["F"]["attempt_history"][0]["session_id"], "W-F")
        self.assertEqual(state["tasks"]["A"]["attempt_history"][0]["session_id"], "W-F")

    def test_reservation_retry_reports_ambiguous_spawn_without_new_attempt(self):
        execution_id, package = self.start_parallel()
        first = self.reserve(execution_id, "F")
        repeated = self.reserve(execution_id, "F")
        self.assertTrue(first["reserved_now"])
        self.assertFalse(repeated["reserved_now"])
        self.assertTrue(repeated["requires_runtime_reconciliation"])
        self.assertEqual(first["result_ref"], repeated["result_ref"])
        self.assertEqual(len(self.read_state(package)["tasks"]["F"]["attempt_history"]), 1)

    def test_project_agent_model_override_conflict_is_reported(self):
        self.configure_model("fixture-a")
        # Simulate a project editing its own agent configuration.
        path = self.project / ".codex/agents/worker-strong.toml"
        path.write_text(path.read_text(encoding="utf-8") + '\nmodel = "fixture-locked"\n', encoding="utf-8")
        _, result = self.aidf("model", "worker-strong", expected_code=1)
        self.assertIn("locks model to 'fixture-locked'", result["error"])
