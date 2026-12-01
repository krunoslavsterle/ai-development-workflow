"""Verification and one-time reviewer consultation for final review findings."""

from uuid import uuid4

from . import gitops, packages
from .common import AidfError, now_iso, safe_join
from .manifest import owns_path
from .repairs import preserved_findings
from .state import check_package_running, load_state, mutate, record, set_phase
from .validation import _task_target, bound_validation_guard, integration_target, run_step


def _final_review(state: dict) -> dict:
    reviews = state["integration"]["reviews"]
    return reviews[-1] if reviews else {}


def integration_proof_missing(state: dict) -> list[str]:
    review = _final_review(state)
    integration = state["integration"]
    proofs = integration.get("finding_proofs", {})
    amendments = integration.get("repair_amendments", {})
    preserved = preserved_findings(state)
    missing = []
    for finding_id in review.get("blocking", integration["outstanding_findings"]):
        proof = proofs.get(finding_id, {})
        if proof.get("withdrawal"):
            continue
        result = proof.get("integrated_green", {})
        if finding_id not in amendments and not result:
            result = proof.get("worker_green", {})
        if result.get("status") != "passed" or (
                result.get("tree") != integration["tree"] and finding_id not in preserved):
            missing.append(finding_id)
    return missing


def refresh_resolution_status(state: dict) -> None:
    review = _final_review(state)
    if review.get("verdict") != "BLOCKED" or not review.get("final"):
        return
    missing = integration_proof_missing(state)
    state["integration"]["outstanding_findings"] = missing
    amendments = state["integration"].get("repair_amendments", {})
    for task_id, task in state["tasks"].items():
        assigned = [f["id"] for f in review.get("findings", [])
                    if f["id"] in review["blocking"]
                    and (f["task_id"] == task_id or task_id in amendments.get(f["id"], {}).get("tasks", {}))]
        task["outstanding_findings"] = [finding for finding in assigned if finding in missing]
        task["resolved_findings"] = [finding for finding in assigned if finding not in missing]


def attempt_proof_missing(state: dict, attempt: dict, head: str) -> list[str]:
    proofs = state["integration"].get("finding_proofs", {})
    review = _final_review(state)
    missing = []
    for finding_id in attempt.get("finding_ids", []):
        if finding_id not in review.get("blocking", []):
            continue
        proof = proofs.get(finding_id, {})
        if proof.get("withdrawal"):
            continue
        if attempt.get("repair_id") == finding_id:
            amendment = state["integration"]["repair_amendments"][finding_id]
            red = proof.get("amendment_red", {})
            if not amendment["verification_command"] and (
                    red.get("status") != "failed"
                    or (attempt["task_id"] == amendment["order"][0] and red.get("attempt_id") != attempt["attempt_id"])):
                missing.append(finding_id)
            continue
        green = proof.get("worker_green", {})
        if (green.get("status"), green.get("attempt_id"), green.get("commit")) != (
            "passed", attempt["attempt_id"], head
        ):
            missing.append(finding_id)
    return missing


def _finding(state: dict, finding_id: str) -> tuple[dict, dict]:
    review = _final_review(state)
    if (review.get("verdict") != "BLOCKED" or not review.get("final") or review.get("superseded")
            or review.get("plan_revision") != state["plan_revision"]
            or finding_id not in review.get("blocking", [])):
        raise AidfError("finding is not a blocker from the final integration review", finding=finding_id)
    return review, next(f for f in review["findings"] if f["id"] == finding_id)


def _consult_or_withdraw(ctx, pkg, state, review, finding, action, opts) -> dict:
    packages.require_writer(ctx, state["execution_id"])
    if opts.get("session") != review["reviewer_session"] or not (opts.get("reference") or "").strip():
        raise AidfError("provide the original reviewer --session and a --reference to the consultation")
    task_id, finding_id = finding["task_id"], finding["id"]
    amendment = state["integration"].get("repair_amendments", {}).get(finding_id)
    if opts.get("task"):
        if action != "consult" or opts["task"] not in (amendment["tasks"] if amendment else {task_id}):
            raise AidfError("--task must name a participant in the finding consultation")
        task_id = opts["task"]
    if action == "withdraw" and amendment:
        raise AidfError("a finding with approved repair parts must be reconciled before withdrawal")
    key = "finding_consultations"
    with mutate(pkg) as current:
        packages.require_state_revision(current, state)
        integration = current["integration"]
        consultations = integration.setdefault(key, {})
        if action == "consult":
            consultation = {"session": opts["session"], "reference": opts["reference"]}
            if task_id in consultations and consultations[task_id] != consultation:
                raise AidfError("the task has already used its reviewer consultation", task=task_id)
            if task_id not in consultations:
                consultations[task_id] = consultation
                record(current, "finding-consult", task_id, **consultation)
        else:
            if task_id not in consultations:
                raise AidfError("record the same-reviewer consultation before withdrawing a finding")
            task = current["tasks"][task_id]
            proof = integration.setdefault("finding_proofs", {}).setdefault(finding_id, {})
            withdrawal = {"session": opts["session"], "reference": opts["reference"], "at": now_iso()}
            if "withdrawal" in proof:
                return {"ok": True, "finding": finding_id, "task": task_id, "action": action}
            last_finding = task["outstanding_findings"] == [finding_id]
            if last_finding and task["phase"] not in ("fix-needed", "blocked", "integrated"):
                raise AidfError("reconcile the current fix attempt before withdrawing its only remaining finding")
            if last_finding and task["phase"] == "blocked":
                if any(a.get("writer_unconfirmed") for a in task["attempt_history"]):
                    raise AidfError("confirm that the fix writer stopped before withdrawing the last finding")
                if lean := current.get("lean"):
                    from .tasks import _attempt_checkout, _current_attempt
                    _, head = _attempt_checkout(ctx, pkg, _current_attempt(current, task_id))
                    if head != lean["worker"]["head"]:
                        raise AidfError("preserve or reconcile unsubmitted Lean fix commits before withdrawal")
                prior = next(a for a in reversed(task["attempt_history"]) if a["phase"] == "integrated")
                worker_tree = gitops.git(ctx.root, "rev-parse", f"{prior['worker_commit']}^{{tree}}").strip()
                task.update(current_attempt=prior["attempt_id"], current_snapshot=worker_tree,
                            worker_session=prior["session_id"], result_ref=prior["result_ref"],
                            start_snapshot=prior["base_commit"], blocker=None, resume_phase=None)
            proof["withdrawal"] = withdrawal
            refresh_resolution_status(current)
            if last_finding and task["phase"] != "integrated":
                set_phase(current, task_id, task, "integrated", "finding-withdrawn")
                if current.get("lean"):
                    from .progress import transition
                    prior = next(a for a in task["attempt_history"] if a["attempt_id"] == task["current_attempt"])
                    transition(current, task_id, "implemented", prior["worker_commit"])
                task.update(next_action="integrated", completed_at=None if current.get("lean") else now_iso())
                if all(t["phase"] == "integrated" for t in current["tasks"].values()):
                    current["completion_snapshot"] = integration["commit"]
            record(current, "finding-withdraw", task_id, finding=finding_id, **withdrawal)
    return {"ok": True, "finding": finding_id, "task": task_id, "action": action}


def _verification_setup(ctx, pkg, state, finding, action, opts):
    finding_id, task_id = finding["id"], finding["task_id"]
    amendment = state["integration"].get("repair_amendments", {}).get(finding_id)
    if amendment:
        return _amended_verification(ctx, pkg, state, finding_id, amendment, action, opts)
    attempt_id = opts.get("attempt")
    if attempt_id is not None:
        target = _task_target(ctx, state, task_id, attempt_id)
        task = state["tasks"][task_id]
        attempt = next(a for a in task["attempt_history"] if a["attempt_id"] == attempt_id)
        if finding_id not in attempt["finding_ids"]:
            raise AidfError("verification requires the assigned fix attempt")
        if action == "green" and target.commit == attempt["base_commit"]:
            raise AidfError("green verification requires a committed fix")
        if action == "green" and target.snapshot == gitops.git(
                ctx.root, "rev-parse", f"{attempt['base_commit']}^{{tree}}").strip():
            raise AidfError("green verification requires a source change, not an empty fix commit")
    else:
        if action != "green" or not all(t["phase"] == "integrated" for t in state["tasks"].values()):
            raise AidfError("use --attempt on the worker checkout, or verify green after all fixes are integrated")
        target = integration_target(ctx, pkg, state)

    proof = state["integration"].get("finding_proofs", {}).get(finding_id, {})
    if proof.get("withdrawal"):
        raise AidfError("the reviewer withdrew this finding")
    procedure = finding.get("verification") == "procedure"
    red, worker_green = proof.get("red", {}), proof.get("worker_green", {})
    command = (opts.get("command") or "").strip()
    if action == "red":
        if procedure or not command or not (opts.get("expect") or "").strip():
            raise AidfError("red verification requires --command and the expected failing-test text in --expect")
        return target, command, "red"
    if attempt_id is None:
        if worker_green.get("status") != "passed":
            raise AidfError("record passing worker verification before integration verification")
        previous = worker_green
    elif procedure:
        if not command:
            raise AidfError("procedure verification requires --command")
        return target, command, "worker_green"
    else:
        if (red.get("status") != "failed" or red.get("attempt_id") != attempt_id
                or red.get("commit") == target.commit
                or not gitops.is_ancestor(ctx.root, red["commit"], target.commit)
                or red.get("tree") == target.snapshot):
            raise AidfError("first record the expected red result on an earlier test-only commit of this fix attempt")
        previous = red
    if command and command != previous["command"]:
        raise AidfError("green verification must use the recorded verification command")
    return target, previous["command"], "worker_green" if attempt_id is not None else "integrated_green"


def _amended_verification(ctx, pkg, state, finding_id, amendment, action, opts):
    attempt_id = opts.get("attempt")
    command = (opts.get("command") or "").strip()
    proof = state["integration"].get("finding_proofs", {}).get(finding_id, {})
    red = proof.get("amendment_red", {})
    procedure = amendment["verification_command"]
    if action == "red":
        if procedure or attempt_id is None or not command or not (opts.get("expect") or "").strip():
            raise AidfError("record the shared red test on the first repair task with --attempt, --command and --expect")
        task_id = amendment["order"][0]
        target = _task_target(ctx, state, task_id, attempt_id)
        task = state["tasks"][task_id]
        attempt = next(a for a in task["attempt_history"] if a["attempt_id"] == attempt_id)
        if attempt.get("repair_id") != finding_id or (
                red.get("status") == "failed" and red.get("attempt_id") == attempt_id):
            raise AidfError("the first approved repair attempt may record its failing test only once")
        from .tasks import _attempt_diff
        paths = _attempt_diff(target.checkout, attempt["base_commit"], target.commit)
        outside = [path for path in paths if not any(owns_path(scope, path) for scope in amendment["regression_scope"])]
        if outside:
            raise AidfError("red proof must stay within its approved regression-only paths", paths=outside)
        return target, command, "amendment_red"
    if attempt_id is not None or not all(task["phase"] == "integrated" for task in state["tasks"].values()):
        raise AidfError("run the shared green verification after all repair parts have been integrated")
    target = integration_target(ctx, pkg, state)
    if not procedure and (red.get("status") != "failed"
                          or not gitops.is_ancestor(ctx.root, red["commit"], target.commit)):
        raise AidfError("the integrated candidate must contain the recorded failing regression")
    approved_command = procedure or red["command"]
    if command and command != approved_command:
        raise AidfError("shared green verification must use the recorded verification command")
    return target, approved_command, "integrated_green"


def finding_event(ctx, execution_id: str, finding_id: str, action: str, opts: dict) -> dict:
    pkg, mode = packages.locate(ctx, execution_id)
    if mode != "increment":
        raise AidfError("finding verification is only available for increments")
    if action == "amend":
        from .repairs import amend
        return amend(ctx, pkg, finding_id, opts.get("spec"), opts.get("approval_ref"))
    if opts.get("task") and action != "consult":
        raise AidfError("--task is only available for consultation")
    state = load_state(pkg)
    check_package_running(state, f"finding {action}")
    packages.load_prepared_plan(ctx, pkg, mode, state)
    review, finding = _finding(state, finding_id)
    if action in ("consult", "withdraw"):
        return _consult_or_withdraw(ctx, pkg, state, review, finding, action, opts)
    if opts.get("timeout") is not None and opts["timeout"] <= 0:
        raise AidfError("finding verification timeout must be a positive number of seconds")
    target, command, stage = _verification_setup(ctx, pkg, state, finding, action, opts)
    ref = f"execution/logs/{finding_id}-{stage}-{uuid4().hex}.log"
    log = safe_join(pkg, ref)
    step = {"name": finding_id, "run": command, "timeout_seconds": opts.get("timeout") or 1800}
    amendment = state["integration"].get("repair_amendments", {}).get(finding_id)
    proof_task = amendment["order"][0] if amendment else finding["task_id"]
    env = {"AIDF_COMMIT": target.commit, "AIDF_SNAPSHOT": target.snapshot,
           "AIDF_PLAN_REVISION": target.plan_revision, "AIDF_EXECUTION_ID": execution_id,
           "AIDF_TASK_ID": proof_task}
    if target.attempt_id is not None:
        env["AIDF_ATTEMPT_ID"] = str(target.attempt_id)
    with bound_validation_guard(pkg, target.checkout):
        current = load_state(pkg)
        if _verification_setup(ctx, pkg, current, finding, action, opts) != (target, command, stage):
            raise AidfError("verification target changed before running")
        result = run_step(ctx, step, log, env, None, checkout=target.checkout)
        if action == "red":
            with log.open(encoding="utf-8", errors="replace") as stream:
                expected_failure = any(opts["expect"] in line for line in stream if not line.startswith("# aidf:"))
            valid = result["status"] == "failed" and bool(result["exit_code"]) and expected_failure
        else:
            valid = result["status"] == "passed"
        with mutate(pkg) as current:
            _finding(current, finding_id)
            if _verification_setup(ctx, pkg, current, finding, action, opts) != (target, command, stage):
                raise AidfError("verification target changed while the command ran", log_ref=ref)
            proof = current["integration"].setdefault("finding_proofs", {}).setdefault(finding_id, {})
            entry = {"command": command, "status": result["status"] if valid else "unverified",
                     "exit_code": result["exit_code"], "commit": target.commit, "tree": target.snapshot,
                     "attempt_id": target.attempt_id, "log_ref": ref}
            if action == "red":
                entry["expected_failure"] = opts["expect"]
                proof.pop("worker_green", None)
                proof.pop("integrated_green", None)
            elif stage == "worker_green":
                proof.pop("integrated_green", None)
            proof[stage] = entry
            if stage == "integrated_green":
                refresh_resolution_status(current)
            record(current, "finding-verification", target.task_id or finding["task_id"], finding=finding_id,
                   stage=stage, log_ref=ref, status=entry["status"])
    return {"ok": valid, "finding": finding_id, "stage": stage, **entry,
            **({"log_excerpt": result.get("log_excerpt", [])} if not valid else {})}
