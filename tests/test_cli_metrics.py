"""Synthetic Codex logs exercise usage accounting through the installed CLI."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from cli_fixture import InstalledCliTestCase


START = "2024-01-01T12:00:00Z"
END = "2024-01-01T13:00:00Z"


def event(at, kind, **payload):
    return {"timestamp": at, "type": kind, "payload": payload}


def usage(total):
    input_tokens = total * 2 // 3
    return {"total_tokens": total, "input_tokens": input_tokens,
            "cached_input_tokens": input_tokens // 2, "output_tokens": total - input_tokens,
            "reasoning_output_tokens": (total - input_tokens) // 2}


def response(at, response_id, total):
    return event(at, "token_usage_record", response_id=response_id, usage=usage(total))


def sample(at, total):
    return event(at, "event_msg", type="token_count", info={"total_token_usage": usage(total)})


class MetricsTests(InstalledCliTestCase):
    def rollout(self, sid, started, *events, archive=False, **metadata):
        home = Path(self.env["CODEX_HOME"])
        folder = home / ("archived_sessions" if archive else "sessions")
        folder.mkdir(parents=True, exist_ok=True)
        rows = (event(started, "session_meta", id=sid, cwd=str(self.project), **metadata), *events)
        (folder / f"rollout-{sid}.jsonl").write_text(
            "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8",
        )

    def package(self):
        _, created = self.aidf("init", "standalone", "--title", "Usage fixture", "--metrics-since", START)
        execution_id = created["execution_id"]
        self.aidf("prepare", execution_id)
        return execution_id

    def test_only_registered_session_ids_count_and_response_copies_deduplicate(self):
        execution_id = self.package()
        self.aidf("session", execution_id, "--role", "main", "--id", "parent")
        self.aidf("session", execution_id, "--role", "planner", "--id", "child")
        call = response("2024-01-01T12:05:00Z", "same-answer", 10)
        self.rollout("parent", START, call)
        self.rollout("child", START, call, forked_from_id="parent")
        self.rollout("unrelated", START, sample("2024-01-01T12:05:00Z", 10),
                     sample("2024-01-01T12:06:00Z", 10), agent_nickname="parent")

        _, result = self.aidf("metrics", execution_id)
        totals = result["tokens"]
        self.assertEqual(totals["totals"]["total_tokens"], 10)
        self.assertEqual(totals["identifiable_responses"], 1)
        self.assertEqual(totals["registered_sessions"], 2)
        self.assertEqual(totals["sessions_with_evidence"], 2)
        self.assertEqual(result["window"]["start"], "2024-01-01T12:00:00+00:00")
        self.assertIsNone(result["window"]["accepted_at"])
        self.assertIn("planning_and_package_generation", totals["by_phase"])

    def test_duplicate_cumulative_samples_and_archive_are_not_model_calls(self):
        events = (sample("2024-01-01T12:05:00Z", 10), sample("2024-01-01T12:06:00Z", 10),
                  sample("2024-01-01T12:07:00Z", 15))
        self.rollout("root", START, *events)
        self.rollout("root", START, *events, archive=True)
        _, result = self.aidf("metrics", "--session", "root", "--since", START, "--until", END)
        tokens = result["tokens"]
        self.assertEqual(tokens["status"], "measured")
        self.assertEqual(tokens["totals"], {**usage(15), "uncached_input_tokens": 5})
        self.assertEqual(tokens["identifiable_responses"], 0)
        self.assertEqual(tokens["cumulative_intervals"], 2)

    def test_long_lived_session_requires_baseline_and_handles_reset(self):
        self.rollout("root", "2024-01-01T10:00:00Z", sample("2024-01-01T11:50:00Z", 15),
                     sample("2024-01-01T12:05:00Z", 21), sample("2024-01-01T12:06:00Z", 3),
                     sample("2024-01-01T12:07:00Z", 9))
        self.rollout("no-baseline", "2024-01-01T10:00:00Z", sample("2024-01-01T12:05:00Z", 99))
        self.rollout("fork", START, sample("2024-01-01T12:05:00Z", 99), parent_thread_id="root")
        self.rollout("mixed", START, response("2024-01-01T12:05:00Z", "explicit", 10),
                     sample("2024-01-01T12:06:00Z", 20))
        args = ["metrics", "--since", START, "--until", END]
        for sid in ("root", "no-baseline", "fork", "mixed", "missing"):
            args.extend(("--session", sid))
        _, result = self.aidf(*args)
        tokens = result["tokens"]
        self.assertEqual(tokens["status"], "partial")
        self.assertEqual(tokens["totals"]["total_tokens"], 22)
        for phrase in ("baseline", "reset", "missing or unreadable", "mixed", "parent"):
            self.assertTrue(any(phrase in issue for issue in tokens["coverage_issues"]), tokens)

    def test_replaced_closed_workers_remain_in_package_usage(self):
        execution_id = self.package()
        self.aidf("package", execution_id, "start")
        self.aidf("task", execution_id, "start")
        self.aidf("session", execution_id, "--role", "main", "--id", "root")
        self.aidf("session", execution_id, "--role", "worker", "--id", "worker-one")
        self.aidf("session", execution_id, "--close", "worker-one")
        self.aidf("session", execution_id, "--role", "worker", "--id", "worker-two")
        for sid in ("root", "worker-one", "worker-two"):
            self.rollout(sid, START, response("2024-01-01T12:05:00Z", sid, 10))
        _, result = self.aidf("metrics", execution_id)
        self.assertEqual(result["tokens"]["totals"]["total_tokens"], 30)
        self.assertEqual(result["tokens"]["registered_sessions"], 3)

    def test_closeout_retains_split_at_actual_acceptance(self):
        execution_id = self.package()
        self.aidf("session", execution_id, "--role", "main", "--id", "root")
        self.aidf("session", execution_id, "--role", "planner", "--id", "cumulative")
        self.aidf("package", execution_id, "start")
        _, work = self.aidf("task", execution_id, "start")
        self.write_artifact(work["result_ref"], "# Implementation\n")
        self.aidf("session", execution_id, "--role", "worker", "--id", "fixture-worker")
        self.aidf("task", execution_id, "submit")
        _, review = self.aidf("task", execution_id, "review-start", "--session", "reviewer")
        self.write_review(review)
        self.aidf("task", execution_id, "review-pass")
        self.aidf("run-validation", execution_id)
        self.aidf("task", execution_id, "complete")
        self.aidf("package", execution_id, "await-acceptance")
        self.aidf("package", execution_id, "accept", "--ref", "fixture")
        _, before_closeout = self.aidf("metrics", execution_id)
        accepted = datetime.fromisoformat(before_closeout["window"]["accepted_at"])
        before = (accepted - timedelta(microseconds=1)).isoformat()
        after = datetime.now(timezone.utc).isoformat()
        self.rollout("root", START, response(before, "before", 10), response(after, "after", 15))
        self.rollout("reviewer", START, response(before, "review", 6))
        self.rollout("cumulative", START, sample(before, 3), sample(after, 9))
        _, closeout = self.aidf("closeout", execution_id, "--architecture", "unchanged")
        report = json.loads((self.project / closeout["metrics_ref"]).read_text(encoding="utf-8"))
        self.assertEqual(report["window"]["acceptance_boundary"], "user_acceptance")
        self.assertEqual(report["tokens"]["through_acceptance"]["total_tokens"], 19)
        self.assertEqual(report["tokens"]["after_acceptance"]["total_tokens"], 15)
        self.assertEqual(report["tokens"]["unallocated_at_acceptance"]["total_tokens"], 6)
        self.assertEqual(report["tokens"]["status"], "partial")

    def test_estimate_prices_cached_input_and_reasoning_once(self):
        path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
        config["metrics"]["pricing"] = {"fixture": {"input": 1000, "cached_input": 500, "output": 2000}}
        self.write_yaml(path, config)
        self.rollout("root", START, event(START, "turn_context", model="fixture"),
                     response("2024-01-01T12:05:00Z", "explicit", 10))
        _, result = self.aidf("metrics", "--session", "root", "--since", START, "--until", END)
        self.assertEqual(result["tokens"]["totals"]["uncached_input_tokens"], 3)
        self.assertEqual(result["tokens"]["totals"]["reasoning_output_tokens"], 2)
        self.assertEqual(result["cost"]["api_cost_estimate"], 0.0125)


    def test_increment_measures_confirmed_overlap_and_reviews_once_per_candidate(self):
        execution_id, package = self.parallel_increment()
        self.aidf("prepare", execution_id)
        state_file = package / "execution/state.json"
        state = json.loads(state_file.read_text(encoding="utf-8"))
        state["status"] = "awaiting_acceptance"
        candidate = state["base_commit"]
        tree = state["baseline_snapshot"]
        state["integration"].update(commit=candidate, tree=tree)

        def stamp(second):
            return (datetime.fromisoformat(START) + timedelta(seconds=second)).isoformat()

        state["acceptance"].update(ref="fixture", at=stamp(30), snapshot=candidate, commit=candidate,
                                   tree=tree, plan_revision=state["plan_revision"])
        state["integration"]["reviews"] = [
            {"id": "IR01", "final": False, "verdict": "APPROVED"},
            {"id": "IR02", "final": True, "verdict": "BLOCKED", "superseded": True},
            {"id": "IR03", "final": True, "verdict": "APPROVED"},
        ]
        state["history"][0]["at"] = START

        def record_attempt(task, attempt_id, action, reserved, started, finished):
            worker_id = f"{task}-{attempt_id}"
            record = {
                "execution_id": execution_id, "plan_revision": state["plan_revision"], "task_id": task,
                "attempt_id": attempt_id, "phase": "integrated", "base_commit": candidate,
                "branch": f"aidf/{execution_id}/{task}/{attempt_id}", "worktree": str(self.project),
                "session_id": worker_id, "worker_commit": candidate, "evidence_refs": [],
                "result_ref": f"execution/results/{worker_id}.md", "reserved_at": stamp(reserved),
                "started_at": stamp(started), "finished_at": stamp(finished),
            }
            task_state = state["tasks"][task]
            task_state["attempt_history"].append(record)
            task_state.update(phase="integrated", current_attempt=attempt_id, integration_commit=candidate,
                              integration_tree=tree)
            state["history"].append({"event": action, "at": stamp(reserved), "task": task,
                                     "attempt_id": attempt_id, "to": "reserved"})
            self.rollout(worker_id, stamp(started), response(stamp(started + 1), f"answer-{worker_id}", 10))

        record_attempt("A", 1, "start", 7, 10, 16)
        record_attempt("B", 1, "start", 11, 12, 19)
        record_attempt("A", 2, "fix-start", 18, 20, 22)
        state_file.write_text(json.dumps(state), encoding="utf-8")
        _, report = self.aidf("metrics", execution_id, "--since", START)
        workflow = report["workflow"]
        activity = workflow["worker_activity"]
        self.assertEqual((activity["status"], activity["peak_workers"], activity["overlap_seconds"]),
                         ("measured", 2, 4))
        self.assertEqual((activity["active_worker_seconds"], activity["active_wall_seconds"],
                          activity["reservation_wait_seconds"]), (15, 11, 6))
        self.assertEqual(activity["active_seconds_by_phase"], {"initial_implementation": 13, "fix_implementation": 2})
        self.assertEqual(workflow["elapsed_to_acceptance_seconds"], 30)
        self.assertEqual(workflow["review_cycles"], 2)
        self.assertFalse(workflow["first_pass_approved"])
        self.assertEqual(report["tokens"]["by_phase"]["fix_implementation"]["total_tokens"], 10)

        state["tasks"]["A"]["attempt_history"][1].pop("finished_at")
        state_file.write_text(json.dumps(state), encoding="utf-8")
        _, report = self.aidf("metrics", execution_id, "--since", START)
        self.assertEqual(report["workflow"]["worker_activity"]["status"], "partial")
        self.assertEqual(report["workflow"]["worker_activity"]["incomplete_attempts"], 1)

    def test_increment_metrics_mark_missing_activity_and_usage_unavailable(self):
        execution_id, _ = self.parallel_increment()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        self.aidf("task", execution_id, "F", "start")
        _, report = self.aidf("metrics", execution_id)
        activity = report["workflow"]["worker_activity"]
        self.assertEqual(activity["status"], "unavailable")
        self.assertIsNone(activity["peak_workers"])
        self.assertIsNone(activity["overlap_seconds"])
        self.assertIsNone(report["workflow"]["elapsed_to_acceptance_seconds"])
        self.assertIsNone(report["workflow"]["first_pass_approved"])
        self.assertEqual(report["tokens"]["status"], "unavailable")
