"""Execution packages: identity, creation, preparation, conflicts, closeout and cleanup."""

from __future__ import annotations

from contextlib import nullcontext
import json
import os
import secrets
import shutil
import socket
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import FRAMEWORK_DIR, framework_version, gitops
from .common import (
    AidfError, atomic_write_json, atomic_write_text, ensure_id, file_lock, load_json_file,
    now_iso, parse_iso, rel_to, safe_join, sha256_bytes, sha256_file, slugify, split_front_matter,
)
from .config import execution_dir, load_config
from .models import spawn_parameters
from .manifest import resolve_ref, validate_manifest, verify_contracts
from .state import (
    UNFINISHED, apply_package_transition, evidence_gate, invalidate_package_completion, load_state, mutate, new_state,
    missing_validation, new_task_state, next_action_for, package_gate_steps, record, save_state, state_path,
    task_gate_steps, validate_state, validation_step_sha,
)

LOCK_NAME = ".writer.lock"


@dataclass
class Ctx:
    root: Path
    cfg: dict

    @property
    def exec_root(self) -> Path:
        return execution_dir(self.root, self.cfg)

    def rel(self, path: Path) -> str:
        return rel_to(path, self.root)

    def snapshot(self) -> str:
        return gitops.capture_snapshot(self.root, self.cfg["execution"]["snapshot_exclude"])


def make_ctx(root: Path) -> Ctx:
    return Ctx(root=root, cfg=load_config(root))


# --------------------------------------------------------------------------- workspace

def ensure_workspace(ctx: Ctx) -> Path:
    exec_root = ctx.exec_root
    for part in [exec_root, exec_root / "increments", exec_root / "standalone"]:
        if part.is_symlink():
            raise AidfError(f"execution workspace must not be a symbolic link: {ctx.rel(part)}")
    safe_join(ctx.root, ctx.cfg["execution"]["directory"].rstrip("/"))
    (exec_root / "increments").mkdir(parents=True, exist_ok=True)
    (exec_root / "standalone").mkdir(parents=True, exist_ok=True)
    ignore = exec_root / ".gitignore"
    if not ignore.exists():
        ignore.write_text("# Local AI execution workspace: never committed.\n*\n", encoding="utf-8")
    return exec_root


def locate(ctx: Ctx, execution_id: str) -> tuple[Path, str]:
    """Return (package directory, mode) for an execution ID without scanning content."""
    ensure_id(execution_id)
    exec_root = ctx.exec_root
    inc = exec_root / "increments" / execution_id
    if inc.is_symlink():
        raise AidfError(f"package directory must not be a symbolic link: {ctx.rel(inc)}")
    if inc.is_dir():
        return inc, "increment"
    standalone_root = exec_root / "standalone"
    matches = []
    if standalone_root.is_dir():
        for child in standalone_root.iterdir():
            if child.name == execution_id or child.name.startswith(execution_id + "-"):
                # A slugged directory name must start with exactly "<id>-".
                matches.append(child)
    exact = [m for m in matches if _standalone_id(m) == execution_id]
    if len(exact) > 1:
        raise AidfError(f"ambiguous standalone execution id: {execution_id}")
    if exact:
        if exact[0].is_symlink():
            raise AidfError(f"package directory must not be a symbolic link: {ctx.rel(exact[0])}")
        return exact[0], "standalone"
    raise AidfError(f"execution package not found: {execution_id}")


def _standalone_id(path: Path) -> str | None:
    task = path / "task.md"
    if task.is_file() and not task.is_symlink():
        try:
            front, _ = split_front_matter(task.read_text(encoding="utf-8"))
            return front.get("execution_id")
        except (AidfError, OSError):
            return None
    return None


def list_packages(ctx: Ctx) -> list[dict]:
    """Minimal metadata for all packages (never reads task content)."""
    result = []
    for mode, sub in (("increment", "increments"), ("standalone", "standalone")):
        base = ctx.exec_root / sub
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir()):
            if not child.is_dir() or child.is_symlink():
                continue
            entry = {"id": child.name if mode == "increment" else (_standalone_id(child) or child.name),
                     "mode": mode, "path": ctx.rel(child)}
            path = state_path(child)
            if path.is_file():
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    entry["status"] = data.get("status")
                    if (data.get("closeout") or {}).get("override"):
                        entry["closed_by_override"] = True
                    entry["touched_files"] = sorted({f for t in data.get("tasks", {}).values()
                                                     for f in t.get("touched_files", [])})
                except (OSError, json.JSONDecodeError):
                    entry["status"] = "unreadable"
            else:
                entry["status"] = "draft"
            result.append(entry)
    return result


def new_id(ctx: Ctx, prefix: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    existing = {p["id"] for p in list_packages(ctx)}
    for _ in range(100):
        candidate = f"{prefix}-{stamp}-{secrets.token_hex(2)}"
        if candidate not in existing and not _retained(ctx, candidate):
            return candidate
    raise AidfError("could not generate a unique execution id")


def _retained(ctx: Ctx, execution_id: str) -> bool:
    metrics = ctx.root / ctx.cfg["retention"]["metrics_dir"] / f"{execution_id}.json"
    evidence = ctx.root / ctx.cfg["retention"]["evidence_dir"] / f"{execution_id}.json"
    return metrics.exists() or evidence.exists()


def _render(template: str, values: dict) -> str:
    text = (FRAMEWORK_DIR / "templates" / template).read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", str(value))
    return text


def _check_metrics_since(value: str | None) -> None:
    if value is not None:
        when = parse_iso(value)
        if when is None or when.tzinfo is None or when > datetime.now(timezone.utc):
            raise AidfError("--metrics-since must be an ISO timestamp with a timezone at or before now")


def _write_init(pkg: Path, execution_id: str, mode: str, metrics_since: str | None) -> None:
    data = {"execution_id": execution_id, "mode": mode, "created_at": now_iso(precise=True),
            "framework_version": framework_version()}
    if metrics_since is not None:
        data["metrics_since"] = metrics_since
    atomic_write_json(pkg / "execution" / "init.json", data)


def _require_head(ctx: Ctx) -> str:
    gitops.repo_toplevel(ctx.root)
    head = gitops.head_commit(ctx.root)
    if not head:
        raise AidfError("repository has no commits; a verified Git baseline is required")
    return head


def init_increment(ctx: Ctx, increment_id: str | None, title: str | None, small: bool, metrics_since: str | None = None) -> dict:
    _check_metrics_since(metrics_since)
    exec_root = ensure_workspace(ctx)
    increment_id = ensure_id(increment_id) if increment_id else new_id(ctx, "INC")
    pkg = exec_root / "increments" / increment_id
    if pkg.exists():
        raise AidfError(f"package already exists: {ctx.rel(pkg)}")
    head = _require_head(ctx)
    values = {"EXECUTION_ID": increment_id, "FRAMEWORK_VERSION": framework_version(), "BASE_COMMIT": head,
              "WORKER": ctx.cfg["models"]["default_worker"],
              "MAX_FIX_ATTEMPTS": str(ctx.cfg["workflow"]["max_fix_attempts"]),
              "REVIEW_POLICY": ctx.cfg["workflow"]["default_review_policy"],
              "VALIDATION_PROFILE": ctx.cfg["validation"].get("default_profile") or "default",
              "TITLE": title or increment_id, "PROVIDER": ctx.cfg["documentation"]["provider"]}
    for sub in ("tasks", "execution/results", "execution/reviews", "execution/logs"):
        (pkg / sub).mkdir(parents=True, exist_ok=True)
    context_ref = "context.md" if small else "context/shared.md"
    (pkg / context_ref).parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(pkg / "implementation-plan.md", _render("implementation-overview.md", values))
    atomic_write_text(pkg / context_ref, _render("implementation-context.md", values))
    manifest_text = _render("execution-manifest.yaml", values)
    if small:
        manifest_text = manifest_text.replace("context/shared.md", "context.md")
    atomic_write_text(pkg / "manifest.yaml", manifest_text)
    _write_init(pkg, increment_id, "increment", metrics_since)
    return {
        "execution_id": increment_id,
        "package": ctx.rel(pkg),
        "base_commit": head,
        "created": ["implementation-plan.md", context_ref, "manifest.yaml"],
        "task_template": ctx.rel(FRAMEWORK_DIR / "templates" / "task-implementation-plan.md"),
        "next_action": "fill plan, context, tasks/<id>.md and manifest.yaml; then `aidf prepare`",
    }


def init_standalone(ctx: Ctx, title: str, slug: str | None, metrics_since: str | None = None) -> dict:
    _check_metrics_since(metrics_since)
    exec_root = ensure_workspace(ctx)
    execution_id = new_id(ctx, "S")
    slug = slugify(slug or title)
    pkg = exec_root / "standalone" / f"{execution_id}-{slug}"
    head = _require_head(ctx)
    for sub in ("execution/reviews", "execution/logs"):
        (pkg / sub).mkdir(parents=True, exist_ok=True)
    values = {"EXECUTION_ID": execution_id, "FRAMEWORK_VERSION": framework_version(), "BASE_COMMIT": head,
              "TITLE": title, "WORKER": ctx.cfg["models"]["default_worker"],
              "VALIDATION_PROFILE": ctx.cfg["validation"].get("default_profile") or "default",
              "REVIEW_POLICY": ctx.cfg["workflow"]["default_review_policy"]}
    atomic_write_text(pkg / "task.md", _render("standalone-task.md", values))
    _write_init(pkg, execution_id, "standalone", metrics_since)
    return {
        "execution_id": execution_id,
        "package": ctx.rel(pkg),
        "task": ctx.rel(pkg / "task.md"),
        "base_commit": head,
        "next_action": "fill task.md (and optional context.md); then `aidf prepare`",
    }


# --------------------------------------------------------------------------- prepare / validate

def _spec_hashes(ctx: Ctx, pkg: Path, manifest: dict) -> dict:
    hashes = {}
    for task_id, rt in manifest["_resolved"].items():
        hashes[task_id] = sha256_file(resolve_ref(ctx.root, pkg, rt["specification"], ctx.exec_root))
    return hashes


def _manifest_sha(pkg: Path, mode: str) -> str:
    return sha256_file(pkg / ("manifest.yaml" if mode == "increment" else "task.md"))


def _contract_hash(data: dict) -> str:
    return sha256_bytes(json.dumps(data, sort_keys=True, default=str).encode("utf-8"))


def _plan_inputs(ctx: Ctx, pkg: Path, mode: str, manifest: dict) -> tuple[dict, dict, str]:
    specs = _spec_hashes(ctx, pkg, manifest)
    overview = pkg / "implementation-plan.md"
    overview_sha = sha256_file(overview) if mode == "increment" and overview.is_file() else None
    base = manifest["repository"]["base_commit"]
    contracts = {}
    for task_id, task in manifest["_resolved"].items():
        inputs = {"task": task, "spec": specs[task_id], "base_commit": base, "overview": overview_sha}
        if mode == "increment" and any(step["owner"] == "reviewer" and step.get("required", True)
                                       for step in task["validation_steps"]):
            inputs["reviewer_runs_validation"] = ctx.cfg["workflow"]["reviewer_runs_validation"]
        contracts[task_id] = _contract_hash(inputs)
    integration = manifest.get("integration") or {}
    focus = (integration.get("review") or {}).get("focus") or []
    profile, steps = package_gate_steps(ctx.cfg, {}, manifest)
    package_contract = _contract_hash({
        "base_commit": base,
        "overview": overview_sha,
        "integration": integration,
        "focus": {ref: manifest["_context_identities"][ref] for ref in focus},
        "validation_profile": profile,
        "validation_steps": steps,
    })
    return specs, contracts, package_contract


def _changed_tasks(state: dict, specs: dict, contracts: dict) -> set[str]:
    from .repairs import added_repair_tasks
    repair_tasks = added_repair_tasks(state)
    return {task_id for task_id, task in state["tasks"].items()
            if task_id not in repair_tasks and (task.get("spec_sha256") != specs.get(task_id)
            or task.get("plan_contract_sha256") != contracts.get(task_id)
            or task_id not in contracts)}.union(contracts.keys() - state["tasks"].keys())


def _installation_revision(ctx: Ctx) -> str:
    path = ctx.root / ".ai-framework/managed-files.json"
    info = load_json_file(path) if path.is_file() else {}
    revision = info.get("source_revision") if isinstance(info, dict) else None
    if not isinstance(revision, str) or not gitops.COMMIT_SHA.fullmatch(revision):
        raise AidfError("install the Lean experiment from a pinned Git commit before preparing a package")
    return revision


def plan_issues(ctx: Ctx, pkg: Path, mode: str, manifest: dict, state: dict) -> list[str]:
    issues = []
    if manifest["execution_id"] != state["execution_id"]:
        issues.append("execution identity differs from prepared state")
    if bool(state.get("lean")) != (manifest.get("execution_strategy") == "lean"):
        issues.append("execution strategy differs from prepared state")
    if state.get("lean") and state["lean"]["source_revision"] != _installation_revision(ctx):
        issues.append("restore the installation commit pinned by this Lean package before continuing")
    if state.get("manifest_sha256") != _manifest_sha(pkg, mode):
        issues.append("manifest changed since prepare")
    if state["plan_revision"] != str(manifest["source"]["plan_revision"]):
        issues.append("plan revision differs from prepared state")
    specs, contracts, package_contract = _plan_inputs(ctx, pkg, mode, manifest)
    changed = _changed_tasks(state, specs, contracts)
    if changed:
        issues.append(f"task specification, required context or routing changed: {', '.join(sorted(changed))}")
    if state.get("package_contract_sha256") != package_contract:
        issues.append("package overview or integration contract differs from prepared state")
    if issues:
        issues.append("Record approval for a new plan revision and run `aidf prepare --refresh`.")
    return issues


def load_prepared_plan(ctx: Ctx, pkg: Path, mode: str, state: dict) -> dict:
    manifest, errors, _ = validate_manifest(ctx.root, ctx.cfg, pkg, mode, check_git=False)
    issues = errors or plan_issues(ctx, pkg, mode, manifest, state)
    if issues:
        raise AidfError("prepared plan does not match execution inputs", issues=issues)
    if mode == "increment":
        from .repairs import apply_amendments
        apply_amendments(pkg, manifest, state)
    else:
        for route in manifest["_resolved"].values():
            verify_contracts(ctx.root, pkg, ctx.exec_root, route.get("pinned_context", []), route["context_identities"])
    return manifest


def validate_package(ctx: Ctx, execution_id: str, *, draft: bool = False) -> dict:
    pkg, mode = locate(ctx, execution_id)
    manifest, errors, warnings = validate_manifest(ctx.root, ctx.cfg, pkg, mode, draft=draft)
    if mode == "increment" and not (pkg / "implementation-plan.md").is_file():
        errors.append("implementation-plan.md: missing")
    state_info = None
    if state_path(pkg).is_file():
        try:
            state = load_json_file(state_path(pkg))
            state_errors = validate_state(state)
            errors.extend(f"state: {e}" for e in state_errors)
            if not state_errors:
                state_info = state["status"]
                if state["execution_id"] != manifest.get("execution_id"):
                    errors.append("state: execution_id does not match manifest")
                if not errors and state_info != "completed":
                    warnings.extend(plan_issues(ctx, pkg, mode, manifest, state))
        except AidfError as exc:
            errors.append(f"state: {exc.message}")
    preview = {}
    if draft and not errors:
        assignments = {}
        for task_id, task in manifest["_resolved"].items():
            assignments.setdefault((task["worker"], task["reasoning"]), []).append(task_id)
            if task["review_policy"] != "none":
                assignments.setdefault((task["reviewer"], task["reviewer_reasoning"]), []).append(task_id)
        review = (manifest.get("integration") or {}).get("review")
        if review:
            assignments.setdefault((review.get("reviewer", "reviewer"), review.get("reasoning", "high")), []).append("integration")
        preview["assignments"] = []
        for (agent, reasoning), uses in assignments.items():
            try:
                params = spawn_parameters(ctx, agent, reasoning)
            except AidfError as exc:
                errors.append(f"{', '.join(uses)}: {exc.message}")
                continue
            if params["reasoning_effort"] != reasoning:
                effective = params["reasoning_effort"] or "runtime default"
                warnings.append(f"{', '.join(uses)}: {agent} requested {reasoning}, resolves to {effective}")
            preview["assignments"].append({"uses": uses, "requested_reasoning": reasoning, **params})
        profile, steps = package_gate_steps(ctx.cfg, {}, manifest)
        preview["final_validation"] = {"profile": profile, "steps": steps}
    return {"ok": not errors, "execution_id": execution_id, "mode": mode, "state": state_info or "draft",
            "errors": errors, "warnings": warnings, **preview}


def prepare(ctx: Ctx, execution_id: str, refresh: bool) -> dict:
    _, mode = locate(ctx, execution_id)
    with (slot_guard(ctx) if mode == "increment" else nullcontext()), writer_guard(ctx), (
        integration_guard(ctx, execution_id) if mode == "increment" else nullcontext()
    ):
        return _prepare(ctx, execution_id, refresh)


def _prepare(ctx: Ctx, execution_id: str, refresh: bool) -> dict:
    pkg, mode = locate(ctx, execution_id)
    manifest, errors, warnings = validate_manifest(ctx.root, ctx.cfg, pkg, mode)
    if mode == "increment" and not (pkg / "implementation-plan.md").is_file():
        errors.append("implementation-plan.md: missing")
    if errors:
        raise AidfError("package validation failed", errors=errors, warnings=warnings)
    hashes, contracts, package_contract = _plan_inputs(ctx, pkg, mode, manifest)
    base = manifest["repository"]["base_commit"]
    pinned_tree = gitops.git(ctx.root, "rev-parse", f"{base}^{{tree}}").strip() if mode == "increment" else None
    for sub in ("execution/reviews", "execution/logs") + (("execution/results",) if mode == "increment" else ()):
        (pkg / sub).mkdir(parents=True, exist_ok=True)
    msha = _manifest_sha(pkg, mode)
    if not state_path(pkg).exists():
        if refresh:
            raise AidfError("nothing to refresh: package has no execution state")
        state = new_state(execution_id=execution_id, mode=mode, manifest=manifest, cfg=ctx.cfg,
                          spec_hashes=hashes, manifest_sha=msha, baseline_snapshot=pinned_tree or ctx.snapshot())
        state["package_contract_sha256"] = package_contract
        if state.get("lean"):
            state["lean"]["source_revision"] = _installation_revision(ctx)
        for task_id, task in state["tasks"].items():
            task["plan_contract_sha256"] = contracts[task_id]
        with file_lock(pkg / "execution" / ".state.lock"):
            save_state(pkg, state)
        return {"ok": True, "execution_id": execution_id, "mode": mode, "status": "prepared",
                "tasks": len(state["tasks"]), "warnings": warnings, "next_action": "aidf package <id> start"}
    if not refresh:
        raise AidfError("package already prepared; use --refresh after an approved plan revision")
    changes: dict[str, list] = {"added": [], "removed": [], "reopened": [], "updated": []}
    with mutate(pkg) as state:
        if state["status"] == "completed":
            raise AidfError("cannot refresh a completed package")
        source = manifest["source"]
        new_rev = str(source["plan_revision"])
        resolved = manifest["_resolved"]
        affected = _changed_tasks(state, hashes, contracts)
        inputs_changed = (
            bool(affected) or state.get("manifest_sha256") != msha
            or state.get("package_contract_sha256") != package_contract
        )
        if inputs_changed and new_rev == state["plan_revision"]:
            raise AidfError("plan changed but source.plan_revision was not incremented")
        if new_rev != state["plan_revision"] and state["approval"]["required"] \
                and source.get("approval_ref") == state["approval"]["ref"]:
            raise AidfError("record the approval reference for the new plan revision")
        lean = state.get("lean")
        if bool(lean) != (manifest.get("execution_strategy") == "lean"):
            raise AidfError("execution strategy is pinned at prepare; use a new package")
        if lean:
            if lean["source_revision"] != _installation_revision(ctx):
                raise AidfError("restore the installation commit pinned by this Lean package before continuing")
            external = source.get("provider") == "external"
            if lean["progress_sync"] != (source.get("progress_sync") if external else None):
                raise AidfError("the Lean progress contract is pinned at prepare")
            if external and any(task.get("source_ref") != resolved[tid].get("source_ref")
                                for tid, task in state["tasks"].items() if tid in resolved):
                raise AidfError("existing Lean progress rows are pinned at prepare")
            staged = {tid for tid, task in state["tasks"].items() if task["phase"] == "implemented"}
            if affected.intersection(staged):
                raise AidfError("revised contracts affect unintegrated Lean checkpoints; preserve them and request a scope decision")
            if any(task["phase"] == "blocked" for task in state["tasks"].values()):
                raise AidfError("reconcile the blocked Lean attempt before refreshing the plan")
            if worker := lean["worker"]:
                if any(spawn_parameters(ctx, rt["worker"], rt["reasoning"]) != worker["spawn"]
                       or rt["workstream"] != worker["workstream"] for rt in resolved.values()):
                    raise AidfError("the Lean worker profile and workstream are pinned at first reservation")
        if mode == "increment" and (inputs_changed or new_rev != state["plan_revision"]):
            if any(r.get("final") and r["verdict"] != "ABORTED" for r in state["integration"]["reviews"]):
                raise AidfError("increment scope is frozen after final review starts; use a separate increment for material changes")
            intent = state["integration"]["intent"]
            if intent and intent["status"] == "pending":
                raise AidfError("reconcile the pending integration before refreshing the plan")
            if _count_slots(state):
                raise AidfError("reconcile open worker and reviewer assignments before refreshing the plan")
            if state["integration"]["commit"] and base != state["base_commit"]:
                raise AidfError("cannot replace the approved baseline of a started increment")
            if not lean:
                affected.update(tid for tid, task in state["tasks"].items() if task["phase"] == "implemented")
            if state["status"] == "awaiting_acceptance":
                require_writer(ctx, execution_id)
        # A changed prerequisite also invalidates work already relying on it.
        while True:
            dependents = {task_id for task_id, rt in resolved.items()
                          if affected.intersection(rt["depends_on"])}
            if dependents <= affected:
                break
            affected.update(dependents)
        if lean and affected.intersection(staged):
            raise AidfError("revised prerequisites affect unintegrated Lean checkpoints; preserve them and request a scope decision")
        for task_id in state["tasks"].keys() - resolved.keys():
            if state["tasks"][task_id]["phase"] != "pending" or state["tasks"][task_id]["attempt_history"]:
                raise AidfError(f"task {task_id} was removed from the plan but has execution progress")
            del state["tasks"][task_id]
            changes["removed"].append(task_id)
        for task_id, rt in resolved.items():
            task = state["tasks"].get(task_id)
            if task is None:
                task = state["tasks"][task_id] = new_task_state(rt, hashes[task_id])
                if lean:
                    task.update(source_ref=rt.get("source_ref"), progress={"status": "planned", "commit": None,
                                                                          "completed_at": None})
                changes["added"].append(task_id)
            elif task_id in affected:
                for key in ("worker", "reasoning", "reviewer", "reviewer_reasoning", "review_policy",
                            "validation_profile", "workstream"):
                    if task[key] != rt[key]:
                        task[key] = rt[key]
                        changes["updated"].append(f"{task_id}.{key}")
                        if key in ("worker", "reasoning", "workstream"):
                            task["worker_session"] = None
                        if key in ("reviewer", "reviewer_reasoning"):
                            task["reviewer_session"] = None
                extensions = sum(event["by"] for event in state["history"]
                                 if event["event"] == "extend-budget" and event.get("task") == task_id)
                task["attempts"]["max_fix"] = max(task["attempts"]["fix"], rt["max_fix_attempts"] + extensions)
                task["spec_sha256"] = hashes[task_id]
                if task["phase"] != "pending":
                    previous = task["phase"]
                    if mode == "increment":
                        task["phase"] = "fix-needed" if task["integration_commit"] else "pending"
                        task.update(completed_at=None, blocker=None, resume_phase=None)
                    else:
                        task["phase"] = "changes_requested" if task["current_snapshot"] else "pending"
                        task.update(completed_at=None, blocker=None, resume_phase=None,
                                    last_reviewed_snapshot=None, evidence=[], outstanding_findings=[])
                    if task["reviews"] and task["reviews"][-1]["verdict"] is None:
                        task["reviews"][-1].update(verdict="ABORTED", finished_at=now_iso())
                    task["next_action"] = next_action_for(task)
                    record(state, "reopen", task_id, previous, task["phase"], reason=f"plan revision {new_rev}")
                    changes["reopened"].append(task_id)
            task["plan_contract_sha256"] = contracts[task_id]
            task["context_identities"] = rt["context_identities"]
        if inputs_changed or new_rev != state["plan_revision"]:
            keep_snapshot = not (changes["reopened"] or changes["added"])
            if mode == "increment":
                previous_evidence = state["integration"]["evidence"]
                outstanding = state["integration"]["outstanding_findings"]
                invalidate_package_completion(state, keep_snapshot=keep_snapshot)
                state["integration"].update(evidence=previous_evidence, outstanding_findings=outstanding)
            else:
                invalidate_package_completion(state, keep_snapshot=keep_snapshot)
            if state["status"] == "awaiting_acceptance":
                if mode != "increment":
                    acquire_writer(ctx, execution_id)
                apply_package_transition(state, "reopen", ("awaiting_acceptance",), "running",
                                         reason=f"plan revision {new_rev}")
                state["next_action"] = "aidf next"
            state["integration"]["review_required"] = bool((manifest.get("integration") or {}).get("review"))
        state["task_order"] = list(manifest["_order"])
        state["plan_revision"] = new_rev
        state["base_commit"] = base
        if pinned_tree:
            state["baseline_snapshot"] = pinned_tree
        state["manifest_sha256"] = msha
        state["package_contract_sha256"] = package_contract
        state["approval"]["ref"] = source.get("approval_ref")
        record(state, "refresh", None, plan_revision=new_rev)
        status = state["status"]
    return {"ok": True, "execution_id": execution_id, "status": status, "plan_revision": new_rev,
            "changes": {k: v for k, v in changes.items() if v}, "warnings": warnings}


# --------------------------------------------------------------------------- writer ownership

def lock_path(ctx: Ctx) -> Path:
    return ctx.exec_root / LOCK_NAME


def read_writer(ctx: Ctx) -> dict | None:
    path = lock_path(ctx)
    if not path.is_file():
        return None
    try:
        holder = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(holder, dict) and isinstance(holder.get("execution_id"), str):
            return holder
        return {"execution_id": "<unreadable>"}
    except (OSError, json.JSONDecodeError):
        return {"execution_id": "<unreadable>"}


def validation_guard(ctx: Ctx, execution_id: str):
    pkg, _ = locate(ctx, execution_id)
    return file_lock(pkg / "execution" / ".validation.lock")


def writer_guard(ctx: Ctx):
    # Lifecycle commands acquire this before the package state lock.
    return file_lock(ctx.exec_root / ".writer.guard")


def acquire_writer(ctx: Ctx, execution_id: str) -> None:
    """Claim the working tree while holding writer_guard."""
    if not ctx.cfg["workflow"]["single_writer"]:
        return
    holder = read_writer(ctx)
    if holder:
        other = holder.get("execution_id")
        if other == execution_id:
            return
        try:
            other_pkg, _ = locate(ctx, other)
        except AidfError as exc:
            if exc.message != f"execution package not found: {other}":
                raise AidfError(f"cannot verify writer ownership for package {other}: {exc.message}") from exc
        else:
            other_status = load_state(other_pkg)["status"]
            if other_status in ("running", "awaiting_acceptance"):
                raise AidfError(f"working tree is owned by package {other} ({other_status}); "
                                "release ownership or use a separate Git worktree")
    # If saving package state fails, the claim still points at the previous
    # state. A subsequent start can replace claims on inactive packages.
    atomic_write_json(lock_path(ctx), {"execution_id": execution_id, "acquired_at": now_iso(),
                                      "host": socket.gethostname()})


def release_writer(ctx: Ctx, execution_id: str) -> None:
    """Release only this package's claim while holding writer_guard."""
    holder = read_writer(ctx)
    if holder and holder.get("execution_id") == execution_id:
        lock_path(ctx).unlink(missing_ok=True)


def require_writer(ctx: Ctx, execution_id: str) -> None:
    if not ctx.cfg["workflow"]["single_writer"]:
        return
    holder = read_writer(ctx)
    if not holder or holder.get("execution_id") != execution_id:
        raise AidfError(f"package {execution_id} does not hold writer ownership "
                        f"(holder: {holder.get('execution_id') if holder else 'none'}); run `aidf package {execution_id} resume`")


def detect_conflicts(ctx: Ctx, execution_id: str) -> list[dict]:
    """Uncommitted changes that belong to other unfinished packages."""
    dirty = set(gitops.dirty_files(ctx.root))
    conflicts = []
    for pkg in list_packages(ctx):
        if pkg["id"] == execution_id or pkg.get("status") not in UNFINISHED:
            continue
        overlap = sorted(dirty.intersection(pkg.get("touched_files", [])))
        if overlap:
            conflicts.append({"execution_id": pkg["id"], "status": pkg["status"], "uncommitted_files": overlap})
    return conflicts


# --------------------------------------------------------------------------- increment coordination

def _git_common_dir(root: Path) -> Path:
    return Path(gitops.git(root, "rev-parse", "--path-format=absolute", "--git-common-dir").strip())


def slot_guard(ctx: Ctx):
    return file_lock(_git_common_dir(ctx.root) / "aidf-locks" / "slots.lock")


def integration_guard(ctx: Ctx, execution_id: str):
    ensure_id(execution_id)
    return file_lock(_git_common_dir(ctx.root) / "aidf-locks" / f"{execution_id}.integration.lock")


def integration_worktree(pkg: Path) -> Path:
    # Never accept an arbitrary path from state as an owned/cleanup target.
    if load_state(pkg)["integration"].get("checkout_owner") == "project":
        return gitops.repo_toplevel(pkg)
    return safe_join(pkg, "execution/worktrees/integration")


def _lean_increment_branch(branch: str, execution_id: str) -> bool:
    prefix = f"increment/{execution_id}"
    return branch in (prefix, f"aidf/{execution_id}/integration") or branch.startswith(prefix + "-")


def _project_packages(ctx: Ctx):
    entries = gitops.git(ctx.root, "worktree", "list", "--porcelain", "-z").split("\0")
    for entry in entries:
        if not entry.startswith("worktree "):
            continue
        root = Path(entry.removeprefix("worktree "))
        # Generated checkouts carry source only; their canonical package is
        # in the coordinating checkout that owns the enclosing workspace.
        if not (root / ".ai-framework/project.yaml").is_file():
            continue
        if root == ctx.root:
            peer = ctx
        else:
            try:
                peer = make_ctx(root)
            except AidfError as exc:
                if not any(root.glob(".agent-work/*/*/execution/state.json")):
                    continue
                raise AidfError(f"cannot verify project slots in {root}: {exc.message}") from exc
        for entry in list_packages(peer):
            if (entry["mode"] != "increment" or entry["status"] == "draft"
                    or (entry["status"] == "completed" and not entry.get("closed_by_override"))):
                continue
            state = load_state(peer.root / entry["path"])
            if state["status"] != "completed" or _count_slots(state) or (
                    (state.get("lean", {}).get("worker") or {}).get("session_id")):
                yield peer, state


def _count_slots(state: dict) -> int:
    attempts = [a for task in state["tasks"].values() for a in task["attempt_history"]]
    workers = sum(a["phase"] in ("reserved", "running") or a.get("writer_unconfirmed", False)
                  for a in attempts)
    reviewers = sum(r["verdict"] is None for r in state["integration"]["reviews"])
    return workers + reviewers


def check_slot_capacity(ctx: Ctx, state: dict, *, runtime_limit: int | None = None,
                        open_sessions: int | None = None, reuse: bool = False) -> None:
    if (runtime_limit is None) != (open_sessions is None):
        raise AidfError("--runtime-limit and --open-sessions must be provided together")
    if runtime_limit is not None and (runtime_limit < 1 or open_sessions < 0):
        raise AidfError("runtime limit must be positive and open sessions cannot be negative")
    peers = list(_project_packages(ctx))
    capacity = min([ctx.cfg["execution"]["max_parallel_agents"],
                    *(peer.cfg["execution"]["max_parallel_agents"] for peer, _ in peers)])
    if runtime_limit is not None:
        capacity = min(capacity, runtime_limit)
    active = sum(_count_slots(package) for _, package in peers)
    if active >= capacity:
        raise AidfError("project agent slots are occupied", active=active, capacity=capacity)
    if runtime_limit is not None and not reuse:
        reserved = sum(
            sum(a["phase"] == "reserved" and not a.get("reuse_session")
                for task in package["tasks"].values() for a in task["attempt_history"])
            + sum(r["verdict"] is None and not r.get("reviewer_session") for r in package["integration"]["reviews"])
            for _, package in peers
        )
        if open_sessions + reserved >= runtime_limit:
            raise AidfError("runtime sessions are occupied", open_sessions=open_sessions,
                            pending_reservations=reserved, runtime_limit=runtime_limit)


def project_session_active(ctx: Ctx, session_id: str, *, exclude_attempt: dict | None = None,
                           allow_idle_lean_owner: str | None = None) -> bool:
    return any(
        (peer["execution_id"] != allow_idle_lean_owner
         and (peer.get("lean", {}).get("worker") or {}).get("session_id") == session_id)
        or any(any(a != exclude_attempt and session_id in (a.get("session_id"), a.get("reuse_session")) and
                (a["phase"] in ("reserved", "running") or a.get("writer_unconfirmed"))
                for a in task["attempt_history"]) for task in peer["tasks"].values())
        or any(review.get("reviewer_session") == session_id and review["verdict"] is None
               for review in peer["integration"]["reviews"])
        for _, peer in _project_packages(ctx)
    )


def require_state_revision(state: dict, observed: dict) -> None:
    if state["revision"] != observed["revision"] or state["plan_revision"] != observed["plan_revision"]:
        raise AidfError("execution state changed during verification; retry the command")


def increment_head(ctx: Ctx, pkg: Path, state: dict, *, clean: bool = True) -> str:
    integration = state["integration"]
    root = integration_worktree(pkg)
    if integration.get("worktree", str(root)) != str(root) or not root.is_dir():
        raise AidfError("integration worktree missing or mismatched", worktree=str(root))
    branch = gitops.git(root, "branch", "--show-current").strip()
    head = gitops.head_commit(root)
    if (gitops.repo_toplevel(root) != root or _git_common_dir(root) != _git_common_dir(ctx.root)
            or branch != integration["branch"] or head != integration["commit"]):
        raise AidfError("integration worktree differs from its recorded branch or commit",
                        worktree=str(root), branch=branch, head=head, expected=integration["commit"])
    if gitops.git(root, "rev-parse", "HEAD^{tree}").strip() != integration["tree"]:
        raise AidfError("integration tree differs from the recorded Git commit", worktree=str(root), head=head)
    dirty = gitops.dirty_files(root) if clean else []
    if dirty:
        raise AidfError("integration worktree contains local changes", worktree=str(root), changes=dirty)
    return head


def _increment_package_event(ctx: Ctx, pkg: Path, execution_id: str, event: str,
                             reason: str | None, next_action: str | None, ref: str | None,
                             manual_checks: list[str] | None) -> dict:
    with slot_guard(ctx), writer_guard(ctx), integration_guard(ctx, execution_id):
        observed = load_state(pkg)
        status_choices = {
            "start": ("prepared",), "resume": ("paused", "blocked"), "pause": ("running",),
            "block": ("running", "paused", "prepared"), "await-acceptance": ("running",),
            "accept": ("awaiting_acceptance",), "reopen": ("awaiting_acceptance",),
        }
        if event in ("reopen", "accept") and observed.get("lean", {}).get("accepted_at"):
            raise AidfError("Lean acceptance is finalized; finish synchronization and closeout")
        if event not in status_choices or observed["status"] not in status_choices[event]:
            raise AidfError(f"invalid package transition: package is '{observed['status']}' for '{event}'")
        initializes_branch = event in ("start", "resume") and observed["integration"]["branch"] is None
        if initializes_branch:
            load_prepared_plan(ctx, pkg, "increment", observed)
            if observed["approval"]["required"] and not observed["approval"].get("ref"):
                raise AidfError("plan approval reference missing")
            branch = f"aidf/{execution_id}/integration"
            base = observed["base_commit"]
            current = gitops.git(ctx.root, "branch", "--show-current").strip()
            adopt = observed.get("lean") and _lean_increment_branch(current, execution_id)
            if observed.get("lean"):
                if gitops.head_commit(ctx.root) != base or gitops.git(ctx.root, "status", "--porcelain", "--", ".ai-framework"):
                    raise AidfError("commit coordinator setup and approve its exact HEAD as repository.base_commit before starting Lean")
                if adopt:
                    gitops._require_clean(ctx.root)
                else:
                    existing = gitops.git(ctx.root, "for-each-ref", "--format=%(refname:short)", "refs/heads/increment").splitlines()
                    if any(_lean_increment_branch(name, execution_id) for name in existing):
                        raise AidfError("start Lean from the existing increment checkout instead of creating another branch")
            acquire_writer(ctx, execution_id)
            if adopt:
                root, branch = ctx.root, current
            else:
                root = integration_worktree(pkg)
                gitops.ensure_worktree(ctx.root, path=root, branch=branch, base_commit=base)
            tree = gitops.git(root, "rev-parse", "HEAD^{tree}").strip()
            checkpoint = {"branch": branch, "commit": base, "tree": tree, "worktree": str(root),
                          **({"checkout_owner": "project"} if adopt else {})}
        elif event == "resume":
            load_prepared_plan(ctx, pkg, "increment", observed)
        elif event == "block" and (not reason or not next_action):
            raise AidfError("block requires --reason and --next-action")
        elif event in ("await-acceptance", "accept"):
            require_writer(ctx, execution_id)
            head = increment_head(ctx, pkg, observed)
            unmet = package_gates(ctx, observed, pkg, "increment", head)
            if unmet:
                raise AidfError("package gates not satisfied", unmet=unmet)
            if event == "accept":
                manifest = load_prepared_plan(ctx, pkg, "increment", observed)
                _, _, selected_evidence = integration_evidence(ctx, observed, manifest)
        if event == "accept" and not ref:
            raise AidfError("accept requires --ref (who/where acceptance was given)")
        if event in ("resume", "reopen"):
            acquire_writer(ctx, execution_id)
        with mutate(pkg) as state:
            require_state_revision(state, observed)
            if event in ("start", "resume", "reopen"):
                apply_package_transition(state, event, status_choices[event], "running", reason=reason)
                state.update(next_action="aidf next", blocker=None)
                if initializes_branch:
                    state["integration"].update(checkpoint)
                elif event == "reopen":
                    state["acceptance"].update(ref=None, manual_checks=[], at=None, snapshot=None,
                                               review_id=None, commit=None, tree=None,
                                               plan_revision=None, evidence_refs=[])
            elif event in ("pause", "block"):
                apply_package_transition(state, event, status_choices[event],
                                         "paused" if event == "pause" else "blocked", reason=reason)
                state["next_action"] = next_action or "aidf package <id> resume"
                if event == "block":
                    state["blocker"] = {"reason": reason, "next_action": next_action, "at": now_iso()}
            else:
                if event == "await-acceptance":
                    apply_package_transition(state, event, status_choices[event], "awaiting_acceptance", snapshot=head)
                    state["next_action"] = "user acceptance (aidf package <id> accept --ref ...)"
                else:
                    integration = state["integration"]
                    review = integration["reviews"][-1]
                    evidence = [e["log_ref"] for e in selected_evidence
                                if e.get("status") == "passed" and e.get("log_ref")]
                    for proof in integration.get("finding_proofs", {}).values():
                        if not proof.get("withdrawal"):
                            evidence.extend(entry["log_ref"] for entry in proof.values() if entry.get("log_ref"))
                    state["acceptance"].update(ref=ref, manual_checks=manual_checks or [],
                                               at=now_iso(precise=True), snapshot=head, review_id=review["id"],
                                               commit=head, tree=integration["tree"],
                                               plan_revision=state["plan_revision"], evidence_refs=evidence)
                    record(state, "accept", None, ref=ref, snapshot=head, tree=integration["tree"])
                    state["next_action"] = "closeout"
            output = {"ok": True, "execution_id": execution_id, "status": state["status"]}
            if event in ("await-acceptance", "accept"):
                output["snapshot_ref"] = head
        if event in ("pause", "block"):
            release_writer(ctx, execution_id)
        return output


# --------------------------------------------------------------------------- package transitions

def package_event(ctx: Ctx, execution_id: str, event: str, *, reason: str | None = None,
                  next_action: str | None = None, ref: str | None = None,
                  manual_checks: list[str] | None = None, allow_conflicts: bool = False) -> dict:
    pkg, mode = locate(ctx, execution_id)
    if mode == "increment":
        return _increment_package_event(ctx, pkg, execution_id, event, reason, next_action, ref, manual_checks)
    with writer_guard(ctx), (validation_guard(ctx, execution_id) if event in ("accept", "await-acceptance") else nullcontext()):
        return _package_event(ctx, execution_id, event, reason, next_action, ref, manual_checks, allow_conflicts)


def _package_event(ctx: Ctx, execution_id: str, event: str, reason: str | None,
                   next_action: str | None, ref: str | None, manual_checks: list[str] | None,
                   allow_conflicts: bool) -> dict:
    pkg, mode = locate(ctx, execution_id)
    output: dict = {"ok": True, "execution_id": execution_id}
    with mutate(pkg) as state:
        if event in ("start", "resume"):
            load_prepared_plan(ctx, pkg, mode, state)
        if event == "start":
            if state["approval"]["required"] and not state["approval"].get("ref"):
                raise AidfError("plan approval reference missing")
            apply_package_transition(state, "start", ("prepared",), "running")
            state["next_action"] = "aidf next"
        elif event == "resume":
            apply_package_transition(state, "resume", ("paused", "blocked"), "running")
            state["blocker"] = None
            state["next_action"] = "aidf next"
        elif event == "pause":
            apply_package_transition(state, "pause", ("running",), "paused", reason=reason)
            state["next_action"] = next_action or "aidf package <id> resume"
        elif event == "block":
            if not reason or not next_action:
                raise AidfError("block requires --reason and --next-action")
            apply_package_transition(state, "block", ("running", "paused", "prepared"), "blocked", reason=reason)
            state["blocker"] = {"reason": reason, "next_action": next_action, "at": now_iso()}
            state["next_action"] = next_action
        elif event == "await-acceptance":
            require_writer(ctx, execution_id)
            snapshot = ctx.snapshot()
            gates = package_gates(ctx, state, pkg, mode, snapshot)
            if gates:
                raise AidfError("package gates not satisfied", unmet=gates)
            apply_package_transition(state, "await-acceptance", ("running",), "awaiting_acceptance", snapshot=snapshot)
            output["snapshot_ref"] = snapshot
            state["next_action"] = "user acceptance (aidf package <id> accept --ref ...)"
        elif event == "accept":
            if not ref:
                raise AidfError("accept requires --ref (who/where acceptance was given)")
            if state["status"] != "awaiting_acceptance":
                raise AidfError(f"package is '{state['status']}'; accept requires awaiting_acceptance")
            require_writer(ctx, execution_id)
            snapshot = ctx.snapshot()
            gates = package_gates(ctx, state, pkg, mode, snapshot)
            if gates:
                raise AidfError("package gates not satisfied", unmet=gates)
            state["acceptance"].update(ref=ref, manual_checks=manual_checks or [], at=now_iso(precise=True), snapshot=snapshot)
            record(state, "accept", None, ref=ref, snapshot=snapshot)
            output["snapshot_ref"] = snapshot
            state["next_action"] = "closeout"
        elif event == "reopen":
            apply_package_transition(state, "reopen", ("awaiting_acceptance",), "running", reason=reason)
            invalidate_package_completion(state)
            state["next_action"] = "reopen affected tasks with `aidf task <id> <task> reopen`"
        else:
            raise AidfError(f"unknown package event: {event}")
        if event in ("start", "resume", "reopen"):
            conflicts = detect_conflicts(ctx, execution_id)
            if conflicts and not allow_conflicts:
                raise AidfError("uncommitted changes of other unfinished packages are present; they cannot be "
                                "isolated in this working tree", conflicts=conflicts,
                                next_action="commit or otherwise resolve those changes, or use a separate Git worktree")
            acquire_writer(ctx, execution_id)
            if conflicts:
                output["conflicts_acknowledged"] = conflicts
        output["status"] = state["status"]
    if event in ("pause", "block"):
        release_writer(ctx, execution_id)
        touched = {f for t in load_state(pkg)["tasks"].values() for f in t["touched_files"]}
        dirty = sorted(touched.intersection(gitops.dirty_files(ctx.root)))
        if dirty:
            output["uncommitted_package_changes"] = dirty
            output["note"] = "changes stay in the working tree; nothing was stashed, discarded or committed"
    return output


def completion_issue(state: dict, snapshot: str) -> str | None:
    completed = state.get("completion_snapshot")
    if completed is None:
        return "package has no recorded completion snapshot; reopen and complete the affected task"
    if completed != snapshot:
        return "working tree changed after technical completion; reopen the affected task and verify again"
    return None


def integration_review_issue(state: dict, snapshot: str) -> str | None:
    integration = state["integration"]
    if state["mode"] == "increment":
        last = integration["reviews"][-1] if integration["reviews"] else {}
        if (last.get("superseded") or last.get("verdict") not in ("APPROVED", "BLOCKED")
                or last.get("final") is not True or not last.get("reviewer_session")):
            return "final integration review has not been recorded"
        if last["verdict"] == "BLOCKED" and last.get("plan_revision") == state["plan_revision"]:
            from .findings import integration_proof_missing
            if not last.get("blocking"):
                return "the blocked review has no recorded findings"
            missing = integration_proof_missing(state)
            return f"blocking findings lack verified resolution: {', '.join(missing)}" if missing else None
        if (last.get("target") != snapshot or last.get("tree") != integration["tree"]
                or last.get("plan_revision") != state["plan_revision"]):
            return "approved review differs from the current integration candidate"
        return None
    if integration["review_required"]:
        last = integration["reviews"][-1] if integration["reviews"] else None
        if not last or last.get("superseded") or last.get("verdict") != "PASS":
            return "integration review has not passed"
        if last.get("target") != snapshot:
            return "working tree changed after the integration review"
    return None


def pending_sync_ids(state: dict) -> list[str]:
    return [item["id"] for item in state["pending_sync"] if item["status"] == "pending"]


def attempt_evidence_issues(ctx: Ctx, task: dict, route: dict, attempt: dict, commit: str, tree: str) -> list[str]:
    if attempt.get('lean') and 'repair_checks' not in attempt:
        # Broad task suites belong to the combined candidate even on a fix.
        # submit separately enforces each assigned finding's proof at this HEAD.
        return []
    checks = attempt.get("repair_checks", route.get("original_checks", route["checks"]))
    steps = [step for step in task_gate_steps(ctx.cfg, task) if step["name"] in checks]
    if not steps:
        return []
    if not commit or not tree:
        return ["attempt has no committed validation target"]
    return evidence_gate(task, task["validation_profile"], steps, tree, plan_revision=attempt["plan_revision"],
                         commit=commit, attempt_id=attempt["attempt_id"])


def integrated_attempt_issues(ctx: Ctx, state: dict, manifest: dict) -> dict[str, list[str]]:
    issues = {}
    for task_id, task in state["tasks"].items():
        if task["phase"] != "integrated":
            continue
        attempt = next(a for a in task["attempt_history"] if a["attempt_id"] == task["current_attempt"])
        unmet = attempt_evidence_issues(ctx, task, manifest["_resolved"][task_id], attempt,
                                        attempt["worker_commit"], task["current_snapshot"])
        if unmet:
            issues[task_id] = unmet
    return issues


def integration_evidence(ctx: Ctx, state: dict, manifest: dict) -> tuple[str | None, list[dict], list[dict]]:
    profile, steps = package_gate_steps(ctx.cfg, state, manifest)
    integration = state["integration"]
    head, tree = integration["commit"], integration["tree"]
    selected = []
    for step in steps:
        fingerprint = validation_step_sha(step)
        for entry in reversed(integration["evidence"]):
            if (entry.get("profile"), entry.get("step"), entry.get("step_sha256"), entry.get("plan_revision")) != (
                profile, step["name"], fingerprint, state["plan_revision"]
            ):
                continue
            previous = entry.get("commit")
            if previous == head and entry.get("snapshot") == tree:
                pass
            elif step.get("exact_commit"):
                continue
            elif entry.get("snapshot") == tree and gitops.commit_exists(ctx.root, previous):
                pass
            elif (paths := step.get("inputs")) and gitops.commit_exists(ctx.root, previous):
                if gitops.git(ctx.root, "diff", "--no-renames", "--name-only", "-z", previous, head, "--", *paths):
                    continue
            else:
                continue
            selected.append(entry)
            break
    return profile, steps, selected


def integration_validation_missing(ctx: Ctx, state: dict, manifest: dict) -> list[dict]:
    profile, steps, evidence = integration_evidence(ctx, state, manifest)
    # Keep stored provenance intact. Evaluate just the selected compatible result per step.
    tree = state["integration"]["tree"]
    eligible = [{**entry, "snapshot": tree, "commit": state["integration"]["commit"]} for entry in evidence]
    return missing_validation({"evidence": eligible}, profile, steps, tree, commit=state["integration"]["commit"])


def integration_evidence_issues(ctx: Ctx, state: dict, manifest: dict) -> list[str]:
    return [f"validation step '{step['name']}' has no passing evidence for the integration candidate "
            f"(latest: {step['latest']})" for step in integration_validation_missing(ctx, state, manifest)]


def package_gates(ctx: Ctx, state: dict, pkg: Path, mode: str, snapshot: str) -> list[str]:
    unmet = []
    terminal = "integrated" if mode == "increment" else "completed"
    unfinished = [tid for tid, t in state["tasks"].items() if t["phase"] != terminal]
    if unfinished:
        unmet.append(f"unfinished tasks: {', '.join(unfinished)}")
        return unmet
    try:
        manifest = load_prepared_plan(ctx, pkg, mode, state)
    except AidfError as exc:
        return exc.details.get("issues") or [exc.message]
    unmet.extend(issue for issue in (completion_issue(state, snapshot), integration_review_issue(state, snapshot))
                 if issue)
    if mode == "increment":
        checkout = integration_worktree(pkg)
        contracts = set()
        for route in manifest["_resolved"].values():
            contracts.update(route.get("pinned_context", []))
        try:
            verify_contracts(checkout, pkg, checkout / ctx.exec_root.relative_to(ctx.root), contracts,
                             manifest["_context_identities"])
        except AidfError as exc:
            unmet.append(f"{exc.message}: {exc.details}")
        for task_id, issues in integrated_attempt_issues(ctx, state, manifest).items():
            unmet.extend(f"task {task_id}: {issue}" for issue in issues)
    integration = state["integration"]
    profile, steps = package_gate_steps(ctx.cfg, state, manifest)
    if mode == "increment":
        unmet.extend(integration_evidence_issues(ctx, state, manifest))
    elif steps:
        unmet.extend(evidence_gate(integration, profile, steps, snapshot))
    return unmet


# --------------------------------------------------------------------------- sync

def sync_event(ctx: Ctx, execution_id: str, action: str, *, item: str | None, task: str | None,
               sync_id: str | None, ref: str | None, observed: dict | None = None) -> dict:
    from .progress import check

    pkg, _ = locate(ctx, execution_id)
    if action == "check":
        state = load_state(pkg)
        if state.get("lean") and state["lean"]["source_revision"] != _installation_revision(ctx):
            raise AidfError("restore the installation commit pinned by this Lean package before synchronization")
        row = next((s for s in state["pending_sync"] if s["id"] == sync_id and s.get("progress")), None)
        if row is None:
            raise AidfError(f"unknown progress sync item: {sync_id}")
        return {"ok": True, "action": check(state, row, observed), "item": row}
    with mutate(pkg) as state:
        if action in ("add", "done") and state["status"] == "completed":
            raise AidfError("cannot change synchronization for a completed package")
        if action == "add":
            if not item:
                raise AidfError("sync add requires --item")
            if task and task not in state["tasks"]:
                raise AidfError(f"unknown task: {task}")
            new = {"id": f"SYNC-{len(state['pending_sync']) + 1:03d}", "task": task, "item": item,
                   "status": "pending", "at": now_iso()}
            state["pending_sync"].append(new)
            record(state, "sync-add", task, sync=new["id"])
            result = new
        elif action == "done":
            matches = [s for s in state["pending_sync"] if s["id"] == sync_id]
            if not matches:
                raise AidfError(f"unknown sync item: {sync_id}")
            if not ref:
                raise AidfError("sync done requires --ref (provider record/revision confirming the update)")
            result = matches[0]
            if result.get("progress") and state["lean"]["source_revision"] != _installation_revision(ctx):
                raise AidfError("restore the installation commit pinned by this Lean package before synchronization")
            decision = check(state, result, observed) if result.get("progress") else "acknowledge"
            if decision == "write":
                raise AidfError("progress not yet confirmed remotely; write and read back before acknowledging")
            if decision == "acknowledge":
                result.update({"status": "done", "ref": ref, "done_at": now_iso()})
                record(state, "sync-done", result.get("task"), sync=sync_id)
        else:
            result = None
        pending = [s for s in state["pending_sync"] if s["status"] == "pending"]
    response = {"ok": True, "execution_id": execution_id, "item": result, "pending_count": len(pending)}
    if action == "list":
        response["pending"] = [{key: s[key] for key in ("id", "task", "item", "target", "progress") if key in s}
                               for s in pending]
    return response


# --------------------------------------------------------------------------- closeout / cleanup

def closeout(ctx: Ctx, execution_id: str, architecture: str, note: str | None, *,
             override_reason: str | None = None) -> dict:
    pkg, mode = locate(ctx, execution_id)
    if mode == "increment":
        with slot_guard(ctx), writer_guard(ctx), integration_guard(ctx, execution_id):
            return _close_increment(ctx, pkg, architecture, note, override_reason=override_reason)
    if override_reason is not None:
        raise AidfError("manual closeout is available only for increments")
    with writer_guard(ctx), validation_guard(ctx, execution_id):
        return _closeout(ctx, execution_id, architecture, note)


def _close_increment(ctx: Ctx, pkg: Path, architecture: str, note: str | None, *,
                     override_reason: str | None = None) -> dict:
    from . import metrics as metrics_mod

    if architecture not in ("updated", "unchanged"):
        raise AidfError("--architecture must be 'updated' or 'unchanged'")
    manual = override_reason is not None
    observed = load_state(pkg, for_manual_closeout=manual)
    execution_id = observed["execution_id"]
    integration = observed["integration"]
    if manual and not override_reason.strip():
        raise AidfError("manual closeout requires a nonempty reason")
    if observed["status"] == "completed" and (not manual or observed["closeout"]):
        raise AidfError("increment already closed out")
    if not manual and observed["status"] not in ("running", "awaiting_acceptance"):
        raise AidfError("closeout requires a running or awaiting-acceptance increment")
    if not manual:
        require_writer(ctx, execution_id)
    head = integration["commit"]
    unmet = []
    try:
        head = increment_head(ctx, pkg, observed)
    except AidfError as exc:
        if not manual:
            raise
        unmet.append(exc.message)
    checkpoint_verified = not unmet
    if observed["status"] == "completed":
        unmet.append("existing completed status has no closeout record")
    if head is None:
        unmet.append("no integration candidate has been checkpointed")
    unmet.extend(package_gates(ctx, observed, pkg, "increment", head))
    if manual and (integration["intent"] or {}).get("status") == "pending":
        unmet.append("integration intent is pending")
    acceptance = observed["acceptance"]
    if acceptance["required"]:
        if observed["status"] != "awaiting_acceptance" or not acceptance["ref"]:
            unmet.append("required acceptance has not been recorded (await-acceptance, then accept)")
        elif (acceptance["commit"] != head or acceptance["tree"] != integration["tree"]
              or acceptance["plan_revision"] != observed["plan_revision"]
              or not integration["reviews"] or acceptance["review_id"] != integration["reviews"][-1]["id"]):
            unmet.append("recorded acceptance differs from the current integration candidate")
    active = _count_slots(observed)
    lean = observed.get("lean")
    if active or (lean and (lean.get("worker") or {}).get("session_id")):
        unmet.append("worker and reviewer assignments must be reconciled before closeout")
    pending = pending_sync_ids(observed)
    if pending:
        unmet.append(f"documentation synchronization pending: {', '.join(pending)}")
    if unmet and not manual:
        raise AidfError("closeout gates not satisfied", unmet=unmet)
    if lean and not manual and not lean.get("accepted_at"):
        from .progress import transition
        with mutate(pkg) as state:
            require_state_revision(state, observed)
            at = state["lean"]["accepted_at"] = acceptance.get("at") or now_iso(precise=True)
            for task_id, task in state["tasks"].items():
                transition(state, task_id, "done", head, completed_at=at)
                task["completed_at"] = at
        observed = load_state(pkg)
        if pending := pending_sync_ids(observed):
            return {"ok": True, "execution_id": execution_id, "status": observed["status"],
                    "action": "sync", "pending_sync": pending}
    decision = ({"reason": override_reason.strip(), "previous_status": observed["status"],
                 "unmet": unmet, "checkpoint_verified": checkpoint_verified}
                if manual else None)
    retention_state = {**observed, "closeout": {"override": decision}} if manual else observed
    evidence_dir = safe_join(ctx.root, ctx.cfg["retention"]["evidence_dir"].rstrip("/"))
    metrics_dir = safe_join(ctx.root, ctx.cfg["retention"]["metrics_dir"].rstrip("/"))
    metrics = metrics_mod.collect(ctx, pkg, retention_state, closing=True)
    metrics["status"] = "completed"
    if manual:
        metrics["closeout_override"] = decision
    evidence_ref = retain_evidence(ctx, pkg, retention_state, evidence_dir, status="completed")
    metrics_path = metrics_dir / f"{execution_id}.json"
    atomic_write_json(metrics_path, metrics)
    if not manual:
        require_writer(ctx, execution_id)
        increment_head(ctx, pkg, observed)
    sessions = set()
    with mutate(pkg, for_manual_closeout=manual) as state:
        require_state_revision(state, observed)
        if not manual:
            for task in state["tasks"].values():
                sessions.update(a["session_id"] for a in task["attempt_history"] if a["session_id"])
            for entry in state["sessions"]["workstreams"].values():
                entry["status"] = "closed"
            for entry in state["sessions"]["other"]:
                if entry["role"] == "integration-reviewer":
                    sessions.add(entry["session_id"])
                    entry["status"] = "closed"
        previous = state["status"]
        state["status"] = "completed"
        state["closeout"] = {"at": now_iso(precise=True), "architecture": architecture, "note": note,
                             "metrics_collected_at": metrics["collected_at"],
                             "evidence_ref": evidence_ref, "metrics_ref": ctx.rel(metrics_path)}
        if manual:
            state["closeout"]["override"] = decision
        state["next_action"] = "preserve worktrees and evidence" if manual else "aidf cleanup <id>"
        record(state, "closeout-override" if manual else "closeout", None, previous, "completed",
               commit=head, tree=integration["tree"], **({"reason": decision["reason"]} if manual else {}))
    release_writer(ctx, execution_id)
    cleanup_result = None
    if not manual and ctx.cfg["retention"]["cleanup_after_closeout"]:
        try:
            cleanup_result = _cleanup(ctx, execution_id, abandon=False, confirm=None)
        except (AidfError, OSError) as exc:
            cleanup_result = {"status": "preserved", "reason": str(exc),
                              **(exc.details if isinstance(exc, AidfError) else {})}
    return {"ok": True, "execution_id": execution_id, "status": "completed", "commit": head,
            "evidence_ref": evidence_ref, "metrics_ref": ctx.rel(metrics_path),
            "close_sessions": sorted(sessions),
            **({"override": decision, "active_assignments": active,
                "next_action": "preserve worktrees and evidence"} if manual
               else {"cleanup": cleanup_result,
                     "next_action": ("none" if cleanup_result and cleanup_result["status"] == "removed"
                                     else f"aidf cleanup {execution_id}")})}


def _closeout(ctx: Ctx, execution_id: str, architecture: str, note: str | None) -> dict:
    from . import metrics as metrics_mod

    pkg, mode = locate(ctx, execution_id)
    if architecture not in ("updated", "unchanged"):
        raise AidfError("--architecture must be 'updated' or 'unchanged'")
    with mutate(pkg) as state:
        unmet = []
        if state["status"] == "completed":
            raise AidfError("package already closed out; run cleanup")
        snapshot = ctx.snapshot()
        if state["acceptance"]["required"]:
            if state["status"] != "awaiting_acceptance" or not state["acceptance"].get("ref"):
                unmet.append("required acceptance has not been recorded (await-acceptance, then accept)")
            elif state["acceptance"].get("snapshot") != snapshot:
                unmet.append("accepted snapshot differs from the working tree; reopen and obtain acceptance again")
        elif state["status"] not in ("running", "awaiting_acceptance"):
            unmet.append(f"package is '{state['status']}'")
        unmet.extend(package_gates(ctx, state, pkg, mode, snapshot))
        pending = pending_sync_ids(state)
        if pending:
            unmet.append(f"documentation synchronization pending: {', '.join(pending)}")
        if unmet:
            raise AidfError("closeout gates not satisfied", unmet=unmet)

        require_writer(ctx, execution_id)
        evidence_dir = safe_join(ctx.root, ctx.cfg["retention"]["evidence_dir"].rstrip("/"))
        metrics_dir = safe_join(ctx.root, ctx.cfg["retention"]["metrics_dir"].rstrip("/"))
        metrics = metrics_mod.collect(ctx, pkg, state, closing=True)
        metrics["status"] = "completed"
        if ctx.snapshot() != snapshot:
            raise AidfError("working tree changed during closeout; reopen the affected task and verify again")
        evidence_ref = retain_evidence(ctx, pkg, state, evidence_dir, status="completed")
        metrics_path = metrics_dir / f"{execution_id}.json"
        atomic_write_json(metrics_path, metrics)
        if not metrics_path.is_file() or not (ctx.root / evidence_ref).is_file():
            raise AidfError("evidence or metrics retention failed; package not marked completed")
        sessions = []
        for ws, info in state["sessions"]["workstreams"].items():
            if info.get("status") == "active":
                sessions.append(info.get("session_id"))
                info["status"] = "closed"
        for task in state["tasks"].values():
            for key in ("worker_session", "reviewer_session"):
                if task.get(key) and task[key] not in sessions:
                    sessions.append(task[key])
        for info in state["sessions"]["other"]:
            if info["role"] == "integration-reviewer" and info["status"] == "active":
                if info["session_id"] not in sessions:
                    sessions.append(info["session_id"])
                info["status"] = "closed"
        previous = state["status"]
        state["status"] = "completed"
        state["closeout"] = {"at": now_iso(precise=True), "architecture": architecture, "note": note,
                             "metrics_collected_at": metrics["collected_at"], "evidence_ref": evidence_ref, "metrics_ref": ctx.rel(metrics_path)}
        state["next_action"] = "aidf cleanup <id>"
        record(state, "closeout", None, previous, "completed")
    release_writer(ctx, execution_id)
    return {"ok": True, "execution_id": execution_id, "status": "completed",
            "evidence_ref": evidence_ref, "metrics_ref": ctx.rel(metrics_path),
            "close_sessions": [s for s in sessions if s], "next_action": f"aidf cleanup {execution_id}"}


def retain_evidence(ctx: Ctx, pkg: Path, state: dict, evidence_dir: Path, status: str) -> str:
    keep = ctx.cfg["retention"]["keep_logs"]
    execution_id = state["execution_id"]
    copied = []
    log_dir = evidence_dir / execution_id / "logs"
    all_evidence = [e for t in state["tasks"].values() for e in t["evidence"]] + state["integration"]["evidence"]
    proofs = [entry for proof in state["integration"].get("finding_proofs", {}).values()
              for entry in proof.values() if entry.get("log_ref")]
    for entry in all_evidence:
        log_ref = entry.get("log_ref")
        if not log_ref or keep == "none" or (keep == "failed" and entry.get("status") == "passed"):
            continue
        try:
            src = safe_join(pkg, log_ref, allow_missing=False)
        except AidfError:
            continue
        dest = safe_join(log_dir, log_ref.removeprefix("execution/logs/")) if state["mode"] == "increment" else log_dir / src.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        copied.append(ctx.rel(dest))
    override = (state.get("closeout") or {}).get("override")
    for entry in proofs:
        ref = entry["log_ref"]
        src = safe_join(pkg, ref)
        if override and not src.is_file():
            continue
        dest = safe_join(log_dir, ref.removeprefix("execution/logs/"))
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        copied.append(ctx.rel(dest))
    artifacts = []
    if state["mode"] == "increment":
        results = [a["result_ref"] for t in state["tasks"].values() for a in t["attempt_history"] if a["result_ref"]]
        reviews = (r["ref"] for r in state["integration"]["reviews"] if r.get("ref"))
        attachments = []
        for result in results:
            sidecars = safe_join(pkg, str(Path(result).with_suffix("")) + "-logs")
            for directory, _, filenames in os.walk(sidecars, followlinks=False):
                attachments.extend(str(path.relative_to(pkg)) for name in sorted(filenames)
                                   if (path := Path(directory) / name).is_file() and not path.is_symlink())
        amendments = [item["ref"] for item in state["integration"].get("repair_amendments", {}).values()]
        for ref in dict.fromkeys([*results, *reviews, *attachments, *amendments]):
            if ref and (src := safe_join(pkg, ref)).is_file():
                dest = safe_join(evidence_dir / execution_id, ref)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
                artifacts.append(ctx.rel(dest))
    summary = {
        "execution_id": execution_id,
        "mode": state["mode"],
        "status": status,
        "framework_version": state["framework_version"],
        "plan_revision": state["plan_revision"],
        "base_commit": state["base_commit"],
        "approval": state["approval"],
        "completion_snapshot": state.get("completion_snapshot"),
        "acceptance": state["acceptance"],
        "retained_at": now_iso(),
        "sync": state["pending_sync"],
        "integration": state["integration"] if state["mode"] == "increment" else {
            "reviews": state["integration"]["reviews"], "evidence": state["integration"]["evidence"]},
        "tasks": {
            task_id: {
                "phase": t["phase"], "worker": t["worker"], "reviewer": t["reviewer"],
                "final_snapshot": t["current_snapshot"],
                "reviews": [{k: r.get(k) for k in ("id", "type", "verdict", "target", "reviewer_session")}
                            for r in t["reviews"]],
                "evidence": [{k: e.get(k) for k in ("step", "profile", "step_sha256", "status", "exit_code",
                                                    "snapshot", "tests_total", "tests_failed", "at")} for e in t["evidence"]],
                "attempts": t["attempts"],
            } for task_id, t in state["tasks"].items()
        },
        "retained_logs": copied,
        "retained_artifacts": artifacts,
    }
    if state["mode"] == "increment":
        if override:
            summary["closeout_override"] = override
        cancelled = [event for event in state["history"] if event["event"] == "integration-intent-cancelled"]
        if cancelled:
            summary["cancelled_merge_intents"] = cancelled
        if lean := state.get("lean"):
            summary.update(execution_strategy="lean", lean_version=lean["version"])
        for task_id, task in state["tasks"].items():
            if lean:
                summary["tasks"][task_id]["progress"] = task["progress"]
            summary["tasks"][task_id].update(attempt_history=task["attempt_history"], evidence=task["evidence"],
                                              integration_commit=task["integration_commit"],
                                              integration_tree=task["integration_tree"])
    path = evidence_dir / f"{execution_id}.json"
    atomic_write_json(path, summary)
    return ctx.rel(path)


def cleanup(ctx: Ctx, execution_id: str, *, abandon: bool, confirm: str | None, dry_run: bool = False) -> dict:
    if abandon and dry_run:
        raise AidfError("use --dry-run for completed packages")
    try:
        _, mode = locate(ctx, execution_id)
    except AidfError:
        mode = None
    with (slot_guard(ctx) if mode == "increment" else nullcontext()), writer_guard(ctx), (
        integration_guard(ctx, execution_id) if mode == "increment" else nullcontext()
    ):
        return _cleanup(ctx, execution_id, abandon=abandon, confirm=confirm, dry_run=dry_run)


def _generated_directories(ctx: Ctx, worktree: Path, ignored: list[str]) -> tuple[list[Path], list[str]]:
    if not ignored:
        return [], []
    tracked = [Path(name) for name in gitops.git(worktree, "ls-files", "-z").split("\0") if name]
    npm_roots = {file.parent for file in tracked if file.name == "package.json"}
    dotnet_roots = {file.parent for file in tracked if file.suffix in (".csproj", ".fsproj", ".vbproj", ".sln", ".slnx")}
    configured = set(ctx.cfg["retention"]["generated_worktree_paths"])
    disposable, protected = [], []
    for path in ignored:
        if not path.endswith("/"):
            protected.append(path)
            continue
        rel = Path(path.rstrip("/"))
        known = (str(rel) in configured
                 or rel.name in ("node_modules", "dist", "TestResults") and npm_roots.intersection(rel.parents)
                 or rel.name in ("bin", "obj", "TestResults") and rel.parent in dotnet_roots)
        candidate = worktree / rel
        if known and not candidate.is_symlink() and candidate.is_dir():
            disposable.append(safe_join(worktree, str(rel)))
        else:
            protected.append(path)
    return disposable, protected


def _discard_generated(directory: Path) -> None:
    # Preserve a nested repository or mount even if it is inside a disposable directory.
    if directory.is_symlink() or not directory.is_dir():
        raise AidfError("generated directory changed since cleanup inspection", path=str(directory))
    for root, dirs, files in os.walk(directory, followlinks=False):
        if ".git" in dirs or ".git" in files or Path(root).is_mount():
            raise AidfError("generated directory contains a Git checkout or mount", path=str(directory))
    shutil.rmtree(directory)


def _cleanup_worktrees(ctx: Ctx, pkg: Path, state: dict) -> list[dict]:
    if _count_slots(state):
        raise AidfError("refusing cleanup: reconcile active and unconfirmed sessions first")
    integration = state["integration"]
    intent = integration["intent"]
    if intent and intent["status"] == "pending":
        raise AidfError("refusing cleanup: reconcile the pending integration first")
    worktrees = pkg / "execution/worktrees"
    expected = {worktrees / f"{task_id}-{a['attempt_id']}": a["branch"]
                for task_id, task in state["tasks"].items() for a in task["attempt_history"] if not state.get("lean")}
    if worker := (state.get("lean") or {}).get("worker"):
        if worker["session_id"]:
            raise AidfError("refusing cleanup: confirm the Lean session stopped and close it first")
        if integration.get("checkout_owner") != "project":
            expected[integration_worktree(pkg)] = worker["branch"]
    if integration["branch"] and integration.get("checkout_owner") != "project":
        expected[worktrees / "integration"] = integration["branch"]
    if worktrees.is_symlink() or worktrees.resolve() != worktrees:
        raise AidfError("refusing cleanup: the worktree container is symlinked")
    unknown = sorted(str(path) for path in worktrees.iterdir() if path not in expected) if worktrees.exists() else []
    if unknown:
        raise AidfError("refusing cleanup: unrelated paths exist in the worktree container", paths=unknown)
    registered = gitops.git(ctx.root, "worktree", "list", "--porcelain", "-z")
    registrations = {}
    for entry in registered.split("\0\0"):
        fields = dict(part.split(" ", 1) if " " in part else (part, "") for part in entry.split("\0") if part)
        if "worktree" in fields and (path := Path(fields["worktree"])).is_relative_to(pkg):
            registrations[path] = fields
    if unowned := sorted(str(path) for path in registrations.keys() - expected.keys()):
        raise AidfError("refusing cleanup: unrecognized registered worktree beneath this package", paths=unowned)
    plan = []
    for path, branch in expected.items():
        registration = registrations.get(path, {})
        if not registration and not path.exists() and not path.is_symlink():
            continue
        if (registration.get("branch") != f"refs/heads/{branch}" or path.is_symlink()
                or not path.is_dir() or gitops.repo_toplevel(path) != path
                or _git_common_dir(path) != _git_common_dir(ctx.root)):
            raise AidfError("refusing cleanup: worktree identity differs", worktree=str(path))
        entries = gitops.git(path, "status", "--porcelain=v1", "--no-renames", "-z",
                             "--untracked-files=all", "--ignored=matching").split("\0")
        changes = [entry[3:] for entry in entries if entry and not entry.startswith("!! ")]
        if "locked" in registration:
            changes.append("Git worktree is locked")
        if not changes:
            try:
                gitops._require_clean(path)
            except AidfError as exc:
                changes.append(exc.message)
        if changes:
            plan.append({"path": path, "generated": [], "protected": changes})
        else:
            generated, protected = _generated_directories(ctx, path, [e[3:] for e in entries if e.startswith("!! ")])
            plan.append({"path": path, "generated": generated, "protected": protected})
    return plan


def _cleanup(ctx: Ctx, execution_id: str, *, abandon: bool, confirm: str | None, dry_run: bool = False) -> dict:
    ensure_id(execution_id)
    try:
        pkg, mode = locate(ctx, execution_id)
    except AidfError:
        if _retained(ctx, execution_id):
            return {"ok": True, "execution_id": execution_id, "status": "already_removed"}
        raise
    # Containment: the package must be a real directory directly under its mode directory.
    expected_parent = ctx.exec_root / ("increments" if mode == "increment" else "standalone")
    if pkg.is_symlink() or pkg.parent.resolve() != expected_parent.resolve() or expected_parent.is_symlink() \
            or ctx.exec_root.is_symlink():
        raise AidfError("refusing cleanup: package path is not a direct, non-symlinked child of the workspace")
    try:
        pkg.resolve().relative_to(ctx.root.resolve())
    except ValueError as exc:
        raise AidfError("refusing cleanup: package is outside the project") from exc
    state = None
    if state_path(pkg).is_file():
        state = load_state(pkg)
    status = state["status"] if state else "draft"
    if state and state.get("lean") and (abandon or (state.get("closeout") or {}).get("override")):
        raise AidfError("Lean cleanup requires normal acceptance and closeout; preserve this package and its checkout")
    worktrees = []
    if not abandon:
        if status != "completed" or not state.get("closeout"):
            raise AidfError(f"refusing cleanup: package is '{status}'; only closed-out completed packages "
                            "are removed (use --abandon with --confirm for abandoned work)")
        for key in ("evidence_ref", "metrics_ref"):
            if not (ctx.root / state["closeout"][key]).is_file():
                raise AidfError(f"refusing cleanup: retained {key} is missing")
    else:
        touched = sorted({f for t in (state or {"tasks": {}})["tasks"].values() for f in t["touched_files"]})
        dirty = sorted(set(touched).intersection(gitops.dirty_files(ctx.root)))
        report = {"execution_id": execution_id, "status": status, "uncommitted_package_changes": dirty,
                  "logs": sorted(p.name for p in (pkg / "execution" / "logs").glob("*")) if (pkg / "execution" / "logs").is_dir() else []}
        if status == "completed":
            raise AidfError("package is completed; use normal cleanup")
        if confirm != execution_id:
            raise AidfError("abandoning an unfinished package requires --confirm <execution-id>", report=report)
        if mode == "increment" and state:
            worktrees = _cleanup_worktrees(ctx, pkg, state)
        if state:
            evidence_dir = safe_join(ctx.root, ctx.cfg["retention"]["evidence_dir"].rstrip("/"))
            retain_evidence(ctx, pkg, state, evidence_dir, status="abandoned")
            from . import metrics as metrics_mod
            metrics = metrics_mod.collect(ctx, pkg, state)
            metrics["status"] = "abandoned"
            atomic_write_json(safe_join(ctx.root, ctx.cfg["retention"]["metrics_dir"].rstrip("/"))
                              / f"{execution_id}.json", metrics)
    if not abandon and mode == "increment" and state:
        worktrees = _cleanup_worktrees(ctx, pkg, state)
    removable = sum(not tree["protected"] for tree in worktrees)
    protected = [{"worktree": item["path"].name, "paths": item["protected"][:10],
                  "path_count": len(item["protected"])} for item in worktrees if item["protected"]]
    if dry_run:
        return {"ok": True, "execution_id": execution_id, "status": "preview",
                "removable_worktrees": removable, "protected_worktrees": protected,
                "disposable_directories": sum(len(tree["generated"]) for tree in worktrees)}
    if protected and abandon:
        raise AidfError("refusing cleanup: worktree contains local changes or files", protected_worktrees=protected)
    removed = generated = 0
    for tree in worktrees:
        for directory in tree["generated"]:
            try:
                _discard_generated(directory)
            except (AidfError, OSError) as exc:
                protected.append({"worktree": tree["path"].name, "paths": [str(exc)], "path_count": 1})
                break
            generated += 1
        else:
            if not tree["protected"]:
                try:
                    gitops.git(ctx.root, "worktree", "remove", "--", str(tree["path"]))
                except AidfError as exc:
                    protected.append({"worktree": tree["path"].name, "paths": [exc.message], "path_count": 1})
                else:
                    removed += 1
    if protected:
        if not (removed or generated):
            raise AidfError("refusing cleanup: worktree contains local changes or files", protected_worktrees=protected)
        return {"ok": True, "execution_id": execution_id, "status": "partial",
                "removed_worktrees": removed, "removed_generated_directories": generated,
                "protected_worktrees": protected}
    shutil.rmtree(pkg)
    release_writer(ctx, execution_id)
    return {"ok": True, "execution_id": execution_id, "removed": ctx.rel(pkg),
            "status": "abandoned" if abandon else "removed",
            "removed_worktrees": removed, "removed_generated_directories": generated}


def status_summary(ctx: Ctx, execution_id: str | None) -> dict:
    if not execution_id:
        holder = read_writer(ctx)
        return {"ok": True, "writer": holder.get("execution_id") if holder else None,
                "packages": [{k: v for k, v in p.items() if k != "touched_files"} for p in list_packages(ctx)]}
    try:
        pkg, mode = locate(ctx, execution_id)
    except AidfError as exc:
        if exc.message != f"execution package not found: {execution_id}":
            raise
        evidence = safe_join(ctx.root, f"{ctx.cfg['retention']['evidence_dir'].rstrip('/')}/{execution_id}.json")
        if not evidence.is_file():
            raise
        retained = load_json_file(evidence)
        if retained.get("execution_id") != execution_id:
            raise
        return {"ok": True, "execution_id": execution_id, "mode": retained["mode"],
                "status": retained["status"], "plan_revision": retained["plan_revision"],
                "evidence_ref": ctx.rel(evidence),
                **({"closeout_override": retained["closeout_override"]} if retained.get("closeout_override") else {})}
    state = load_state(pkg)
    return {
        "ok": True, "execution_id": execution_id, "mode": mode, "status": state["status"],
        "plan_revision": state["plan_revision"], "next_action": state["next_action"],
        "blocker": state["blocker"],
        **({"execution_strategy": "lean", "lean_version": state["lean"]["version"]} if state.get("lean") else {}),
        "tasks": {tid: {"phase": t["phase"], "fix": f"{t['attempts']['fix']}/{t['attempts']['max_fix']}",
                        **({"progress": t["progress"]} if state.get("lean") else {}),
                        **({"blocker": t["blocker"]} if t["blocker"] else {})}
                  for tid, t in ((tid, state["tasks"][tid]) for tid in state["task_order"])},
        "pending_sync": [s["id"] for s in state["pending_sync"] if s["status"] == "pending"],
        **({"closeout_override": state["closeout"]["override"]}
           if (state["closeout"] or {}).get("override") else {}),
    }

