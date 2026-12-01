"""Independent review routing and review artifact checks."""

from __future__ import annotations

from pathlib import Path
import re

from . import gitops, packages
from .common import AidfError, now_iso, safe_join, split_front_matter
from .manifest import current_context_path, verify_contracts
from .models import spawn_parameters
from .packages import Ctx, load_prepared_plan, locate
from .state import check_package_running, evidence_gate, load_state, mutate, package_gate_steps, record, set_phase
from .validation import ValidationTarget, bound_validation_guard, integration_target


def _review_metadata(state: dict, review: dict, scope: list[str] | str) -> dict:
    return {"execution_id": state["execution_id"], "review_id": review["id"], "tasks": scope,
            "reviewed_snapshot": review["target"]}


def _read_review_result(pkg: Path, state: dict, review: dict, scope: list[str] | str,
                        current: str, verdict: str, requested_findings: list[str] | None) -> list[str]:
    if current != review["target"]:
        raise AidfError("working tree changed during the review; the review is not bound to the current snapshot",
                        reviewed=review["target"], current=current)
    metadata = _read_artifact(pkg, review)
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


def _read_artifact(pkg: Path, review: dict) -> dict:
    path = safe_join(pkg, review["ref"])
    if not path.is_file():
        raise AidfError(f"review result missing: {review['ref']}")
    try:
        metadata, _ = split_front_matter(path.read_text(encoding="utf-8"))
    except (AidfError, OSError, UnicodeError) as exc:
        raise AidfError(f"cannot read review front matter at {review['ref']}: {exc}") from exc
    if not metadata:
        raise AidfError(f"review result requires YAML front matter: {review['ref']}")
    return metadata


def _worker_sessions(state: dict, task_ids: list[str]) -> set[str]:
    sessions = {entry["session_id"] for entry in state["sessions"]["workstreams"].values()
                if entry.get("status") == "active" and entry.get("session_id")}
    sessions.update(state["tasks"][task_id]["worker_session"] for task_id in task_ids)
    sessions.update(attempt.get("session_id") for task_id in task_ids
                    for attempt in state["tasks"][task_id].get("attempt_history", ()))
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


def _bind_reviewer(review: dict, session_id: str) -> None:
    if review.get("reviewer_session") not in (None, session_id):
        raise AidfError("reviewer session is already bound to this round; start a new review to replace it")
    review["reviewer_session"] = session_id


def _legacy_integration_review(ctx: Ctx, pkg: Path, mode: str, action: str, opts: dict) -> dict:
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
            focus = [ctx.rel(path) for ref in (review_cfg.get("focus") or [])
                     if (path := current_context_path(ctx.root, pkg, ref, ctx.exec_root)) is not None]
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


def _review_inputs(ctx: Ctx, pkg: Path, state: dict, action: str) -> tuple[dict, dict, ValidationTarget]:
    check_package_running(state, f"integration {action}")
    manifest = load_prepared_plan(ctx, pkg, "increment", state)
    review_cfg = manifest["integration"]["review"]
    if (state["integration"].get("intent") or {}).get("status") == "pending":
        raise AidfError("reconcile the pending integration intent before reviewing")
    target = integration_target(ctx, pkg, state)
    contracts = set()
    for route in manifest["_resolved"].values():
        contracts.update(route.get("pinned_context", []))
    verify_contracts(target.checkout, pkg, target.checkout / ctx.exec_root.relative_to(ctx.root),
                     contracts, manifest["_context_identities"])
    return manifest, review_cfg, target


def _candidate_metadata(state: dict, review: dict) -> dict:
    return {
        "execution_id": state["execution_id"], "plan_revision": review["plan_revision"], "review_id": review["id"],
        "base_commit": review["base"], "base_tree": review["base_tree"],
        "target_commit": review["target"], "target_tree": review["tree"], "session_id": review.get("reviewer_session"),
    }


def _check_review_inputs(ctx: Ctx, state: dict, manifest: dict) -> None:
    unmet = packages.integration_evidence_issues(ctx, state, manifest)
    if unmet:
        raise AidfError("integration review requires passing evidence for the current candidate", unmet=unmet)


def _open_candidate_review(state: dict, review_id: str | None = None) -> dict:
    reviews = state["integration"]["reviews"]
    review = reviews[-1] if reviews else None
    if not review or review["verdict"] is not None or review.get("superseded"):
        raise AidfError("no integration review in progress")
    if review_id is not None and review["id"] != review_id:
        raise AidfError("review ID does not match the active round", expected=review["id"], review_id=review_id)
    return review


def _matches_target(review: dict, target: ValidationTarget) -> bool:
    return (review.get("target"), review.get("tree"), review.get("plan_revision")) == (
        target.commit, target.snapshot, target.plan_revision,
    )


def _require_same_revision(current: dict, observed: dict) -> None:
    if current["revision"] != observed["revision"]:
        raise AidfError("package changed during review; retry against the current revision and candidate")


def _candidate_review_brief(ctx: Ctx, pkg: Path, state: dict, review: dict,
                            target: ValidationTarget, review_cfg: dict) -> dict:
    exec_root = target.checkout / ctx.cfg["execution"]["directory"].rstrip("/")
    focus, moved = [], []
    for ref in review_cfg.get("focus", []):
        path = current_context_path(target.checkout, pkg, ref, exec_root)
        if path is None:
            moved.append(ref)
        else:
            focus.append(str(path))
    return {
        "ok": True, "review_id": review["id"], "review_ref": ctx.rel(pkg / review["ref"]),
        "artifact": str(pkg / review["ref"]),
        "review_type": review["type"], "base_commit": review["base"], "base_tree": review["base_tree"],
        "target_commit": review["target"], "target_tree": review["tree"], "worktree": str(target.checkout),
        "review_metadata": _candidate_metadata(state, review), "focus": focus,
        **({"unavailable_review_focus": moved} if moved else {}),
        "plan": str(pkg / "implementation-plan.md"),
        "diff_command": f"git diff {review['base']} {review['target']}",
        "spawn": review["spawn"], "session_id": review.get("reviewer_session"),
        "outstanding_findings": list(state["integration"]["outstanding_findings"]),
        "scope_expansion_reason": review.get("scope_expansion_reason"),
    }


def _review_base(ctx: Ctx, state: dict, target: ValidationTarget) -> str:
    approved_base = state["base_commit"]
    if not gitops.commit_exists(ctx.root, approved_base) or not gitops.is_ancestor(ctx.root, approved_base, target.commit):
        raise AidfError("approved baseline is unavailable or outside the integration history")
    return approved_base


def _start_candidate_review(ctx: Ctx, pkg: Path, opts: dict) -> dict:
    with packages.slot_guard(ctx), packages.integration_guard(ctx, pkg.name):
        state = load_state(pkg)
        manifest, review_cfg, target = _review_inputs(ctx, pkg, state, "start")
        reviews = state["integration"]["reviews"]
        previous = reviews[-1] if reviews else None
        if previous and previous["verdict"] is None and not _matches_target(previous, target):
            raise AidfError("the open integration review is stale; reconcile its reviewer before starting a new round",
                            review_id=previous["id"], session_id=previous.get("reviewer_session"))
        final = all(task["phase"] == "integrated" for task in state["tasks"].values())
        if not final:
            raise AidfError("integration review requires all tasks to be integrated")
        if previous and previous["verdict"] is None:
            return _candidate_review_brief(ctx, pkg, state, previous, target, review_cfg)
        if (previous and previous["verdict"] == "APPROVED" and not previous.get("superseded")
                and _matches_target(previous, target) and previous.get("final") == final):
            return _candidate_review_brief(ctx, pkg, state, previous, target, review_cfg)
        if any(entry.get("final") and not entry.get("superseded") and entry["verdict"] in ("APPROVED", "BLOCKED") for entry in reviews):
            raise AidfError("the single integration review is complete; resolve findings with verification evidence")
        packages.check_slot_capacity(ctx, state, runtime_limit=opts.get("runtime_limit"),
                                     open_sessions=opts.get("open_sessions"))
        base = _review_base(ctx, state, target)
        number = len(reviews) + 1
        spawn = spawn_parameters(ctx, review_cfg.get("reviewer", "reviewer"), review_cfg.get("reasoning", "high"))
        entry = {
            "id": f"IR{number:02d}", "ref": f"execution/reviews/integration-R{number:02d}.md",
            "type": "full", "base": base, "base_tree": gitops.git(ctx.root, "rev-parse", f"{base}^{{tree}}").strip(),
            "target": target.commit, "tree": target.snapshot, "plan_revision": target.plan_revision,
            "verdict": None, "reviewer_session": None, "started_at": now_iso(precise=True), "spawn": spawn, "final": final,
        }
        brief = _candidate_review_brief(ctx, pkg, state, entry, target, review_cfg)
        with mutate(pkg) as current:
            _require_same_revision(current, state)
            current["integration"]["reviews"].append(entry)
            record(current, "integration-review-start", review=entry["id"], commit=target.commit,
                   tree=target.snapshot, plan_revision=target.plan_revision)
        return brief


def bind_integration_reviewer(ctx: Ctx, execution_id: str, *, review_id: str, session_id: str,
                              model: str | None, reasoning: str | None) -> dict:
    pkg, mode = locate(ctx, execution_id)
    if mode != "increment" or not review_id:
        raise AidfError("integration reviewer registration requires an increment and review ID")
    if not isinstance(session_id, str) or not session_id.strip() or len(session_id) > 256:
        raise AidfError("a nonempty integration reviewer session ID is required")
    with packages.slot_guard(ctx):
        state = load_state(pkg)
        _, review_cfg, target = _review_inputs(ctx, pkg, state, "register reviewer")
        review = _open_candidate_review(state, review_id)
        if not _matches_target(review, target):
            raise AidfError("integration reviewer registration target is stale")
        _require_independent_reviewer(state, list(state["tasks"]), session_id)
        requested = review["spawn"]
        if requested.get("model") and model != requested["model"]:
            raise AidfError("integration reviewer model does not match its reservation", expected=requested["model"])
        if requested.get("reasoning_effort") and reasoning != requested["reasoning_effort"]:
            raise AidfError("integration reviewer reasoning does not match its reservation", expected=requested["reasoning_effort"])
        if review.get("reviewer_session") == session_id:
            return _candidate_review_brief(ctx, pkg, state, review, target, review_cfg)
        if packages.project_session_active(ctx, session_id):
            raise AidfError("reviewer session is already assigned in this project", session_id=session_id)
        with mutate(pkg) as current:
            _require_same_revision(current, state)
            bound = _open_candidate_review(current, review_id)
            _bind_reviewer(bound, session_id)
            bound.update(model=model, reasoning=reasoning, registered_at=now_iso(precise=True))
            record(current, "session", role="integration-reviewer", session=session_id, review=review_id,
                   model=model, reasoning=reasoning)
    return _candidate_review_brief(ctx, pkg, state, bound, target, review_cfg)


def _nonempty(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _candidate_findings(metadata: dict, state: dict, manifest: dict, review: dict,
                        package_checks: set[str]) -> tuple[list[dict], dict[str, str]]:
    findings = metadata.get("findings")
    resolutions = metadata.get("resolutions")
    if not isinstance(findings, list) or not isinstance(resolutions, dict):
        raise AidfError("integration artifact requires a findings list and a resolutions mapping")
    outstanding = set(state["integration"]["outstanding_findings"])
    previous = {finding["id"]: finding for entry in state["integration"]["reviews"]
                for finding in entry.get("findings", [])}
    seen = set()
    for finding in findings:
        required = ("id", "severity", "task_id", "location", "scenario", "consequence", "expected")
        if not isinstance(finding, dict) or not all(_nonempty(finding.get(field)) for field in required):
            raise AidfError("each integration finding requires id, severity, task_id, location, scenario, consequence and expected")
        fid, owner = finding["id"], finding["task_id"]
        if fid in seen or (fid not in previous and not re.fullmatch(fr"{review['id']}-F[0-9]+", fid)):
            raise AidfError("integration finding ID must be unique and belong to this round or an open blocker", finding=fid)
        if owner not in state["tasks"] or (fid in previous and previous[fid]["task_id"] != owner):
            raise AidfError("integration finding must have its original or a valid task owner", finding=fid)
        if finding["severity"] not in ("critical", "major", "minor"):
            raise AidfError("integration finding severity must be critical, major or minor", finding=fid)
        checks = finding.get("checks", [])
        known_steps = set(manifest["_resolved"][owner]["checks"]) | package_checks
        if not isinstance(checks, list) or not all(isinstance(check, str) and check in known_steps for check in checks):
            raise AidfError("integration finding references an unknown validation step", finding=fid)
        verification = finding.get("verification", "test")
        if verification not in ("test", "procedure", "evidence"):
            raise AidfError("finding verification must be test, procedure or evidence", finding=fid)
        if verification == "evidence" and (not checks or not set(checks) <= package_checks):
            raise AidfError("evidence findings must name configured integration checks", finding=fid)
        evidence = finding.get("evidence", [])
        if not isinstance(evidence, list) or not all(_nonempty(ref) for ref in evidence):
            raise AidfError("integration finding evidence must be a list of references", finding=fid)
        seen.add(fid)
    blockers = {finding["id"] for finding in findings if _repair_finding(finding)}
    if set(resolutions) != outstanding - blockers or not all(_nonempty(reason) for reason in resolutions.values()):
        raise AidfError("resolutions must explain every removed or downgraded blocker",
                        unresolved=sorted(outstanding - blockers - resolutions.keys()))
    return findings, resolutions


def _repair_finding(finding: dict) -> bool:
    return finding["severity"] in ("major", "critical") and finding.get("verification") != "evidence"


def _candidate_verdict(ctx: Ctx, pkg: Path, action: str, opts: dict) -> dict:
    state = load_state(pkg)
    manifest, _, target = _review_inputs(ctx, pkg, state, action)
    review = _open_candidate_review(state, opts.get("review_id"))
    _require_independent_reviewer(state, list(state["tasks"]), review.get("reviewer_session"))
    if not _matches_target(review, target):
        raise AidfError("integration review target no longer matches the current candidate")
    if action == "pass":
        _check_review_inputs(ctx, state, manifest)
    verdict = {"pass": "APPROVED", "fail": "BLOCKED"}[action]
    metadata = _read_artifact(pkg, review)
    for field, expected in _candidate_metadata(state, review).items():
        if metadata.get(field) != expected:
            raise AidfError(f"review front matter {field} does not match the active round", expected=expected)
    if metadata.get("verdict") != verdict:
        raise AidfError(f"review front matter verdict does not match requested {verdict}")
    _, steps = package_gate_steps(ctx.cfg, state, manifest)
    findings, resolutions = _candidate_findings(metadata, state, manifest, review,
                                                {step["name"] for step in steps if step.get("required", True)})
    owners: dict[str, list[str]] = {}
    blockers = []
    for finding in findings:
        if _repair_finding(finding):
            blockers.append(finding["id"])
            owners.setdefault(finding["task_id"], []).append(finding["id"])
    if bool(blockers) != (verdict == "BLOCKED"):
        raise AidfError(f"{verdict} disagrees with the presence of major or critical repair findings")
    if opts.get("findings") is not None and set(opts["findings"]) != set(blockers):
        raise AidfError("--findings does not match the blocking finding IDs in the review artifact")
    prior_findings = {finding["id"]: finding for entry in state["integration"]["reviews"]
                      for finding in entry.get("findings", [])}
    repeated = [finding["id"] for finding in findings if finding["id"] in blockers
                and finding == prior_findings.get(finding["id"])]
    with mutate(pkg) as current:
        _require_same_revision(current, state)
        entry = _open_candidate_review(current, review["id"])
        entry.update(verdict=verdict, blocking=blockers, findings=findings, resolutions=resolutions,
                     finished_at=now_iso(precise=True))
        current["integration"]["outstanding_findings"] = blockers
        for task_id, task in current["tasks"].items():
            task["outstanding_findings"] = owners.get(task_id, [])
            if review["final"] and task_id in owners:
                task["next_action"] = "resolve review findings, then integrate a fix"
                set_phase(current, task_id, task, "fix-needed", "integration-fix-needed",
                          review=entry["id"], findings=owners[task_id])
        record(current, f"integration-review-{action}", review=review["id"], commit=target.commit,
               tree=target.snapshot, plan_revision=target.plan_revision)
    return {
        "ok": True, "review_id": review["id"], "verdict": verdict, "target_commit": target.commit,
        "target_tree": target.snapshot, "blocking_finding_ids": blockers, "fixes_by_task": owners,
        "repeated_findings": repeated,
        **({"next_action": "escalate repeated blockers without new evidence"} if repeated else {}),
    }


def _reconcile_candidate_review(ctx: Ctx, pkg: Path, opts: dict) -> dict:
    review_id, reason, session_id = (opts.get(field) for field in ("review_id", "reason", "session"))
    if not (_nonempty(review_id) and _nonempty(reason) and opts.get("reviewer_stopped") is True):
        raise AidfError("review reconciliation requires --review-id, --reason and --reviewer-stopped")
    reason = reason.strip()
    with packages.slot_guard(ctx):
        observed = load_state(pkg)
        prior = next((review for review in observed["integration"]["reviews"] if review["id"] == review_id), None)
        if (prior and prior["verdict"] == "ABORTED" and prior.get("reconciliation_reason") == reason
                and prior.get("reviewer_session") == session_id):
            return {"ok": True, "review_id": review_id, "verdict": "ABORTED",
                    "target_commit": prior["target"], "session_id": session_id}
        review = _open_candidate_review(observed, review_id)
        if review.get("reviewer_session") != session_id:
            raise AidfError("--session must match the bound reviewer session (omit it for an unbound round)",
                            expected=review.get("reviewer_session"))
        with mutate(pkg) as current:
            _require_same_revision(current, observed)
            round_state = _open_candidate_review(current, review_id)
            round_state.update(verdict="ABORTED", superseded=True, finished_at=now_iso(precise=True),
                               reconciliation_reason=reason)
            record(current, "integration-review-reconcile", review=review_id, session=session_id,
                   reason=reason, commit=review["target"], tree=review["tree"], plan_revision=review["plan_revision"])
    return {"ok": True, "review_id": review_id, "verdict": "ABORTED",
            "target_commit": review["target"], "session_id": session_id}


def integration_review(ctx: Ctx, execution_id: str, action: str, opts: dict) -> dict:
    if action not in ("start", "pass", "fail", "reconcile"):
        raise AidfError(f"unknown integration review action: {action}")
    pkg, mode = locate(ctx, execution_id)
    if action == "reconcile":
        if mode != "increment":
            raise AidfError("review reconciliation requires an increment")
        return _reconcile_candidate_review(ctx, pkg, opts)
    if mode != "increment":
        return _legacy_integration_review(ctx, pkg, mode, action, opts)
    state = load_state(pkg)
    if action == "start":
        return _start_candidate_review(ctx, pkg, opts)
    target = integration_target(ctx, pkg, state)
    with bound_validation_guard(pkg, target.checkout):
        return _candidate_verdict(ctx, pkg, action, opts)
