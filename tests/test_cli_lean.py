"""Exercise Lean ownership and recovery through installed commands and real Git."""

import json
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import yaml

from cli_fixture import InstalledCliTestCase, commit_repository
from scripts.aidf_lib import packages, tasks
from test_cli_next import IncrementFixture
from test_cli_review_artifact import write_candidate_artifact


class LeanTests(IncrementFixture, InstalledCliTestCase):
    def package(self, *, external=False):
        config_path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(config_path.read_text())
        config["validation"]["integration_profile"] = "combined"
        config["validation"]["profiles"]["combined"] = {"steps": [
            {"name": "consumer", "owner": "orchestrator", "run": ["test", "-s", "src/consumer.txt"]}]}
        self.write_yaml(config_path, config)
        self.base_commit = commit_repository(self.project, self.env, "Commit coordinator validation setup before approval")
        execution, package = self.increment()
        path = package / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text())
        manifest["execution_strategy"] = "lean"
        manifest["tasks"][1].pop("worker")
        for task in manifest["tasks"]:
            task["scope"] = ["src/"]  # app.txt is intentionally unlisted for both implementation and fix.
            task["required_context"].append("project:app.txt")
        if external:
            manifest["source"]["provider"] = "external"
            for task in manifest["tasks"]:
                task["source_ref"] = "fixture/" + task["id"]
        self.write_yaml(path, manifest)
        if external:
            problems = self.aidf("validate", execution, expected_code=1)[1]["errors"]
            self.assertTrue(any("Implemented" in p for p in problems))
            manifest["source"]["progress_sync"] = {
                "schema_ref": "isolated-fixture", "status_options": {
                    status: status for status in ("planned", "active", "implemented", "done")}}
            self.write_yaml(path, manifest)
        self.aidf("prepare", execution)
        self.aidf("package", execution, "start")
        return execution, package

    def task(self, execution, brief, event, *args, **kwargs):
        return self.aidf("task", execution, brief["task"], event, "--attempt", str(brief["attempt"]), *args, **kwargs)[1]

    def submit(self, execution, brief):
        return self.task(execution, brief, "submit")

    def test_existing_increment_checkout_is_assigned_without_a_second_branch(self):
        subprocess.run(["git", "switch", "-c", "increment/INC-007-example"], cwd=self.project, check=True)
        execution, package = self.package()
        first = self.reserve(execution, "T01")
        self.assertEqual(Path(first['cwd']), self.project)
        self.assertFalse((package / 'execution/worktrees/integration').exists())
        self.bind_worker(execution, first, 'original-session')
        self.worker_commit(first, 'app.txt')
        self.submit(execution, first)
        second = self.reserve(execution, 'T02', '--reuse-session', 'original-session')
        self.assertEqual(second['phase'], 'running')
        self.assertEqual(self.read_state(package)['lean']['worker']['session_id'], 'original-session')

    def test_first_registration_rejects_moved_head(self):
        execution, package = self.package()
        brief = self.reserve(execution, 'T01')
        checkout = Path(brief['cwd'])
        (checkout / 'app.txt').write_text('coordinator edit before registration\n')
        commit_repository(checkout, self.env, 'Late setup')
        self.bind_worker(execution, brief, 'not-released', expected_code=1)
        self.assertEqual(self.read_state(package)['tasks']['T01']['phase'], 'reserved')

    def test_interruption_preserves_assignment_and_dirty_checkout(self):
        execution, package = self.package()
        first = self.reserve(execution, "T01")
        self.bind_worker(execution, first, "W")
        head = self.worker_commit(first, "app.txt")
        checkpoint = self.aidf("resume", execution)[1]["checkpoint"]
        self.assertEqual(checkpoint["head"], head)
        self.assertTrue(checkpoint["result_exists"])
        self.submit(execution, first)
        self.task(execution, first, "integrate", expected_code=1)
        self.assertEqual(self.read_state(package)["integration"]["commit"], self.base_commit)
        receipt = self.project / ".ai-framework/managed-files.json"
        original_receipt = receipt.read_text()
        receipt.write_text(json.dumps({**json.loads(original_receipt), "source_revision": "0" * 40}))
        self.aidf("resume", execution, expected_code=1)
        receipt.write_text(original_receipt)
        manifest_path = package / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text())
        manifest["source"].update(plan_revision="2", approval_ref="Director approved revision 2")
        self.write_yaml(manifest_path, manifest)
        (package / "tasks/T02.md").write_text("# Revised consumer contract\n")
        self.aidf("prepare", execution, "--refresh")
        checkpoint = self.aidf("resume", execution)[1]["checkpoint"]
        self.assertEqual(checkpoint["plan_revision"], "2")
        self.assertEqual(checkpoint["checkpoint_plan_revision"], "1")
        second = self.reserve(execution, "T02")
        self.assertEqual(second["cwd"], first["cwd"])
        self.assertEqual(second["base_commit"], head)
        self.assertEqual(second["reuse_session"], "W")
        self.bind_worker(execution, second, "other", expected_code=1)
        self.bind_worker(execution, second, "W")
        cwd = Path(second["cwd"])
        self.assertIn(str(cwd / "app.txt"), second["required_context"])
        self.assertIn("T01", (cwd / "app.txt").read_text())
        (cwd / "app.txt").write_text("unfinished implementation\n")
        self.task(execution, first, "submit")  # an old successful submit has no new effect
        self.task(execution, second, "block", "--reason", "interrupted", "--next-action", "confirm runtime stopped")
        self.task(execution, second, "unblock", expected_code=1)
        self.aidf("cleanup", execution, "--abandon", "--confirm", execution, expected_code=1)
        self.task(execution, second, "unblock", "--writer-stopped")
        replacement = self.reserve(execution, "T02")
        self.assertEqual(replacement["attempt"], second["attempt"])
        self.assertEqual(replacement["cwd"], second["cwd"])
        self.assertEqual(self.aidf("resume", execution)[1]["checkpoint"]["dirty_paths"], ["app.txt"])
        self.assertEqual((cwd / "app.txt").read_text(), "unfinished implementation\n")
        self.bind_worker(execution, replacement, "replacement")
        final = self.worker_commit(replacement, "src/consumer.txt")
        historical = self.aidf("checkpoint", execution, "T01")[1]
        self.assertEqual((historical["head"], historical["checkout_head"]), (head, final))
        self.assertEqual(self.aidf("snapshot", execution, "T01")[1]["commit"], head)
        self.assertEqual(self.aidf("diff", execution, "T01")[1]["target"], head)
        self.submit(execution, replacement)
        # Stop after the real integration branch advanced but before the local success checkpoint.
        with patch.dict(os.environ, self.env, clear=True), patch.object(tasks, "_finish_intent", side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                tasks.task_event(packages.make_ctx(self.project), execution, ["T02"], "integrate",
                                 {"attempt": replacement["attempt"]})
        self.assertEqual(self.read_state(package)["integration"]["commit"], self.base_commit)
        self.assertEqual(self.aidf("resume", execution)[1]["recovered_integration"]["commit"], final)
        self.assertEqual(self.task(execution, replacement, "integrate")["commit"], final)
        state = self.read_state(package)
        self.assertEqual(len([h for h in state["history"] if h["event"] == "integration-intent"]), 1)
        self.assertTrue(all(t["completed_at"] is None for t in state["tasks"].values()))
        self.assertEqual(sorted(p.name for p in (package / "execution/worktrees").iterdir()), ["integration"])

    def test_provider_recovery_review_fix_and_acceptance(self):
        execution, package = self.package(external=True)
        remote = self.project.parent / "remote.json"
        remote.write_text(json.dumps({f"fixture/{tid}": {"status": "planned"} for tid in ("T01", "T02")}))

        def sync(action, row, *, ack=True, expected_code=0):
            values = json.loads(remote.read_text())
            target = row["target"]
            observed = json.dumps({"target": target, **values[target]})
            options = ["--ref", target] if action == "done" else []
            result = self.aidf("sync", execution, action, "--id", row["id"], "--observed", observed,
                               *options, expected_code=expected_code)[1]
            if action == "check" and result.get("action") == "write":
                values[target] = result["item"]["progress"]
                remote.write_text(json.dumps(values))
                if ack:
                    sync("done", row)
            return result.get("action")

        def pending():
            return self.aidf("sync", execution, "list")[1]["pending"]

        briefs = []
        for task, path in (("T01", "app.txt"), ("T02", "src/consumer.txt")):
            brief = self.reserve(execution, task)
            self.bind_worker(execution, brief, "W")
            self.worker_commit(brief, path)
            self.submit(execution, brief)
            briefs.append(brief)
        old, other = pending()
        self.assertEqual(old["progress"]["status"], "implemented")
        # Outage: no observation, no confirmation or loss of either local checkpoint.
        self.aidf("sync", execution, "check", "--id", other["id"], expected_code=1)
        self.assertIn(other["id"], self.aidf("resume", execution)[1]["pending_sync"])
        conflict = json.dumps({"target": other["target"], "status": "cancelled"})
        self.aidf("sync", execution, "check", "--id", other["id"], "--observed", conflict, expected_code=1)
        # Apply the persisted fixture write, but interrupt before its local acknowledgement.
        self.assertEqual(sync("check", other, ack=False), "write")
        checkpoint = self.aidf("resume", execution)[1]["checkpoint"]
        self.assertEqual(checkpoint["completed_tasks"]["T02"]["commit"], other["progress"]["commit"])
        self.assertEqual(sync("check", other), "acknowledge")
        sync("done", other)
        sync("done", other)  # replay does not record a second acknowledgement
        self.assertEqual(sum(h.get("sync") == other["id"] and h["event"] == "sync-done"
                             for h in self.read_state(package)["history"]), 1)
        # An Implemented readback is still outstanding when this task later returns to Active.
        self.assertEqual(sync("check", old, ack=False), "write")
        reviewed = self.task(execution, briefs[-1], "integrate")["commit"]
        review = self.aidf("integration", execution, "start")[1]
        spawn = review["spawn"]
        args = ["--role", "integration-reviewer", "--review-id", review["review_id"],
                "--model", spawn["model"], "--reasoning", spawn["reasoning_effort"]]
        self.aidf("session", execution, "--id", "W", *args, expected_code=1)
        review = self.aidf("session", execution, "--id", "IR", *args)[1]
        finding = {"id": "IR01-F01", "severity": "major", "task_id": "T01", "location": "app.txt",
                   "scenario": "Read the result", "consequence": "Incorrect value", "expected": "fixed"}
        write_candidate_artifact(review, verdict="BLOCKED", findings=[finding])
        self.aidf("integration", execution, "fail")
        self.aidf("closeout", execution, "--architecture", "unchanged", expected_code=1)

        fix = self.reserve(execution, "T01", event="fix-start")
        self.assertEqual(fix["reuse_session"], "W")
        self.bind_worker(execution, fix, "W")
        active, = pending()
        self.assertEqual(active["progress"]["status"], "active")
        self.assertEqual(sync("check", active), "write")
        self.assertEqual(sync("check", old), "discard")
        sync("done", old)  # late receipt cannot change the remote or reactivate the old operation
        self.assertEqual(json.loads(remote.read_text())[old["target"]]["status"], "active")
        cwd = Path(fix["cwd"])
        (cwd / "src/regression.sh").write_text('grep -q "^fixed$" app.txt || { echo stale; exit 1; }\n')
        commit_repository(cwd, self.env, "Reproduce reviewed defect")
        fid = finding["id"]
        number = str(fix["attempt"])
        self.aidf("finding", execution, fid, "red", "--attempt", number, "--command", "sh src/regression.sh",
                  "--expect", "stale")
        self.aidf("finding", execution, fid, "green", "--attempt", number, expected_code=1)
        (cwd / "app.txt").write_text("fixed\n")
        final = commit_repository(cwd, self.env, "Fix reviewed defect")
        result = {k: fix[k] for k in ("execution_id", "plan_revision", "attempt_id")}
        Path(fix["result_ref"]).write_text(f"---\n{yaml.safe_dump(dict(result, task_id='T01', worker_commit=final))}---\nFixed\n")
        self.aidf("run-validation", execution, "T01", "--attempt", number)
        self.task(execution, fix, "submit", expected_code=1)
        self.aidf("finding", execution, fid, "green", "--attempt", number)
        self.task(execution, fix, "submit")
        for row in pending():
            sync("check", row)
        self.task(execution, fix, "integrate")
        self.assertNotEqual(reviewed, final)
        self.aidf("integration", execution, "start", expected_code=1)
        self.aidf("package", execution, "await-acceptance", expected_code=1)
        self.aidf("run-validation", execution, "--integration", "--candidate", final)
        self.aidf("package", execution, "await-acceptance")
        self.aidf("package", execution, "accept", "--ref", "fixture acceptance")
        self.aidf("session", execution, "--close", "W", expected_code=1)
        self.aidf("session", execution, "--close", "W", "--writer-stopped")
        self.assertEqual(self.aidf("closeout", execution, "--architecture", "unchanged")[1]["action"], "sync")
        for row in pending():
            self.assertEqual(row["progress"]["status"], "done")
            self.assertTrue(row["progress"]["completed_at"])
            sync("check", row)
        closed = self.aidf("closeout", execution, "--architecture", "unchanged")[1]
        self.assertEqual(closed["cleanup"]["status"], "removed")
        retained = json.loads((self.project / closed["evidence_ref"]).read_text())
        self.assertEqual([r["target"] for r in retained["integration"]["reviews"]], [reviewed])
        self.assertTrue(all(t["progress"]["status"] == "done" for t in retained["tasks"].values()))
