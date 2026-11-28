"""A review verdict must agree with the active round and its artifact."""

from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

import yaml

from cli_fixture import InstalledCliTestCase, checked, commit_repository
from scripts.aidf_lib import packages, review
from scripts.aidf_lib.common import AidfError
from scripts.aidf_lib.state import load_state, mutate


def git(test, cwd, *args):
    return checked(cwd, test.env, "git", *args)


def worktree(test, label, base):
    path = test.project.parent / label
    branch = f"aidf/INC-PAR/{label}"
    git(test, test.project, "worktree", "add", "--quiet", "-b", branch, str(path), base)
    return path, branch


def attempt_record(state, task_id, number, *, checkout, branch, base, worker, phase="integrated", session=None):
    return {
        "execution_id": state["execution_id"], "plan_revision": state["plan_revision"], "task_id": task_id,
        "attempt_id": number, "phase": phase, "base_commit": base, "branch": branch, "worktree": str(checkout),
        "session_id": session or f"fixture-worker-{task_id}-{number}", "worker_commit": worker,
        "result_ref": f"execution/results/{task_id}/{number}.md" if worker else None, "evidence_refs": [],
    }


def candidate_fixture(test, *, configure=None):
    execution_id, pkg = test.parallel_increment()
    if configure:
        configure()
    test.aidf("prepare", execution_id)
    checkout, branch = worktree(test, "integration", test.base_commit)
    (checkout / "src").mkdir()
    with mutate(pkg) as state:
        state["status"] = "running"
        for task, filename in (("F", "contract.txt"), ("A", "a.txt"), ("B", "b.txt"), ("C", "c.txt")):
            before = git(test, checkout, "rev-parse", "HEAD")
            (checkout / "src" / filename).write_text(f"{task} original\n", encoding="utf-8")
            commit = commit_repository(checkout, test.env, f"Integrate {task}")
            tree = git(test, checkout, "rev-parse", "HEAD^{tree}")
            record = attempt_record(state, task, 1, checkout=checkout, branch=branch, base=before, worker=commit)
            state["tasks"][task].update(phase="integrated", integration_commit=commit, integration_tree=tree,
                                        current_attempt=1, attempt_history=[record])
        state["integration"].update(worktree=str(checkout), branch=branch, commit=commit, tree=tree)
    test.enterContext(patch.object(packages, "slot_guard", return_value=nullcontext(), create=True))
    test.enterContext(patch.object(packages, "check_slot_capacity", create=True))
    return packages.make_ctx(test.project), execution_id, pkg, checkout


def bind(ctx, execution_id, brief, session_id):
    spawn = brief["spawn"]
    return review.bind_integration_reviewer(ctx, execution_id, review_id=brief["review_id"], session_id=session_id,
                                            model=spawn.get("model"), reasoning=spawn.get("reasoning_effort"))


def write_candidate_artifact(brief, **values):
    data = {**brief["review_metadata"], "verdict": "APPROVED", "findings": [], "resolutions": {}, **values}
    front = yaml.safe_dump(data, sort_keys=False)
    Path(brief["artifact"]).write_text(f"---\n{front}---\n# Candidate review\n", encoding="utf-8")


class ReviewArtifactTests(InstalledCliTestCase):
    def test_mismatches_leave_round_open_for_correction(self):
        execution_id, _ = self.standalone()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, brief = self.aidf("task", execution_id, "start")
        self.write_artifact(brief["result_ref"], "# Worker result\n")
        self.aidf("session", execution_id, "--role", "worker", "--id", "fixture-worker")
        self.aidf("task", execution_id, "submit")
        _, review = self.aidf("task", execution_id, "review-start", "--session", "R")
        self.write_artifact(review["review_ref"], "# Review\n\nDecision: FAIL\n")
        _, refusal = self.aidf("task", execution_id, "review-pass", expected_code=1)
        self.assertIn("front matter", refusal["error"])
        for field, invalid in (
            ("execution_id", "INC-999"), ("review_id", "R99"),
            ("tasks", ["different-task"]), ("reviewed_snapshot", "different-snapshot"),
            ("verdict", "FAIL"), ("blocking_finding_ids", ["R01-F01"]),
        ):
            with self.subTest(field=field):
                self.write_review(review, **{field: invalid})
                _, refusal = self.aidf("task", execution_id, "review-pass", expected_code=1)
                self.assertIn(field, refusal["error"])
        self.write_review(review, verdict="FAIL")
        _, refusal = self.aidf("task", execution_id, "review-fail", expected_code=1)
        self.assertIn("blocking_finding_ids", refusal["error"])
        self.write_review(review, verdict="FAIL", blocking_finding_ids=["R01-F01"])
        _, refusal = self.aidf("task", execution_id, "review-fail", "--findings", "R01-F02", expected_code=1)
        self.assertIn("--findings", refusal["error"])
        self.assertEqual(self.aidf("status", execution_id)[1]["tasks"][execution_id]["phase"], "reviewing")
        self.write_review(review)
        _, passed = self.aidf("task", execution_id, "review-pass")
        self.assertEqual(passed["review"], review["review_id"])


    def test_candidate_review_routes_owners_and_verifies_the_fix_delta(self):
        ctx, execution_id, pkg, checkout = candidate_fixture(self)
        opened = review.integration_review(ctx, execution_id, "start", {})
        self.assertEqual(opened["base_commit"], self.base_commit)
        write_candidate_artifact(opened)
        with self.assertRaisesRegex(AidfError, "register the reviewer"):
            review.integration_review(ctx, execution_id, "pass", {})
        opened = bind(ctx, execution_id, opened, "independent-reviewer")
        write_candidate_artifact(opened, target_commit=self.base_commit)
        with self.assertRaisesRegex(AidfError, "target_commit"):
            review.integration_review(ctx, execution_id, "pass", {})
        blockers = [
            {"id": f"{opened['review_id']}-F{number}", "severity": "major", "task_id": owner,
             "location": f"src/{owner.lower()}.txt", "scenario": "Retry with completed work",
             "consequence": "The earlier output is lost", "expected": "Keep both results", "checks": ["test"]}
            for number, owner in enumerate(("A", "B"), 1)
        ]
        write_candidate_artifact(opened, verdict="BLOCKED", findings=blockers)
        blocked = review.integration_review(ctx, execution_id, "fail", {})
        self.assertEqual(blocked["fixes_by_task"], {entry["task_id"]: [entry["id"]] for entry in blockers})
        old = load_state(pkg)
        before = old["integration"]["commit"]
        self.assertEqual([old["tasks"][task]["phase"] for task in ("A", "B")], ["fix-needed", "fix-needed"])
        with self.assertRaisesRegex(AidfError, "all tasks"):
            review.integration_review(ctx, execution_id, "start", {})

        workers = {}
        for owner in ("A", "B"):
            worker, branch = worktree(self, f"fix-{owner}", before)
            (worker / "src" / f"{owner.lower()}.txt").write_text(f"{owner} fixed\n", encoding="utf-8")
            workers[owner] = (worker, branch, commit_repository(worker, self.env, f"Fix {owner}"))
        with mutate(pkg) as state:
            for owner, (worker, branch, commit) in workers.items():
                git(self, checkout, "merge", "--quiet", "--no-ff", "-m", f"Integrate fix {owner}", commit)
                integration_commit = git(self, checkout, "rev-parse", "HEAD")
                tree = git(self, checkout, "rev-parse", "HEAD^{tree}")
                task = state["tasks"][owner]
                task["attempt_history"].append(attempt_record(state, owner, 2, checkout=worker,
                                                               branch=branch, base=before, worker=commit))
                task.update(phase="integrated", current_attempt=2, integration_commit=integration_commit,
                            integration_tree=tree)
            state["integration"].update(commit=integration_commit, tree=tree)
        delta = review.integration_review(ctx, execution_id, "start", {})
        self.assertEqual((delta["review_type"], delta["base_commit"]), ("delta", before))
        self.assertEqual(git(self, checkout, "diff", "--name-only", before, delta["target_commit"]).splitlines(),
                         ["src/a.txt", "src/b.txt"])
        for _, _, commit in workers.values():
            git(self, checkout, "merge-base", "--is-ancestor", commit, delta["target_commit"])
        delta = bind(ctx, execution_id, delta, "independent-reviewer")
        write_candidate_artifact(delta)
        with self.assertRaisesRegex(AidfError, "explain every"):
            review.integration_review(ctx, execution_id, "pass", {})
        write_candidate_artifact(delta, resolutions={finding["id"]: "Reproduced with both fixed outputs preserved"
                                                    for finding in blockers})
        approved = review.integration_review(ctx, execution_id, "pass", {})
        self.assertEqual(approved["verdict"], "APPROVED")
        self.assertFalse(load_state(pkg)["integration"]["outstanding_findings"])
