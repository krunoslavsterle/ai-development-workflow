"""Execution state: schema, persistence and the task/package state machines.

The state file is the single runtime record of a package. Every change goes
through `mutate()`, which holds an exclusive lock, validates the result and
writes it atomically. Transitions enforce the mandatory gates (review,
validation evidence, retry budget, acceptance) so a task or package cannot be
marked complete without them.
"""

from __future__ import annotations

import contextlib
import json
import re
from pathlib import Path
from typing import Any, Iterator

from . import framework_version
from .common import AidfError, atomic_write_json, file_lock, is_safe_relative, load_json_file, now_iso, sha256_bytes

STATE_SCHEMA_VERSION = 2
OBJECT_SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
ATTEMPT_PHASES = ("reserved", "running", "implemented", "integrated", "blocked")

PACKAGE_STATUSES = ("prepared", "running", "paused", "blocked", "awaiting_acceptance", "completed")
TASK_PHASES = ("pending", "implementing", "awaiting_review", "reviewing", "changes_requested",
               "fixing", "validating", "completed", "blocked", "reserved", "running",
               "implemented", "integrated", "fix-needed")
ACTIVE_PACKAGE = ("running",)
UNFINISHED = ("prepared", "running", "paused", "blocked", "awaiting_acceptance")

FAILURE_CAUSES = {
    # cause: (resulting phase, route)
    "implementation_defect": ("changes_requested", "return to the same worker"),
    "misunderstood_requirement": ("changes_requested", "clarify the exact requirement, then return to the worker"),
    "insufficient_capability": ("changes_requested", "escalate to a stronger worker"),
    "missing_contract": ("blocked", "return to the planner"),
    "contradictory_requirements": ("blocked", "escalate to the planner or the user"),
    "unsupported_finding": ("changes_requested", "dispute the finding; the reviewer must justify it"),
    "environment_failure": ("blocked", "orchestrator or user resolves the environment"),
}

TASK_EVENTS: dict[str, tuple[tuple[str, ...], bool]] = {
    # event: (allowed source phases, requires running package)
    "start": (("pending", "fix-needed"), True),
    "submit": (("implementing", "fixing", "running"), True),
    "integrate": (("implemented",), True),
    "resubmit": (("awaiting_review", "reviewing", "validating"), True),
    "review-start": (("awaiting_review",), True),
    "review-pass": (("reviewing",), True),
    "review-fail": (("reviewing",), True),
    "fix-start": (("changes_requested", "fix-needed"), True),
    "dispute": (("changes_requested",), True),
    "fail": (("validating",), True),
    "complete": (("validating",), True),
    "block": (("pending", "implementing", "awaiting_review", "reviewing", "changes_requested",
               "fixing", "validating", "reserved", "running", "implemented"), False),
    "unblock": (("blocked",), False),
    "escalate": (("implementing", "changes_requested", "fixing", "blocked"), False),
    "extend-budget": (("changes_requested", "blocked"), False),
    "reopen": (("completed", "integrated"), False),
}


def state_path(pkg: Path) -> Path:
    return pkg / "execution" / "state.json"


def new_task_state(rt: dict, spec_sha: str) -> dict:
    return {
        "phase": "pending",
        "workstream": rt["workstream"],
        "worker": rt["worker"],
        "reasoning": rt["reasoning"],
        "reviewer": rt["reviewer"],
        "reviewer_reasoning": rt["reviewer_reasoning"],
        "review_policy": rt["review_policy"],
        "validation_profile": rt["validation_profile"],
        "worker_session": None,
        "reviewer_session": None,
        "actual_model": None,
        "actual_reasoning": None,
        "spec_sha256": spec_sha,
        "context_identities": rt.get("context_identities", {}),
        "current_attempt": None,
        "attempt_history": [],
        "integration_commit": None,
        "integration_tree": None,
        "attempts": {"implementation": 0, "fix": 0, "reviews": 0, "escalations": 0,
                     "max_fix": rt["max_fix_attempts"]},
        "start_snapshot": None,
        "current_snapshot": None,
        "last_reviewed_snapshot": None,
        "result_ref": None,
        "reviews": [],
        "outstanding_findings": [],
        "resolved_findings": [],
        "evidence": [],
        "failure_cause": None,
        "blocker": None,
        "resume_phase": None,
        "touched_files": [],
        "next_action": "start",
        "completed_at": None,
    }


def new_state(*, execution_id: str, mode: str, manifest: dict, cfg: dict, spec_hashes: dict,
              manifest_sha: str, baseline_snapshot: str) -> dict:
    source = manifest.get("source") or {}
    approval_required = cfg["workflow"]["require_plan_approval"] if mode == "increment" \
        else cfg["workflow"]["standalone_requires_approval"]
    integration = manifest.get("integration") or {}
    lean = manifest.get("execution_strategy") == "lean"
    progress_sync = source.get("progress_sync") if source.get("provider") == "external" else None
    return {
        **({"lean": {"version": 1, "progress_sync": progress_sync, "worker": None}} if lean else {}),
        "schema_version": STATE_SCHEMA_VERSION,
        "framework_version": framework_version(),
        "execution_id": execution_id,
        "mode": mode,
        "status": "prepared",
        "plan_revision": str(source.get("plan_revision")),
        "manifest_sha256": manifest_sha,
        "base_commit": (manifest.get("repository") or {}).get("base_commit"),
        "baseline_snapshot": baseline_snapshot,
        "completion_snapshot": None,
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "revision": 0,
        "approval": {"required": approval_required, "ref": source.get("approval_ref")},
        "acceptance": {"required": cfg["workflow"]["require_manual_acceptance"],
                       "ref": None, "manual_checks": [], "at": None, "snapshot": None,
                       "review_id": None, "commit": None, "tree": None, "plan_revision": None,
                       "evidence_refs": []},
        "blocker": None,
        "next_action": "start package",
        "sessions": {"workstreams": {}, "other": []},
        "pending_sync": [],
        "integration": {
            "review_required": bool(integration.get("review")),
            "branch": None,
            "commit": None,
            "tree": None,
            "intent": None,
            "reviews": [],
            "outstanding_findings": [],
            "evidence": [],
        },
        "closeout": None,
        "history": [{"at": now_iso(), "event": "prepare", "to": "prepared"}],
        "tasks": {task_id: {**new_task_state(rt, spec_hashes[task_id]),
                            **({"source_ref": rt.get("source_ref"), "progress": {
                                "status": "planned", "commit": None, "completed_at": None}} if lean else {})}
                  for task_id, rt in manifest["_resolved"].items()},
        "task_order": list(manifest["_order"]),
    }


# --------------------------------------------------------------------------- validation

def _git_object(value: Any) -> bool:
    return isinstance(value, str) and OBJECT_SHA.fullmatch(value) is not None


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _refs(value: Any) -> bool:
    return isinstance(value, list) and all(is_safe_relative(ref) for ref in value)


def _attempt_errors(state: dict, task_id: str, task: dict) -> list[str]:
    where = f"tasks.{task_id}"
    history = task.get("attempt_history")
    if not isinstance(history, list):
        return [f"{where}.attempt_history: must be a list"]
    errors = []
    by_id = {}
    for index, attempt in enumerate(history):
        at = f"{where}.attempt_history[{index}]"
        if not isinstance(attempt, dict):
            errors.append(f"{at}: must be an object")
            continue
        number = attempt.get("attempt_id")
        if type(number) is not int or number < 1 or number in by_id:
            errors.append(f"{at}.attempt_id: must be a unique positive integer")
        else:
            by_id[number] = attempt
        if attempt.get("execution_id") != state["execution_id"] or attempt.get("task_id") != task_id:
            errors.append(f"{at}: execution_id and task_id must match the containing task")
        for field in ("plan_revision", "branch", "worktree"):
            if not _text(attempt.get(field)):
                errors.append(f"{at}.{field}: must be a nonempty string")
        if _text(attempt.get("worktree")) and not Path(attempt["worktree"]).is_absolute():
            errors.append(f"{at}.worktree: must be an absolute path")
        if not _git_object(attempt.get("base_commit")):
            errors.append(f"{at}.base_commit: must be a Git commit ID")
        for field, validator in (("session_id", _text), ("worker_commit", _git_object),
                                 ("result_ref", is_safe_relative)):
            if field not in attempt or (attempt[field] is not None and not validator(attempt[field])):
                errors.append(f"{at}.{field}: invalid or missing")
        if not _refs(attempt.get("evidence_refs")):
            errors.append(f"{at}.evidence_refs: must be a list of relative evidence paths")
        phase = attempt.get("phase")
        if phase not in ATTEMPT_PHASES:
            errors.append(f"{at}.phase: invalid value {phase!r}")
        if phase in ("running", "implemented", "integrated") and not _text(attempt.get("session_id")):
            errors.append(f"{at}.session_id: required in phase {phase}")
        if phase in ("implemented", "integrated") and (not _git_object(attempt.get("worker_commit"))
                                                       or not is_safe_relative(attempt.get("result_ref"))):
            errors.append(f"{at}: worker_commit and result_ref are required in phase {phase}")
    number = task.get("current_attempt")
    current = by_id.get(number) if type(number) is int else None
    if "current_attempt" not in task or (number is not None and current is None):
        errors.append(f"{where}.current_attempt: must refer to an attempt in this task")
    phase = task.get("phase")
    if phase in ("reserved", "running", "implemented", "integrated") and (
        current is None or current.get("phase") != phase
    ):
        errors.append(f"{where}.current_attempt: an attempt in phase {phase} is required")
    for field in ("integration_commit", "integration_tree"):
        value = task.get(field)
        if value is None and phase in ("integrated", "fix-needed"):
            errors.append(f"{where}.{field}: required in phase {phase}")
        elif field not in task or (value is not None and not _git_object(value)):
            errors.append(f"{where}.{field}: invalid or missing")
    return errors


def _integration_errors(state: dict) -> list[str]:
    integration = state["integration"]
    acceptance = state["acceptance"]
    errors = []
    for key, holder, fields in (
        ("integration", integration, {"branch": _text, "commit": _git_object, "tree": _git_object}),
        ("acceptance", acceptance, {"review_id": _text, "commit": _git_object, "tree": _git_object,
                                    "plan_revision": _text}),
    ):
        if not isinstance(holder, dict):
            errors.append(f"{key}: must be an object")
            continue
        for name, validator in fields.items():
            if name not in holder or (holder[name] is not None and not validator(holder[name])):
                errors.append(f"{key}.{name}: invalid or missing")
    if isinstance(acceptance, dict) and not _refs(acceptance.get("evidence_refs")):
        errors.append("acceptance.evidence_refs: must be a list of relative evidence paths")
    if not isinstance(integration, dict):
        return errors
    if "intent" not in integration:
        return errors + ["integration.intent: required"]
    intent = integration["intent"]
    if intent is None:
        return errors
    at = "integration.intent"
    if not isinstance(intent, dict):
        return errors + [f"{at}: must be an object or null"]
    for field in ("before", "candidate_commit", "candidate_tree", "worker_commit"):
        if not _git_object(intent.get(field)):
            errors.append(f"{at}.{field}: must be a Git object ID")
    if not _text(intent.get("branch")) or not _text(intent.get("plan_revision")):
        errors.append(f"{at}: branch and plan_revision are required")
    if intent.get("status") not in ("pending", "applied"):
        errors.append(f"{at}.status: must be pending or applied")
    task_id = intent.get("task_id")
    task = state["tasks"].get(task_id) if isinstance(task_id, str) else None
    attempts = task.get("attempt_history") if isinstance(task, dict) else None
    if type(intent.get("attempt_id")) is not int or not isinstance(attempts, list) or not any(
        isinstance(entry, dict) and entry.get("attempt_id") == intent["attempt_id"]
        and entry.get("plan_revision") == intent.get("checkpoint_plan_revision", intent.get("plan_revision"))
        and entry.get("worker_commit") == intent.get("worker_commit")
        for entry in attempts
    ):
        errors.append(f"{at}: must reference the matching task attempt and worker commit")
    return errors


def validate_state(state: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(state, dict):
        return ["state must be a JSON object"]
    version = state.get("schema_version")
    if type(version) is not int or version != STATE_SCHEMA_VERSION:
        errors.append(f"schema_version: unsupported value {version!r}")
        if type(version) is int and version == 1:
            errors.append("v1 state: reopen with the compatible AIDF v1 pin (v1.3.0 at the v2 baseline)")
        return errors
    for key in ("framework_version", "execution_id", "mode", "status", "plan_revision", "tasks",
                "task_order", "history", "approval", "acceptance", "sessions", "pending_sync", "integration"):
        if key not in state:
            errors.append(f"{key}: required")
    if errors:
        return errors
    if state["mode"] not in ("increment", "standalone"):
        errors.append("mode: invalid")
    if state["status"] not in PACKAGE_STATUSES:
        errors.append(f"status: invalid value {state['status']!r}")
    if state["status"] == "blocked" and not state.get("blocker"):
        errors.append("blocker: required while package is blocked")
    if not isinstance(state["tasks"], dict):
        return errors + ["tasks: must be an object"]
    if (not isinstance(state["task_order"], list)
            or not all(isinstance(task_id, str) for task_id in state["task_order"])
            or sorted(state["task_order"]) != sorted(state["tasks"])):
        errors.append("task_order: does not match tasks")
    for task_id, task in state["tasks"].items():
        where = f"tasks.{task_id}"
        if not isinstance(task, dict):
            errors.append(f"{where}: must be an object")
            continue
        phase = task.get("phase")
        if phase not in TASK_PHASES:
            errors.append(f"{where}.phase: invalid value {phase!r}")
        errors.extend(_attempt_errors(state, task_id, task))
        identities = task.get("context_identities")
        if not isinstance(identities, dict) or not all(_text(value) for value in identities.values()):
            errors.append(f"{where}.context_identities: must map references to nonempty identities")
        attempts = task.get("attempts")
        if not isinstance(attempts, dict):
            errors.append(f"{where}.attempts: must be an object")
            continue
        for key in ("implementation", "fix", "reviews", "escalations", "max_fix"):
            if type(attempts.get(key)) is not int or attempts[key] < 0:
                errors.append(f"{where}.attempts.{key}: must be a non-negative integer")
        if isinstance(attempts.get("fix"), int) and isinstance(attempts.get("max_fix"), int) \
                and attempts["fix"] > attempts["max_fix"]:
            errors.append(f"{where}.attempts.fix: exceeds max_fix")
        if phase == "blocked" and not task.get("blocker"):
            errors.append(f"{where}.blocker: required while blocked")
        if phase == "completed" and not task.get("completed_at"):
            errors.append(f"{where}.completed_at: required when completed")
        if phase in ("awaiting_review", "reviewing", "validating", "completed") and not task.get("current_snapshot"):
            errors.append(f"{where}.current_snapshot: required in phase {phase}")
    errors.extend(_integration_errors(state))
    if "lean" in state:
        lean = state["lean"]
        if (state["mode"] != "increment" or not isinstance(lean, dict) or type(lean.get("version")) is not int
                or lean["version"] != 1 or not _git_object(lean.get("source_revision"))
                or "worker" not in lean or "progress_sync" not in lean):
            errors.append("lean: unsupported or missing increment strategy, version or installation pin")
        elif (worker := lean["worker"]) is not None and (
            not isinstance(worker, dict) or not _git_object(worker.get("head"))
            or not all(_text(worker.get(key)) for key in ("branch", "worktree", "workstream"))
            or not isinstance(worker.get("spawn"), dict) or "session_id" not in worker
        ):
            errors.append("lean.worker: invalid assignment")
    if state["status"] == "completed":
        terminal = ("completed", "integrated") if state["mode"] == "increment" else ("completed",)
        closeout = state.get("closeout")
        override = closeout.get("override") if isinstance(closeout, dict) else None
        manual = (state["mode"] == "increment" and isinstance(override, dict)
                  and _text(override.get("reason")) and isinstance(override.get("unmet"), list)
                  and all(_text(issue) for issue in override["unmet"]))
        if override is not None and not manual:
            errors.append("closeout.override: requires an Increment, a reason and a list of unmet gates")
        if not manual and any(not isinstance(t, dict) or t.get("phase") not in terminal for t in state["tasks"].values()):
            errors.append("status: completed package with unfinished tasks")
        if not closeout:
            errors.append("closeout: required for completed package")
    return errors


def load_state(pkg: Path, *, for_manual_closeout: bool = False) -> dict:
    path = state_path(pkg)
    if not path.is_file():
        raise AidfError("execution state not found; run `aidf prepare` first", path=str(path))
    state = load_json_file(path)
    if (for_manual_closeout and isinstance(state, dict) and state.get("mode") == "increment"
            and state.get("status") == "completed" and not state.get("closeout")):
        # A legacy administrative edit may have marked this completed before writing a closeout.
        # Only the manual closeout command may repair that marker. Validate the rest normally.
        errors = validate_state({**state, "status": "running"})
    else:
        errors = validate_state(state)
    if errors:
        raise AidfError("invalid execution state", errors=errors)
    return state


def save_state(pkg: Path, state: dict) -> None:
    state["updated_at"] = now_iso()
    state["revision"] = int(state.get("revision", 0)) + 1
    errors = validate_state(state)
    if errors:
        raise AidfError("refusing to save invalid execution state", errors=errors)
    atomic_write_json(state_path(pkg), state)


@contextlib.contextmanager
def mutate(pkg: Path, *, for_manual_closeout: bool = False) -> Iterator[dict]:
    """Lock, load, yield for modification, validate and atomically save."""
    with file_lock(pkg / "execution" / ".state.lock"):
        state = load_state(pkg, for_manual_closeout=for_manual_closeout)
        yield state
        save_state(pkg, state)


def record(state: dict, event: str, task: str | None = None, frm: str | None = None,
           to: str | None = None, **extra: Any) -> None:
    entry: dict[str, Any] = {"at": now_iso(), "event": event}
    if task:
        entry["task"] = task
    if frm:
        entry["from"] = frm
    if to:
        entry["to"] = to
    entry.update({k: v for k, v in extra.items() if v not in (None, [], "")})
    state["history"].append(entry)


# --------------------------------------------------------------------------- helpers

def latest_review(task: dict) -> dict | None:
    return task["reviews"][-1] if task["reviews"] else None


def invalidate_package_completion(state: dict, *, keep_snapshot: bool = False) -> None:
    if not keep_snapshot:
        state["completion_snapshot"] = None
    state["acceptance"].update(ref=None, manual_checks=[], at=None, snapshot=None,
                               review_id=None, commit=None, tree=None, plan_revision=None, evidence_refs=[])
    integration = state["integration"]
    if state["mode"] != "increment":
        integration.update(evidence=[], outstanding_findings=[])
    for review in integration["reviews"]:
        if review["verdict"] is None:
            if state["mode"] == "increment":
                # An outstanding reservation remains active until the runtime writer is reconciled.
                continue
            review.update(verdict="ABORTED", finished_at=now_iso())
        review["superseded"] = True


def review_required(task: dict) -> bool:
    return task["review_policy"] != "none"


def validation_step_sha(step: dict, timeout: int | None = None) -> str:
    definition = step if timeout is None else {**step, "timeout_seconds": timeout}
    canonical = json.dumps(definition, sort_keys=True, separators=(",", ":"))
    return sha256_bytes(canonical.encode("utf-8"))


def has_validation_finding(holder: dict, step: dict) -> bool:
    return (holder.get("review_policy") == "none" and step["owner"] != "closeout"
            and f"V-{step['name']}" in holder["outstanding_findings"])


def missing_validation(holder: dict, profile: str | None, steps: list[dict], snapshot: str, *,
                       plan_revision: str | None = None, commit: str | None = None,
                       attempt_id: int | None = None) -> list[dict]:
    identity = {key: value for key, value in (
        ("plan_revision", plan_revision), ("commit", commit), ("attempt_id", attempt_id),
    ) if value is not None}
    missing = []
    for step in steps:
        if not step.get("required", True) and not has_validation_finding(holder, step):
            continue
        step_sha = validation_step_sha(step)
        latest = next((entry for entry in reversed(holder["evidence"])
                       if entry.get("profile") == profile and entry["step"] == step["name"]
                       and entry.get("step_sha256") == step_sha and entry.get("snapshot") == snapshot
                       and all(entry.get(key) == value for key, value in identity.items())), None)
        status = latest["status"] if latest else "not_executed"
        if identity and status == "passed" and (
            type(latest.get("exit_code")) is not int or latest["exit_code"] != 0
            or latest.get("tests_failed") not in (None, 0) or latest.get("tests_skipped") not in (None, 0)
            or latest.get("tests_total") == 0
        ):
            status = "incomplete"
        if status != "passed":
            missing.append({"name": step["name"], "owner": step["owner"], "latest": status})
    return missing


def evidence_gate(holder: dict, profile: str | None, steps: list[dict], snapshot: str, *,
                  plan_revision: str | None = None, commit: str | None = None,
                  attempt_id: int | None = None) -> list[str]:
    return [
        f"validation step '{step['name']}' has no passing evidence at snapshot {snapshot[:12]} "
        f"(profile: {profile}, latest: {step['latest']})"
        for step in missing_validation(holder, profile, steps, snapshot,
                                       plan_revision=plan_revision, commit=commit, attempt_id=attempt_id)
    ]


def task_gate_steps(cfg: dict, task: dict) -> list[dict]:
    profile = cfg["validation"]["profiles"].get(task.get("validation_profile") or "")
    if not profile:
        return []
    owners = {"worker", "orchestrator"}
    if cfg["workflow"]["reviewer_runs_validation"]:
        owners.add("reviewer")
    return [step for step in profile["steps"] if step["owner"] in owners or has_validation_finding(task, step)]


def package_gate_steps(cfg: dict, state: dict, manifest: dict) -> tuple[str | None, list[dict]]:
    integration = manifest.get("integration") or {}
    name = integration.get("validation_profile") or cfg["validation"].get("integration_profile")
    default = cfg["validation"].get("default_profile")
    profile = name or default
    steps = [s for s in cfg["validation"]["profiles"][profile]["steps"] if name or s["owner"] == "closeout"] if profile else []
    # Each route is already pinned in its task contract. Fold those checks into
    # the candidate gate without changing the historical per-package contract.
    if state.get("lean"):
        resources = cfg["validation"].get("resources", {})
        scheduled = [(s, resources.get(profile, {}).get(s['name'])) for s in steps]
        for route in manifest["_resolved"].values():
            source = route["validation_profile"]
            for step in route["validation_steps"]:
                resource = resources.get(source, {}).get(step['name'])
                if (step, resource) in scheduled:
                    continue
                label = f"{source}--{step['name']}"
                deferred = {**step, 'name': label, '_source_profile': source, '_source_step': step['name']}
                same = next((s for s in steps if s['name'] == label), None)
                if same is None:
                    steps.append(deferred)
                    scheduled.append((step, resource))
                elif same != deferred:
                    raise AidfError(f'ambiguous deferred validation name: {label}')
                profile = profile or source
    return profile, steps


def guard_phase(task_id: str, task: dict, event: str) -> None:
    allowed, _ = TASK_EVENTS[event]
    if task["phase"] not in allowed:
        raise AidfError(f"invalid transition: task {task_id} is '{task['phase']}', '{event}' requires one of "
                        f"{', '.join(allowed)}")


def set_phase(state: dict, task_id: str, task: dict, phase: str, event: str, **extra: Any) -> None:
    previous = task["phase"]
    task["phase"] = phase
    record(state, event, task_id, previous, phase, **extra)


def next_action_for(task: dict) -> str:
    phase = task["phase"]
    if phase == "changes_requested" and task["attempts"]["fix"] >= task["attempts"]["max_fix"]:
        return "fix budget exhausted: block the task (or the user extends the budget)"
    return {
        "pending": "start",
        "reserved": "register worker session",
        "running": "worker implements, then submit",
        "implemented": "integrate",
        "integrated": "none",
        "fix-needed": "fix-start",
        "implementing": "worker implements, then submit",
        "awaiting_review": "review-start",
        "reviewing": "reviewer decides: review-pass or review-fail",
        "changes_requested": "fix-start (same worker unless escalated)",
        "fixing": "worker fixes, then submit",
        "validating": "aidf next shows remaining validation or complete",
        "completed": "none",
        "blocked": "resolve blocker, then unblock",
    }[phase]


def apply_package_transition(state: dict, event: str, allowed: tuple[str, ...], target: str, **extra: Any) -> None:
    if state["status"] not in allowed:
        raise AidfError(f"invalid package transition: package is '{state['status']}', '{event}' requires one of "
                        f"{', '.join(allowed)}")
    previous = state["status"]
    state["status"] = target
    record(state, event, None, previous, target, **extra)


def check_package_running(state: dict, event: str) -> None:
    if state["status"] != "running":
        raise AidfError(f"package is '{state['status']}'; '{event}' requires a running package "
                        "(aidf package <id> start|resume)")

