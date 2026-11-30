"""One final review, repair proof, evidence reuse and closeout through the installed CLI."""

import json
from pathlib import Path

import yaml

from cli_fixture import InstalledCliTestCase, checked, commit_repository
from scripts.aidf_lib import packages
from test_cli_next import IncrementFixture
from test_cli_review_artifact import write_candidate_artifact


class IncrementFindingTests(IncrementFixture, InstalledCliTestCase):
    def test_one_review_closes_after_verified_repairs_and_affected_checks(self):
        def configure(validation):
            validation["integration_profile"] = "integration"
            validation["profiles"]["integration"] = {"steps": [
                {"name": "endpoint", "owner": "orchestrator", "run": ["true"], "inputs": ["src/endpoint.py"]},
                {"name": "source", "owner": "orchestrator", "run": ["true"]},
                {"name": "publish", "owner": "orchestrator", "run": ["true"], "exact_commit": True},
            ]}
        config_path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(config_path.read_text())
        configure(config["validation"])
        self.write_yaml(config_path, config)
        execution, package = self.increment()
        self.aidf("prepare", execution)
        self.aidf("package", execution, "start")
        self.aidf("integration", execution, "start", expected_code=1)
        for task, file in (("T01", "app.txt"), ("T02", "src/endpoint.py")):
            self.submit_and_merge(execution, package, self.reserve(execution, task), file)
        brief = self.aidf("integration", execution, "start")[1]
        spawn = brief["spawn"]
        brief = self.aidf("session", execution, "--role", "integration-reviewer", "--review-id", brief["review_id"],
                          "--id", "reviewer", "--model", spawn["model"], "--reasoning", spawn["reasoning_effort"])[1]
        finding = {"severity": "major", "task_id": "T01", "location": "app.txt", "scenario": "Read the result",
                   "consequence": "Result is incorrect", "expected": "Result is fixed"}
        evidence = {**finding, "id": "IR01-F01", "verification": "evidence", "checks": ["source"]}
        write_candidate_artifact(brief, findings=[evidence])
        self.aidf("integration", execution, "pass", expected_code=1)
        self.assertEqual(self.aidf("integration", execution, "start")[1]["review_id"], brief["review_id"])
        self.assertEqual(self.read_state(package)["tasks"]["T01"]["phase"], "integrated")
        self.aidf("run-validation", execution, "--integration", "--candidate", brief["target_commit"])
        ctx = packages.make_ctx(self.project)
        state = self.read_state(package)
        manifest = packages.load_prepared_plan(ctx, package, "increment", state)
        state["integration"]["commit"] = checked(self.project, self.env, "git", "commit-tree",
                                                 brief["target_tree"], "-p", brief["target_commit"],
                                                 "-m", "Same tree, different commit")
        self.assertEqual([step["name"] for step in packages.integration_validation_missing(ctx, state, manifest)],
                         ["publish"])

        blocker = {**finding, "id": "IR01-F02"}
        withdrawn = {**finding, "id": "IR01-F03"}
        procedure = {**finding, "id": "IR01-F04", "task_id": "T02", "verification": "procedure"}
        write_candidate_artifact(brief, verdict="BLOCKED", findings=[evidence, blocker, withdrawn, procedure])
        result = self.aidf("integration", execution, "fail")[1]
        self.assertEqual(result["blocking_finding_ids"], ["IR01-F02", "IR01-F03", "IR01-F04"])
        self.aidf("finding", execution, "IR01-F03", "consult", "--session", "reviewer", "--reference", "request")
        self.aidf("finding", execution, "IR01-F02", "consult", "--session", "reviewer", "--reference", "second",
                  expected_code=1)
        self.aidf("finding", execution, "IR01-F03", "withdraw", "--session", "reviewer", "--reference", "reply")

        worker = self.reserve(execution, "T01", event="fix-start")
        self.assertEqual(worker["finding_ids"], ["IR01-F02"])
        self.bind_worker(execution, worker, "W-fix")
        root = Path(worker["cwd"])
        number = str(worker["attempt"])
        regression = root / "src/regression.sh"
        regression.write_text('grep -q "^fixed$" app.txt || { echo "result is stale"; exit 1; }\n')
        commit_repository(root, self.env, "Reproduce reviewed problem")
        self.aidf("finding", execution, "IR01-F02", "red", "--attempt", number,
                  "--command", "bash src/regression.sh", "--expect", "wrong reason", expected_code=1)
        self.aidf("finding", execution, "IR01-F02", "red", "--attempt", number,
                  "--command", "bash src/regression.sh", "--expect", "result is stale")
        self.aidf("finding", execution, "IR01-F02", "green", "--attempt", number, expected_code=1)
        (root / "app.txt").write_text("fixed\n")
        fixed = commit_repository(root, self.env, "Repair reviewed problem")
        metadata = {k: worker[k] for k in ("execution_id", "plan_revision", "attempt_id")}
        front = yaml.safe_dump({**metadata, "task_id": "T01", "worker_commit": fixed})
        Path(worker["result_ref"]).write_text(f"---\n{front}---\n# Verified review finding\n")
        self.aidf("run-validation", execution, "T01", "--attempt", number)
        self.aidf("task", execution, "T01", "submit", "--attempt", number, expected_code=1)
        self.aidf("finding", execution, "IR01-F02", "green", "--attempt", number)
        self.aidf("task", execution, "T01", "submit", "--attempt", number)
        self.aidf("task", execution, "T01", "integrate", "--attempt", number)

        worker = self.reserve(execution, "T02", event="fix-start")
        self.bind_worker(execution, worker, "W-procedure")
        self.worker_commit(worker, "src/procedure.txt")
        number = str(worker["attempt"])
        self.aidf("finding", execution, "IR01-F04", "green", "--attempt", number,
                  "--command", "test -s src/procedure.txt")
        self.aidf("run-validation", execution, "T02", "--attempt", number)
        self.aidf("task", execution, "T02", "submit", "--attempt", number)
        candidate = self.aidf("task", execution, "T02", "integrate", "--attempt", number)[1]["commit"]
        self.aidf("integration", execution, "start", expected_code=1)
        waiting = self.aidf("next", execution)[1]
        self.assertEqual(waiting["action"], "verify-integrated-findings")
        self.assertEqual(waiting["finding_ids"], ["IR01-F02"])
        self.aidf("finding", execution, "IR01-F02", "green")
        expected = self.aidf("next", execution)[1]
        self.assertEqual(expected["action"], "integration-validation")
        self.assertEqual({step["name"] for step in expected["steps"]}, {"source", "publish"})
        results = self.aidf("run-validation", execution, "--integration", "--candidate", candidate)[1]
        self.assertEqual([step["step"] for step in results["steps"] if step.get("reused")], ["endpoint"])
        self.aidf("package", execution, "await-acceptance")
        self.aidf("package", execution, "accept", "--ref", "fixture acceptance")
        closed = self.aidf("closeout", execution, "--architecture", "unchanged")[1]
        self.assertEqual(closed["commit"], candidate)
        self.assertEqual(closed["cleanup"]["status"], "removed")
        integration = json.loads((self.project / closed["evidence_ref"]).read_text())["integration"]
        self.assertEqual(len(integration["reviews"]), 1)
        self.assertEqual(integration["outstanding_findings"], [])
