"""Aggregate usage from explicitly registered Codex rollout sessions."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .common import AidfError, now_iso, parse_iso
from .packages import Ctx

FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens", "total_tokens")


def _empty() -> dict:
    return dict.fromkeys(FIELDS, 0)


def _add(acc: dict, usage: dict) -> None:
    for key in FIELDS:
        acc[key] += usage[key]


def _totals(usage: dict) -> dict:
    return {**usage, "uncached_input_tokens": usage["input_tokens"] - usage["cached_input_tokens"]}


def _timestamp(value):
    parsed = parse_iso(value) if isinstance(value, str) else None
    return parsed if parsed is not None and parsed.tzinfo is not None else None


def _require_timestamp(value, option):
    parsed = _timestamp(value)
    if parsed is None:
        raise AidfError(f"{option} must be an ISO timestamp with a timezone")
    return parsed


def codex_home(ctx: Ctx) -> Path:
    configured = ctx.cfg["metrics"].get("codex_home")
    if configured:
        return Path(os.path.expanduser(configured))
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _usage(value) -> dict | None:
    if not isinstance(value, dict):
        return None
    usage = {key: value.get(key) for key in FIELDS}
    if not all(type(count) is int and count >= 0 for count in usage.values()):
        return None
    if (usage["cached_input_tokens"] > usage["input_tokens"]
            or usage["reasoning_output_tokens"] > usage["output_tokens"]):
        return None
    return usage


def parse_rollout(path: Path, registered: set[str]) -> dict | None:
    """Read usage only from a file whose session metadata contains a registered ID."""
    meta = None
    malformed = False
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    malformed = True
                    continue
                if not isinstance(item, dict) or not isinstance(item.get("payload"), dict):
                    continue
                kind, payload = item.get("type"), item["payload"]
                at = _timestamp(item.get("timestamp"))
                if meta is None:
                    if kind != "session_meta":
                        continue
                    sid = payload.get("id")
                    if not isinstance(sid, str) or sid not in registered:
                        return None
                    source = payload.get("source")
                    subagent = isinstance(source, dict) and source.get("subagent")
                    meta = {"id": sid, "started": at, "events": [], "limits": [], "last_model": None,
                            "has_parent": bool(payload.get("parent_thread_id") or payload.get("forked_from_id")
                                               or subagent)}
                elif kind == "turn_context" and isinstance(payload.get("model"), str):
                    meta["last_model"] = payload["model"]
                elif kind == "token_usage_record":
                    response = payload.get("response_id")
                    usage = _usage(payload.get("usage"))
                    if at and isinstance(response, str) and response and usage is not None:
                        meta["events"].append((at, "response", response, usage, meta["last_model"]))
                    else:
                        malformed = True
                elif kind == "event_msg" and payload.get("type") == "token_count":
                    info = payload.get("info")
                    if isinstance(info, dict):
                        usage = _usage(info.get("total_token_usage"))
                        if at and usage is not None:
                            meta["events"].append((at, "cumulative", None, usage, meta["last_model"]))
                        else:
                            malformed = True
                    if at and isinstance(payload.get("rate_limits"), dict):
                        limits = {key: value.get("used_percent") for key, value in payload["rate_limits"].items()
                                  if key in ("primary", "secondary") and isinstance(value, dict)}
                        if limits:
                            meta["limits"].append((at, {"at": at.isoformat(), **limits}))
    except OSError:
        malformed = True
    if meta is not None:
        meta["malformed"] = malformed
    return meta


def _session_rollouts(home: Path, registered: set[str]) -> dict:
    sessions = {}
    for name in ("sessions", "archived_sessions"):
        for path in sorted((home / name).rglob("rollout-*.jsonl")):
            log = parse_rollout(path, registered)
            if log is None:
                continue
            sid = log["id"]
            if sid not in sessions:
                sessions[sid] = log
                continue
            previous = sessions[sid]
            previous["events"].extend(log["events"])
            previous["limits"].extend(log["limits"])
            previous["malformed"] |= log["malformed"]
            previous["has_parent"] |= log["has_parent"]
            if log["started"] is not None:
                previous["started"] = min(previous["started"] or log["started"], log["started"])
    return sessions


def _deltas(log: dict, start, end, accepted) -> tuple[list, set[str]]:
    events = sorted((event for event in log["events"] if event[0] <= end), key=lambda event: event[0])
    responses = [event for event in events if event[1] == "response" and event[0] >= start]
    samples = [event for event in events if event[1] == "cumulative"]
    issues = {"some rollout records are malformed"} if log["malformed"] else set()
    if responses:
        if any(sample[0] >= start for sample in samples):
            issues.add("mixed response and cumulative records; cumulative coverage is uncertain")
        return responses, issues
    if log["has_parent"] and any(event[0] >= start for event in samples):
        issues.add("cumulative records may contain a copied parent prefix")
        return [], issues
    previous = _empty() if log["started"] is not None and log["started"] >= start else None
    previous_at = log["started"] if previous is not None else None
    deltas = []
    for at, kind, key, total, model in samples:
        delta = {field: total[field] - previous[field] for field in FIELDS} if previous is not None else None
        if at >= start:
            if delta is None:
                issues.add("missing cumulative baseline at the start of the window")
            elif any(value < 0 for value in delta.values()):
                issues.add("cumulative counters reset; skipped the ambiguous interval")
            elif any(delta.values()):
                if _usage(delta) is None:
                    issues.add("inconsistent cumulative counter increments")
                elif accepted is not None and at > accepted and (previous_at is None or previous_at < accepted):
                    issues.add("a cumulative interval spans acceptance; its split is unknown")
                    deltas.append((at, "cumulative-unallocated", key, delta, model))
                else:
                    deltas.append((at, kind, key, delta, model))
        previous, previous_at = total, at
    return deltas, issues


def _registrations(state: dict) -> dict:
    registered = {}

    def remember(sid, role, model=None):
        if isinstance(sid, str) and sid:
            info = registered.setdefault(sid, {"roles": set(), "model": None})
            info["roles"].add("reviewer" if role == "integration-reviewer" else role)
            if model:
                info["model"] = model

    for event in state["history"]:
        if event["event"] == "session":
            remember(event.get("session"), event.get("role"), event.get("model"))
    for info in state["sessions"]["workstreams"].values():
        remember(info.get("session_id"), "worker", info.get("model"))
    for info in state["sessions"]["other"]:
        remember(info.get("session_id"), info.get("role"), info.get("model"))
    for task in state["tasks"].values():
        remember(task.get("worker_session"), "worker", task.get("actual_model"))
        for attempt in task.get("attempt_history", []):
            remember(attempt.get("session_id"), "worker", attempt.get("model"))
        remember(task.get("reviewer_session"), "reviewer")
        for review in task["reviews"]:
            remember(review.get("reviewer_session"), "reviewer")
    for review in state["integration"]["reviews"]:
        remember(review.get("reviewer_session"), "reviewer", review.get("model"))
    return registered


def _collect_usage(ctx: Ctx, registered: dict, start, end, accepted=None, phase_for=None, issues=()) -> dict:
    counts = {"registered_sessions": len(registered), "sessions_with_evidence": 0,
              "identifiable_responses": 0, "cumulative_intervals": 0}
    if not registered:
        return {"tokens": {"status": "unavailable", "reason": "no registered session IDs", **counts}}
    home = codex_home(ctx)
    if not home.is_dir():
        return {"tokens": {"status": "unavailable", "reason": f"Codex home not found ({home.name})", **counts}}

    sessions = _session_rollouts(home, set(registered))
    warnings = set(issues)
    events = []
    for sid, log in sessions.items():
        deltas, problems = _deltas(log, start, end, accepted)
        warnings.update(problems)
        if deltas:
            counts["sessions_with_evidence"] += 1
        elif not any(start <= row[0] <= end for row in log["events"]):
            warnings.add("one or more registered sessions have no usage records in the window")
        events.extend((sid, *event) for event in deltas)
    if registered.keys() - sessions.keys():
        warnings.add("one or more registered sessions have missing or unreadable rollouts")
    if not events:
        return {"tokens": {"status": "unavailable", "reason": "no attributable usage in the window",
                           "coverage_issues": sorted(warnings), **counts}}

    response_usage = {}
    conflicted = set()
    for _, _, _, response, usage, _ in events:
        if response is not None and response_usage.setdefault(response, usage) != usage:
            conflicted.add(response)
    if conflicted:
        warnings.add("duplicate response ID has conflicting usage; skipped ambiguous responses")
    seen = set()
    total, before, after, unallocated = _empty(), _empty(), _empty(), _empty()
    by_model, by_phase = {}, {}
    methods = set()
    mismatches = set()
    # Prefer the parent/root copy when attribution is ambiguous across files.
    for sid, at, kind, response, usage, model in sorted(
            events, key=lambda row: (sessions[row[0]]["has_parent"], row[1], row[0])):
        if response is not None:
            if response in seen or response in conflicted:
                continue
            seen.add(response)
            counts["identifiable_responses"] += 1
            methods.add("token_usage_record")
        else:
            counts["cumulative_intervals"] += 1
            methods.add("cumulative_token_count")
        _add(total, usage)
        if accepted is not None:
            bucket = unallocated if kind == "cumulative-unallocated" else (before if at <= accepted else after)
            _add(bucket, usage)
        _add(by_model.setdefault(model or "unknown", _empty()), usage)
        phase = phase_for(sid, at) if phase_for else "unattributed"
        _add(by_phase.setdefault(phase, _empty()), usage)
        reported = registered[sid]["model"]
        if reported and model and reported != model:
            mismatches.add((sid, reported, model))

    if not methods:
        return {"tokens": {"status": "unavailable", "reason": "no unambiguous usage in the window",
                           "coverage_issues": sorted(warnings), **counts}}
    tokens = {"status": "partial" if warnings else "measured", "method": sorted(methods),
              **counts, "totals": _totals(total), "by_model": by_model,
              "by_phase": {"attribution": "estimated", **by_phase}}
    if warnings:
        tokens["coverage_issues"] = sorted(warnings)
    if accepted is not None:
        tokens.update(through_acceptance=_totals(before), after_acceptance=_totals(after))
        if any(unallocated.values()):
            tokens["unallocated_at_acceptance"] = _totals(unallocated)
    if mismatches:
        tokens["model_mismatches"] = [{"session": sid, "recorded": recorded, "actual": actual}
                                     for sid, recorded, actual in sorted(mismatches)]
    result = {"tokens": tokens, "cost": _cost(ctx, by_model)}
    limits = sorted((sample for log in sessions.values() for sample in log["limits"]
                     if start <= sample[0] <= end), key=lambda sample: sample[0])
    if limits:
        result["subscription_usage"] = {"first": limits[0][1], "last": limits[-1][1]}
    return result


def _increment_workers(state: dict, windows: dict) -> None:
    phases = {(event.get("task"), event.get("attempt_id")):
              "fix_implementation" if event["event"] == "fix-start" or event.get("from") == "fix-needed"
              else "initial_implementation"
              for event in state["history"] if event.get("to") == "reserved"}
    for task_id, task in state["tasks"].items():
        for attempt in task.get("attempt_history", []):
            started = _timestamp(attempt.get("started_at"))
            reserved = _timestamp(attempt.get("reserved_at"))
            finished = _timestamp(attempt.get("finished_at") or attempt.get("stopped_at"))
            session = attempt.get("session_id")
            if started and reserved and reserved <= started:
                windows["reservation"].append((reserved, started))
            elif session or started or attempt.get("phase") == "reserved" or attempt.get("writer_unconfirmed"):
                windows["missing_reservations"] += 1
            if started and finished and started <= finished and session:
                key = (task_id, attempt["attempt_id"])
                windows["worker"].append((started, finished, phases.get(key, "unattributed"), session))
            elif (session or started or attempt.get("writer_unconfirmed")
                  or attempt.get("phase") in ("running", "implemented", "integrated")):
                windows["incomplete_attempts"] += 1


def _windows(state: dict) -> dict:
    """Construct confirmed worker and reviewer intervals."""
    windows = {"worker": [], "reviewer": [], "reservation": [], "incomplete_attempts": 0,
               "missing_reservations": 0}
    if state["mode"] == "increment":
        _increment_workers(state, windows)
    else:
        open_work = {}
        for event in state["history"]:
            task, at = event.get("task"), _timestamp(event.get("at"))
            if event["event"] in ("start", "fix-start") and task:
                phase = "initial_implementation" if event["event"] == "start" else "fix_implementation"
                open_work[task] = (phase, at)
            elif event["event"] in ("submit", "resubmit") and task in open_work:
                phase, begin = open_work.pop(task)
                windows["worker"].append((begin, at, phase, None))
    for task in state["tasks"].values():
        for review in task["reviews"]:
            begin, end = _timestamp(review.get("started_at")), _timestamp(review.get("finished_at"))
            phase = "initial_review" if review.get("type") == "full" and review["id"] == "R01" else (
                "delta_review" if review.get("type") == "delta" else "full_rereview")
            windows["reviewer"].append((begin, end, phase, review.get("reviewer_session")))
    for review in state["integration"]["reviews"]:
        v2 = state["mode"] == "increment"
        begin = _timestamp(review.get("registered_at" if v2 else "started_at"))
        end = _timestamp(review.get("finished_at"))
        if v2 and not (begin and end and begin <= end):
            # A reservation or interrupted session has no confirmed activity interval.
            continue
        if not v2 or review.get("reviewer_session"):
            windows["reviewer"].append((begin, end, "integration_review", review.get("reviewer_session")))
    return windows


def _phase_for(at, role: str, windows: dict, prepared_at, closing_at, session: str | None = None) -> str:
    if at is None:
        return "unattributed"
    if prepared_at and at < prepared_at:
        return "planning_and_package_generation"
    if role in ("worker", "reviewer"):
        matching = {phase for begin, end, phase, worker in windows[role]
                    if (session is None or session == worker)
                    and begin and at >= begin and (end is None or at <= end)}
        return matching.pop() if len(matching) == 1 else "unattributed"
    if closing_at and at >= closing_at:
        return "closeout"
    return "orchestration"


def _worker_activity(windows: dict, start, end) -> dict:
    workers_at, phase_seconds = {}, {}
    for begin, finish, phase, session in windows["worker"]:
        left, right = max(begin, start), min(finish, end)
        if left < right:
            phase_seconds[phase] = phase_seconds.get(phase, 0) + (right - left).total_seconds()
            starts = workers_at.setdefault(left, {})
            ends = workers_at.setdefault(right, {})
            starts[session] = starts.get(session, 0) + 1
            ends[session] = ends.get(session, 0) - 1
    active = {}
    peak = overlap = worker_seconds = wall = 0
    prior = start
    for at, changes in sorted(workers_at.items()):
        duration = (at - prior).total_seconds()
        worker_seconds += duration * len(active)
        if active:
            wall += duration
        if len(active) >= 2:
            overlap += duration
        for session, change in changes.items():
            count = active.get(session, 0) + change
            if count:
                active[session] = count
            else:
                active.pop(session, None)
        peak = max(peak, len(active))
        prior = at
    incomplete = windows["incomplete_attempts"]
    measured = bool(windows["worker"])
    reservations = windows["reservation"]
    wait = sum(max(0, (min(finish, end) - max(begin, start)).total_seconds())
               for begin, finish in reservations)
    return {
        "status": "partial" if measured and incomplete else "measured" if measured else "unavailable",
        "confirmed_intervals": len(windows["worker"]), "incomplete_attempts": incomplete,
        "peak_workers": peak if measured else None,
        "overlap_seconds": round(overlap, 6) if measured else None,
        "active_worker_seconds": round(worker_seconds, 6) if measured else None,
        "active_wall_seconds": round(wall, 6) if measured else None,
        "active_seconds_by_phase": {phase: round(seconds, 6) for phase, seconds in sorted(phase_seconds.items())}
                                   if measured else None,
        "reservation_wait_seconds": round(wait, 6) if reservations else None,
        "reservation_status": ("partial" if windows["missing_reservations"] else "measured")
                              if reservations else "unavailable",
    }


def _acceptance_matches(state: dict) -> bool:
    acceptance = state["acceptance"]
    if not acceptance.get("ref") or not acceptance.get("snapshot"):
        return False
    if state["mode"] != "increment":
        return acceptance["snapshot"] == state.get("completion_snapshot")
    integration = state["integration"]
    return (acceptance.get("commit") == integration.get("commit")
            and acceptance.get("tree") == integration.get("tree")
            and acceptance.get("plan_revision") == state["plan_revision"])


def _workflow_stats(state: dict, windows: dict, start, end, accepted) -> dict:
    tasks = state["tasks"].values()
    reviewed = [t for t in tasks if any(r.get("verdict") in ("PASS", "FAIL") for r in t["reviews"])]
    first_pass = [t for t in reviewed
                  if next(r["verdict"] for r in t["reviews"] if r.get("verdict") in ("PASS", "FAIL")) == "PASS"]
    reviews = state["integration"]["reviews"]
    stats = {
        "tasks_total": len(state["tasks"]),
        "accepted_tasks": sum(1 for t in tasks if t["phase"] == "completed"),
        "review_cycles": sum(1 for t in tasks for r in t["reviews"] if r.get("verdict") in ("PASS", "FAIL")),
        "fix_attempts": sum(t["attempts"]["fix"] for t in tasks),
        "escalations": sum(t["attempts"]["escalations"] for t in tasks),
        "blocked_tasks": sum(1 for t in tasks if t["phase"] == "blocked"),
        "first_pass_review_rate": round(len(first_pass) / len(reviewed), 3) if reviewed else None,
        "integration_reviews": len(reviews),
        "elapsed_to_acceptance_seconds": round((accepted - start).total_seconds(), 6) if accepted else None,
    }
    if state["mode"] == "increment":
        decisions = [r["verdict"] for r in reviews
                     if r.get("final", True) and r.get("verdict") in ("APPROVED", "BLOCKED")]
        integrated = sum(t["phase"] == "integrated" for t in tasks)
        accepted_candidate = accepted is not None or state["status"] == "completed" or _acceptance_matches(state)
        stats.update(integrated_tasks=integrated, accepted_tasks=integrated if accepted_candidate else 0,
                     review_cycles=len(decisions), first_pass_review_rate=float(decisions[0] == "APPROVED") if decisions else None,
                     first_pass_approved=decisions[0] == "APPROVED" if decisions else None,
                     worker_activity=_worker_activity(windows, start, accepted or end))
    return stats


def _cost(ctx: Ctx, by_model: dict) -> dict:
    pricing = ctx.cfg["metrics"].get("pricing") or {}
    if not pricing:
        return {"status": "unavailable", "reason": "metrics.pricing not configured"}
    total = 0.0
    missing = []
    for model, usage in by_model.items():
        price = pricing.get(model)
        if not isinstance(price, dict):
            missing.append(model)
            continue
        uncached = usage["input_tokens"] - usage["cached_input_tokens"]
        total += (uncached * float(price.get("input", 0)) + usage["cached_input_tokens"] *
                  float(price.get("cached_input", price.get("input", 0))) +
                  usage["output_tokens"] * float(price.get("output", 0))) / 1_000_000
    out = {"status": "estimated" if not missing else "partial", "api_cost_estimate": round(total, 4),
           "currency": ctx.cfg["metrics"].get("currency", "USD")}
    if missing:
        out["unpriced_models"] = missing
    return out




def _init_metadata(pkg: Path) -> dict:
    try:
        value = json.loads((pkg / "execution/init.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def collect(ctx: Ctx, pkg: Path, state: dict, since: str | None = None, *, closing=False) -> dict:
    init = _init_metadata(pkg)
    created = _timestamp(init.get("created_at")) or _timestamp(state.get("created_at"))
    end = _require_timestamp(now_iso(precise=True), "collection time")
    start = _require_timestamp(since, "--since") if since is not None else (
        _timestamp(init.get("metrics_since")) or created
    )
    if start is None or start > end:
        raise AidfError("metrics start must be a timestamp at or before collection")
    acceptance = state["acceptance"]
    accepted = None
    boundary = None
    if acceptance["required"]:
        if _acceptance_matches(state):
            accepted = _timestamp(acceptance.get("at"))
            boundary = "user_acceptance" if accepted is not None else None
    elif (closing or state["status"] == "completed") and not (state.get("closeout") or {}).get("override"):
        closeout = state.get("closeout") or {}
        accepted = _timestamp(closeout.get("metrics_collected_at") or closeout.get("at")) or end
        boundary = "technical_closeout"
    if accepted is not None and not start <= accepted <= end:
        accepted, boundary = None, None

    registered = _registrations(state)
    coverage = []
    if not any(info["roles"] & {"main", "planner", "orchestrator"} for info in registered.values()):
        coverage.append("no main, planner or orchestrator session is registered")
    if since is None and not init.get("metrics_since"):
        coverage.append("window starts at package creation; earlier planning may be excluded")
    windows = _windows(state)
    prepared = _timestamp(next((e["at"] for e in state["history"] if e["event"] == "prepare"), None))

    def phase_for(sid, at):
        roles = registered[sid]["roles"]
        if "worker" in roles and "reviewer" in roles:
            return "unattributed"
        if "worker" in roles:
            role = "worker"
        elif "reviewer" in roles:
            role = "reviewer"
        else:
            role = "main"
        return _phase_for(at, role, windows, prepared, accepted,
                          sid if state["mode"] == "increment" else None)

    return {
        "execution_id": state["execution_id"], "mode": state["mode"], "status": state["status"],
        "framework_version": state["framework_version"], "collected_at": end.isoformat(),
        "window": {"start": start.isoformat(), "end": end.isoformat(),
                   "accepted_at": accepted.isoformat() if accepted else None,
                   "acceptance_boundary": boundary},
        "duration_seconds": int((end - created).total_seconds()) if created else None,
        "workflow": _workflow_stats(state, windows, start, end, accepted),
        **_collect_usage(ctx, registered, start, end, accepted, phase_for, coverage),
    }


def collect_direct(ctx: Ctx, session_ids: list[str], since: str | None, until: str | None) -> dict:
    start = _require_timestamp(since, "--since")
    end = _require_timestamp(until, "--until")
    if end < start:
        raise AidfError("--until must be at or after --since")
    registered = {sid: {"roles": {"main"}, "model": None} for sid in session_ids}
    return {
        "mode": "direct",
        "window": {"start": start.isoformat(), "end": end.isoformat(),
                   "accepted_at": end.isoformat(), "acceptance_boundary": "explicit_end"},
        **_collect_usage(ctx, registered, start, end, end),
    }
