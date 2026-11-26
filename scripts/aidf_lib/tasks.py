"""Task-level operations: ready-task selection, transitions, sessions, snapshots, checkpoints, resume."""

from __future__ import annotations

from pathlib import Path

from . import framework_version, gitops
from .common import AidfError, atomic_write_text, dump, now_iso, safe_join
from .config import REASONING_LEVELS, is_worker, model_profile
from .manifest import resolve_ref, validate_manifest
from .packages import Ctx, locate, read_writer, require_writer
from .state import (
    FAILURE_CAUSES, TASK_EVENTS, check_package_running, evidence_gate, guard_phase, latest_review,
    load_state, mutate, next_action_for, record, review_required, set_phase, task_gate_steps,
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


def _load(ctx: Ctx, execution_id: str, validate: bool = False) -> tuple[Path, str, dict | None]:
    pkg, mode = locate(ctx, execution_id)
    manifest = None
    if validate:
        manifest, errors, _ = validate_manifest(ctx.root, ctx.cfg, pkg, mode, check_git=False)
        if errors:
            raise AidfError("manifest does not validate", errors=errors)
    return pkg, mode, manifest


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
    params = {"agent_type": agent, "fork_turns": "none", "reasoning_effort": effective}
    if profile["model"]:
        params["model"] = profile["model"]
    else:
        notes.append(f"no model mapped for {agent} in models.profiles; the runtime default subagent/parent "
                     "model will be used")
    if notes:
        params["notes"] = notes
    return params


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
    if rt.get("worker_skill"):
        brief["skill"] = rt["worker_skill"]
    if rt.get("scope"):
        brief["scope"] = rt["scope"]
    return brief


def next_tasks(ctx: Ctx, execution_id: str, show_all: bool) -> dict:
    pkg, mode, manifest = _load(ctx, execution_id, validate=True)
    state = load_state(pkg)
    resolved = manifest["_resolved"]
    out: dict = {"ok": True, "execution_id": execution_id, "status": state["status"]}
    if state["status"] in ("paused", "blocked", "prepared"):
        out["action"] = {"prepared": "aidf package <id> start", "paused": "aidf package <id> resume",
                         "blocked": "resolve package blocker, then resume"}[state["status"]]
        if state["blocker"]:
            out["blocker"] = state["blocker"]
        return out
    if state["status"] in ("awaiting_acceptance", "completed"):
        out["action"] = "closeout" if state["status"] == "awaiting_acceptance" and state["acceptance"].get("ref") \
            else ("await user acceptance" if state["status"] == "awaiting_acceptance" else "aidf cleanup <id>")
        return out
    actions = []
    for task_id in state["task_order"]:
        task = state["tasks"][task_id]
        if task["phase"] in IN_PROGRESS or task["phase"] == "blocked":
            actions.append({"task": task_id, "phase": task["phase"], "action": next_action_for(task)})
    batch_ready = _ready_batches(state, resolved)
    for batch, members in batch_ready.items():
        actions.append({"batch": batch, "tasks": members, "action": "batch review-start"})
    for task_id in state["task_order"]:
        task = state["tasks"][task_id]
        if task["phase"] != "pending":
            continue
        waiting = _deps_status(state, task_id, resolved)
        if waiting:
            if show_all:
                actions.append({"task": task_id, "phase": "pending", "action": "wait", "waiting_for": waiting})
            continue
        entry = {"task": task_id, "phase": "pending", "action": "start",
                 "worker": task["worker"], "reasoning": task["reasoning"], "workstream": task["workstream"]}
        session = state["sessions"]["workstreams"].get(task["workstream"])
        if (session and session.get("status") == "active" and resolved[task_id]["reuse_worker"]
                and session.get("agent") == task["worker"] and session.get("reasoning") == task["reasoning"]):
            entry["reuse_session"] = session["session_id"]
        elif session and session.get("status") == "active":
            entry["previous_session"] = session["session_id"]
            entry["session_note"] = "workstream session uses a different agent/profile; start a new session"
        actions.append(entry)
    if not actions:
        if all(t["phase"] == "completed" for t in state["tasks"].values()):
            out["action"] = "package gates: integration validation/review, then await-acceptance or closeout"
        else:
            out["action"] = "no task is actionable (check blockers/dependencies)"
        return out
    out["next"] = actions if show_all else actions[0]
    return out


def _ready_batches(state: dict, resolved: dict) -> dict:
    batches: dict[str, list[str]] = {}
    for task_id, rt in resolved.items():
        if rt["review_policy"] == "batch":
            batches.setdefault(rt["review_batch"], []).append(task_id)
    return {b: m for b, m in batches.items()
            if all(state["tasks"][t]["phase"] == "awaiting_review" for t in m)}


def task_info(ctx: Ctx, execution_id: str, task_id: str | None) -> dict:
    pkg, mode, manifest = _load(ctx, execution_id, validate=True)
    state = load_state(pkg)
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
    pkg, mode, manifest = _load(ctx, execution_id, validate=True)
    resolved = manifest["_resolved"]
    needs_writer = event in ("start", "submit", "resubmit", "fix-start", "complete", "review-start")
    if needs_writer:
        require_writer(ctx, execution_id)
    snapshot_needed = event in ("start", "submit", "resubmit", "review-start", "review-pass", "review-fail", "complete")
    current = ctx.snapshot() if snapshot_needed else None
    results = []
    with mutate(pkg) as state:
        if not task_ids:
            task_ids = [_resolve_task_id(state, None)]
        for task_id in task_ids:
            if task_id not in state["tasks"]:
                raise AidfError(f"unknown task: {task_id}")
        if TASK_EVENTS[event][1]:
            check_package_running(state, event)
        if event.startswith("review-"):
            _check_batch(state, resolved, task_ids)
        review_round = None
        for task_id in task_ids:
            task = state["tasks"][task_id]
            guard_phase(task_id, task, event)
            handler = _HANDLERS[event]
            result = handler(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, review_round)
            if event == "review-start":
                review_round = result.get("_round_ref")
            result.pop("_round_ref", None)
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
        members = sorted(t for t, rt in resolved.items() if rt.get("review_batch") == batch)
        if sorted(task_ids) != members:
            raise AidfError(f"batch '{batch}' must be reviewed together: {', '.join(members)}")


def _start(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, _round):
    waiting = _deps_status(state, task_id, resolved)
    if waiting:
        raise AidfError(f"task {task_id} has unfinished dependencies: {', '.join(waiting)}")
    task["attempts"]["implementation"] += 1
    task["start_snapshot"] = task["start_snapshot"] or current
    set_phase(state, task_id, task, "implementing", "start")
    brief = task_brief(ctx, pkg, mode, state, resolved[task_id], task_id)
    session = state["sessions"]["workstreams"].get(task["workstream"])
    if (session and session.get("status") == "active" and resolved[task_id]["reuse_worker"]
            and session.get("agent") == task["worker"] and session.get("reasoning") == task["reasoning"]):
        brief["reuse_session"] = session["session_id"]
        task["worker_session"] = session["session_id"]
    else:
        brief["spawn"] = spawn_parameters(ctx, task["worker"], task["reasoning"])
    brief["start_snapshot"] = task["start_snapshot"]
    return brief


def _submit(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, _round):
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


def _review_start(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, round_ref):
    batch = resolved[task_id]["review_batch"] if len(task_ids) > 1 or resolved[task_id]["review_policy"] == "batch" else None
    member_snapshots = {state["tasks"][t]["current_snapshot"] for t in task_ids}
    if current not in member_snapshots:
        raise AidfError(f"working tree changed since task {task_id} was submitted; resubmit first",
                        submitted=task["current_snapshot"], current=current)
    task["current_snapshot"] = current  # a batch is reviewed at the latest member snapshot
    prev = latest_review(task)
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
    round_no = task["attempts"]["reviews"]
    ref = round_ref or review_ref(mode, task_id, round_no, batch)
    entry = {"id": f"R{round_no:02d}", "ref": ref, "type": review_type, "base": base, "target": current,
             "verdict": None, "started_at": now_iso()}
    if reason:
        entry["scope_expansion_reason"] = reason
    task["reviews"].append(entry)
    if opts.get("session"):
        task["reviewer_session"] = opts["session"]
    set_phase(state, task_id, task, "reviewing", "review-start", review=entry["id"])
    changes = gitops.changed_files(ctx.root, base, current)
    profile = ctx.cfg["validation"]["profiles"].get(task["validation_profile"] or "") or {"steps": []}
    out = {
        "task": task_id, "review_id": entry["id"], "review_type": review_type, "review_ref": ctx.rel(pkg / ref),
        "review_policy": task["review_policy"],
        "specification": _task_paths(ctx, pkg, resolved[task_id])["specification"],
        "baseline_snapshot": base, "reviewed_snapshot": current,
        "diff_command": f"git diff {base} {current}",
        "changed_files": [f"{c['change'][0].upper()} {c['path']}" for c in changes],
        "result_ref": ctx.rel(pkg / task["result_ref"]) if task["result_ref"] else None,
        "_round_ref": ref,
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
    if task["reviewer_session"] and resolved[task_id]["reuse_reviewer"]:
        out["reuse_session"] = task["reviewer_session"]
    else:
        out["spawn"] = spawn_parameters(ctx, task["reviewer"], task["reviewer_reasoning"])
    if reason:
        out["scope_expansion_reason"] = reason
    return out


def _review_done(ctx, pkg, mode, state, task_id, task, current, verdict: str) -> dict:
    review = latest_review(task)
    if current != review["target"]:
        raise AidfError("working tree changed during the review; the review is not bound to the current snapshot",
                        reviewed=review["target"], current=current)
    if not (pkg / review["ref"]).is_file():
        raise AidfError(f"review result missing: {review['ref']} (reviewer writes it, or the orchestrator saves "
                        "the reviewer's returned result verbatim)")
    review["verdict"] = verdict
    review["finished_at"] = now_iso()
    task["last_reviewed_snapshot"] = current
    return review


def _review_pass(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, _round):
    review = _review_done(ctx, pkg, mode, state, task_id, task, current, "PASS")
    task["resolved_findings"] = sorted({*task["resolved_findings"], *task["outstanding_findings"]})
    task["outstanding_findings"] = []
    set_phase(state, task_id, task, "validating", "review-pass", review=review["id"])
    steps = [s["name"] for s in task_gate_steps(ctx.cfg, task) if s["owner"] != "worker"]
    return {"task": task_id, "review": review["id"], "verdict": "PASS",
            "remaining_validation": steps}


def _review_fail(ctx, pkg, mode, state, task_id, task, resolved, current, opts, task_ids, _round):
    findings = opts.get("findings") or []
    if not findings:
        raise AidfError("review-fail requires --findings with the blocking finding IDs")
    cause = opts.get("cause") or "implementation_defect"
    if cause not in FAILURE_CAUSES or cause == "unsupported_finding":
        raise AidfError(f"invalid failure cause for review-fail: {cause}")
    review = _review_done(ctx, pkg, mode, state, task_id, task, current, "FAIL")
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
    if task["worker_session"]:
        out["reuse_session"] = task["worker_session"]
    else:
        out["spawn"] = spawn_parameters(ctx, task["worker"], task["reasoning"])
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
        elif task["last_reviewed_snapshot"] != current:
            unmet.append("the passing review does not cover the current snapshot")
    unmet.extend(evidence_gate(task, task_gate_steps(ctx.cfg, task), current))
    if task["outstanding_findings"]:
        unmet.append(f"outstanding findings: {', '.join(task['outstanding_findings'])}")
    if unmet:
        raise AidfError(f"task {task_id} cannot be completed", unmet=unmet)
    task["completed_at"] = now_iso()
    task["blocker"] = None
    set_phase(state, task_id, task, "completed", "complete", snapshot=current)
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
    checkpoint = write_checkpoint(ctx, pkg, mode, state, task_id)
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
    task.update({"worker": worker, "reasoning": reasoning, "worker_session": None})
    task["attempts"]["escalations"] += 1
    if task["phase"] == "fixing":
        set_phase(state, task_id, task, "changes_requested", "escalate", worker=worker, reasoning=reasoning)
    else:
        record(state, "escalate", task_id, worker=worker, reasoning=reasoning, reason=opts.get("reason"))
    if task["phase"] == "blocked" and task["resume_phase"] == "fixing":
        task["resume_phase"] = "changes_requested"
    checkpoint = write_checkpoint(ctx, pkg, mode, state, task_id)
    return {"task": task_id, "previous": previous, "spawn": spawn_parameters(ctx, worker, reasoning),
            "checkpoint_ref": checkpoint, "close_session": previous["session"],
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
    task["completed_at"] = None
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
    pkg, mode, manifest = _load(ctx, execution_id, validate=True)
    review_cfg = (manifest.get("integration") or {}).get("review")
    if not review_cfg:
        raise AidfError("this package defines no integration review")
    current = ctx.snapshot()
    with mutate(pkg) as state:
        check_package_running(state, f"integration {action}")
        integ = state["integration"]
        if action == "start":
            if any(t["phase"] != "completed" for t in state["tasks"].values()):
                raise AidfError("integration review requires all tasks to be completed")
            round_no = len(integ["reviews"]) + 1
            ref = f"execution/reviews/integration-R{round_no:02d}.md"
            integ["reviews"].append({"id": f"IR{round_no:02d}", "ref": ref, "base": state["baseline_snapshot"],
                                     "target": current, "verdict": None, "started_at": now_iso()})
            record(state, "integration-review-start", None, review=f"IR{round_no:02d}")
            reviewer = review_cfg.get("reviewer", "reviewer")
            focus = [ctx.rel(resolve_ref(ctx.root, pkg, f, ctx.exec_root)) for f in (review_cfg.get("focus") or [])]
            return {"ok": True, "review_id": f"IR{round_no:02d}", "review_ref": ctx.rel(pkg / ref),
                    "review_type": "integration", "focus": focus,
                    "plan": ctx.rel(pkg / "implementation-plan.md"),
                    "diff_command": f"git diff {state['baseline_snapshot']} {current}",
                    "spawn": spawn_parameters(ctx, reviewer, review_cfg.get("reasoning", "high"))}
        if not integ["reviews"] or integ["reviews"][-1]["verdict"] is not None:
            raise AidfError("no integration review in progress")
        review = integ["reviews"][-1]
        if review["target"] != current:
            raise AidfError("working tree changed during the integration review")
        if not (pkg / review["ref"]).is_file():
            raise AidfError(f"integration review result missing: {review['ref']}")
        review["verdict"] = "PASS" if action == "pass" else "FAIL"
        review["finished_at"] = now_iso()
        if action == "fail":
            findings = opts.get("findings") or []
            if not findings:
                raise AidfError("integration review fail requires --findings")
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
    pkg, _ = locate(ctx, execution_id)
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
            record(state, "session", None, role=role, session=session_id)
            return {"ok": True, "role": role, "session_id": session_id}
        task_id = _resolve_task_id(state, task_id)
        task = state["tasks"][task_id]
        if role == "worker":
            task["worker_session"] = session_id
            task["actual_model"] = model
            task["actual_reasoning"] = reasoning
            state["sessions"]["workstreams"][task["workstream"]] = {
                "agent": task["worker"], "reasoning": task["reasoning"], "status": "active", **entry}
        elif role == "reviewer":
            if session_id == task["worker_session"] or session_id in {
                    i.get("session_id") for i in state["sessions"]["workstreams"].values()}:
                raise AidfError("reviewer session must be independent of worker sessions")
            task["reviewer_session"] = session_id
        else:
            raise AidfError(f"unknown session role: {role}")
        record(state, "session", task_id, role=role, session=session_id, model=model)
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

def write_checkpoint(ctx: Ctx, pkg: Path, mode: str, state: dict, task_id: str) -> str:
    task = state["tasks"][task_id]
    review = latest_review(task)
    data = {
        "execution_id": state["execution_id"], "task": task_id, "phase": task["phase"],
        "plan_revision": state["plan_revision"],
        "specification": "task.md" if mode == "standalone" else None,
        "result_ref": task["result_ref"], "last_review_ref": review["ref"] if review else None,
        "outstanding_findings": task["outstanding_findings"],
        "attempts": task["attempts"], "current_snapshot": task["current_snapshot"],
        "touched_files": task["touched_files"], "blocker": task["blocker"],
        "next_action": next_action_for(task), "written_at": now_iso(),
    }
    ref = f"execution/checkpoints/{task_id}.yaml"
    atomic_write_text(pkg / ref, dump({k: v for k, v in data.items() if v not in (None, [])}) + "\n")
    return ref


def checkpoint_cmd(ctx: Ctx, execution_id: str, task_id: str | None) -> dict:
    pkg, mode = locate(ctx, execution_id)
    with mutate(pkg) as state:
        task_id = _resolve_task_id(state, task_id)
        ref = write_checkpoint(ctx, pkg, mode, state, task_id)
        record(state, "checkpoint", task_id)
    return {"ok": True, "task": task_id, "checkpoint_ref": ctx.rel(pkg / ref)}


def resume_cmd(ctx: Ctx, execution_id: str) -> dict:
    pkg, mode = locate(ctx, execution_id)
    state = load_state(pkg)
    manifest, errors, _ = validate_manifest(ctx.root, ctx.cfg, pkg, mode, check_git=True)
    issues = list(errors)
    if manifest.get("execution_id") != state["execution_id"]:
        issues.append("package identity mismatch between manifest and state")
    if str(state["framework_version"]).split(".")[0] != framework_version().split(".")[0]:
        issues.append(f"state written by framework {state['framework_version']}, installed {framework_version()}")
    if str((manifest.get("source") or {}).get("plan_revision")) != state["plan_revision"]:
        issues.append("approved plan revision differs from the executed revision; run `aidf prepare --refresh`")
    current = ctx.snapshot()
    stale = []
    for task_id in state["task_order"]:
        task = state["tasks"][task_id]
        if task["phase"] in ("awaiting_review", "reviewing", "validating") and task["current_snapshot"] != current:
            stale.append(task_id)
    writer = read_writer(ctx)
    sessions = {ws: info["session_id"] for ws, info in state["sessions"]["workstreams"].items()
                if info.get("status") == "active"}
    out = {
        "ok": not issues, "execution_id": execution_id, "status": state["status"],
        "plan_revision": state["plan_revision"], "issues": issues,
        "writer": writer.get("execution_id") if writer else None,
        "head": gitops.head_commit(ctx.root), "snapshot": current,
        "stale_evidence_tasks": stale,
        "recorded_sessions": sessions,
        "session_note": "verify recorded sessions still exist in the runtime; if not, start new sessions from "
                        "the task checkpoint (`aidf checkpoint`) and do not assume earlier context survives",
        "next": next_tasks(ctx, execution_id, show_all=True).get("next") if not issues else None,
    }
    if stale:
        out["stale_note"] = ("code changed after submission/review for these tasks; earlier review and validation "
                             "evidence does not cover the current snapshot; run `aidf task <id> <task> resubmit` "
                             "after confirming the changes belong to the task")
    return out
