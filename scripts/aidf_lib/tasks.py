"""Task-level operations: ready-task selection, transitions, sessions, snapshots, checkpoints, resume."""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path

from . import framework_version, gitops
from .common import AidfError, atomic_write_text, dump, now_iso, safe_join, sha256_file, split_front_matter
from .config import REASONING_LEVELS, is_worker, model_profile
from .models import check_spawn_receipt, spawn_parameters
from .manifest import PROJECT_PREFIX, current_context_path, editable_project_context, owns_path, resolve_ref, validate_manifest
from .packages import (
    Ctx, _git_common_dir, attempt_evidence_issues, check_slot_capacity, completion_issue, increment_head,
    integrated_attempt_issues, integration_guard, integration_review_issue, integration_validation_missing,
    integration_worktree,
    load_prepared_plan, locate, pending_sync_ids,
    plan_issues, project_session_active, read_writer, require_state_revision, require_writer,
    slot_guard, validation_guard,
)
from .progress import transition as progress_transition
from .review import (
    _bind_reviewer, _read_review_result, _require_independent_reviewer,
    _review_metadata, _was_reviewer, _worker_sessions,
)
from .state import (
    FAILURE_CAUSES, TASK_EVENTS, check_package_running, evidence_gate, guard_phase, has_validation_finding, invalidate_package_completion, latest_review,
    load_state, missing_validation, mutate, next_action_for, package_gate_steps, record, review_required, set_phase, task_gate_steps,
)

from .validation import bound_validation_guard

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
    terminal = ("implemented", "integrated") if state.get("lean") else (
        ("integrated",) if state["mode"] == "increment" else ("completed",))
    return [d for d in deps if state["tasks"].get(d, {}).get("phase") not in terminal]


def _task_paths(ctx: Ctx, pkg: Path, rt: dict) -> dict:
    unavailable = []

    def entries(refs: list[str]) -> list[str]:
        paths = []
        for ref in refs:
            if path := current_context_path(ctx.root, pkg, ref, ctx.exec_root):
                paths.append(ctx.rel(path))
            else:
                unavailable.append(ref)
        return paths

    return {
        "specification": ctx.rel(resolve_ref(ctx.root, pkg, rt["specification"], ctx.exec_root)),
        "required_context": entries(rt["required_context"]),
        "optional_context": entries(rt["optional_context"]),
        **({"unavailable_project_context": unavailable} if unavailable else {}),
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
        "worker_validation_steps": [s["name"] for s in profile["steps"]
                                    if s["owner"] == "worker" and s["name"] in rt["checks"]],
        "plan_revision": state["plan_revision"],
        "context_identities": rt["context_identities"],
        "skills": rt["skills"],
        "checks": rt["checks"],
        "write_e2e_tests": ctx.cfg["workflow"]["write_e2e_tests"],
    }
    worker_skill = ((ctx.cfg["agents"]["extensions"] or {}).get(task["worker"]) or {}).get("skill")
    if worker_skill:
        brief["skill"] = worker_skill
    if rt.get("scope"):
        brief["scope"] = rt["scope"]
        brief["scope_is_advisory"] = True
    if rt.get("read_only"):
        brief["read_only"] = True
    return brief


def next_tasks(ctx: Ctx, execution_id: str, show_all: bool) -> dict:
    pkg, mode = locate(ctx, execution_id)
    state = load_state(pkg)
    out: dict = {"ok": True, "execution_id": execution_id, "status": state["status"]}
    if state["status"] == "completed":
        if (state["closeout"] or {}).get("override"):
            return {**out, "action": "preserve-closed-package", "override": state["closeout"]["override"]}
        return {**out, "action": "cleanup"}
    manifest = load_prepared_plan(ctx, pkg, mode, state)
    if mode == "increment":
        return _next_increment(ctx, pkg, state, manifest, show_all)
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


def _next_increment(ctx: Ctx, pkg: Path, state: dict, manifest: dict, show_all: bool) -> dict:
    out = {"ok": True, "execution_id": state["execution_id"], "status": state["status"]}
    if state["status"] in ("prepared", "paused", "blocked"):
        return {**out, "action": f"aidf package <id> {'start' if state['status'] == 'prepared' else 'resume'}",
                "blocker": state["blocker"]}
    intent = state["integration"]["intent"]
    if intent and intent["status"] == "pending":
        recovery = {"task": intent["task_id"], "attempt": intent["attempt_id"], "action": "recover-integration"}
        return {**out, "next": [recovery] if show_all else recovery}
    if all(task["phase"] == "integrated" for task in state["tasks"].values()):
        return {**out, **_next_increment_package(ctx, pkg, state, manifest)}
    lean = state.get("lean")
    if lean:
        worker = lean["worker"] or {}
        tasks = state["tasks"]
        active = next((tid for tid in state["task_order"] if tasks[tid]["phase"] in
                       ("reserved", "running", "blocked")), None)
        if active:
            task = tasks[active]
            entry = {"task": active, "phase": task["phase"], "attempt": task["current_attempt"],
                     "action": {"reserved": "reconcile-session", "running": "submit", "blocked": "unblock"}[task["phase"]],
                     "session_id": worker.get("session_id"), "blocker": task["blocker"]}
            return {**out, "next": [entry] if show_all else entry}
        if all(t["phase"] in ("implemented", "integrated") for t in tasks.values()):
            task_id, number = worker["checkpoint"]
            entry = {"task": task_id, "attempt": number, "action": "integrate"}
            return {**out, "next": [entry] if show_all else entry}
    actionable, waiting = [], []
    for task_id in state["task_order"]:
        task = state["tasks"][task_id]
        phase = task["phase"]
        entry = {"task": task_id, "phase": phase, "attempt": task["current_attempt"]}
        if phase in ("pending", "fix-needed"):
            deps = _deps_status(state, task_id, manifest["_resolved"])
            if deps:
                waiting.append({**entry, "action": "wait", "waiting_for": deps})
                continue
            entry.update(action="fix-start" if phase == "fix-needed" else "start",
                         worker=task["worker"], reasoning=task["reasoning"],
                         base_commit=state["integration"]["commit"])
            if lean:
                entry.update(base_commit=worker.get("head", entry["base_commit"]), reuse_session=worker.get("session_id"))
                actionable.append(entry)
                break
        elif lean:
            continue
        elif phase in ("reserved", "running", "implemented", "blocked"):
            entry.update(action={"reserved": "reconcile-session", "running": "submit",
                                 "implemented": "integrate", "blocked": "unblock"}[phase])
            if phase == "blocked":
                entry["blocker"] = task["blocker"]
        else:
            continue
        actionable.append(entry)
    actions = actionable + waiting if show_all else actionable
    if actions:
        out["next"] = actions if show_all else actions[0]
    else:
        out["action"] = "no task is actionable (check blockers/dependencies)"
    return out


def _next_increment_package(ctx: Ctx, pkg: Path, state: dict, manifest: dict) -> dict:
    head = increment_head(ctx, pkg, state)
    if unsuccessful := integrated_attempt_issues(ctx, state, manifest):
        action = "reopen-package" if state["status"] == "awaiting_acceptance" else "reopen-task"
        return {"action": action, "unmet": unsuccessful}
    integration = state["integration"]
    profile, _ = package_gate_steps(ctx.cfg, state, manifest)
    missing = integration_validation_missing(ctx, state, manifest)
    validation = {"action": "integration-validation", "profile": profile, "candidate": head, "steps": missing}
    latest = integration["reviews"][-1] if integration["reviews"] else {}
    if integration_review_issue(state, head):
        if latest.get("final") and latest.get("verdict") == "BLOCKED":
            from .findings import integration_proof_missing
            return {"action": "verify-integrated-findings", "finding_ids": integration_proof_missing(state),
                    **({"parallel": validation} if missing else {})}
        if latest.get("target") == head and latest.get("verdict") is None:
            return validation if missing else {"action": "integration-review-verdict", "review_ref": latest["ref"]}
        return {"action": "integration-review-start", "candidate": head,
                **({"parallel": validation} if missing else {})}
    if missing:
        return validation
    if state["acceptance"]["required"]:
        if state["status"] == "running":
            return {"action": "await-acceptance", "snapshot_ref": head}
        if state["acceptance"].get("commit") != head:
            return {"action": "accept", "snapshot_ref": head}
    pending = pending_sync_ids(state)
    if pending:
        return {"action": "sync", "pending_sync": pending}
    if session := (state.get("lean", {}).get("worker") or {}).get("session_id"):
        return {"action": "close-worker-session", "session_id": session}
    return {"action": "closeout"}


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
    if mode == "increment":
        attempt = next((a for a in task["attempt_history"] if a["attempt_id"] == task["current_attempt"]), None)
        if attempt:
            info.update(attempt=attempt["attempt_id"], worktree=attempt["worktree"], branch=attempt["branch"],
                        base_commit=attempt["base_commit"],
                        result_ref=str(safe_join(pkg, attempt["result_ref"])) if attempt["result_ref"] else None)
        else:
            info["result_ref"] = None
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
    if opts.get("cancel_intent") and (mode != "increment" or event != "block"):
        raise AidfError("--cancel-intent is only available when blocking an increment attempt")
    if mode == "increment":
        brief = _increment_task_event(ctx, pkg, execution_id, task_ids, event, opts)
        # A continuing native writer can claim its next checkpoint itself. The
        # first handoff and recovery still require a real registration receipt.
        if event in ('start', 'fix-start') and opts.get('reuse_session') and brief.get('reuse_session') == opts['reuse_session']:
            worker = (load_state(pkg).get('lean') or {}).get('worker') or {}
            if worker.get('session_id') == opts['reuse_session'] and Path.cwd().resolve() == Path(brief['cwd']):
                _bind_increment_worker(ctx, pkg, execution_id, brief['task'], worker['session_id'],
                                       worker['model'], worker['reasoning'], brief['attempt'], brief['cwd'])
                brief['phase'] = 'running'
        return brief
    if event == "integrate":
        raise AidfError("standalone tasks use complete after review and validation")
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


def _current_attempt(state: dict, task_id: str, number: int | None = None) -> dict:
    task = state["tasks"][task_id]
    current = task["current_attempt"]
    if not current or (number is not None and current != number):
        raise AidfError(f"stale or missing attempt for {task_id}", attempt=number, current_attempt=current)
    attempt = next(a for a in task["attempt_history"] if a["attempt_id"] == current)
    if attempt["plan_revision"] != state["plan_revision"] and not (
            state.get("lean") and attempt["phase"] in ("implemented", "integrated")
            and attempt.get("plan_contract_sha256") == task["plan_contract_sha256"]):
        raise AidfError(f"attempt {current} belongs to a different plan revision")
    return attempt


def _require_attempt(state: dict, task_id: str, number: int | None) -> dict:
    if number is None or number < 1:
        raise AidfError("this operation requires a positive --attempt")
    return _current_attempt(state, task_id, number)


def _attempt_path(pkg: Path, task_id: str, number: int, *, lean: bool = False) -> Path:
    return integration_worktree(pkg) if lean else safe_join(pkg, f"execution/worktrees/{task_id}-{number}")


def _attempt_result_path(task_id: str, number: int) -> str:
    return f"execution/results/{task_id}/{number}.md"


def _handed_off_inputs(ctx: Ctx, pkg: Path, root: Path, state: dict, task_id: str, rt: dict) -> dict:
    task = state["tasks"][task_id]
    exec_root = root / ctx.exec_root.relative_to(ctx.root)
    def resolve(ref: str) -> Path:
        return resolve_ref(root, pkg, ref, exec_root)
    available = {}
    unavailable = []
    for ref, expected in rt["context_identities"].items():
        # Project source references are entrypoints, not immutable worker inputs.
        # Keep package documents and skill procedures pinned to the approved revision.
        if editable_project_context(ref) and ref not in rt.get("pinned_context", []):
            if path := current_context_path(root, pkg, ref, exec_root):
                available[ref] = str(path)
            else:
                unavailable.append(ref)
            continue
        path = resolve(ref)
        if not path.is_file() or path.is_symlink():
            raise AidfError("approved input is missing or not a regular file", reference=ref, path=str(path))
        if ref.startswith(PROJECT_PREFIX):
            oid = gitops.git(root, "hash-object", "--no-filters", "--", str(path)).strip()
            actual = f"git-blob:{oid}"
        else:
            actual = f"sha256:{sha256_file(path)}"
        if actual != expected:
            raise AidfError("approved input identity differs in assigned checkout",
                            reference=ref, expected=expected, actual=actual, path=str(path))
        available[ref] = str(path)
    spec = resolve(rt["specification"])
    if not spec.is_file() or sha256_file(spec) != task["spec_sha256"]:
        raise AidfError("approved specification changed", path=str(spec))
    return {
        "specification": str(spec), "spec_sha256": task["spec_sha256"],
        "required_context": [available[ref] for ref in rt["required_context"] if ref in available],
        "optional_context": [available[ref] for ref in rt["optional_context"] if ref in available],
        "context_identities": rt["context_identities"],
        **({"unavailable_project_context": unavailable} if unavailable else {}),
        "skills": [{**skill, "path": str(resolve(PROJECT_PREFIX + skill["path"]))} for skill in rt["skills"]],
        "checks": rt["checks"], "scope": rt["scope"], "scope_is_advisory": True, "read_only": rt["read_only"],
        "write_e2e_tests": ctx.cfg["workflow"]["write_e2e_tests"],
    }


def _reserve_increment(ctx: Ctx, pkg: Path, observed: dict, task_id: str, rt: dict, manifest: dict,
                       event: str, opts: dict) -> dict:
    task = observed["tasks"][task_id]
    from .repairs import repair_for_task
    repair_id, repair = repair_for_task(observed, task_id)
    check_package_running(observed, event)
    spawn = spawn_parameters(ctx, task["worker"], task["reasoning"])
    lean = observed.get("lean")
    worker = lean["worker"] if lean else None
    if worker and spawn != worker["spawn"]:
        raise AidfError("configured worker profile differs from the original Lean assignment")
    if task["phase"] == "reserved":
        attempt = _current_attempt(observed, task_id)
        reserved_now = False
    else:
        guard_phase(task_id, task, event)
        waiting = _deps_status(observed, task_id, manifest["_resolved"])
        if waiting:
            raise AidfError(f"task {task_id} is waiting for integrated dependencies", waiting_for=waiting)
        review_fix = bool(repair_id) or (task["phase"] == "fix-needed" and bool(task["outstanding_findings"]))
        if review_fix and any(set(a["finding_ids"]) & set(task["outstanding_findings"])
                              and (not repair_id or a.get("repair_id") == repair_id)
                              for a in task["attempt_history"]) and not (opts.get("reason") or "").strip():
            raise AidfError("a final review fix was already assigned; --reason must reference the user's decision to retry")
        if not review_fix and task["phase"] == "fix-needed" and task["attempts"]["fix"] >= task["attempts"]["max_fix"]:
            raise AidfError("fix budget exhausted")
        if any(a.get("writer_unconfirmed") for a in task["attempt_history"]):
            raise AidfError("previous writer must be reconciled before reserving another attempt")
        intent = observed["integration"]["intent"]
        if intent and intent["status"] == "pending":
            raise AidfError("reconcile pending integration before starting from its HEAD")
        reuse = opts.get("reuse_session")
        if lean:
            if any(a["phase"] in ("running", "reserved", "blocked") or a.get("writer_unconfirmed")
                   for t in observed["tasks"].values() for a in t["attempt_history"]
                   if a["attempt_id"] == t["current_attempt"]):
                raise AidfError("reconcile the current Lean task before assigning another one")
            assigned = worker.get("session_id") if worker else None
            if reuse and reuse != assigned:
                raise AidfError("Lean must continue the assigned worker session", session_id=assigned)
            reuse = assigned
        elif reuse:
            compatible = any(
                prior.get("session_id") == reuse and not prior.get("session_closed")
                and prior["phase"] in ("implemented", "integrated")
                and prior.get("workstream") == task["workstream"]
                and prior.get("worker") == task["worker"] and prior["plan_revision"] == observed["plan_revision"]
                and prior.get("context_identities") == rt["context_identities"]
                and prior.get("model") == spawn.get("model")
                and prior.get("reasoning") == spawn.get("reasoning_effort")
                for holder in observed["tasks"].values() for prior in holder["attempt_history"]
            )
            if not compatible or project_session_active(ctx, reuse) or _was_reviewer(observed, task_id, reuse):
                raise AidfError("requested idle session is incompatible with the reserved worker context")
        check_slot_capacity(ctx, observed, runtime_limit=opts.get("runtime_limit"),
                            open_sessions=opts.get("open_sessions"), reuse=bool(reuse))
        base = worker["head"] if worker else increment_head(ctx, pkg, observed)
        number = max((a["attempt_id"] for a in task["attempt_history"]), default=0) + 1
        path = _attempt_path(pkg, task_id, number, lean=bool(lean))
        if lean and gitops.git(ctx.root, "diff", "--name-only", observed["base_commit"], "--", ".ai-framework"):
            raise AidfError("coordinator framework configuration differs from the approved increment baseline")
        branch = observed["integration"]["branch"] if lean else f"aidf/{observed['execution_id']}/{task_id}/{number}"
        if worker:
            base = worker["head"]
            _, head = _attempt_checkout(ctx, pkg, {"task_id": task_id, "attempt_id": number,
                "lean": True, "worktree": str(path), "branch": branch, "base_commit": base})
            if head != base:
                raise AidfError("Lean checkout has commits beyond its last checkpoint; preserve and inspect them")
        _handed_off_inputs(ctx, pkg, path if worker else integration_worktree(pkg), observed, task_id, rt)
        result_ref = _attempt_result_path(task_id, number)
        attempt = {
            "execution_id": observed["execution_id"], "task_id": task_id, "attempt_id": number,
            "plan_revision": observed["plan_revision"], "base_commit": base,
            "branch": branch, "worktree": str(path), "session_id": None,
            **({"lean": True, "plan_contract_sha256": task["plan_contract_sha256"]} if lean else {}),
            "worker_commit": None, "result_ref": result_ref, "evidence_refs": [], "phase": "reserved",
            "reserved_at": now_iso(precise=True),
            "finding_ids": list(repair.get("finding_ids", [repair_id])) if repair else list(task["outstanding_findings"]),
            "spawn": spawn, "reuse_session": reuse, "worker": task["worker"],
            "workstream": task["workstream"], "context_identities": rt["context_identities"],
        }
        if repair_id:
            attempt.update(repair_id=repair_id, repair_checks=list(rt["checks"]))
        with mutate(pkg) as state:
            require_state_revision(state, observed)
            task = state["tasks"][task_id]
            counter = "fix" if task["phase"] == "fix-needed" else "implementation"
            if review_fix and counter == "fix":
                task["attempts"]["max_fix"] = max(task["attempts"]["max_fix"], task["attempts"]["fix"] + 1)
            if lean and not worker:
                state["lean"]["worker"] = {"head": base, "branch": branch, "worktree": str(path),
                                           "spawn": spawn, "workstream": task["workstream"], "session_id": None}
            task["attempts"][counter] += 1
            task["attempt_history"].append(attempt)
            task.update(current_attempt=number, worker_session=None, start_snapshot=base,
                        current_snapshot=None, result_ref=None, blocker=None, resume_phase=None)
            set_phase(state, task_id, task, "reserved", event, attempt_id=number, base_commit=base,
                      findings=attempt["finding_ids"], reason=opts.get("reason"))
            task["next_action"] = next_action_for(task)
        reserved_now = True
    number = attempt["attempt_id"]
    root = _attempt_path(pkg, task_id, number, lean=bool(lean))
    if str(root) != attempt["worktree"]:
        raise AidfError("reserved worktree path does not match the package")
    result_path = safe_join(pkg, attempt["result_ref"])
    if reserved_now and result_path.exists():
        raise AidfError("reserved result path already contains an artifact", result_ref=str(result_path))
    if (reserved_now and not worker and observed["integration"].get("checkout_owner") != "project") or not root.exists():
        if worker and "model" in worker:
            raise AidfError("Lean checkout is missing; restore it before resuming the assignment")
        gitops.ensure_worktree(ctx.root, path=root, branch=attempt["branch"], base_commit=attempt["base_commit"])
    else:
        _attempt_checkout(ctx, pkg, attempt, clean=False)
    inputs = _handed_off_inputs(ctx, pkg, root, observed, task_id, rt)
    result_path.parent.mkdir(parents=True, exist_ok=True)
    review_context = {}
    if attempt["finding_ids"]:
        review = next((r for r in reversed(observed["integration"]["reviews"])
                       if set(attempt["finding_ids"]).intersection(r.get("blocking", []))), None)
        if review:
            review_context = {
                "review_ref": str(safe_join(pkg, review["ref"])),
                "reviewed_commit": review["target"],
                "reviewer_session": review.get("reviewer_session"),
                "findings": [f for f in review.get("findings", []) if f["id"] in attempt["finding_ids"]],
            }
    if repair:
        review_context["repair"] = {"finding_id": repair_id, "finding_ids": attempt["finding_ids"], "spec": str(safe_join(pkg, repair["ref"])),
                                    "responsibility": repair["tasks"][task_id]["responsibility"],
                                    "decision": repair["decision"], "approval_ref": repair["approval_ref"],
                                    "reproduction_task": repair["order"][0]}
    return {
        "task": task_id, "phase": "reserved", "attempt": number, "attempt_id": number,
        "plan_revision": observed["plan_revision"], "base_commit": attempt["base_commit"],
        "branch": attempt["branch"], "worktree": str(root), "cwd": str(root),
        "result_ref": str(result_path), "result_package_ref": attempt["result_ref"],
        "spawn": attempt["spawn"], "reuse_session": attempt.get("reuse_session"), "reserved_now": reserved_now,
        "requires_runtime_reconciliation": not reserved_now, "finding_ids": attempt["finding_ids"],
        **inputs, **review_context,
        **({"assignment": observed["execution_id"], "context_brief": str(pkg / "implementation-plan.md")}
           if lean else {}),
    }


def _attempt_checkout(ctx: Ctx, pkg: Path, attempt: dict, *, clean: bool = True) -> tuple[Path, str]:
    root = _attempt_path(pkg, attempt["task_id"], attempt["attempt_id"], lean=bool(attempt.get("lean")))
    if str(root) != attempt["worktree"] or not root.is_dir():
        raise AidfError("attempt worktree missing or mismatched", worktree=str(root))
    head = gitops.head_commit(root)
    if (gitops.repo_toplevel(root) != root or _git_common_dir(root) != _git_common_dir(ctx.root)
            or gitops.git(root, "branch", "--show-current").strip() != attempt["branch"]):
        raise AidfError("attempt worktree repository or branch differs from the reservation", worktree=str(root))
    dirty = gitops.dirty_files(root) if clean else []
    if dirty:
        raise AidfError("attempt worktree contains local changes", worktree=str(root), changes=dirty)
    if not gitops.is_ancestor(root, attempt["base_commit"], head):
        raise AidfError("attempt HEAD is not descended from its reserved base", head=head, base=attempt["base_commit"])
    return root, head


def _attempt_diff(root: Path, base: str, head: str) -> list[str]:
    commits = gitops.git(root, "rev-list", "--parents", f"{base}..{head}").splitlines()
    changed = set()
    for line in commits:
        commit, *parents = line.split()
        for parent in parents:
            changed.update(item["path"] for item in gitops.changed_files(root, parent, commit))
    return sorted(changed)


def _check_worker_changes(ctx: Ctx, changed: list[str], *, read_only: bool = False) -> None:
    if read_only and changed:
        raise AidfError("read-only tasks cannot change repository files", paths=changed)
    # The framework owns its installed policy and evidence workspace, independently
    # of whether the planner suggested any paths in the task brief.
    protected = (".ai-framework", ctx.rel(ctx.exec_root).rstrip("/"))
    outside = [path for path in changed if any(path == p or path.startswith(p + "/") for p in protected)]
    if outside:
        raise AidfError("worker changes include protected framework or execution files", paths=outside)


def _submit_increment(ctx: Ctx, pkg: Path, observed: dict, task_id: str, rt: dict, opts: dict) -> dict:
    attempt = _require_attempt(observed, task_id, opts.get("attempt"))
    if attempt.get("lean") and attempt["phase"] in ("implemented", "integrated"):
        return {"task": task_id, "phase": attempt["phase"], "attempt": attempt["attempt_id"],
                "worker_commit": attempt["worker_commit"]}
    root, head = _attempt_checkout(ctx, pkg, attempt)
    if attempt["phase"] in ("implemented", "integrated"):
        if head != attempt["worker_commit"]:
            raise AidfError("attempt has already submitted a different worker commit", worker_commit=attempt["worker_commit"])
        return {"task": task_id, "phase": attempt["phase"], "attempt": attempt["attempt_id"], "worker_commit": head}
    check_package_running(observed, "submit")
    guard_phase(task_id, observed["tasks"][task_id], "submit")
    if head == attempt["base_commit"]:
        raise AidfError("submit requires a distinct committed attempt; use an empty commit for a no-change result")
    result = safe_join(pkg, _attempt_result_path(task_id, attempt["attempt_id"]))
    if result != safe_join(pkg, attempt["result_ref"]) or not result.is_file():
        raise AidfError("reserved worker result missing", result_ref=str(result))
    try:
        metadata, body = split_front_matter(result.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        raise AidfError("cannot read worker result", result_ref=str(result)) from exc
    identity = {key: attempt[key] for key in ("execution_id", "plan_revision", "task_id", "attempt_id")}
    identity["worker_commit"] = head
    if not isinstance(metadata, dict) or not body.strip() or any(
        type(metadata.get(key)) is not type(value) or metadata.get(key) != value for key, value in identity.items()
    ):
        raise AidfError("result front matter does not match the reserved attempt and worker commit",
                        result_ref=str(result), expected=identity)
    result_sha = sha256_file(result)
    changed = _attempt_diff(root, attempt["base_commit"], head)
    _check_worker_changes(ctx, changed, read_only=rt["read_only"])
    if attempt.get("repair_id") and not changed:
        raise AidfError("an approved repair part requires a committed change")
    tree = gitops.git(root, "rev-parse", f"{head}^{{tree}}").strip()
    task = observed["tasks"][task_id]
    evidence = [entry for entry in task["evidence"] if entry.get("attempt_id") == attempt["attempt_id"]
                and entry.get("plan_revision") == attempt["plan_revision"] and entry.get("commit") == head]
    unmet = attempt_evidence_issues(ctx, task, rt, attempt, head, tree)
    if unmet:
        raise AidfError("attempt checks are not satisfied", unmet=unmet)
    from .findings import attempt_proof_missing
    if missing := attempt_proof_missing(observed, attempt, head):
        raise AidfError("review findings lack passing worker verification", findings=missing)
    with mutate(pkg) as state:
        require_state_revision(state, observed)
        task = state["tasks"][task_id]
        current = _current_attempt(state, task_id)
        refs = sorted({entry["log_ref"] for entry in evidence if entry.get("log_ref")})
        current.update(phase="implemented", worker_commit=head,
                       evidence_refs=refs, result_sha256=result_sha, finished_at=now_iso(precise=True))
        task.update(current_snapshot=tree, result_ref=current["result_ref"], touched_files=changed)
        set_phase(state, task_id, task, "implemented", "submit", attempt_id=attempt["attempt_id"],
                  worker_commit=head, session=attempt["session_id"])
        task["next_action"] = next_action_for(task)
        if lean := state.get("lean"):
            lean["worker"].update(head=head, checkpoint=[task_id, attempt["attempt_id"]])
            progress_transition(state, task_id, "implemented", head)
            task["next_action"] = "next Lean task or integrate the increment"
    return {"task": task_id, "phase": "implemented", "attempt": attempt["attempt_id"],
            "worker_commit": head, "tree": tree, "result_ref": str(result), "evidence_refs": refs}


def _finish_intent(ctx: Ctx, pkg: Path, intent: dict) -> dict:
    root = _attempt_path(pkg, intent["task_id"], intent["attempt_id"], lean=bool(intent.get("lean")))
    with bound_validation_guard(pkg, root):
        current = load_state(pkg)
        if current["integration"]["intent"] != intent:
            raise AidfError("integration intent changed before recovery; retry with the recorded candidate")
        return _apply_intent(ctx, pkg, current)


def _inspect_intent(ctx: Ctx, pkg: Path, state: dict) -> tuple[Path, str]:
    integration = state["integration"]
    intent = integration["intent"]
    if (intent["branch"] != integration["branch"] or intent["before"] != integration["commit"]
            or intent["plan_revision"] != state["plan_revision"]):
        raise AidfError("pending integration intent differs from its recorded branch, base or plan revision")
    root = integration_worktree(pkg)
    if _git_common_dir(root) != _git_common_dir(ctx.root):
        raise AidfError("integration worktree repository differs from the canonical package")
    candidate = intent["candidate_commit"]
    tree = gitops.git(ctx.root, "rev-parse", f"{candidate}^{{tree}}").strip()
    if tree != intent["candidate_tree"]:
        raise AidfError("stored integration candidate tree differs from the Git object")
    if bool(intent.get("lean")) != bool(state.get("lean")):
        raise AidfError("integration intent differs from the prepared execution strategy")
    inspection = gitops.inspect_merge(root, branch=intent["branch"], before=intent["before"],
                                      candidate_commit=candidate, fast_forward=bool(state.get("lean")))
    if inspection == "diverged":
        raise AidfError("integration HEAD diverged; preserve and inspect the worktree", worktree=str(root),
                        expected_before=intent["before"], expected_candidate=candidate, actual=gitops.head_commit(root))
    dirty = gitops.dirty_files(root)
    if dirty:
        raise AidfError("integration worktree contains local changes", worktree=str(root), changes=dirty)
    parents = gitops.git(ctx.root, "rev-list", "--parents", "-n", "1", candidate).split()[1:]
    if not state.get("lean") and parents != [intent["before"], intent["worker_commit"]]:
        raise AidfError("stored integration candidate does not match the recorded ancestry")
    return root, inspection


def _apply_intent(ctx: Ctx, pkg: Path, observed: dict) -> dict:
    intent = observed["integration"]["intent"]
    root, inspection = _inspect_intent(ctx, pkg, observed)
    candidate = intent["candidate_commit"]
    tree = intent["candidate_tree"]
    task_id = intent["task_id"]
    number = intent["attempt_id"]
    lean = observed.get("lean")
    if lean:
        covered = _lean_integration_tasks(ctx, pkg, observed, task_id, number, intent["before"])
        if candidate != lean["worker"]["head"] or candidate != intent["worker_commit"]:
            raise AidfError("Lean candidate differs from the last checkpoint")
    elif inspection == "pending":
        attempt = _current_attempt(observed, task_id, number)
        worker_root, head = _attempt_checkout(ctx, pkg, attempt)
        if head != intent["worker_commit"]:
            raise AidfError("worker HEAD changed after the integration intent was recorded")
        route = load_prepared_plan(ctx, pkg, "increment", observed)["_resolved"][task_id]
        worker_tree = gitops.git(worker_root, "rev-parse", f"{head}^{{tree}}").strip()
        unmet = attempt_evidence_issues(ctx, observed["tasks"][task_id], route, attempt, head, worker_tree)
        if unmet:
            raise AidfError("attempt checks are not satisfied", unmet=unmet,
                            next_action="rerun the checks or use task block --cancel-intent for this attempt")
    if lean:
        if inspection != "applied":
            raise AidfError("increment branch is not at its verified worker checkpoint")
    else:
        gitops.advance_integration(root, branch=intent["branch"], before=intent["before"], candidate_commit=candidate)
    with mutate(pkg) as state:
        integration = state["integration"]
        if integration["intent"] != intent or state["plan_revision"] != intent["plan_revision"]:
            raise AidfError("integration intent changed before checkpoint; preserve the checkout and inspect state")
        for tid in (covered if lean else [task_id]):
            task = state["tasks"][tid]
            attempt = _current_attempt(state, tid)
            attempt.update(phase="integrated", integration_commit=candidate, integration_tree=tree)
            task.update(integration_commit=candidate, integration_tree=tree,
                        completed_at=None if lean else now_iso(precise=True))
            set_phase(state, tid, task, "integrated", "integrate", attempt_id=attempt["attempt_id"], commit=candidate,
                      tree=tree, worker_commit=attempt["worker_commit"])
            task["next_action"] = next_action_for(task)
        integration.update(commit=candidate, tree=tree, intent={**intent, "status": "applied"})
        state["completion_snapshot"] = candidate if all(entry["phase"] == "integrated"
                                                       for entry in state["tasks"].values()) else None
        state["acceptance"].update(ref=None, manual_checks=[], at=None, snapshot=None, review_id=None,
                                   commit=None, tree=None, plan_revision=None, evidence_refs=[])
        from .findings import refresh_resolution_status
        refresh_resolution_status(state)
    return {"task": task_id, "phase": "integrated", "attempt": number, "commit": candidate, "tree": tree,
            "worker_commit": intent["worker_commit"]}


def _integrate_increment(ctx: Ctx, pkg: Path, observed: dict, task_id: str, rt: dict, opts: dict) -> dict:
    attempt = _require_attempt(observed, task_id, opts.get("attempt"))
    intent = observed["integration"]["intent"]
    if intent and intent["status"] == "pending":
        recovered = _finish_intent(ctx, pkg, intent)
        if recovered["task"] == task_id:
            return recovered
        observed = load_state(pkg)
    if attempt["phase"] == "integrated":
        return {"task": task_id, "phase": "integrated", "attempt": attempt["attempt_id"],
                "commit": attempt["integration_commit"], "tree": attempt["integration_tree"],
                "worker_commit": attempt["worker_commit"]}
    root = _attempt_path(pkg, task_id, attempt["attempt_id"], lean=bool(attempt.get("lean")))
    with bound_validation_guard(pkg, root):
        current = load_state(pkg)
        intended = _prepare_attempt_merge(ctx, pkg, current, task_id, rt, attempt["attempt_id"])
    return _finish_intent(ctx, pkg, intended)


def _lean_integration_tasks(ctx: Ctx, pkg: Path, state: dict, task_id: str, number: int, before: str) -> list[str]:
    worker = state["lean"]["worker"]
    reviews = state["integration"]["reviews"]
    final_blocked = bool(reviews and reviews[-1].get("final") and reviews[-1]["verdict"] == "BLOCKED")
    allowed = ("implemented", "integrated", "fix-needed", "pending") if final_blocked else ("implemented", "integrated")
    if worker["checkpoint"] != [task_id, number] or any(t["phase"] not in allowed for t in state["tasks"].values()):
        raise AidfError("Lean integrates only the latest checkpoint, with all initial tasks finished and no live attempt")
    root, head = _attempt_checkout(ctx, pkg, _current_attempt(state, task_id, number))
    if head != worker["head"]:
        raise AidfError("Lean checkout changed after the last checkpoint", head=head)
    routes = load_prepared_plan(ctx, pkg, "increment", state)["_resolved"]
    chain = {}
    for tid, task in state["tasks"].items():
        if task["phase"] != "implemented":
            continue
        attempt = _current_attempt(state, tid)
        base, commit = attempt["base_commit"], attempt["worker_commit"]
        if base in chain or base == commit or not gitops.is_ancestor(root, base, commit):
            raise AidfError("Lean task checkpoints do not form one integration chain", task=tid)
        if not gitops.is_ancestor(root, commit, head):
            raise AidfError("Lean checkpoint is absent from the candidate", task=tid)
        result = safe_join(pkg, attempt["result_ref"])
        if not result.is_file() or sha256_file(result) != attempt["result_sha256"]:
            raise AidfError("submitted result changed after submit", result_ref=str(result))
        _check_worker_changes(ctx, _attempt_diff(root, base, commit), read_only=routes[tid]["read_only"])
        tree = gitops.git(root, "rev-parse", f"{commit}^{{tree}}").strip()
        if unmet := attempt_evidence_issues(ctx, task, routes[tid], attempt, commit, tree):
            raise AidfError("attempt checks are not satisfied", task=tid, unmet=unmet)
        chain[base] = (tid, commit)
    covered = []
    while before in chain:
        tid, before = chain.pop(before)
        covered.append(tid)
    if chain or before != head:
        raise AidfError("Lean checkpoints do not cover the candidate from its integration base")
    return covered


def _prepare_attempt_merge(ctx: Ctx, pkg: Path, observed: dict, task_id: str, rt: dict, number: int) -> dict:
    check_package_running(observed, "integrate")
    task = observed["tasks"][task_id]
    guard_phase(task_id, task, "integrate")
    attempt = _current_attempt(observed, task_id, number)
    before = observed["integration"]["commit"] if observed.get("lean") else increment_head(ctx, pkg, observed)
    worker = attempt["worker_commit"]
    if observed.get("lean"):
        _lean_integration_tasks(ctx, pkg, observed, task_id, number, before)
        return _save_integration_intent(pkg, observed, attempt, before, worker,
                                        gitops.git(ctx.root, "rev-parse", f"{worker}^{{tree}}").strip())
    root, head = _attempt_checkout(ctx, pkg, attempt)
    if head != worker:
        raise AidfError("worker HEAD changed after submit", expected=worker, head=head, worktree=str(root))
    result = safe_join(pkg, attempt["result_ref"])
    if not result.is_file() or sha256_file(result) != attempt.get("result_sha256"):
        raise AidfError("submitted result changed after submit", result_ref=str(result))
    _check_worker_changes(ctx, _attempt_diff(root, attempt["base_commit"], worker), read_only=rt["read_only"])
    worker_tree = gitops.git(root, "rev-parse", f"{worker}^{{tree}}").strip()
    unmet = attempt_evidence_issues(ctx, task, rt, attempt, worker, worker_tree)
    if unmet:
        raise AidfError("attempt checks are not satisfied", unmet=unmet)
    try:
        candidate = gitops.prepare_merge(ctx.root, before=before, worker_commit=worker,
                                         scratch_path=safe_join(pkg, "execution/merge-scratch"))
    except AidfError as exc:
        # Conflicts leave Git and evidence intact; the owner can block and
        # reconcile the attempt before starting again on the current HEAD.
        raise AidfError(exc.message, **{**exc.details, "worktree": str(root), "worker_commit": worker,
                                       "next_action": "block this attempt and reconcile its worker before retrying"}) from exc
    tree = gitops.git(ctx.root, "rev-parse", f"{candidate}^{{tree}}").strip()
    changes = [item["path"] for item in gitops.changed_files(ctx.root, before, candidate)]
    _check_worker_changes(ctx, changes, read_only=rt["read_only"])
    return _save_integration_intent(pkg, observed, attempt, before, candidate, tree)


def _save_integration_intent(pkg: Path, observed: dict, attempt: dict, before: str,
                             candidate: str, tree: str) -> dict:
    task_id, worker = attempt["task_id"], attempt["worker_commit"]
    intent = {
        **({"lean": True, "checkpoint_plan_revision": attempt["plan_revision"]} if observed.get("lean") else {}),
        "task_id": task_id, "attempt_id": attempt["attempt_id"], "plan_revision": observed["plan_revision"],
        "branch": observed["integration"]["branch"], "before": before, "worker_commit": worker,
        "candidate_commit": candidate, "candidate_tree": tree, "status": "pending",
    }
    with mutate(pkg) as state:
        require_state_revision(state, observed)
        state["integration"]["intent"] = intent
        record(state, "integration-intent", task_id, attempt_id=attempt["attempt_id"], before=before,
               worker_commit=worker, candidate_commit=candidate, candidate_tree=tree)
    return intent


def _block_increment(ctx: Ctx, pkg: Path, observed: dict, task_id: str, event: str, opts: dict) -> dict:
    task = observed["tasks"][task_id]
    guard_phase(task_id, task, event)
    attempt = _require_attempt(observed, task_id, opts.get("attempt")) if task["current_attempt"] else None
    stopped = opts.get("writer_stopped", False)
    if event == "unblock" and attempt and attempt.get("writer_unconfirmed") and not stopped:
        raise AidfError("verify the previous session stopped writing, then repeat with --writer-stopped")
    lean = observed.get("lean")
    if lean and event == "block" and task["phase"] not in ("running", "reserved"):
        raise AidfError("use package block to preserve Lean checkpoints or pause between tasks")
    if event == "block" and (not opts.get("reason") or not opts.get("next_action")):
        raise AidfError("block requires --reason and --next-action")
    intent = observed["integration"]["intent"]
    owns_pending = (intent and intent["status"] == "pending" and intent["task_id"] == task_id
                    and attempt and intent["attempt_id"] == attempt["attempt_id"])
    cancelled = None
    if opts.get("cancel_intent"):
        if not owns_pending:
            raise AidfError("no pending integration intent matches this task attempt")
        require_writer(ctx, observed["execution_id"])
        _, inspection = _inspect_intent(ctx, pkg, observed)
        if inspection == "applied":
            raise AidfError("integration candidate is already applied; run aidf resume to checkpoint it",
                            candidate_commit=intent["candidate_commit"])
        cancelled = intent
    elif owns_pending:
        raise AidfError("reconcile the pending integration or use block --cancel-intent for an unapplied intent")
    backup = {}
    if attempt and attempt["phase"] in ("reserved", "running", "implemented", "blocked"):
        root = Path(attempt["worktree"])
        if root.is_dir():
            root, head = _attempt_checkout(ctx, pkg, attempt, clean=False)
            backup = {"preserved_head": head, "uncommitted_paths": gitops.dirty_files(root)}
    with mutate(pkg) as state:
        require_state_revision(state, observed)
        task = state["tasks"][task_id]
        if event == "block":
            if cancelled:
                state["integration"]["intent"] = None
                record(state, "integration-intent-cancelled", task_id, intent=cancelled, reason=opts["reason"])
            if attempt:
                current = _current_attempt(state, task_id)
                active = current["phase"] in ("reserved", "running")
                current.update(phase="blocked", writer_unconfirmed=bool(active and not stopped), **backup)
                if stopped:
                    current["stopped_at"] = now_iso(precise=True)
            task["blocker"] = {"reason": opts["reason"], "next_action": opts["next_action"], "at": now_iso()}
            target = "blocked"
        else:
            if attempt:
                current = _current_attempt(state, task_id)
                current.update(writer_unconfirmed=False, **backup)
                if stopped:
                    current["stopped_at"] = now_iso(precise=True)
            task["blocker"] = None
            if lean and attempt:
                worker = state["lean"]["worker"]
                previous = worker["session_id"] or current.get("reuse_session")
                if previous:
                    state["sessions"]["workstreams"][worker["workstream"]]["status"] = "closed"
                    record(state, "session-close", task_id, session=previous, reason="writer stopped for recovery")
                worker["session_id"] = None
                current.update(phase="reserved", reuse_session=None, session_id=None)
                task["worker_session"] = None
                target = "reserved"
            else:
                target = "fix-needed" if task["integration_commit"] else "pending"
        set_phase(state, task_id, task, target, event, attempt_id=task["current_attempt"],
                  cause=opts.get("reason"), writer_stopped=stopped)
        task["next_action"] = next_action_for(task)
    if cancelled:
        backup["cancelled_intent"] = cancelled
    return {"task": task_id, "phase": target, **backup}


def _increment_task_event(ctx: Ctx, pkg: Path, execution_id: str, task_ids: list[str], event: str, opts: dict) -> dict:
    handlers = ("start", "fix-start", "submit", "integrate", "block", "unblock", "reopen")
    if event not in handlers:
        raise AidfError(f"increment tasks use {', '.join(handlers)}; review the integrated candidate")
    uses_slots = event != "integrate"
    uses_branch = event in ("start", "fix-start", "integrate", "block", "reopen")
    with (slot_guard(ctx) if uses_slots else nullcontext()), (
        integration_guard(ctx, execution_id) if uses_branch else nullcontext()
    ):
        observed = load_state(pkg)
        task_ids = task_ids or [_resolve_task_id(observed, None)]
        if len(task_ids) != 1:
            raise AidfError("increment attempt operations take exactly one task")
        task_id = _resolve_task_id(observed, task_ids[0])
        if event in ("block", "unblock"):
            # A stale plan can still stop and reconcile work already assigned under it.
            if opts.get("cancel_intent"):
                attempt = _require_attempt(observed, task_id, opts.get("attempt"))
                root = _attempt_path(pkg, task_id, attempt["attempt_id"], lean=bool(attempt.get("lean")))
                with bound_validation_guard(pkg, root):
                    result = _block_increment(ctx, pkg, load_state(pkg), task_id, event, opts)
            else:
                result = _block_increment(ctx, pkg, observed, task_id, event, opts)
            return {"ok": True, "execution_id": execution_id, **result}
        require_writer(ctx, execution_id)
        if observed.get("lean", {}).get("accepted_at") and event not in ("submit", "integrate"):
            raise AidfError("Lean acceptance is finalized; finish synchronization and closeout")
        manifest = load_prepared_plan(ctx, pkg, "increment", observed)
        rt = manifest["_resolved"][task_id]
        if event in ("start", "fix-start"):
            result = _reserve_increment(ctx, pkg, observed, task_id, rt, manifest, event, opts)
        elif event == "submit":
            attempt = _require_attempt(observed, task_id, opts.get("attempt"))
            root = _attempt_path(pkg, task_id, attempt["attempt_id"], lean=bool(attempt.get("lean")))
            with bound_validation_guard(pkg, root):
                result = _submit_increment(ctx, pkg, load_state(pkg), task_id, rt, opts)
        elif event == "integrate":
            result = _integrate_increment(ctx, pkg, observed, task_id, rt, opts)
        elif event == "reopen":
            check_package_running(observed, "reopen")
            reviews = observed["integration"]["reviews"]
            ci_repair = (observed.get("lean") and reviews and reviews[-1]["verdict"] in ("BLOCKED", "APPROVED")
                         and not observed["integration"]["outstanding_findings"] and any(
                             step["latest"] == "failed" for step in integration_validation_missing(ctx, observed, manifest)))
            if not ci_repair and any(r.get("final") and r["verdict"] != "ABORTED" for r in reviews):
                raise AidfError("task scope is frozen after final review starts; use the assigned review findings")
            guard_phase(task_id, observed["tasks"][task_id], "reopen")
            attempt = _require_attempt(observed, task_id, opts.get("attempt"))
            if not opts.get("reason"):
                raise AidfError("reopen requires --reason")
            with mutate(pkg) as state:
                require_state_revision(state, observed)
                task = state["tasks"][task_id]
                state["completion_snapshot"] = None
                if ci_repair and reviews[-1]["verdict"] == "APPROVED":
                    state["integration"]["reviews"][-1]["superseded"] = True
                set_phase(state, task_id, task, "fix-needed", "reopen", reason=opts["reason"],
                          attempt_id=attempt["attempt_id"])
                task["next_action"] = next_action_for(task)
            result = {"task": task_id, "phase": "fix-needed", "attempt": attempt["attempt_id"]}
    return {"ok": True, "execution_id": execution_id, **result}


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


def _assign_worker(state: dict, task_id: str, session_id: str,
                   model: str | None = None, reasoning: str | None = None) -> None:
    task = state["tasks"][task_id]
    if _was_reviewer(state, task_id, session_id):
        raise AidfError("worker session must be independent of the reviewer sessions for this task")
    task.update(worker_session=session_id, actual_model=model, actual_reasoning=reasoning)
    record(state, "session", task_id, role="worker", session=session_id, model=model, reasoning=reasoning)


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
    _check_worker_changes(ctx, [c["path"] for c in changes], read_only=resolved[task_id]["read_only"])
    outside = [c["path"] for c in changes if scope and not any(owns_path(entry, c["path"]) for entry in scope)]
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
        out["outside_suggested_paths"] = outside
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
    fixed = model_profile(ctx.cfg, worker)["plan_reasoning"]
    reasoning = opts.get("reasoning") or fixed or task["reasoning"]
    if not (opts.get("reason") or "").strip():
        raise AidfError("escalate requires --reason describing the capability gap")
    if fixed and worker == task["worker"] and reasoning == fixed and task["reasoning"] != fixed:
        raise AidfError("escalation cannot lower the current worker reasoning")
    if reasoning not in REASONING_LEVELS:
        raise AidfError(f"invalid reasoning level: {reasoning}")
    if worker == task["worker"] and reasoning == task["reasoning"]:
        raise AidfError("escalation must change the worker or the reasoning level")
    spawn = spawn_parameters(ctx, worker, reasoning)
    previous = {"worker": task["worker"], "reasoning": task["reasoning"], "session": task["worker_session"]}
    task.update(worker=worker, reasoning=reasoning, worker_session=None, actual_model=None, actual_reasoning=None)
    task["attempts"]["escalations"] += 1
    if task["phase"] == "fixing":
        set_phase(state, task_id, task, "changes_requested", "escalate", worker=worker, reasoning=reasoning, reason=opts["reason"])
    else:
        record(state, "escalate", task_id, worker=worker, reasoning=reasoning, reason=opts.get("reason"))
    if task["phase"] == "blocked" and task["resume_phase"] == "fixing":
        task["resume_phase"] = "changes_requested"
    handover = _worker_handover(ctx, pkg, mode, state, task_id, resolved[task_id], spawn)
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

# --------------------------------------------------------------------------- sessions

def _bind_increment_worker(ctx: Ctx, pkg: Path, execution_id: str, task_id: str | None,
                           session_id: str | None, model: str | None, reasoning: str | None,
                           number: int | None, cwd: str | None) -> dict:
    if not session_id:
        raise AidfError("session id required")
    with slot_guard(ctx):
        observed = load_state(pkg)
        require_writer(ctx, execution_id)
        load_prepared_plan(ctx, pkg, "increment", observed)
        task_id = _resolve_task_id(observed, task_id)
        attempt = _require_attempt(observed, task_id, number)
        lean = observed.get("lean")
        worker = lean["worker"] if lean else None
        if lean and (not (model or "").strip() or not (reasoning or "").strip()):
            raise AidfError("Lean requires the runtime-confirmed actual model and reasoning")
        if worker and ((worker.get("session_id") and worker["session_id"] != session_id)
                       or ("model" in worker and (worker["model"], worker["reasoning"]) != (model, reasoning))):
            raise AidfError("Lean registration must preserve the assigned session and actual worker profile")
        if attempt["phase"] == "running" and attempt["session_id"] == session_id:
            return {"ok": True, "task": task_id, "role": "worker", "session_id": session_id, "attempt": number}
        if attempt["phase"] != "reserved":
            raise AidfError("worker registration requires a currently reserved attempt")
        check_package_running(observed, "session")
        if cwd is None or not Path(cwd).is_absolute() or Path(cwd).resolve() != Path(attempt["worktree"]):
            raise AidfError("worker registration requires the runtime-confirmed absolute --cwd for the reserved worktree",
                            expected=attempt["worktree"], reported=cwd)
        checkout, head = _attempt_checkout(ctx, pkg, attempt, clean=False)
        if lean and not attempt.get("started_at") and (head != attempt["base_commit"] or gitops.dirty_files(checkout)):
            raise AidfError("reserved Lean checkout moved or is dirty before first writer registration; reconcile setup before writing")
        if lean and gitops.git(ctx.root, "diff", "--name-only", observed["base_commit"], "--", ".ai-framework"):
            raise AidfError("coordinator framework configuration differs from the approved increment baseline")
        if attempt.get("reuse_session") and attempt["reuse_session"] != session_id:
            raise AidfError("reported session differs from the reserved idle session")
        check_spawn_receipt(attempt["spawn"], model, reasoning)
        if project_session_active(ctx, session_id, exclude_attempt=attempt,
                                  allow_idle_lean_owner=execution_id if lean else None) or any(
            _was_reviewer(observed, tid, session_id) for tid in (observed["tasks"] if lean else [task_id])
        ):
            raise AidfError("session is already assigned or cannot serve as this worker")
        with mutate(pkg) as state:
            require_state_revision(state, observed)
            task = state["tasks"][task_id]
            current = _current_attempt(state, task_id)
            current.update(phase="running", session_id=session_id, started_at=now_iso(precise=True),
                           model=model, reasoning=reasoning)
            _assign_worker(state, task_id, session_id, model, reasoning)
            state["sessions"]["workstreams"][task["workstream"]] = {
                "agent": task["worker"], "status": "active", "session_id": session_id,
                "model": model, "reasoning": reasoning, "at": now_iso(),
                "requested_model": attempt["spawn"].get("model"),
                "requested_reasoning": attempt["spawn"].get("reasoning_effort"),
                "plan_revision": state["plan_revision"], "context_identities": task["context_identities"],
                "worktree": attempt["worktree"],
            }
            set_phase(state, task_id, task, "running", "register-worker", attempt_id=number, session=session_id)
            task["next_action"] = next_action_for(task)
            if lean:
                state["lean"]["worker"].update(session_id=session_id, model=model, reasoning=reasoning)
                progress_transition(state, task_id, "active", (task.get("progress") or {}).get("commit"))
    return {"ok": True, "task": task_id, "role": "worker", "session_id": session_id, "attempt": number}


def set_session(ctx: Ctx, execution_id: str, task_id: str | None, role: str, session_id: str | None,
                model: str | None, reasoning: str | None, close: str | None, *,
                attempt: int | None = None, cwd: str | None = None, review_id: str | None = None,
                writer_stopped: bool = False) -> dict:
    pkg, mode = locate(ctx, execution_id)
    if mode == "increment" and not close:
        if role == "worker":
            return _bind_increment_worker(ctx, pkg, execution_id, task_id, session_id, model, reasoning, attempt, cwd)
        if role == "integration-reviewer":
            from .review import bind_integration_reviewer
            if task_id or not review_id or not session_id:
                raise AidfError("integration reviewer registration requires --review-id and --id")
            return bind_integration_reviewer(ctx, execution_id, review_id=review_id, session_id=session_id,
                                             model=model, reasoning=reasoning)
        if role == "reviewer":
            raise AidfError("increment reviewers bind to the integration review")
    with (slot_guard(ctx) if mode == "increment" else nullcontext()):
        if mode == "increment" and close:
            state = load_state(pkg)
            worker = state.get("lean", {}).get("worker") or {}
            owns_lean = worker.get("session_id") == close
            if project_session_active(ctx, close, allow_idle_lean_owner=execution_id if owns_lean else None):
                raise AidfError("reconcile the active attempt or review before closing its session")
            if owns_lean and not writer_stopped:
                raise AidfError("confirm the Lean runtime writer has stopped, then use --writer-stopped")
        return _set_legacy_session(ctx, pkg, mode, task_id, role, session_id, model, reasoning, close)


def _set_legacy_session(ctx: Ctx, pkg: Path, mode: str, task_id: str | None, role: str, session_id: str | None,
                        model: str | None, reasoning: str | None, close: str | None) -> dict:
    with mutate(pkg) as state:
        if close:
            closed = []
            worker = state.get("lean", {}).get("worker") or {}
            if worker.get("session_id") == close:
                worker["session_id"] = None
                closed.append("lean.worker")
            for ws, info in state["sessions"]["workstreams"].items():
                if info.get("session_id") == close and info.get("status") in ("active", "idle"):
                    info["status"] = "closed"
                    closed.append(ws)
            for tid, task in state["tasks"].items():
                for attempt in task["attempt_history"]:
                    if attempt.get("session_id") == close:
                        attempt["session_closed"] = True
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
    if execution_id:
        pkg, mode = locate(ctx, execution_id)
        state = load_state(pkg)
        if mode == "increment" and task_id is None:
            commit = increment_head(ctx, pkg, state)
            return {"ok": True, "snapshot": state["integration"]["tree"], "commit": commit}
        if mode == "increment":
            task_id = _resolve_task_id(state, task_id)
            attempt = _current_attempt(state, task_id)
            root, head = _attempt_checkout(ctx, pkg, attempt, clean=False)
            if attempt.get("lean") and attempt.get("worker_commit"):
                head = attempt["worker_commit"]
                current = gitops.git(root, "rev-parse", f"{head}^{{tree}}").strip()
            else:
                current = Ctx(root, ctx.cfg).snapshot()
            out = {"ok": True, "snapshot": current, "commit": head}
        else:
            current = ctx.snapshot()
            out = {"ok": True, "snapshot": current}
        task_id = _resolve_task_id(state, task_id)
        task = state["tasks"][task_id]
        out.update({"task": task_id, "submitted_snapshot": task["current_snapshot"],
                    "changed_since_submit": bool(task["current_snapshot"]) and task["current_snapshot"] != current,
                    "last_reviewed_snapshot": task["last_reviewed_snapshot"]})
        return out
    return {"ok": True, "snapshot": ctx.snapshot()}


def diff_cmd(ctx: Ctx, execution_id: str, task_id: str | None, base: str | None, target: str | None,
             patch: bool) -> dict:
    pkg, mode = locate(ctx, execution_id)
    state = load_state(pkg)
    task_id = _resolve_task_id(state, task_id)
    task = state["tasks"][task_id]
    base = base or task["start_snapshot"]
    if not base:
        raise AidfError(f"task {task_id} has not started; no baseline snapshot")
    if not target and mode == "increment":
        attempt = _current_attempt(state, task_id)
        root, _ = _attempt_checkout(ctx, pkg, attempt, clean=False)
        target = (attempt.get("worker_commit") if attempt.get("lean") else None) or Ctx(root, ctx.cfg).snapshot()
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
    if mode == "increment":
        observed = load_state(pkg)
        task_id = _resolve_task_id(observed, task_id)
        task = observed["tasks"][task_id]
        rt = load_prepared_plan(ctx, pkg, mode, observed)["_resolved"][task_id]
        attempt = _current_attempt(observed, task_id)
        root, live_head = _attempt_checkout(ctx, pkg, attempt, clean=False)
        head = (attempt.get("worker_commit") if attempt.get("lean") else None) or live_head
        data = {"execution_id": execution_id, "task": task_id, "phase": task["phase"],
                "plan_revision": observed["plan_revision"], "attempt": attempt["attempt_id"],
                "base_commit": attempt["base_commit"], "branch": attempt["branch"],
                "worktree": str(root), "head": head, "dirty_paths": gitops.dirty_files(root),
                "session_id": attempt["session_id"], "outstanding_findings": task["outstanding_findings"],
                "result_ref": str(safe_join(pkg, attempt["result_ref"])), "next_action": task["next_action"],
                **_handed_off_inputs(ctx, pkg, root, observed, task_id, rt)}
        if observed.get("lean"):
            data.update(checkout_head=live_head, context_brief=str(pkg / "implementation-plan.md"),
                        checkpoint_plan_revision=attempt["plan_revision"],
                        completed_tasks={tid: t["progress"] for tid, t in observed["tasks"].items()
                                         if t["phase"] in ("implemented", "integrated")},
                        pending_sync=pending_sync_ids(observed), evidence_refs=attempt["evidence_refs"],
                        committed_paths=gitops.changed_files(root, attempt["base_commit"], head),
                        result_exists=safe_join(pkg, attempt["result_ref"]).is_file())
        ref = safe_join(pkg, f"execution/checkpoints/{task_id}/{attempt['attempt_id']}.yaml")
        atomic_write_text(ref, dump(data) + "\n")
        return {"ok": True, **data, "checkpoint_ref": str(ref)}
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
    if mode == "increment":
        return _resume_increment(ctx, pkg, state)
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


def _resume_increment(ctx: Ctx, pkg: Path, observed: dict) -> dict:
    execution_id = observed["execution_id"]
    issues = []
    output = {"execution_id": execution_id, "status": observed["status"],
              "plan_revision": observed["plan_revision"], "issues": issues}
    try:
        with integration_guard(ctx, execution_id):
            observed = load_state(pkg)
            load_prepared_plan(ctx, pkg, "increment", observed)
            if str(observed["framework_version"]).split(".")[0] != framework_version().split(".")[0]:
                raise AidfError(f"state written by framework {observed['framework_version']}, installed {framework_version()}")
            intent = observed["integration"]["intent"]
            if intent and intent["status"] == "pending":
                require_writer(ctx, execution_id)
                output["recovered_integration"] = _finish_intent(ctx, pkg, intent)
                observed = load_state(pkg)
            if observed.get("lean", {}).get("worker") and not all(
                    t["phase"] == "integrated" for t in observed["tasks"].values()):
                output["head"] = gitops.head_commit(integration_worktree(pkg))
            elif observed["integration"]["commit"]:
                output["head"] = increment_head(ctx, pkg, observed)
    except AidfError as exc:
        issues.extend(exc.details.get("issues") or [exc.message])
        if exc.details:
            output["details"] = exc.details
    output["recorded_attempts"] = [
        {key: attempt.get(key) for key in ("task_id", "attempt_id", "phase", "session_id", "worktree", "base_commit")}
        for task in observed["tasks"].values() for attempt in task["attempt_history"]
        if attempt["phase"] in ("reserved", "running", "implemented") or attempt.get("writer_unconfirmed")
    ]
    if lean := observed.get("lean"):
        worker = lean["worker"]
        output["assignment"] = worker
        output["pending_sync"] = pending_sync_ids(observed)
        if not issues and worker and observed["status"] != "completed":
            active = next((a for a in output["recorded_attempts"] if a["phase"] in ("running", "reserved", "blocked")), None)
            ref = [active["task_id"], active["attempt_id"]] if active else worker.get("checkpoint")
            if ref:
                task = observed["tasks"][ref[0]]
                if ref[1] == task["current_attempt"] and task["phase"] in ("reserved", "running", "blocked", "implemented", "integrated"):
                    try:
                        if Path(worker["worktree"]).is_dir():
                            output["checkpoint"] = checkpoint_cmd(ctx, execution_id, ref[0])
                        elif active and active["phase"] != "reserved":
                            raise AidfError("Lean checkout is missing; restore it before resuming the assignment")
                    except AidfError as exc:
                        issues.append(exc.message)
    output["ok"] = not issues
    if not issues:
        route = next_tasks(ctx, execution_id, show_all=False)
        output["next"] = route.get("next") or {
            key: value for key, value in route.items()
            if key not in ("ok", "execution_id", "status", "plan_revision")
        }
    return output
