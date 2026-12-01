"""Approved repair scope layered over an unchanged reviewed plan."""

import yaml

from . import gitops, packages
from .common import AidfError, atomic_write_text, ensure_id, safe_join, sha256_bytes, sha256_file
from .manifest import valid_scope_path
from .state import load_state, mutate, new_task_state, record, set_phase


def repair_for_task(state: dict, task_id: str) -> tuple[str | None, dict | None]:
    for finding, amendment in state["integration"].get("repair_amendments", {}).items():
        if task_id in amendment["tasks"]:
            return finding, amendment
    return None, None


def amendments_by_finding(state: dict) -> dict:
    """Index shared scope by finding while keeping each verification command independent."""
    result = {}
    for primary, amendment in state["integration"].get("repair_amendments", {}).items():
        for fid in amendment.get("finding_ids", [primary]):
            procedure = (amendment["verification_command"] if fid == primary else
                         amendment.get("verification_commands", {}).get(fid))
            result[fid] = {**amendment, "primary": primary, "verification_command": procedure}
    return result


def added_repair_tasks(state: dict) -> set[str]:
    return {task_id for amendment in state["integration"].get("repair_amendments", {}).values()
            for task_id, part in amendment["tasks"].items() if part["new"]}


def apply_amendments(pkg, manifest: dict, state: dict) -> None:
    resolved = manifest["_resolved"]
    originals = dict(resolved)
    for finding, amendment in state["integration"].get("repair_amendments", {}).items():
        source = safe_join(pkg, amendment["ref"], allow_missing=False)
        if sha256_file(source) != amendment["sha256"]:
            raise AidfError("approved repair specification changed", finding=finding)
        previous = None
        for task_id in amendment["order"]:
            part = amendment["tasks"][task_id]
            original = originals[part["template"]]
            route = {**original, "id": task_id, "scope": part["scope"], "read_only": False,
                     "depends_on": [previous] if previous else [], "checks": part["checks"],
                     "original_checks": original["checks"],
                     "validation_steps": [step for step in part["steps"] if step["name"] in part["checks"]]}
            if part["new"]:
                route["specification"] = amendment["ref"]
            resolved[task_id] = route
            if part["new"]:
                manifest["_order"].append(task_id)
            previous = task_id


def preserved_findings(state: dict) -> set[str]:
    """Carry explicit evidence dispositions only over the approved repair integrations."""
    preserved = set()
    for amendment in state["integration"].get("repair_amendments", {}).values():
        integrated = [event for event in state["history"][amendment["history_offset"]:]
                      if event["event"] == "integrate"]
        if all(event["task"] in amendment["tasks"] for event in integrated):
            preserved.update(amendment["preserve_findings"])
    return preserved


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _proof_on_candidate(ctx, state: dict, finding: str, candidate: str) -> bool:
    proof = state["integration"].get("finding_proofs", {}).get(finding, {})
    if proof.get("withdrawal"):
        return True
    result = proof.get("integrated_green") or proof.get("worker_green", {})
    return result.get("status") == "passed" and gitops.is_ancestor(ctx.root, result["commit"], candidate)


def amend(ctx, pkg, finding_id: str, spec: str | None, approval: str | None) -> dict:
    from .findings import _finding, integration_proof_missing, refresh_resolution_status

    if not _text(spec) or not _text(approval):
        raise AidfError("amend requires --spec and --approval-ref")
    source = safe_join(pkg, spec, allow_missing=False)
    raw = source.read_bytes()
    try:
        contents = raw.decode("utf-8")
        data = yaml.safe_load(contents)
    except (UnicodeError, yaml.YAMLError) as exc:
        raise AidfError("invalid YAML repair specification") from exc
    if not isinstance(data, dict) or set(data) - {
            "decision", "tasks", "finding_ids", "preserve_findings", "verification_command", "verification_commands", "regression_scope"}:
        raise AidfError("repair specification requires a decision and ordered tasks")
    if not _text(data.get("decision")) or not isinstance(data.get("tasks"), list) or not data["tasks"]:
        raise AidfError("repair specification requires a decision and ordered tasks")
    with packages.slot_guard(ctx), packages.writer_guard(ctx), packages.integration_guard(ctx, pkg.name):
        state = load_state(pkg)
        if state["status"] not in ("running", "blocked", "paused"):
            raise AidfError("repair amendment requires a running, blocked or paused increment")
        if state["status"] == "running":
            packages.require_writer(ctx, state["execution_id"])
        manifest = packages.load_prepared_plan(ctx, pkg, "increment", state)
        _, finding = _finding(state, finding_id)
        ids = data.get("finding_ids", [finding_id])
        if (not isinstance(ids, list) or not all(_text(fid) for fid in ids) or finding_id not in ids
                or len(ids) != len(set(ids)) or not set(ids) <= set(integration_proof_missing(state))):
            raise AidfError("finding_ids must name distinct open blockers including the named finding")
        findings = {fid: _finding(state, fid)[1] for fid in ids}
        integration = state["integration"]
        if packages._count_slots(state) or (integration["intent"] or {}).get("status") == "pending":
            raise AidfError("reconcile active assignments and pending integration before approving the repair")
        if set(ids).intersection(amendments_by_finding(state)):
            raise AidfError("this finding already has an approved repair amendment")
        head = packages.increment_head(ctx, pkg, state)
        parts = {}
        lean = state.get("lean")
        if lean and lean["worker"]["head"] != head:
            raise AidfError("integrate the last Lean repair checkpoint before approving additional repair scope")
        row_refs = {task.get("source_ref") for task in state["tasks"].values()}
        owners = {"worker", "orchestrator"}
        if ctx.cfg["workflow"]["reviewer_runs_validation"]:
            owners.add("reviewer")
        for item in data["tasks"]:
            allowed = {"id", "like", "responsibility", "scope", "checks"} | ({"source_ref"} if lean else set())
            if not isinstance(item, dict) or set(item) - allowed:
                raise AidfError("each repair part requires id and responsibility")
            task_id = item.get("id")
            if not _text(task_id) or not _text(item.get("responsibility")):
                raise AidfError("each repair part requires an id and responsibility")
            ensure_id(task_id)
            existing = state["tasks"].get(task_id)
            template = item.get("like", task_id)
            if (not _text(template) or template not in manifest["_resolved"]
                    or repair_for_task(state, template)[0] or repair_for_task(state, task_id)[0]
                    or (existing and template != task_id) or task_id in parts):
                raise AidfError("use an existing task or a new ID with an existing task in like", task=task_id)
            if existing:
                others = set(existing["outstanding_findings"]) - set(ids)
                if (existing["phase"] not in ("integrated", "fix-needed")
                        or any(not _proof_on_candidate(ctx, state, other, head) for other in others)):
                    raise AidfError("repair task has unresolved implementation outside this finding", task=task_id)
            route = manifest["_resolved"][template]
            steps = ctx.cfg["validation"]["profiles"].get(route["validation_profile"], {}).get("steps", [])
            checks = item.get("checks", route["checks"])
            scope = item.get("scope", [])
            if not isinstance(scope, list) or not all(valid_scope_path(p) for p in scope):
                raise AidfError("repair path hints must contain safe paths or directory prefixes", task=task_id)
            if not isinstance(checks, list) or not all(
                    isinstance(check, str) and any(step["name"] == check and step.get("required", True)
                                                   and step["owner"] in owners
                                                   for step in steps) for check in checks):
                raise AidfError("repair checks must be configured worker or orchestrator steps", task=task_id)
            part = parts[task_id] = {"new": not existing, "template": template, "responsibility": item["responsibility"],
                                     "scope": scope, "checks": checks, "steps": steps}
            if lean and lean.get("progress_sync") and not existing:
                row = item.get("source_ref")
                if not _text(row) or row in row_refs:
                    raise AidfError("new external Lean repair parts need a distinct existing source_ref", task=task_id)
                part["source_ref"] = row
                row_refs.add(row)
            elif "source_ref" in item:
                raise AidfError("source_ref is only for new external Lean repair parts", task=task_id)
        for fid, member in findings.items():
            if member["task_id"] not in parts:
                raise AidfError("repair must include the original finding owner", finding=fid, task=member["task_id"])
        preserve = data.get("preserve_findings", [])
        others = set(integration["reviews"][-1]["blocking"]) - set(ids)
        if not isinstance(preserve, list) or not all(
                isinstance(item, str) and item in others and _proof_on_candidate(ctx, state, item, head)
                for item in preserve):
            raise AidfError("preserve_findings must name other findings with passing proof included in the repair base")
        procedure = data.get("verification_command")
        if (not _text(procedure) if finding.get("verification") == "procedure" else procedure is not None):
            raise AidfError("provide verification_command only for a procedure finding")
        commands = data.get("verification_commands", {})
        secondary_procedures = {fid for fid in ids if fid != finding_id and findings[fid].get("verification") == "procedure"}
        if not isinstance(commands, dict) or set(commands) != secondary_procedures or not all(_text(v) for v in commands.values()):
            raise AidfError("verification_commands must provide one command per additional procedure finding")
        regression = data.get("regression_scope", [])
        if not isinstance(regression, list) or not all(valid_scope_path(path) for path in regression):
            raise AidfError("regression_scope must list safe regression-only paths or directory prefixes")
        ref = f"execution/repairs/approved-{finding_id}.yaml"
        checksum = sha256_bytes(raw)
        amendment = {"finding_ids": ids, "verification_commands": commands, "ref": ref, "sha256": checksum, "approval_ref": approval, "decision": data["decision"],
                     "baseline": head, "history_offset": len(state["history"]), "tasks": parts, "order": list(parts),
                     "preserve_findings": list(dict.fromkeys(preserve)), "verification_command": procedure,
                     "regression_scope": regression}
        with mutate(pkg) as current:
            packages.require_state_revision(current, state)
            # Never overwrite the submitted specification, even if it used the default location.
            destination = safe_join(pkg, ref)
            if destination.exists() and sha256_file(destination) != checksum:
                raise AidfError("approved repair archive path already contains different content", ref=ref)
            if not destination.exists():
                atomic_write_text(destination, contents)
            current["integration"].setdefault("repair_amendments", {})[finding_id] = amendment
            for task_id, part in parts.items():
                if part["new"]:
                    route = manifest["_resolved"][part["template"]]
                    task = current["tasks"][task_id] = new_task_state(route, checksum)
                    if lean:
                        task.update(source_ref=part.get("source_ref"), progress={"status": "planned", "commit": None,
                                                                               "completed_at": None})
                    current["task_order"].append(task_id)
                else:
                    set_phase(current, task_id, current["tasks"][task_id], "fix-needed", "repair-scope-approved",
                              finding=finding_id)
                    current["tasks"][task_id]["next_action"] = "fix-start"
            current["completion_snapshot"] = None
            refresh_resolution_status(current)
            record(current, "finding-amend", finding=finding_id, finding_ids=ids, approval_ref=approval, spec=ref, tasks=list(parts))
    return {"ok": True, "finding": finding_id, "finding_ids": ids, "tasks": list(parts), "approved_spec": ref, "baseline": head}
