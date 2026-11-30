"""Package completion and acceptance must refer to the reviewed working tree."""

import json
import os
from pathlib import Path

import yaml

from cli_fixture import InstalledCliTestCase, checked


from test_cli_next import IncrementFixture


class CompletionSnapshotTests(IncrementFixture, InstalledCliTestCase):
    def start_standalone(self):
        execution_id, package = self.standalone()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        return execution_id, package

    def finish_task(self, execution_id, *task, content, event="start"):
        _, brief = self.aidf("task", execution_id, *task, event)
        self.write_artifact("app.txt", content)
        self.write_artifact(brief["result_ref"], "# Worker result\n")
        self.aidf("session", execution_id, *(("--task", task[0]) if task else ()), "--role", "worker", "--id", "fixture-worker")
        self.aidf("task", execution_id, *task, "submit")
        _, review = self.aidf("task", execution_id, *task, "review-start", "--session", "R")
        if task == ("T02",) and (self.project / "between.txt").exists():
            self.assertIn("A between.txt", review["changed_files"])
        self.write_review(review)
        self.aidf("task", execution_id, *task, "review-pass")
        self.aidf("run-validation", execution_id, *task)
        self.aidf("task", execution_id, *task, "complete")
        return review["reviewed_snapshot"]

    def assert_snapshot_refusal(self, *args):
        _, result = self.aidf(*args, expected_code=1)
        self.assertTrue(any("reopen" in reason for reason in result["unmet"]), result)

    def test_drift_at_each_boundary_and_recovery(self):
        execution_id, package = self.start_standalone()
        original = "reviewed initial content\n"
        self.finish_task(execution_id, content=original)
        self.write_artifact("app.txt", "drift before awaiting acceptance\n")
        self.assert_snapshot_refusal("package", execution_id, "await-acceptance")
        self.write_artifact("app.txt", original)
        self.aidf("package", execution_id, "await-acceptance")
        self.write_artifact("new.txt", "unreviewed file\n")
        self.assert_snapshot_refusal("package", execution_id, "accept", "--ref", "invalid")
        (self.project / "new.txt").unlink()
        self.aidf("package", execution_id, "accept", "--ref", "original",
                  "--manual-check", "original manual check")
        self.write_artifact("app.txt", "drift after acceptance\n")
        self.assert_snapshot_refusal("closeout", execution_id, "--architecture", "unchanged")

        self.aidf("package", execution_id, "reopen", "--reason", "Review changed code")
        self.aidf("task", execution_id, "reopen", "--reason", "Review changed code")
        snapshot = self.finish_task(execution_id, event="fix-start", content="new accepted content\n")
        _, awaiting = self.aidf("package", execution_id, "await-acceptance")
        _, accepted = self.aidf("package", execution_id, "accept", "--ref", "updated")
        self.assertEqual(awaiting["snapshot_ref"], snapshot)
        self.assertEqual(accepted["snapshot_ref"], snapshot)
        _, closeout = self.aidf("closeout", execution_id, "--architecture", "unchanged")
        self.aidf("cleanup", execution_id)
        self.assertFalse(package.exists())
        retained = json.loads((self.project / closeout["evidence_ref"]).read_text(encoding="utf-8"))
        self.assertEqual(retained["completion_snapshot"], snapshot)
        self.assertEqual(retained["acceptance"]["snapshot"], snapshot)
        self.assertEqual(retained["acceptance"]["ref"], "updated")
        self.assertEqual(retained["acceptance"]["manual_checks"], [])

    def test_closeout_without_manual_acceptance_still_checks_completion_snapshot(self):
        config_path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["workflow"]["require_manual_acceptance"] = False
        self.write_yaml(config_path, config)
        execution_id, _ = self.start_standalone()
        self.finish_task(execution_id, content="reviewed\n")
        self.write_artifact("app.txt", "drift\n")
        self.assert_snapshot_refusal("closeout", execution_id, "--architecture", "unchanged")
        self.write_artifact("app.txt", "reviewed\n")
        self.aidf("closeout", execution_id, "--architecture", "unchanged")

    def test_multi_task_increment_uses_last_completed_snapshot_and_custom_retention(self):
        config_path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["retention"].update(evidence_dir="artifacts/evidence", metrics_dir="artifacts/metrics", keep_logs="all")
        config["execution"]["snapshot_exclude"] = ["artifacts/evidence", "artifacts/metrics", "generated"]
        self.write_yaml(config_path, config)

        execution_id, package = self.increment()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        first_brief = self.reserve(execution_id, "T01")
        first = self.submit_and_merge(execution_id, package, first_brief, "app.txt")
        self.write_artifact("between.txt", "coordination checkout file\n")
        final_brief = self.reserve(execution_id, "T02")
        final = self.submit_and_merge(execution_id, package, final_brief, "src/endpoint.py")
        self.assertNotEqual(first["commit"], final["commit"])
        self.aidf("package", execution_id, "await-acceptance", expected_code=1)
        self.approve_candidate(package)
        root = Path(self.read_state(package)["integration"]["worktree"])
        drift = root / "local.txt"
        drift.write_text("unreviewed file\n", encoding="utf-8")
        _, refused = self.aidf("package", execution_id, "await-acceptance", expected_code=1)
        self.assertEqual(refused["changes"], ["local.txt"])
        drift.unlink()
        self.aidf("package", execution_id, "await-acceptance")
        self.aidf("package", execution_id, "accept", "--ref", "fixture")
        dirty = Path(first_brief["cwd"]) / "local.txt"
        dirty.write_text("unfinished local work\n", encoding="utf-8")
        _, closeout = self.aidf("closeout", execution_id, "--architecture", "unchanged")
        self.assertEqual(closeout["cleanup"]["status"], "partial")
        self.aidf("sync", execution_id, "add", "--item", "too late", expected_code=1)
        self.aidf("cleanup", execution_id, expected_code=1)
        self.assertTrue(dirty.is_file())
        dirty.unlink()
        self.aidf("cleanup", execution_id)
        self.assertTrue(closeout["evidence_ref"].startswith("artifacts/evidence/"))
        self.assertTrue((self.project / "between.txt").is_file())
        retained = json.loads((self.project / closeout["evidence_ref"]).read_text(encoding="utf-8"))
        self.assertEqual(retained["completion_snapshot"], final["commit"])
        self.assertEqual(retained["integration"]["tree"], final["tree"])
        self.assertEqual(retained["tasks"]["T01"]["integration_commit"], first["commit"])
        self.assertEqual(len(retained["retained_artifacts"]), 2)
        self.assertTrue(all((self.project / ref).is_file() for ref in retained["retained_artifacts"]))
        branches = checked(self.project, self.env, "git", "branch", "--list", "aidf/INC-007/*")
        self.assertIn("aidf/INC-007/T01/1", branches)

    def test_older_completion_requires_reopening_instead_of_claiming_current_snapshot(self):
        execution_id, package = self.start_standalone()
        self.finish_task(execution_id, content="reviewed\n")
        path = package / "execution/state.json"
        state = json.loads(path.read_text(encoding="utf-8"))
        del state["completion_snapshot"]
        del state["acceptance"]["snapshot"]
        path.write_text(json.dumps(state), encoding="utf-8")

        self.assertEqual(self.aidf("status", execution_id)[1]["status"], "running")
        self.assert_snapshot_refusal("package", execution_id, "await-acceptance")

    def test_snapshot_detects_same_size_edit_with_cached_file_timestamp(self):
        checked(self.project, self.env, "git", "config", "core.trustctime", "false")
        app = self.project / "app.txt"
        index = self.project / ".git/index"
        cached = app.stat()
        _, original = self.aidf("snapshot")

        # Simulate a filesystem where the index write and file edit share a timestamp.
        app.write_text("modified\n", encoding="utf-8")
        os.utime(app, ns=(cached.st_atime_ns, cached.st_mtime_ns))
        os.utime(index, ns=(cached.st_atime_ns, cached.st_mtime_ns))
        _, changed = self.aidf("snapshot")
        self.assertNotEqual(changed["snapshot"], original["snapshot"])
