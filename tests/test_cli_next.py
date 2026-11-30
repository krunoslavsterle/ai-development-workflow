"""Follow next's routing through the installed CLI."""

import json
from pathlib import Path

import yaml

from cli_fixture import InstalledCliTestCase, checked, commit_repository, diagnostics, run


class IncrementFixture:
    """Drive the installed coordinator using Git worktrees and bound evidence."""

    def start_parallel(self, **settings):
        execution_id, package = self.parallel_increment(**settings)
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        return execution_id, package

    @staticmethod
    def read_state(package):
        return json.loads((package / "execution/state.json").read_text(encoding="utf-8"))

    def reserve(self, execution_id, task, *options, event="start"):
        return self.aidf("task", execution_id, task, event, *options)[1]

    def bind_worker(self, execution_id, brief, session_id, *, expected_code=0, **overrides):
        args = {"cwd": brief["cwd"], "model": brief["spawn"]["model"],
                "reasoning": brief["spawn"]["reasoning_effort"], **overrides}
        return self.aidf("session", execution_id, "--task", brief["task"], "--attempt", str(brief["attempt"]),
                         "--id", session_id, *(value for key, arg in args.items() for value in (f"--{key}", arg)),
                         expected_code=expected_code)[1]

    def worker_commit(self, brief, path):
        root = Path(brief["cwd"])
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"{brief['task']} attempt {brief['attempt']}\n", encoding="utf-8")
        commit = commit_repository(root, self.env, "Fixture worker changes")
        metadata = {key: brief[key] for key in ("execution_id", "plan_revision", "attempt_id")}
        metadata.update(task_id=brief["task"], worker_commit=commit)
        front = yaml.safe_dump(metadata, sort_keys=False)
        Path(brief["result_ref"]).write_text(f"---\n{front}---\n# Worker result\n", encoding="utf-8")
        return commit

    def validation_receipt(self, package, task, checkout, *, owner=None, attempt=None):
        # Exercise the lifecycle independently at T04's persisted-evidence boundary.
        # The validator owns execution and receipt correctness in its installed suites.
        code = """
import sys
from pathlib import Path
sys.path.insert(0, str(Path(".ai-framework/scripts").resolve()))
from aidf_lib.packages import load_prepared_plan, make_ctx, package_gate_steps
from aidf_lib.state import mutate, validation_step_sha
from aidf_lib import gitops
pkg, task, root, owner, number = sys.argv[1:]
root = Path(root)
commit = gitops.head_commit(root)
tree = gitops.git(root, "rev-parse", "HEAD^{tree}").strip()
ctx = make_ctx(Path.cwd())
with mutate(Path(pkg)) as state:
    manifest = load_prepared_plan(ctx, Path(pkg), "increment", state)
    if task:
        holder = state["tasks"][task]
        profile, steps = holder["validation_profile"], manifest["_resolved"][task]["validation_steps"]
    else:
        holder = state["integration"]
        profile, steps = package_gate_steps(ctx.cfg, state, manifest)
    for step in steps:
        if owner and step["owner"] != owner:
            continue
        holder["evidence"].append({"profile": profile, "step": step["name"], "status": "passed", "exit_code": 0,
                                   "step_sha256": validation_step_sha(step), "snapshot": tree,
                                   "commit": commit, "attempt_id": int(number) if number else None,
                                   "plan_revision": state["plan_revision"]})
"""
        result = run(self.project, self.env, "python", "-c", code, str(package), task or "",
                     str(checkout), owner or "", str(attempt) if attempt is not None else "")
        self.assertEqual(result.returncode, 0, diagnostics(result))

    def submit_and_merge(self, execution_id, package, brief, path):
        self.bind_worker(execution_id, brief, f"W-{brief['task']}")
        worker = self.worker_commit(brief, path)
        self.validation_receipt(package, brief["task"], brief["cwd"], attempt=brief["attempt"])
        _, submitted = self.aidf("task", execution_id, brief["task"], "submit", "--attempt", str(brief["attempt"]))
        self.assertEqual(submitted["worker_commit"], worker)
        return self.aidf("task", execution_id, brief["task"], "integrate", "--attempt", str(brief["attempt"]))[1]

    def approve_candidate(self, package):
        path = package / "execution/state.json"
        state = self.read_state(package)
        integration = state["integration"]
        integration["reviews"].append({"id": "IR01", "target": integration["commit"],
                                       "tree": integration["tree"], "verdict": "APPROVED",
                                       "plan_revision": state["plan_revision"], "reviewer_session": "IR", "final": True})
        path.write_text(json.dumps(state), encoding="utf-8")


class NextTests(IncrementFixture, InstalledCliTestCase):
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
        for task, file in (("T01", "app.txt"), ("T02", "src/endpoint.py")):
            worker = self.reserve(execution_id, task)
            self.bind_worker(execution_id, worker, f"W-{task}")
            self.worker_commit(worker, file)
            self.validation_receipt(package, task, worker["cwd"], owner="worker", attempt=worker["attempt"])
            _, missing = self.aidf("task", execution_id, task, "submit", "--attempt", "1", expected_code=1)
            self.assertTrue(any("verify" in unmet for unmet in missing["unmet"]))
            self.validation_receipt(package, task, worker["cwd"], owner="orchestrator", attempt=worker["attempt"])
            self.aidf("task", execution_id, task, "submit", "--attempt", "1")
            self.aidf("task", execution_id, task, "integrate", "--attempt", "1")
        step = self.next(execution_id)
        self.assertEqual(step["action"], "integration-review-start")
        self.assertEqual(step["parallel"]["action"], "integration-validation")
        integration = self.read_state(package)["integration"]
        self.validation_receipt(package, None, integration["worktree"])
        self.assertEqual(self.next(execution_id)["action"], "integration-review-start")
        self.approve_candidate(package)
        _, sync = self.aidf("sync", execution_id, "add", "--item", "Update issue")
        self.assertEqual(self.next(execution_id)["action"], "sync")
        self.aidf("sync", execution_id, "done", "--id", sync["item"]["id"], "--ref", "fixture")
        action = self.next(execution_id)["action"]
        self.assertEqual(action, "closeout")
        self.aidf(action, execution_id, "--architecture", "unchanged")

    def test_parallel_next_waits_for_integration_and_does_not_write_state(self):
        execution_id, package = self.start_parallel(max_parallel_agents=2)
        f = self.submit_and_merge(execution_id, package, self.reserve(execution_id, "F"), "src/contract.txt")
        state_path = package / "execution/state.json"
        before = state_path.read_bytes()
        _, listing = self.aidf("next", execution_id, "--all")
        self.assertEqual(state_path.read_bytes(), before)
        _, resume = self.aidf("resume", execution_id)
        self.assertEqual(resume["next"]["task"], "A")
        self.assertEqual([(item["task"], item["action"]) for item in listing["next"]],
                         [("A", "start"), ("B", "start"), ("C", "wait")])
        a, b = (self.reserve(execution_id, task) for task in ("A", "B"))
        self.assertEqual(a["base_commit"], f["commit"])
        self.assertEqual(b["base_commit"], f["commit"])
        self.bind_worker(execution_id, b, "W-B")
        self.bind_worker(execution_id, a, "W-A")
        worker = self.worker_commit(a, "src/a.txt")
        self.validation_receipt(package, "A", a["cwd"], attempt=1)
        self.aidf("task", execution_id, "A", "submit", "--attempt", "1")
        self.assertEqual(self.aidf("next", execution_id, "--all")[1]["next"][-1]["action"], "wait")
        _, integrated = self.aidf("task", execution_id, "A", "integrate", "--attempt", "1")
        c = self.reserve(execution_id, "C")
        self.assertEqual(c["base_commit"], integrated["commit"])
        self.assertEqual(self.read_state(package)["tasks"]["B"]["phase"], "running")
        self.assertEqual(checked(Path(c["cwd"]), self.env, "git", "rev-parse", "HEAD^2"), worker)
        self.assertTrue((Path(c["cwd"]) / "src/a.txt").is_file())

    def test_validate_refuses_direct_and_transitive_batch_dependencies(self):
        execution_id, package = self.increment()
        path = package / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
        for task in manifest["tasks"]:
            task.update(review_policy="batch", review_batch="fixture")
        self.write_yaml(path, manifest)
        _, validation = self.aidf("validate", execution_id, expected_code=1)
        self.assertTrue(any("review batch dependency cycle" in error for error in validation["errors"]))

        manifest["tasks"][1].update(depends_on=["T03"], dependency_reasons={"T03": "Use intermediary"})
        manifest["tasks"].append(self._task("T03", "Intermediary", ["bridge.txt"], {"T01": "Uses renderer"}))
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
