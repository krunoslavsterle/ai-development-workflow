"""Independent reviewer assignment through the installed CLI."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import yaml

from test_cli_review_artifact import bind, candidate_fixture
from test_cli_next import IncrementFixture
from scripts.aidf_lib import review
from scripts.aidf_lib.common import AidfError
from scripts.aidf_lib.state import load_state, mutate

from cli_fixture import InstalledCliTestCase, diagnostics, run


class ReviewSessionTests(IncrementFixture, InstalledCliTestCase):
    def test_current_worker_cannot_start_review_and_verdict_requires_registration(self):
        execution_id, _ = self.standalone()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, brief = self.aidf("task", execution_id, "start")
        self.write_artifact(brief["result_ref"], "# Worker result\n")
        _, error = self.aidf("task", execution_id, "submit", expected_code=1)
        self.assertIn("register the worker session", error["error"])
        self.aidf("session", execution_id, "--role", "worker", "--id", "W")
        self.write_artifact(brief["result_ref"], "# Worker result\n")
        self.aidf("task", execution_id, "submit")
        self.aidf("session", execution_id, "--role", "reviewer", "--id", "W", expected_code=1)
        self.aidf("task", execution_id, "review-start", "--session", "W", expected_code=1)
        _, review = self.aidf("task", execution_id, "review-start")
        self.write_review(review)
        self.aidf("task", execution_id, "review-pass", expected_code=1)
        self.aidf("session", execution_id, "--role", "reviewer", "--id", "R")
        self.aidf("session", execution_id, "--role", "worker", "--id", "R", expected_code=1)
        self.aidf("task", execution_id, "review-pass")

    def test_previous_worker_stays_ineligible_after_escalation_close_and_resume(self):
        execution_id, package = self.standalone()
        spec = package / "task.md"
        _, front, body = spec.read_text().split("---\n", 2)
        metadata = yaml.safe_load(front)
        metadata.update(worker="worker-weak", reasoning="low")
        spec.write_text(f"---\n{yaml.safe_dump(metadata)}---\n{body}")
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, brief = self.aidf("task", execution_id, "start")
        self.aidf("session", execution_id, "--role", "worker", "--id", "W1")
        self.write_artifact(brief["result_ref"], "# Worker result\n")
        self.aidf("task", execution_id, "submit")
        _, review = self.aidf("task", execution_id, "review-start", "--session", "R")
        self.write_review(review, verdict="FAIL", blocking_finding_ids=["R01-F01"])
        _, failure = self.aidf("task", execution_id, "review-fail")
        self.assertEqual(failure["blocking_finding_ids"], ["R01-F01"])
        self.aidf("task", execution_id, "escalate", "--reason", "Capability gap", "--reasoning", "high", "--worker", "worker-strong")
        self.aidf("session", execution_id, "--role", "worker", "--id", "W2")
        self.aidf("session", execution_id, "--close", "W1")
        self.aidf("package", execution_id, "pause")
        self.aidf("resume", execution_id)
        self.aidf("package", execution_id, "resume")
        self.aidf("session", execution_id, "--role", "reviewer", "--id", "W1", expected_code=1)
        self.aidf("task", execution_id, "fix-start")
        self.write_artifact("app.txt", "fixed\n")
        self.aidf("session", execution_id, "--role", "worker", "--id", "fixture-worker")
        self.aidf("task", execution_id, "submit")
        self.aidf("task", execution_id, "review-start", "--session", "W1", expected_code=1)
        _, review = self.aidf("task", execution_id, "review-start")
        self.assertEqual(review["review_type"], "delta")
        self.assertEqual(review["reuse_session"], "R")
        self.write_review(review)
        self.aidf("task", execution_id, "review-pass")

    def test_candidate_review_rejects_authors_of_any_attempt(self):
        ctx, execution_id, pkg, _ = candidate_fixture(self)
        with mutate(pkg) as state:
            task = state["tasks"]["B"]
            historical = {**task["attempt_history"][0], "attempt_id": 2, "session_id": "old-fix-worker",
                          "phase": "blocked"}
            task["attempt_history"].append(historical)
        opened = review.integration_review(ctx, execution_id, "start", {})
        for session in ("fixture-worker-A-1", "fixture-worker-C-1", "old-fix-worker"):
            with self.subTest(session=session):
                with self.assertRaisesRegex(AidfError, "independent"):
                    bind(ctx, execution_id, opened, session)
        self.assertIsNone(load_state(pkg)["integration"]["reviews"][-1]["reviewer_session"])
        bound = bind(ctx, execution_id, opened, "independent")
        self.assertEqual(bound["review_metadata"]["session_id"], "independent")
        with self.assertRaisesRegex(AidfError, "already bound"):
            bind(ctx, execution_id, opened, "another-reviewer")


    def open_final_review(self, execution_id, package):
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        filenames = {"F": "src/contract.txt", "A": "src/a.txt", "B": "src/b.txt",
                     "C": "src/c.txt", "T01": "app.txt", "T02": "src/endpoint.py"}
        for task in self.read_state(package)["task_order"]:
            brief = self.reserve(execution_id, task)
            self.bind_worker(execution_id, brief, f"{execution_id}-worker-{task}")
            self.worker_commit(brief, filenames[task])
            self.validation_receipt(package, task, brief["cwd"], attempt=brief["attempt"])
            args = ("task", execution_id, task)
            self.aidf(*args, "submit", "--attempt", str(brief["attempt"]))
            self.aidf(*args, "integrate", "--attempt", str(brief["attempt"]))
        return self.aidf("integration", execution_id, "start")[1]

    def reviewer_arguments(self, execution_id, brief, session):
        spawn = brief["spawn"]
        args = ["session", execution_id, "--role", "integration-reviewer", "--review-id", brief["review_id"],
                "--id", session, "--reasoning", spawn["reasoning_effort"]]
        if spawn.get("model"):
            args += ["--model", spawn["model"]]
        return args

    def test_concurrent_review_binding_allows_one_project_owner(self):
        first = self.parallel_increment()
        second = self.increment()
        config_path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["workflow"]["single_writer"] = False
        self.write_yaml(config_path, config)
        first_brief = self.open_final_review(*first)
        second_brief = self.open_final_review(*second)

        calls = [self.reviewer_arguments(first[0], first_brief, "one-reviewer"),
                 self.reviewer_arguments(second[0], second_brief, "one-reviewer")]
        with ThreadPoolExecutor() as pool:
            results = list(pool.map(lambda args: run(self.project, self.env, ".ai-framework/scripts/aidf",
                                                     "--json", *args), calls))
        self.assertEqual(sorted(result.returncode for result in results), [0, 1],
                         "\n".join(diagnostics(result) for result in results))
        winner, loser = sorted(range(2), key=lambda index: results[index].returncode)
        failed = json.loads(results[loser].stdout)
        self.assertIn("already assigned in this project", failed["error"])
        state = [self.read_state(package) for _, package in (first, second)]
        self.assertEqual(state[winner]["integration"]["reviews"][-1]["reviewer_session"], "one-reviewer")
        self.assertIsNone(state[loser]["integration"]["reviews"][-1]["reviewer_session"])
        self.aidf(*calls[winner])

    def reconcile_review(self, execution_id, review_id, *, session=None, stopped=True, expected_code=0):
        # Exercise T04's dispatcher using the installed code independently of T03b's CLI mapping.
        code = """
import sys
from pathlib import Path
sys.path.insert(0, str(Path(".ai-framework/scripts").resolve()))
from aidf_lib.common import AidfError, dump
from aidf_lib.packages import make_ctx
from aidf_lib.review import integration_review
try:
    result = integration_review(make_ctx(Path.cwd()), sys.argv[1], "reconcile", {
        "review_id": sys.argv[2], "session": sys.argv[3] or None, "reviewer_stopped": sys.argv[4] == "yes",
        "reason": "Confirmed with runtime",
    })
except AidfError as exc:
    print(dump({"ok": False, "error": exc.message, **exc.details}, True))
    sys.exit(1)
print(dump(result, True))
"""
        result = run(self.project, self.env, "python", "-c", code, execution_id, review_id,
                     session or "", "yes" if stopped else "no")
        self.assertEqual(result.returncode, expected_code, diagnostics(result))
        return json.loads(result.stdout)

    def test_frozen_and_lost_rounds_reconcile_then_release_review_reservation(self):
        execution_id, package = self.parallel_increment()
        first = self.open_final_review(execution_id, package)
        _, bound = self.aidf(*self.reviewer_arguments(execution_id, first, "first-reviewer"))
        artifact = Path(bound["artifact"])
        front = yaml.safe_dump({**bound["review_metadata"], "verdict": "APPROVED",
                                "findings": [], "resolutions": {}}, sort_keys=False)
        artifact.write_text(f"---\n{front}---\n# Final review\n", encoding="utf-8")

        _, refused = self.aidf("task", execution_id, "F", "reopen", "--attempt", "1",
                               "--reason", "Unrelated edit", expected_code=1)
        self.assertIn("scope is frozen", refused["error"])
        same = self.aidf("integration", execution_id, "start")[1]
        self.assertEqual(same["review_id"], first["review_id"])
        self.aidf("session", execution_id, "--close", "first-reviewer", expected_code=1)

        self.reconcile_review(execution_id, first["review_id"], session="first-reviewer", stopped=False, expected_code=1)
        self.reconcile_review(execution_id, first["review_id"], session="wrong-reviewer", expected_code=1)
        self.assertIsNone(self.read_state(package)["integration"]["reviews"][0]["verdict"])
        reconciled = self.reconcile_review(execution_id, first["review_id"], session="first-reviewer")
        self.assertEqual(reconciled["verdict"], "ABORTED")
        self.assertEqual(artifact.read_text(encoding="utf-8"), f"---\n{front}---\n# Final review\n")

        _, second = self.aidf("integration", execution_id, "start")
        self.assertEqual(second["target_commit"], first["target_commit"])
        self.assertNotEqual(second["review_id"], first["review_id"])
        self.aidf(*self.reviewer_arguments(execution_id, second, "lost-reviewer"))
        self.assertEqual(self.reconcile_review(execution_id, first["review_id"], session="first-reviewer"), reconciled)
        self.reconcile_review(execution_id, second["review_id"], expected_code=1)
        self.reconcile_review(execution_id, second["review_id"], session="lost-reviewer")
        _, third = self.aidf("integration", execution_id, "start")
        self.assertEqual(third["target_commit"], second["target_commit"])
        self.reconcile_review(execution_id, third["review_id"])  # Runtime confirmed no reviewer started.
        state = self.read_state(package)
        self.assertEqual([entry["verdict"] for entry in state["integration"]["reviews"]], ["ABORTED"] * 3)
        self.assertEqual([entry.get("reviewer_session") for entry in state["integration"]["reviews"]],
                         ["first-reviewer", "lost-reviewer", None])
        history = [event for event in state["history"] if event["event"] == "integration-review-reconcile"]
        self.assertEqual([event["review"] for event in history], [first["review_id"], second["review_id"], third["review_id"]])
