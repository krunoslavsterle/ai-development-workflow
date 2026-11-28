"""Independent review routing and review artifact checks."""

from __future__ import annotations

from pathlib import Path

from .common import AidfError, now_iso, safe_join, split_front_matter
from .manifest import resolve_ref
from .models import spawn_parameters
from .packages import Ctx, load_prepared_plan, locate
from .state import check_package_running, mutate, record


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


def _bind_reviewer(review: dict, session_id: str) -> None:
    if review.get("reviewer_session") not in (None, session_id):
        raise AidfError("reviewer session is already bound to this round; start a new review to replace it")
    review["reviewer_session"] = session_id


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
