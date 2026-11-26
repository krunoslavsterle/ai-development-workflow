"""Task-level operations: ready-task selection, transitions, sessions, snapshots, checkpoints, resume."""

from __future__ import annotations

from contextlib import nullcontext
import tomllib
from pathlib import Path

from . import framework_version, gitops
from .common import AidfError, atomic_write_text, dump, now_iso, safe_join, split_front_matter
from .config import REASONING_LEVELS, is_worker, model_profile
from .manifest import resolve_ref, validate_manifest
from .packages import (
    Ctx, completion_issue, integration_review_issue, load_prepared_plan,
    locate, pending_sync_ids, plan_issues, read_writer, require_writer, validation_guard,
)
from .state import (
    FAILURE_CAUSES, TASK_EVENTS, check_package_running, evidence_gate, guard_phase, has_validation_finding, invalidate_package_completion, latest_review,
    load_state, missing_validation, mutate, next_action_for, package_gate_steps, record, review_required, set_phase, task_gate_steps,
)

IN_PROGRESS = ("implementing", "awaiting_review", "reviewing", "changes_requested", "fixing", "validating")


# --------------------------------------------------------------------------- paths

def result_ref(mode: str, task_id: str) -> str:
    return "execution/result.md" if mode == "standalone" else f"execution/results/{task_id}.md"


def review_ref(mode: str, task_id: str, round_no: int, batch: str | None = None) -> str:
    if batch:
        return f"execution/reviews/batch-{batch}-R{round_no:02d}.md"
    if mode == "standalone":
        return f"execution/reviews/R{round_no:02d}.md"
    return f"execution/reviews/{task_id}-R{round_no:02d}.md"


def _resolve_task_id(state: dict, task_id: str | None) -> str:
    if task_id:
        if task_id not in state["tasks"]:
            raise AidfError(f"unknown task: {task_id}")
        return task_id
    if len(state["tasks"]) == 1:
        return next(iter(state["tasks"]))
    raise AidfError("task id required for a package with several tasks")


# --------------------------------------------------------------------------- model resolution

def spawn_parameters(ctx: Ctx, agent: str, reasoning: str) -> dict:
    """Resolve the native Codex spawn parameters for a logical agent/profile.

    Generic agent files do not lock a model; the selection is passed explicitly
    at spawn time (`model`, `reasoning_effort`). A missing mapping is reported,
    never silently replaced.
    """
    profile = model_profile(ctx.cfg, agent)
    supported = profile["reasoning"]
    effective = reasoning
    notes = []
    if supported and reasoning not in supported:
        policy = ctx.cfg["models"]["fallback"]
        higher = [lvl for lvl in REASONING_LEVELS[REASONING_LEVELS.index(reasoning) + 1:] if lvl in supported]
        if policy == "escalate" and higher:
            effective = higher[0]
            notes.append(f"reasoning '{reasoning}' unsupported for {agent}; escalated to '{effective}'")
        elif policy == "parent":
            effective = None
            notes.append(f"reasoning '{reasoning}' unsupported for {agent}; inheriting the runtime default")
        else:
            raise AidfError(f"reasoning '{reasoning}' is not available for {agent} "
                            f"(supported: {', '.join(supported)}); re-plan or change models.profiles")
    model = profile["model"]
    agent_file = ctx.root / ".codex/agents" / f"{agent}.toml"
    if agent_file.is_file():
        try:
            agent_settings = tomllib.loads(agent_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise AidfError(f"cannot read configuration for agent '{agent}': {exc}") from exc
        for key, wanted in (("model", model), ("model_reasoning_effort", effective)):
            locked = agent_settings.get(key)
            if locked is not None and wanted is not None and locked != wanted:
                raise AidfError(f"agent '{agent}' locks {key} to '{locked}', but the assignment requires '{wanted}'")
        model = agent_settings.get("model", model)
        effective = agent_settings.get("model_reasoning_effort", effective)
    params = {"agent_type": agent, "fork_turns": "none", "reasoning_effort": effective}
    if model:
        params["model"] = model
    else:
        notes.append(f"no model mapped for {agent} in models.profiles; the runtime default subagent/parent "
                     "model will be used")
    if notes:
        params["notes"] = notes
    return params


def _worker_assignment(ctx: Ctx, state: dict, task_id: str, *, same_task: bool = False) -> tuple[dict, dict | None]:
    task = state["tasks"][task_id]
    spawn = spawn_parameters(ctx, task["worker"], task["reasoning"])
    session = state["sessions"]["workstreams"].get(task["workstream"])
    if not session or session.get("status") != "active" or session["agent"] != task["worker"]:
        return spawn, None
    if same_task and session["session_id"] != task["worker_session"]:
        return spawn, None
    model = spawn.get("model")
    effort = spawn["reasoning_effort"]
    model_matches = (session.get("model") == model if model is not None
                     else session.get("requested_model") is None)
    effort_matches = (session.get("reasoning") == effort if effort is not None
                      else session.get("requested_reasoning") is None)
    if model_matches and effort_matches and not _was_reviewer(state, task_id, session["session_id"]):
        return spawn, session
    return spawn, None


# --------------------------------------------------------------------------- next / task info

def _deps_status(state: dict, task_id: str, manifest_resolved: dict | None) -> list[str]:
    deps = (manifest_resolved or {}).get(task_id, {}).get("depends_on", [])
    return [d for d in deps if state["tasks"].get(d, {}).get("phase") != "completed"]


def _task_paths(ctx: Ctx, pkg: Path, rt: dict) -> dict:
    def rel(ref: str) -> str:
        return ctx.rel(resolve_ref(ctx.root, pkg, ref, ctx.exec_root))
    return {
        "specification": rel(rt["specification"]),
        "required_context": [rel(r) for r in rt["required_context"]],
        "optional_context": [rel(r) for r in rt["optional_context"]],
    }


def task_brief(ctx: Ctx, pkg: Path, mode: str, state: dict, rt: dict, task_id: str) -> dict:
    task = state["tasks"][task_id]
    profile = ctx.cfg["validation"]["profiles"].get(task["validation_profile"] or "") or {"steps": []}
    brief = {
        "execution_id": state["execution_id"],
        "task": task_id,
        "phase": task["phase"],
        "workstream": task["workstream"],
        **_task_paths(ctx, pkg, rt),
        "result_ref": ctx.rel(pkg / result_ref(mode, task_id)),
        "worker_validation_steps": [s["name"] for s in profile["steps"] if s["owner"] == "worker"],
    }
    worker_skill = ((ctx.cfg["agents"]["extensions"] or {}).get(task["worker"]) or {}).get("skill")
    if worker_skill:
        brief["skill"] = worker_skill
    if rt.get("scope"):
        brief["scope"] = rt["scope"]
    return brief


def next_tasks(ctx: Ctx, execution_id: str, show_all: bool) -> dict:
    pkg, mode = locate(ctx, execution_id)
    state = load_state(pkg)
    out: dict = {"ok": True, "execution_id": execution_id, "status": state["status"]}
    if state["status"] == "completed":
        return {**out, "action": "cleanup"}
    manifest = load_prepared_plan(ctx, pkg, mode, state)
    resolved = manifest["_resolved"]
    if state["status"] in ("paused", "blocked", "prepared"):
        out["action"] = {"prepared": "aidf package <id> start", "paused": "aidf package <id> resume",
                         "blocked": "resolve package blocker, then resume"}[state["status"]]
        if state["blocker"]:
            out["blocker"] = state["blocker"]
        return out
    if all(t["phase"] == "completed" for t in state["tasks"].values()):
        return {**out, **_next_package_action(ctx, state, manifest)}
    review_phases = ("awaiting_review", "reviewing", "validating")
    snapshot = ctx.snapshot() if any(t["phase"] in review_phases for t in state["tasks"].values()) else None
    actions = []
    waiting_actions = []
    batches = _review_batches(resolved)
    for task_id in state["task_order"]:
        task = state["tasks"][task_id]
        phase = task["phase"]
        if phase not in IN_PROGRESS and phase != "blocked":
            continue
        if resolved[task_id]["review_policy"] == "batch" and phase in ("awaiting_review", "reviewing"):
            continue
        waiting = _deps_status(state, task_id, resolved) if phase == "changes_requested" else []
        if waiting:
            waiting_actions.append({"task": task_id, "phase": phase, "action": "wait", "waiting_for": waiting})
        else:
            actions.append({"task": task_id, "phase": phase, **_next_task_action(ctx, task, snapshot)})
    for batch, members in batches.items():
        phases = [state["tasks"][tid]["phase"] for tid in members]
        if all(phase == "awaiting_review" for phase in phases):
            if any(state["tasks"][tid]["current_snapshot"] == snapshot for tid in members):
                actions.append({"batch": batch, "tasks": members, "action": "batch review-start"})
            else:
                actions.append({"task": members[-1], "action": "resubmit", "reason": "snapshot changed"})
        elif all(phase == "reviewing" for phase in phases):
            if any(state["tasks"][tid]["current_snapshot"] != snapshot for tid in members):
                actions.append({"batch": batch, "tasks": members, "action": "resubmit", "reason": "snapshot changed"})
            else:
                actions.append({"batch": batch, "tasks": members, "action": "review-verdict"})
        elif all(phase in ("reviewing", "awaiting_review") for phase in phases):
            actions.append({"batch": batch, "tasks": members, "action": "resubmit", "reason": "batch round was interrupted"})
        elif "awaiting_review" in phases and all(phase in ("awaiting_review", "completed") for phase in phases):
            completed = [tid for tid in members if state["tasks"][tid]["phase"] == "completed"]
            actions.append({"batch": batch, "tasks": completed, "action": "reopen-task",
                            "reason": "all batch members must be submitted for the next review"})
        elif show_all and "awaiting_review" in phases:
            waiting_actions.append({"batch": batch, "tasks": members, "action": "wait-for-batch"})
    for task_id in state["task_order"]:
        task = state["tasks"][task_id]
        if task["phase"] != "pending":
            continue
        waiting = _deps_status(state, task_id, resolved)
        if waiting:
            if show_all:
                waiting_actions.append({"task": task_id, "phase": "pending", "action": "wait", "waiting_for": waiting})
            continue
        entry = {"task": task_id, "phase": "pending", "action": "start",
                 "worker": task["worker"], "reasoning": task["reasoning"], "workstream": task["workstream"]}
        _, compatible = _worker_assignment(ctx, state, task_id)
        if compatible and resolved[task_id]["reuse_worker"]:
            entry["reuse_session"] = compatible["session_id"]
        actions.append(entry)
    if show_all:
        actions.extend(waiting_actions)
    if not actions:
        return {**out, "action": "no task is actionable (check blockers/dependencies)"}
    out["next"] = actions if show_all else actions[0]
    return out


def _review_batches(resolved: dict) -> dict:
    batches: dict[str, list[str]] = {}
    for task_id, rt in resolved.items():
        if rt["review_policy"] == "batch":
            batches.setdefault(rt["review_batch"], []).append(task_id)
    return batches


def _next_task_action(ctx: Ctx, task: dict, snapshot: str | None) -> dict:
    phase = task["phase"]
    if phase in ("awaiting_review", "reviewing", "validating") and task["current_snapshot"] != snapshot:
        return {"action": "resubmit", "reason": "snapshot changed"}
    if phase == "reviewing":
        return {"action": "review-verdict"}
    if phase == "changes_requested" and task["attempts"]["fix"] < task["attempts"]["max_fix"]:
        return {"action": "fix-start"}
    if phase == "validating":
        if review_required(task) and not (latest_review(task) or {}).get("reviewer_session"):
            return {"action": "resubmit", "reason": "review has no recorded reviewer session"}
        profile = task["validation_profile"]
        steps = missing_validation(task, profile, task_gate_steps(ctx.cfg, task), snapshot)
        if steps:
            return {"action": "run-validation", "profile": profile,
                    "steps": [{"name": step["name"], "owner": step["owner"]} for step in steps]}
        covered = {f"V-{step['name']}" for step in task_gate_steps(ctx.cfg, task)
                   if has_validation_finding(task, step)}
        unresolved = set(task["outstanding_findings"]) - covered
        if unresolved:
            return {"action": "block", "reason": "unresolved findings", "findings": sorted(unresolved)}
        return {"action": "complete"}
    return {"action": next_action_for(task)}


def _next_package_action(ctx: Ctx, state: dict, manifest: dict) -> dict:
    snapshot = ctx.snapshot()
    reason = completion_issue(state, snapshot)
    if reason:
        action = "reopen-package" if state["status"] == "awaiting_acceptance" else "reopen-task"
        return {"action": action, "reason": reason}
    integration = state["integration"]
    profile, steps = package_gate_steps(ctx.cfg, state, manifest)
    missing = missing_validation(integration, profile, steps, snapshot)
    if missing:
        return {"action": "integration-validation", "profile": profile,
                "steps": [{"name": step["name"], "owner": step["owner"]} for step in missing]}
    integration_problem = integration_review_issue(state, snapshot)
    if integration_problem:
        if state["status"] == "awaiting_acceptance":
            return {"action": "reopen-package", "reason": integration_problem}
        last = integration["reviews"][-1] if integration["reviews"] else {}
        if not last.get("superseded") and last.get("target") == snapshot:
            if last["verdict"] is None:
                return {"action": "integration-review-verdict", "review_ref": last["ref"]}
            if last["verdict"] == "FAIL":
                return {"action": "reopen-task", "finding_ids": integration["outstanding_findings"]}
        return {"action": "integration-review-start"}
    if state["acceptance"]["required"]:
        if state["status"] == "running":
            return {"action": "await-acceptance", "snapshot_ref": snapshot}
        if not state["acceptance"].get("ref"):
            return {"action": "accept", "snapshot_ref": snapshot}
        if state["acceptance"].get("snapshot") != snapshot:
            return {"action": "reopen-package", "reason": "accepted snapshot differs from the working tree"}
    pending = pending_sync_ids(state)
    if pending:
        return {"action": "sync", "pending_sync": pending}
    return {"action": "closeout"}


def task_info(ctx: Ctx, execution_id: str, task_id: str | None) -> dict:
    pkg, mode = locate(ctx, execution_id)
    state = load_state(pkg)
    manifest = load_prepared_plan(ctx, pkg, mode, state)
    task_id = _resolve_task_id(state, task_id)
    task = state["tasks"][task_id]
    rt = manifest["_resolved"][task_id]
    info = task_brief(ctx, pkg, mode, state, rt, task_id)
    info.update({
        "depends_on": rt["depends_on"],
        "waiting_for": _deps_status(state, task_id, manifest["_resolved"]),
        "worker": task["worker"], "reasoning": task["reasoning"],
        "reviewer": task["reviewer"], "reviewer_reasoning": task["reviewer_reasoning"],
        "review_policy": task["review_policy"], "validation_profile": task["validation_profile"],
        "attempts": task["attempts"], "worker_session": task["worker_session"],
        "reviewer_session": task["reviewer_session"], "outstanding_findings": task["outstanding_findings"],
        "last_review": latest_review(task), "next_action": next_action_for(task),
    })
    if task["blocker"]:
        info["blocker"] = task["blocker"]
    return {"ok": True, **info}


# --------------------------------------------------------------------------- transitions

def task_event(ctx: Ctx, execution_id: str, task_ids: list[str], event: str, opts: dict) -> dict:
    if event not in TASK_EVENTS:
        raise AidfError(f"unknown task event: {event}")
    pkg, mode = locate(ctx, execution_id)
    needs_writer = event in ("start", "submit", "resubmit", "fix-start", "complete", "review-start", "reopen")
    snapshot_needed = event in ("submit", "resubmit", "review-start", "review-pass", "review-fail", "complete")
    results = []
    with (validation_guard(ctx, execution_id) if event == "complete" else nullcontext()), mutate(pkg) as state:
        resolved = load_prepared_plan(ctx, pkg, mode, state)["_resolved"]
        if needs_writer:
            require_writer(ctx, execution_id)
        current = ctx.snapshot() if snapshot_needed else None
        if not task_ids:
            task_ids = [_resolve_task_id(state, None)]
        for task_id in task_ids:
            if task_id not in state["tasks"]:
                raise AidfError(f"unknown task: {task_id}")
        if TASK_EVENTS[event][1]:
            check_package_running(state, event)
        if event.startswith("review-"):
            _check_batch(state, resolved, task_ids)
        for task_id in task_ids:
            guard_phase(task_id, state["tasks"][task_id], event)
        review_round = None
        if event == "review-start":
            session_id = opts.get("session")
            if session_id:
                _require_independent_reviewer(state, task_ids, session_id)
            else:
                sessions = {state["tasks"][tid]["reviewer_session"] for tid in task_ids}
                if len(sessions) == 1 and all(resolved[tid]["reuse_reviewer"] for tid in task_ids):
                    candidate = next(iter(sessions))
                    if candidate and candidate not in _worker_sessions(state, task_ids):
                        session_id = candidate
            opts = {**opts, "session": session_id}
            review_round = _new_task_review_round(pkg, mode, state, resolved, task_ids)
        elif event in ("review-pass", "review-fail"):
            rounds = [latest_review(state["tasks"][tid]) for tid in task_ids]
            review = rounds[0]
            if any(entry is None or entry.get("verdict") is not None or
                   any(entry[key] != review[key] for key in ("id", "ref", "target"))
                   for entry in rounds):
                raise AidfError("tasks do not share an open review round; resubmit and start a new review")
            for entry in rounds:
                _require_independent_reviewer(state, task_ids, entry.get("reviewer_session"))
            if any(entry["reviewer_session"] != review["reviewer_session"] for entry in rounds):
                raise AidfError("batch tasks must share a reviewer session")
            verdict = "PASS" if event == "review-pass" else "FAIL"
            findings = _read_review_result(
                pkg, state, review, sorted(task_ids), current, verdict, opts.get("findings"),
            )
            opts = {**opts, "findings": findings}
        for task_id in task_ids:
            task = state["tasks"][task_id]
            handler = _HANDLERS[event]
            result = handler(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, review_round)
            task["next_action"] = next_action_for(task)
            result.setdefault("phase", task["phase"])
            result.setdefault("next_action", task["next_action"])
            results.append(result)
    if len(results) == 1:
        return {"ok": True, "execution_id": execution_id, **results[0]}
    return {"ok": True, "execution_id": execution_id, "tasks": results}


def _check_batch(state: dict, resolved: dict, task_ids: list[str]) -> None:
    batches = {resolved[t]["review_batch"] for t in task_ids if resolved[t]["review_policy"] == "batch"}
    if len(task_ids) > 1 and (len(batches) != 1 or any(resolved[t]["review_policy"] != "batch" for t in task_ids)):
        raise AidfError("several tasks can only be reviewed together as one review batch")
    if batches:
        batch = next(iter(batches))
        members = sorted(_review_batches(resolved)[batch])
        if sorted(task_ids) != members:
            raise AidfError(f"batch '{batch}' must be reviewed together: {', '.join(members)}")


def _new_task_review_round(pkg: Path, mode: str, state: dict, resolved: dict, task_ids: list[str]) -> dict:
    first = task_ids[0]
    batch = resolved[first]["review_batch"] if resolved[first]["review_policy"] == "batch" else None
    previous_rounds = [int(review["id"][1:]) for tid in task_ids for review in state["tasks"][tid]["reviews"]]
    number = max(previous_rounds, default=0) + 1
    ref = review_ref(mode, first, number, batch)
    if batch:
        prior_refs = {review["ref"] for task in state["tasks"].values() for review in task["reviews"]}
        while ref in prior_refs or (pkg / ref).exists():
            number += 1
            ref = review_ref(mode, first, number, batch)
    return {"id": f"R{number:02d}", "ref": ref}


def _review_metadata(state: dict, review: dict, scope: list[str] | str) -> dict:
    return {"execution_id": state["execution_id"], "review_id": review["id"], "tasks": scope,
            "reviewed_snapshot": review["target"]}


def _read_review_result(pkg: Path, state: dict, review: dict, scope: list[str] | str,
                        current: str, verdict: str, requested_findings: list[str] | None) -> list[str]:
    if current != review["target"]:
        raise AidfError("working tree changed during the review; the review is not bound to the current snapshot",
                        reviewed=review["target"], current=current)
    path = safe_join(pkg, review["ref"])
    if not path.is_file():
        raise AidfError(f"review result missing: {review['ref']}")
    try:
        metadata, _ = split_front_matter(path.read_text(encoding="utf-8"))
    except (AidfError, OSError, UnicodeError) as exc:
        raise AidfError(f"cannot read review front matter at {review['ref']}: {exc}") from exc
    if not metadata:
        raise AidfError(f"review result requires YAML front matter: {review['ref']}")
    for key, expected in _review_metadata(state, review, scope).items():
        actual = metadata.get(key)
        # Task ordering in a batch does not change its scope.
        if key == "tasks" and isinstance(actual, list) and all(isinstance(tid, str) for tid in actual):
            actual = sorted(actual)
        if actual != expected:
            raise AidfError(f"review front matter {key} does not match the active round", expected=expected)
    if metadata.get("verdict") != verdict:
        raise AidfError(f"review front matter verdict does not match requested {verdict}")
    findings = metadata.get("blocking_finding_ids")
    if not isinstance(findings, list) or not all(isinstance(fid, str) and fid.strip() for fid in findings):
        raise AidfError("review front matter blocking_finding_ids must be a list of finding IDs")
    if len(findings) != len(set(findings)):
        raise AidfError("review front matter blocking_finding_ids contains duplicates")
    if bool(findings) != (verdict == "FAIL"):
        requirement = "nonempty" if verdict == "FAIL" else "empty"
        raise AidfError(f"review front matter blocking_finding_ids must be {requirement} for {verdict}")
    if requested_findings is not None and set(requested_findings) != set(findings):
        raise AidfError("--findings does not match review front matter blocking_finding_ids")
    return findings


def _worker_sessions(state: dict, task_ids: list[str]) -> set[str]:
    sessions = {entry["session_id"] for entry in state["sessions"]["workstreams"].values()
                if entry.get("status") == "active" and entry.get("session_id")}
    sessions.update(state["tasks"][task_id]["worker_session"] for task_id in task_ids)
    sessions.update(event["session"] for event in state["history"]
                    if event.get("event") == "session" and event.get("role") == "worker"
                    and event.get("task") in task_ids and event.get("session"))
    sessions.discard(None)
    return sessions


def _require_independent_reviewer(state: dict, task_ids: list[str], session_id: str | None) -> None:
    if not session_id:
        raise AidfError("register the reviewer session for this round before recording a verdict")
    if session_id in _worker_sessions(state, task_ids):
        raise AidfError("reviewer session must be independent of current and previous worker sessions")


def _was_reviewer(state: dict, task_id: str, session_id: str) -> bool:
    task = state["tasks"][task_id]
    reviews = task["reviews"] + state["integration"]["reviews"]
    return (
        session_id == task["reviewer_session"]
        or any(review.get("reviewer_session") == session_id for review in reviews)
        or any(event.get("task") == task_id and event.get("event") == "session"
               and event.get("role") == "reviewer" and event.get("session") == session_id
               for event in state["history"])
    )


def _assign_worker(state: dict, task_id: str, session_id: str,
                   model: str | None = None, reasoning: str | None = None) -> None:
    task = state["tasks"][task_id]
    if _was_reviewer(state, task_id, session_id):
        raise AidfError("worker session must be independent of the reviewer sessions for this task")
    task.update(worker_session=session_id, actual_model=model, actual_reasoning=reasoning)
    record(state, "session", task_id, role="worker", session=session_id, model=model, reasoning=reasoning)


def _bind_reviewer(review: dict, session_id: str) -> None:
    if review.get("reviewer_session") not in (None, session_id):
        raise AidfError("reviewer session is already bound to this round; start a new review to replace it")
    review["reviewer_session"] = session_id


def _start(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, _round):
    waiting = _deps_status(state, task_id, resolved)
    if waiting:
        raise AidfError(f"task {task_id} has unfinished dependencies: {', '.join(waiting)}")
    task["attempts"]["implementation"] += 1
    # Include changes made between tasks in the next full review.
    baseline = next((event["snapshot"] for event in reversed(state["history"])
                     if event["event"] == "complete" and event.get("snapshot")), state["baseline_snapshot"])
    task["start_snapshot"] = task["start_snapshot"] or baseline
    set_phase(state, task_id, task, "implementing", "start")
    brief = task_brief(ctx, pkg, mode, state, resolved[task_id], task_id)
    spawn, session = _worker_assignment(ctx, state, task_id)
    if session and resolved[task_id]["reuse_worker"]:
        brief["reuse_session"] = session["session_id"]
        _assign_worker(state, task_id, session["session_id"], session.get("model"), session.get("reasoning"))
    else:
        task.update(worker_session=None, actual_model=None, actual_reasoning=None)
        brief["spawn"] = spawn
    brief["start_snapshot"] = task["start_snapshot"]
    return brief


def _submit(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, _round):
    if review_required(task) and not task["worker_session"] and (
            task["phase"] in ("implementing", "fixing") or current != task["current_snapshot"]):
        raise AidfError("register the worker session before submitting work for independent review")
    ref = result_ref(mode, task_id)
    if not (pkg / ref).is_file():
        raise AidfError(f"worker result missing: {ref}")
    base = task["start_snapshot"]
    changes = gitops.changed_files(ctx.root, base, current) if base else []
    scope = resolved[task_id].get("scope") or []
    outside = [c["path"] for c in changes if scope and not gitops.matches_any(c["path"], scope)]
    task["touched_files"] = sorted({*task["touched_files"], *(c["path"] for c in changes)})
    task["current_snapshot"] = current
    task["result_ref"] = ref
    task["failure_cause"] = None
    target = "awaiting_review" if review_required(task) else "validating"
    set_phase(state, task_id, task, target, "submit", snapshot=current)
    out = {"task": task_id, "snapshot_ref": current, "result_ref": ctx.rel(pkg / ref), "changed_files": len(changes)}
    if not changes:
        out["warning"] = "no file changes since the task started"
    if outside:
        out["outside_scope"] = outside
    return out


def _resubmit(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, _round):
    review = latest_review(task)
    if task["phase"] == "reviewing" and review and review["verdict"] is None:
        review["verdict"] = "ABORTED"
        review["finished_at"] = now_iso()
    return _submit(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, _round)


def _review_start(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, review_round):
    member_snapshots = {state["tasks"][t]["current_snapshot"] for t in task_ids}
    if current not in member_snapshots:
        raise AidfError(f"working tree changed since task {task_id} was submitted; resubmit first",
                        submitted=task["current_snapshot"], current=current)
    task["current_snapshot"] = current  # a batch is reviewed at the latest member snapshot
    prev = next((review for review in reversed(task["reviews"]) if review["verdict"] in ("PASS", "FAIL")), None)
    rereview = opts.get("full") and "full" or resolved[task_id]["rereview"]
    review_type = "full"
    base = task["start_snapshot"]
    reason = None
    if prev and rereview == "delta" and task["last_reviewed_snapshot"]:
        if gitops.object_exists(ctx.root, task["last_reviewed_snapshot"]):
            review_type = "delta"
            base = task["last_reviewed_snapshot"]
        else:
            reason = "previous reviewed snapshot is unavailable; delta baseline not reliable"
    if opts.get("full") and prev:
        reason = opts.get("reason") or "full re-review requested"
    task["attempts"]["reviews"] += 1
    entry = {**review_round, "type": review_type, "base": base, "target": current,
             "verdict": None, "started_at": now_iso()}
    if reason:
        entry["scope_expansion_reason"] = reason
    task["reviews"].append(entry)
    task["reviewer_session"] = opts.get("session")
    if task["reviewer_session"]:
        _bind_reviewer(entry, task["reviewer_session"])
    set_phase(state, task_id, task, "reviewing", "review-start", review=entry["id"])
    changes = gitops.changed_files(ctx.root, base, current)
    profile = ctx.cfg["validation"]["profiles"].get(task["validation_profile"] or "") or {"steps": []}
    out = {
        "task": task_id, "review_id": entry["id"], "review_type": review_type, "review_ref": ctx.rel(pkg / entry["ref"]),
        "review_policy": task["review_policy"],
        **_task_paths(ctx, pkg, resolved[task_id]),
        "baseline_snapshot": base, "reviewed_snapshot": current,
        "diff_command": f"git diff {base} {current}",
        "changed_files": [f"{c['change'][0].upper()} {c['path']}" for c in changes],
        "result_ref": ctx.rel(pkg / task["result_ref"]) if task["result_ref"] else None,
        "review_metadata": _review_metadata(state, entry, sorted(task_ids)),
    }
    if review_type == "delta":
        out["previous_review_ref"] = ctx.rel(pkg / prev["ref"])
        out["previous_blocking_findings"] = list(task["outstanding_findings"])
        if prev.get("disputed"):
            out["disputed_findings"] = prev["disputed"]
    if ctx.cfg["workflow"]["reviewer_runs_validation"]:
        out["reviewer_validation_steps"] = [s["name"] for s in profile["steps"] if s["owner"] == "reviewer"]
    reviewer_ext = (ctx.cfg["agents"]["extensions"] or {}).get(task["reviewer"]) or {}
    if reviewer_ext.get("skill"):
        out["skill"] = reviewer_ext["skill"]
    if task["reviewer_session"]:
        out["reuse_session"] = task["reviewer_session"]
    else:
        out["spawn"] = spawn_parameters(ctx, task["reviewer"], task["reviewer_reasoning"])
    if reason:
        out["scope_expansion_reason"] = reason
    return out


def _review_done(task: dict, current: str, verdict: str) -> dict:
    review = latest_review(task)
    review["verdict"] = verdict
    review["finished_at"] = now_iso()
    task["last_reviewed_snapshot"] = current
    return review


def _review_pass(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, _round):
    review = _review_done(task, current, "PASS")
    task["resolved_findings"] = sorted({*task["resolved_findings"], *task["outstanding_findings"]})
    task["outstanding_findings"] = []
    set_phase(state, task_id, task, "validating", "review-pass", review=review["id"])
    steps = [step["name"] for step in missing_validation(
        task, task["validation_profile"], task_gate_steps(ctx.cfg, task), current,
    )]
    return {"task": task_id, "review": review["id"], "verdict": "PASS",
            "remaining_validation": steps}


def _review_fail(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, _round):
    findings = opts["findings"]
    cause = opts.get("cause") or "implementation_defect"
    if cause not in FAILURE_CAUSES or cause == "unsupported_finding":
        raise AidfError(f"invalid failure cause for review-fail: {cause}")
    review = _review_done(task, current, "FAIL")
    review["blocking"] = findings
    previous = set(task["outstanding_findings"])
    repeated = sorted(previous.intersection(findings))
    task["resolved_findings"] = sorted({*task["resolved_findings"], *(previous - set(findings))})
    task["outstanding_findings"] = list(findings)
    task["failure_cause"] = cause
    phase, route = FAILURE_CAUSES[cause]
    out = {"task": task_id, "review": review["id"], "verdict": "FAIL", "review_ref": ctx.rel(pkg / review["ref"]),
           "blocking_finding_ids": findings, "failure_cause": cause, "route": route}
    if phase == "blocked":
        task["blocker"] = {"cause": cause, "reason": opts.get("reason") or f"review {review['id']}: {cause}",
                           "next_action": route, "at": now_iso()}
        task["resume_phase"] = "changes_requested"
        set_phase(state, task_id, task, "blocked", "review-fail", review=review["id"], cause=cause)
    else:
        set_phase(state, task_id, task, "changes_requested", "review-fail", review=review["id"], cause=cause)
    if repeated and task["attempts"]["fix"] > 0:
        out["repeated_findings"] = repeated
        out["stop_recommended"] = "the same findings failed again; do not retry without new information"
    if task["attempts"]["fix"] >= task["attempts"]["max_fix"] and phase != "blocked":
        out["budget"] = "fix budget exhausted; block the task with checkpoint and next action"
    return out


def _fix_start(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, _round):
    waiting = _deps_status(state, task_id, resolved)
    if waiting:
        raise AidfError(f"task {task_id} has unfinished dependencies: {', '.join(waiting)}")
    attempts = task["attempts"]
    if attempts["fix"] >= attempts["max_fix"]:
        raise AidfError(f"fix budget exhausted for {task_id} ({attempts['fix']}/{attempts['max_fix']}); "
                        "block the task (aidf task ... block) or obtain an explicit budget extension")
    attempts["fix"] += 1
    set_phase(state, task_id, task, "fixing", "fix-start", attempt=attempts["fix"])
    review = latest_review(task)
    out = {"task": task_id, "fix_attempt": f"{attempts['fix']}/{attempts['max_fix']}",
           "findings": task["outstanding_findings"], "result_ref": ctx.rel(pkg / result_ref(mode, task_id))}
    if review:
        out["review_ref"] = ctx.rel(pkg / review["ref"])
        out["message"] = (f"Resolve findings {', '.join(task['outstanding_findings'])} from "
                          f"{ctx.rel(pkg / review['ref'])} for task {task_id}.")
    if task["failure_cause"] == "misunderstood_requirement":
        out["note"] = "clarify the exact requirement in the message to the worker"
    spawn, session = _worker_assignment(ctx, state, task_id, same_task=True)
    if session:
        out["reuse_session"] = session["session_id"]
    else:
        task.update(worker_session=None, actual_model=None, actual_reasoning=None)
        out.update(_worker_handover(ctx, pkg, mode, state, task_id, resolved[task_id], spawn))
    return out


def _dispute(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, _round):
    findings = opts.get("findings") or []
    if not findings or not set(findings) <= set(task["outstanding_findings"]):
        raise AidfError("dispute requires --findings that are currently outstanding")
    review = latest_review(task)
    if review.get("disputed"):
        raise AidfError("findings of this review round were already disputed once; escalate to the user")
    review["disputed"] = findings
    set_phase(state, task_id, task, "awaiting_review", "dispute", findings=findings)
    return {"task": task_id, "disputed": findings,
            "next_action": "review-start; the reviewer must justify or withdraw the disputed findings"}


def _fail(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, _round):
    cause = opts.get("cause") or "implementation_defect"
    if cause not in FAILURE_CAUSES:
        raise AidfError(f"unknown failure cause: {cause}")
    phase, route = FAILURE_CAUSES[cause]
    task["failure_cause"] = cause
    note = opts.get("reason") or "validation failed"
    if opts.get("evidence"):
        task["outstanding_findings"] = [f"V-{opts['evidence']}"]
    if phase == "blocked":
        task["blocker"] = {"cause": cause, "reason": note, "next_action": route, "at": now_iso()}
        task["resume_phase"] = "changes_requested"
    set_phase(state, task_id, task, phase, "fail", cause=cause)
    return {"task": task_id, "failure_cause": cause, "route": route}


def _complete(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, _round):
    unmet = []
    if current != task["current_snapshot"]:
        unmet.append("working tree changed after the last submission")
    if review_required(task):
        review = latest_review(task)
        if not review or review.get("verdict") != "PASS":
            unmet.append("independent review has not passed")
        elif not review.get("reviewer_session"):
            unmet.append("review has no recorded reviewer session; resubmit for an independent review")
        elif task["last_reviewed_snapshot"] != current:
            unmet.append("the passing review does not cover the current snapshot")
    steps = task_gate_steps(ctx.cfg, task)
    unmet.extend(evidence_gate(task, task["validation_profile"], steps, current))
    verified = {f"V-{s['name']}" for s in steps if has_validation_finding(task, s)}
    unresolved = set(task["outstanding_findings"]) - verified
    if unresolved:
        unmet.append(f"outstanding findings: {', '.join(sorted(unresolved))}")
    if unmet:
        raise AidfError(f"task {task_id} cannot be completed", unmet=unmet)
    task["resolved_findings"] = sorted(set(task["resolved_findings"]) | verified)
    task["outstanding_findings"] = []
    task["completed_at"] = now_iso()
    task["blocker"] = None
    set_phase(state, task_id, task, "completed", "complete", snapshot=current)
    if all(member["phase"] == "completed" for member in state["tasks"].values()):
        state["completion_snapshot"] = current
    return {"task": task_id}


def _block(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, _round):
    if not opts.get("reason") or not opts.get("next_action"):
        raise AidfError("block requires --reason and --next-action")
    cause = opts.get("cause")
    if cause is not None and cause not in FAILURE_CAUSES:
        raise AidfError(f"unknown failure cause: {cause}")
    task["resume_phase"] = task["phase"]
    task["blocker"] = {"cause": cause, "reason": opts["reason"], "next_action": opts["next_action"],
                       "attempted": opts.get("attempted"), "at": now_iso()}
    set_phase(state, task_id, task, "blocked", "block", cause=cause)
    checkpoint = write_checkpoint(ctx, pkg, mode, state, task_id, resolved[task_id])
    return {"task": task_id, "checkpoint_ref": checkpoint}


def _unblock(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, _round):
    target = task["resume_phase"] or "pending"
    task["blocker"] = None
    task["resume_phase"] = None
    set_phase(state, task_id, task, target, "unblock", reason=opts.get("reason"))
    return {"task": task_id}


def _escalate(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, _round):
    worker = opts.get("worker")
    if not worker or not is_worker(ctx.cfg, worker):
        raise AidfError("escalate requires --worker <worker agent>")
    reasoning = opts.get("reasoning") or task["reasoning"]
    if reasoning not in REASONING_LEVELS:
        raise AidfError(f"invalid reasoning level: {reasoning}")
    if worker == task["worker"] and reasoning == task["reasoning"]:
        raise AidfError("escalation must change the worker or the reasoning level")
    previous = {"worker": task["worker"], "reasoning": task["reasoning"], "session": task["worker_session"]}
    task.update(worker=worker, reasoning=reasoning, worker_session=None, actual_model=None, actual_reasoning=None)
    task["attempts"]["escalations"] += 1
    if task["phase"] == "fixing":
        set_phase(state, task_id, task, "changes_requested", "escalate", worker=worker, reasoning=reasoning)
    else:
        record(state, "escalate", task_id, worker=worker, reasoning=reasoning, reason=opts.get("reason"))
    if task["phase"] == "blocked" and task["resume_phase"] == "fixing":
        task["resume_phase"] = "changes_requested"
    handover = _worker_handover(ctx, pkg, mode, state, task_id, resolved[task_id],
                                spawn_parameters(ctx, worker, reasoning))
    return {**handover, "previous": previous, "close_session": previous["session"],
            "fix_attempts_used": f"{task['attempts']['fix']}/{task['attempts']['max_fix']}"}


def _extend_budget(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, _round):
    by = opts.get("by") or 0
    if by <= 0 or not opts.get("reason"):
        raise AidfError("extend-budget requires --by N (>0) and --reason naming the user's decision")
    task["attempts"]["max_fix"] += by
    record(state, "extend-budget", task_id, by=by, reason=opts["reason"])
    return {"task": task_id, "fix_budget": f"{task['attempts']['fix']}/{task['attempts']['max_fix']}"}


def _reopen(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, _round):
    if not opts.get("reason"):
        raise AidfError("reopen requires --reason")
    if state["status"] not in ("running",):
        raise AidfError("reopen requires a running package (use `aidf package <id> reopen` first)")
    task.update(completed_at=None, evidence=[])
    invalidate_package_completion(state)
    if opts.get("findings"):
        task["outstanding_findings"] = list(opts["findings"])
    set_phase(state, task_id, task, "changes_requested", "reopen", reason=opts["reason"])
    return {"task": task_id}


_HANDLERS = {
    "start": _start, "submit": _submit, "resubmit": _resubmit, "review-start": _review_start, "review-pass": _review_pass,
    "review-fail": _review_fail, "fix-start": _fix_start, "dispute": _dispute, "fail": _fail,
    "complete": _complete, "block": _block, "unblock": _unblock, "escalate": _escalate,
    "extend-budget": _extend_budget, "reopen": _reopen,
}


# --------------------------------------------------------------------------- integration review

def integration_review(ctx: Ctx, execution_id: str, action: str, opts: dict) -> dict:
    pkg, mode = locate(ctx, execution_id)
    current = ctx.snapshot()
    with mutate(pkg) as state:
        manifest = load_prepared_plan(ctx, pkg, mode, state)
        review_cfg = (manifest.get("integration") or {}).get("review")
        if not review_cfg:
            raise AidfError("this package defines no integration review")
        check_package_running(state, f"integration {action}")
        integ = state["integration"]
        if action == "start":
            if any(t["phase"] != "completed" for t in state["tasks"].values()):
                raise AidfError("integration review requires all tasks to be completed")
            if integ["reviews"] and integ["reviews"][-1]["verdict"] is None:
                integ["reviews"][-1].update(verdict="ABORTED", finished_at=now_iso())
            round_no = len(integ["reviews"]) + 1
            ref = f"execution/reviews/integration-R{round_no:02d}.md"
            integ["reviews"].append({"id": f"IR{round_no:02d}", "ref": ref, "base": state["baseline_snapshot"],
                                     "target": current, "verdict": None, "started_at": now_iso()})
            record(state, "integration-review-start", None, review=f"IR{round_no:02d}")
            reviewer = review_cfg.get("reviewer", "reviewer")
            focus = [ctx.rel(resolve_ref(ctx.root, pkg, f, ctx.exec_root)) for f in (review_cfg.get("focus") or [])]
            return {"ok": True, "review_id": f"IR{round_no:02d}", "review_ref": ctx.rel(pkg / ref),
                    "review_type": "integration", "focus": focus,
                    "review_metadata": _review_metadata(state, integ["reviews"][-1], "integration"),
                    "plan": ctx.rel(pkg / "implementation-plan.md"),
                    "diff_command": f"git diff {state['baseline_snapshot']} {current}",
                    "spawn": spawn_parameters(ctx, reviewer, review_cfg.get("reasoning", "high"))}
        if not integ["reviews"] or integ["reviews"][-1]["verdict"] is not None:
            raise AidfError("no integration review in progress")
        review = integ["reviews"][-1]
        _require_independent_reviewer(state, list(state["tasks"]), review.get("reviewer_session"))
        verdict = "PASS" if action == "pass" else "FAIL"
        findings = _read_review_result(pkg, state, review, "integration", current, verdict, opts.get("findings"))
        review["verdict"] = verdict
        review["finished_at"] = now_iso()
        if action == "fail":
            integ["outstanding_findings"] = findings
            review["blocking"] = findings
        else:
            integ["outstanding_findings"] = []
        record(state, f"integration-review-{action}", None, review=review["id"])
        out = {"ok": True, "review_id": review["id"], "verdict": review["verdict"]}
        if action == "fail":
            out["next_action"] = "reopen the affected tasks with --findings, fix, then re-run the integration review"
        return out


# --------------------------------------------------------------------------- sessions

def set_session(ctx: Ctx, execution_id: str, task_id: str | None, role: str, session_id: str | None,
                model: str | None, reasoning: str | None, close: str | None) -> dict:
    pkg, mode = locate(ctx, execution_id)
    with mutate(pkg) as state:
        if close:
            closed = []
            for ws, info in state["sessions"]["workstreams"].items():
                if info.get("session_id") == close and info.get("status") == "active":
                    info["status"] = "closed"
                    closed.append(ws)
            for tid, task in state["tasks"].items():
                for key in ("worker_session", "reviewer_session"):
                    if task.get(key) == close:
                        task[key] = None
                        if key == "worker_session":
                            task.update(actual_model=None, actual_reasoning=None)
                        closed.append(f"{tid}.{key}")
            for other in state["sessions"]["other"]:
                if other.get("session_id") == close:
                    other["status"] = "closed"
                    closed.append(other["role"])
            record(state, "session-close", None, session=close)
            return {"ok": True, "closed": close, "references_cleared": closed}
        if not session_id:
            raise AidfError("session id required")
        entry = {"session_id": session_id, "model": model, "reasoning": reasoning, "at": now_iso()}
        if role in ("planner", "orchestrator", "main"):
            state["sessions"]["other"].append({"role": role, "status": "active", **entry})
            record(state, "session", None, role=role, session=session_id, model=model, reasoning=reasoning)
            return {"ok": True, "role": role, "session_id": session_id}
        if role == "integration-reviewer":
            if task_id is not None:
                raise AidfError("integration reviewer registration does not take a task")
            load_prepared_plan(ctx, pkg, mode, state)
            reviews = state["integration"]["reviews"]
            if not reviews or reviews[-1]["verdict"] is not None:
                raise AidfError("no integration review in progress")
            _require_independent_reviewer(state, list(state["tasks"]), session_id)
            _bind_reviewer(reviews[-1], session_id)
            if not any(info["role"] == role and info["session_id"] == session_id
                       and info["status"] == "active" for info in state["sessions"]["other"]):
                state["sessions"]["other"].append({"role": role, "status": "active", **entry})
            record(state, "session", role=role, session=session_id, model=model)
            return {"ok": True, "role": role, "session_id": session_id}
        task_id = _resolve_task_id(state, task_id)
        task = state["tasks"][task_id]
        if role == "worker":
            spawn = spawn_parameters(ctx, task["worker"], task["reasoning"])
            prior = state["sessions"]["workstreams"].get(task["workstream"], {})
            same_session = prior.get("session_id") == session_id and prior.get("agent") == task["worker"]
            if same_session:
                if model is None:
                    entry["model"] = prior.get("model")
                if reasoning is None:
                    entry["reasoning"] = prior.get("reasoning")
            elif session_id == task["worker_session"]:
                if model is None:
                    entry["model"] = task.get("actual_model")
                if reasoning is None:
                    entry["reasoning"] = task.get("actual_reasoning")
            _assign_worker(state, task_id, session_id, entry["model"], entry["reasoning"])
            requested = prior if same_session else {}
            state["sessions"]["workstreams"][task["workstream"]] = {
                "agent": task["worker"], "status": "active", **entry,
                "requested_model": requested.get("requested_model", spawn.get("model")),
                "requested_reasoning": requested.get("requested_reasoning", spawn["reasoning_effort"]),
            }
        elif role == "reviewer":
            review = latest_review(task)
            members = [task_id]
            if task["phase"] == "reviewing" and review and review["verdict"] is None:
                members = [tid for tid, member in state["tasks"].items()
                           if member["phase"] == "reviewing" and (latest_review(member) or {}).get("ref") == review["ref"]]
            _require_independent_reviewer(state, members, session_id)
            for tid in members:
                member = state["tasks"][tid]
                if member["phase"] == "reviewing":
                    _bind_reviewer(latest_review(member), session_id)
                member["reviewer_session"] = session_id
                record(state, "session", tid, role=role, session=session_id, model=model)
        else:
            raise AidfError(f"unknown session role: {role}")
        return {"ok": True, "task": task_id, "role": role, "session_id": session_id}


# --------------------------------------------------------------------------- snapshots / diff

def snapshot_cmd(ctx: Ctx, execution_id: str | None, task_id: str | None) -> dict:
    current = ctx.snapshot()
    out = {"ok": True, "snapshot": current}
    if execution_id:
        pkg, _ = locate(ctx, execution_id)
        state = load_state(pkg)
        task_id = _resolve_task_id(state, task_id)
        task = state["tasks"][task_id]
        out.update({"task": task_id, "submitted_snapshot": task["current_snapshot"],
                    "changed_since_submit": bool(task["current_snapshot"]) and task["current_snapshot"] != current,
                    "last_reviewed_snapshot": task["last_reviewed_snapshot"]})
    return out


def diff_cmd(ctx: Ctx, execution_id: str, task_id: str | None, base: str | None, target: str | None,
             patch: bool) -> dict:
    pkg, mode = locate(ctx, execution_id)
    state = load_state(pkg)
    task_id = _resolve_task_id(state, task_id)
    task = state["tasks"][task_id]
    base = base or task["start_snapshot"]
    if not base:
        raise AidfError(f"task {task_id} has not started; no baseline snapshot")
    target = target or ctx.snapshot()
    changes = gitops.changed_files(ctx.root, base, target)
    out = {"ok": True, "task": task_id, "base": base, "target": target,
           "files": [f"{c['change'][0].upper()} {c['path']}" for c in changes]}
    if patch:
        dest = safe_join(pkg, f"execution/logs/{task_id}-{base[:8]}-{target[:8]}.diff")
        lines = gitops.write_patch(ctx.root, base, target, dest)
        out.update({"patch_ref": ctx.rel(dest), "patch_lines": lines})
    return out


# --------------------------------------------------------------------------- checkpoint / resume

def _worker_handover(ctx: Ctx, pkg: Path, mode: str, state: dict, task_id: str, rt: dict, spawn: dict) -> dict:
    brief = task_brief(ctx, pkg, mode, state, rt, task_id)
    brief["checkpoint_ref"] = write_checkpoint(ctx, pkg, mode, state, task_id, rt)
    brief["spawn"] = spawn
    task = state["tasks"][task_id]
    review = latest_review(task)
    if review:
        brief["review_ref"] = ctx.rel(pkg / review["ref"])
    if task["outstanding_findings"]:
        brief["findings"] = task["outstanding_findings"]
    return brief


def write_checkpoint(ctx: Ctx, pkg: Path, mode: str, state: dict, task_id: str, rt: dict) -> str:
    task = state["tasks"][task_id]
    review = latest_review(task)
    data = {
        "execution_id": state["execution_id"], "task": task_id, "phase": task["phase"],
        "plan_revision": state["plan_revision"],
        **_task_paths(ctx, pkg, rt),
        "result_ref": ctx.rel(pkg / result_ref(mode, task_id)),
        "last_review_ref": ctx.rel(pkg / review["ref"]) if review else None,
        "outstanding_findings": task["outstanding_findings"],
        "attempts": task["attempts"], "current_snapshot": task["current_snapshot"],
        "touched_files": task["touched_files"], "blocker": task["blocker"],
        "next_action": next_action_for(task), "written_at": now_iso(),
    }
    ref = f"execution/checkpoints/{task_id}.yaml"
    atomic_write_text(pkg / ref, dump({k: v for k, v in data.items() if v not in (None, [])}) + "\n")
    return ctx.rel(pkg / ref)


def checkpoint_cmd(ctx: Ctx, execution_id: str, task_id: str | None) -> dict:
    pkg, mode = locate(ctx, execution_id)
    with mutate(pkg) as state:
        task_id = _resolve_task_id(state, task_id)
        rt = load_prepared_plan(ctx, pkg, mode, state)["_resolved"][task_id]
        task = state["tasks"][task_id]
        record(state, "checkpoint", task_id)
        if task["phase"] in ("implementing", "fixing"):
            spawn, session = _worker_assignment(ctx, state, task_id, same_task=True)
            if not session:
                return {"ok": True, **_worker_handover(ctx, pkg, mode, state, task_id, rt, spawn)}
        ref = write_checkpoint(ctx, pkg, mode, state, task_id, rt)
    return {"ok": True, "task": task_id, "checkpoint_ref": ref}


def resume_cmd(ctx: Ctx, execution_id: str) -> dict:
    pkg, mode = locate(ctx, execution_id)
    state = load_state(pkg)
    manifest, errors, _ = validate_manifest(ctx.root, ctx.cfg, pkg, mode, check_git=True)
    issues = list(errors)
    if not issues:
        issues.extend(plan_issues(ctx, pkg, mode, manifest, state))
    if str(state["framework_version"]).split(".")[0] != framework_version().split(".")[0]:
        issues.append(f"state written by framework {state['framework_version']}, installed {framework_version()}")
    current = ctx.snapshot()
    stale = []
    for task_id in state["task_order"]:
        task = state["tasks"][task_id]
        if task["phase"] in ("awaiting_review", "reviewing", "validating") and task["current_snapshot"] != current:
            stale.append(task_id)
    writer = read_writer(ctx)
    sessions = {ws: info["session_id"] for ws, info in state["sessions"]["workstreams"].items()
                if info.get("status") == "active"}
    reviewers = {tid: task["reviewer_session"] for tid, task in state["tasks"].items()
                 if task.get("reviewer_session") and task["phase"] != "completed"}
    out = {
        "ok": not issues, "execution_id": execution_id, "status": state["status"],
        "plan_revision": state["plan_revision"], "issues": issues,
        "writer": writer.get("execution_id") if writer else None,
        "head": gitops.head_commit(ctx.root), "snapshot": current,
        "stale_evidence_tasks": stale,
        "recorded_sessions": sessions,
        "recorded_reviewers": reviewers,
        "session_note": "check these recorded IDs in the runtime. For an unavailable worker, close its recorded "
                        "session and get a replacement brief with `aidf checkpoint`. For an interrupted review, "
                        "resubmit and start a replacement round.",
        "next": next_tasks(ctx, execution_id, show_all=True).get("next") if not issues else None,
    }
    if stale:
        out["stale_note"] = ("code changed after submission/review for these tasks; earlier review and validation "
                             "evidence does not cover the current snapshot; run `aidf task <id> <task> resubmit` "
                             "after confirming the changes belong to the task")
    return out
