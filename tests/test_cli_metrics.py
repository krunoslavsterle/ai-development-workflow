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
