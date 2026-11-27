"""Execution manifest: parsing, validation and task resolution.

Increment packages keep the manifest in `manifest.yaml`. A standalone package
keeps the equivalent (single-task) execution metadata in the YAML front matter
of `task.md`; both are normalized into the same structure.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import framework_version
from .common import (
    REASONING_LEVELS, TASK_ID_RE, AidfError, as_list, ensure_id, is_safe_relative,
    load_yaml_file, safe_join, split_front_matter,
)
from .config import REVIEW_POLICIES, agent_role, is_reviewer, is_worker, model_profile

MANIFEST_SCHEMA_VERSION = 1
PROJECT_PREFIX = "project:"
PLACEHOLDER_MARKERS = ("<", "TODO", "TBD")


def _major(version: str) -> str:
    return str(version).split(".")[0]


def load_raw(pkg: Path, mode: str) -> dict:
    if mode == "increment":
        data = load_yaml_file(pkg / "manifest.yaml")
        if not isinstance(data, dict):
            raise AidfError("manifest.yaml must be a mapping")
        return data
    task_file = pkg / "task.md"
    if not task_file.is_file():
        raise AidfError(f"standalone task specification missing: {task_file.name}")
    front, _ = split_front_matter(task_file.read_text(encoding="utf-8"))
    return front


def standalone_to_manifest(front: dict) -> dict:
    """Map standalone front matter onto the manifest structure (single task)."""
    execution_id = front.get("execution_id")
    task = {
        "id": execution_id,
        "specification": "task.md",
        "workstream": "main",
        "depends_on": [],
        "required_context": as_list(front.get("required_context")),
        "optional_context": as_list(front.get("optional_context")),
    }
    for key in ("worker", "reasoning", "reviewer", "reviewer_reasoning", "review_policy",
                "validation_profile", "max_fix_attempts", "scope", "title"):
        if key in front:
            task[key] = front[key]
    return {
        "schema_version": front.get("schema_version"),
        "framework_version": front.get("framework_version"),
        "mode": "standalone",
        "execution_id": execution_id,
        "source": {
            "provider": front.get("provider", "local"),
            "plan_revision": str(front.get("plan_revision", "1")),
            "approval_ref": front.get("approval_ref"),
            "source_ref": front.get("source_ref"),
        },
        "repository": {"base_commit": front.get("base_commit")},
        "defaults": {},
        "workstreams": {"main": {"worker": front.get("worker"), "reasoning": front.get("reasoning")}},
        "tasks": [task],
    }


def _is_placeholder(value: Any) -> bool:
    text = str(value or "").strip()
    return not text or any(marker in text for marker in PLACEHOLDER_MARKERS)


def resolve_ref(root: Path, pkg: Path, ref: str, exec_dir: Path) -> Path:
    """Resolve a context/specification reference.

    Plain references are relative to the package. `project:<path>` references
    point at explicitly allowed project sources and may not reach into `.git`
    or the execution workspace (other packages).
    """
    if not isinstance(ref, str):
        raise AidfError(f"invalid reference: {ref!r}")
    if ref.startswith(PROJECT_PREFIX):
        rel = ref[len(PROJECT_PREFIX):]
        path = safe_join(root, rel)
        top = rel.split("/")[0]
        if top == ".git":
            raise AidfError(f"reference into .git is not allowed: {ref}")
        try:
            path.resolve().relative_to(exec_dir.resolve())
            raise AidfError(f"project reference into the execution workspace is not allowed: {ref}")
        except ValueError:
            pass
        return path
    return safe_join(pkg, ref)


def validate_manifest(root: Path, cfg: dict, pkg: Path, mode: str, *, check_git: bool = True, draft: bool = False) -> tuple[dict, list[str], list[str]]:
    """Validate the package manifest. Returns (normalized, errors, warnings)."""
    from . import gitops  # local import keeps module import cheap
    from .config import execution_dir

    errors: list[str] = []
    warnings: list[str] = []
    raw = load_raw(pkg, mode)
    manifest = raw if mode == "increment" else standalone_to_manifest(raw)
    exec_root = execution_dir(root, cfg)

    if manifest.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        errors.append(f"schema_version: unsupported value {manifest.get('schema_version')!r} "
                      f"(supported: {MANIFEST_SCHEMA_VERSION})")
    fw = manifest.get("framework_version")
    if not isinstance(fw, str) or not fw:
        errors.append("framework_version: required string")
    elif _major(fw) != _major(framework_version()):
        errors.append(f"framework_version: package was created for {fw}; installed framework is "
                      f"{framework_version()} (major versions differ)")
    if manifest.get("mode") != mode:
        errors.append(f"mode: expected '{mode}'")

    execution_id = manifest.get("execution_id")
    try:
        ensure_id(str(execution_id or ""))
    except AidfError as exc:
        errors.append(f"execution_id: {exc.message}")
    if mode == "increment" and execution_id != pkg.name:
        errors.append(f"execution_id: '{execution_id}' does not match package directory '{pkg.name}'")
    if mode == "standalone" and isinstance(execution_id, str) and not pkg.name.startswith(execution_id + "-") and pkg.name != execution_id:
        errors.append(f"execution_id: '{execution_id}' does not match package directory '{pkg.name}'")

    source = manifest.get("source") if isinstance(manifest.get("source"), dict) else {}
    if not isinstance(manifest.get("source"), dict):
        errors.append("source: required mapping")
    if source.get("provider") not in ("local", "external"):
        errors.append("source.provider: must be local or external")
    if source.get("plan_revision") in (None, ""):
        errors.append("source.plan_revision: required")
    approval_required = cfg["workflow"]["require_plan_approval"] if mode == "increment" \
        else cfg["workflow"]["standalone_requires_approval"]
    if approval_required and _is_placeholder(source.get("approval_ref")):
        (warnings if draft else errors).append("source.approval_ref: approval reference required by project policy")
    if mode == "increment" and _is_placeholder(source.get("increment_id")):
        errors.append("source.increment_id: required")

    base = (manifest.get("repository") or {}).get("base_commit") if isinstance(manifest.get("repository"), dict) else None
    if _is_placeholder(base):
        errors.append("repository.base_commit: required verified Git commit SHA")
    elif check_git:
        if not gitops.commit_exists(root, str(base)):
            errors.append(f"repository.base_commit: commit '{base}' not found in repository")
        elif not gitops.is_ancestor(root, str(base)):
            warnings.append(f"repository.base_commit: '{base}' is not an ancestor of HEAD")

    defaults = manifest.get("defaults") or {}
    if not isinstance(defaults, dict):
        errors.append("defaults: must be a mapping")
        defaults = {}
    workstreams = manifest.get("workstreams") or {}
    if not isinstance(workstreams, dict) or not workstreams:
        errors.append("workstreams: at least one workstream required")
        workstreams = {}
    profiles = cfg["validation"]["profiles"]

    def check_common(where: str, node: dict) -> None:
        if "worker" in node and node["worker"] is not None and not is_worker(cfg, node["worker"]):
            errors.append(f"{where}.worker: unknown worker agent '{node['worker']}'")
        if "reviewer" in node and node["reviewer"] is not None and not is_reviewer(cfg, node["reviewer"]):
            errors.append(f"{where}.reviewer: unknown reviewer agent '{node['reviewer']}'")
        for key in ("reasoning", "reviewer_reasoning"):
            if node.get(key) is not None and node[key] not in REASONING_LEVELS:
                errors.append(f"{where}.{key}: must be one of {', '.join(REASONING_LEVELS)}")
        if node.get("review_policy") is not None and node["review_policy"] not in REVIEW_POLICIES:
            errors.append(f"{where}.review_policy: must be one of {', '.join(REVIEW_POLICIES)}")
        if node.get("validation_profile") is not None and node["validation_profile"] not in profiles:
            errors.append(f"{where}.validation_profile: unknown validation profile '{node['validation_profile']}'")
        attempts = node.get("max_fix_attempts")
        if attempts is not None and (not isinstance(attempts, int) or isinstance(attempts, bool) or not 0 <= attempts <= 10):
            errors.append(f"{where}.max_fix_attempts: must be an integer between 0 and 10")

    check_common("defaults", defaults)
    if defaults.get("rereview") not in (None, "delta", "full"):
        errors.append("defaults.rereview: must be delta or full")
    for name, ws in workstreams.items():
        if not isinstance(ws, dict):
            errors.append(f"workstreams.{name}: must be a mapping")
            continue
        check_common(f"workstreams.{name}", ws)

    tasks = manifest.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        errors.append("tasks: at least one task required")
        tasks = []
    seen: set[str] = set()
    ids: list[str] = []
    for index, task in enumerate(tasks):
        where = f"tasks[{index}]"
        if not isinstance(task, dict):
            errors.append(f"{where}: must be a mapping")
            continue
        task_id = task.get("id")
        if not isinstance(task_id, str) or not (TASK_ID_RE.match(task_id) or (mode == "standalone" and task_id == execution_id)):
            errors.append(f"{where}.id: invalid task id {task_id!r}")
            continue
        where = f"tasks.{task_id}"
        if task_id in seen:
            errors.append(f"{where}: duplicate task id")
            continue
        seen.add(task_id)
        ids.append(task_id)
        if task.get("workstream") not in workstreams:
            errors.append(f"{where}.workstream: unknown workstream '{task.get('workstream')}'")
        check_common(where, task)
        spec = task.get("specification")
        if not isinstance(spec, str):
            errors.append(f"{where}.specification: required")
        else:
            try:
                path = resolve_ref(root, pkg, spec, exec_root)
                if spec.startswith(PROJECT_PREFIX):
                    errors.append(f"{where}.specification: must be inside the package")
                elif not path.is_file():
                    errors.append(f"{where}.specification: missing file '{spec}'")
            except AidfError as exc:
                errors.append(f"{where}.specification: {exc.message}")
        for key in ("required_context", "optional_context"):
            refs = task.get(key, [])
            if not isinstance(refs, list):
                errors.append(f"{where}.{key}: must be a list")
                continue
            for ref in refs:
                try:
                    path = resolve_ref(root, pkg, ref, exec_root)
                    if key == "required_context" and not path.is_file():
                        errors.append(f"{where}.{key}: missing file '{ref}'")
                    elif key == "optional_context" and not path.is_file():
                        warnings.append(f"{where}.{key}: missing optional file '{ref}'")
                except AidfError as exc:
                    errors.append(f"{where}.{key}: {exc.message}")
        deps = task.get("depends_on", [])
        if not isinstance(deps, list):
            errors.append(f"{where}.depends_on: must be a list")
        scope = task.get("scope")
        if scope is not None and (not isinstance(scope, list) or not all(isinstance(s, str) and is_safe_relative(s.rstrip("/*") or "x") for s in scope)):
            errors.append(f"{where}.scope: must be a list of safe relative path globs")

    for task in tasks:
        if not isinstance(task, dict) or task.get("id") not in seen:
            continue
        for dep in as_list(task.get("depends_on")):
            if dep not in seen:
                errors.append(f"tasks.{task['id']}.depends_on: unknown task '{dep}'")
            elif dep == task["id"]:
                errors.append(f"tasks.{task['id']}.depends_on: task depends on itself")
    cycle = find_cycle(tasks)
    if cycle:
        errors.append(f"tasks: dependency cycle {' -> '.join(cycle)}")

    integration = manifest.get("integration")
    if integration is not None:
        if not isinstance(integration, dict):
            errors.append("integration: must be a mapping")
        else:
            review = integration.get("review")
            if review is not None:
                if not isinstance(review, dict):
                    errors.append("integration.review: must be a mapping")
                else:
                    check_common("integration.review", review)
                    for ref in as_list(review.get("focus")):
                        try:
                            if not resolve_ref(root, pkg, ref, exec_root).is_file():
                                errors.append(f"integration.review.focus: missing file '{ref}'")
                        except AidfError as exc:
                            errors.append(f"integration.review.focus: {exc.message}")
            profile = integration.get("validation_profile")
            if profile is not None and profile not in profiles:
                errors.append(f"integration.validation_profile: unknown validation profile '{profile}'")

    resolved = {}
    if not errors:
        for task in tasks:
            resolved[task["id"]] = resolve_task(cfg, manifest, task)
        for task_id, rt in resolved.items():
            fixed = model_profile(cfg, rt["worker"])["plan_reasoning"]
            if fixed and rt["reasoning"] != fixed:
                errors.append(f"tasks.{task_id}: {rt['worker']} plans at {fixed}; remove the worker reasoning override")
            if rt["review_policy"] == "none" and cfg["workflow"]["require_independent_review"]:
                errors.append(f"tasks.{task_id}.review_policy: 'none' is not allowed while "
                              "workflow.require_independent_review is true")
            if rt["review_policy"] == "batch" and not rt.get("review_batch"):
                errors.append(f"tasks.{task_id}.review_batch: required when review_policy is batch")
            if rt["validation_profile"] is None and profiles:
                errors.append(f"tasks.{task_id}.validation_profile: no profile resolved")
        batches: dict[str, list[str]] = {}
        batch_for_task = {}
        for task_id, rt in resolved.items():
            if rt["review_policy"] == "batch" and rt.get("review_batch"):
                batch = rt["review_batch"]
                batches.setdefault(batch, []).append(task_id)
                batch_for_task[task_id] = batch
        for batch, members in batches.items():
            if len({resolved[tid]["reviewer"] for tid in members}) > 1:
                errors.append(f"review batch '{batch}': all tasks must use the same reviewer")
        if batches:
            # A dependency on a batch member implicitly waits for every member's submission.
            expanded = [{"id": tid, "depends_on": sorted({
                member for dep in rt["depends_on"]
                for member in batches.get(batch_for_task.get(dep), [dep])
            })} for tid, rt in resolved.items()]
            cycle = find_cycle(expanded)
            if cycle:
                errors.append(f"review batch dependency cycle {' -> '.join(cycle)}")
    manifest["_resolved"] = resolved
    manifest["_order"] = ids
    return manifest, errors, warnings


def find_cycle(tasks: list) -> list[str] | None:
    graph = {t["id"]: [d for d in as_list(t.get("depends_on"))] for t in tasks
             if isinstance(t, dict) and isinstance(t.get("id"), str)}
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(node: str) -> list[str] | None:
        state[node] = 1
        stack.append(node)
        for dep in graph.get(node, []):
            if dep not in graph:
                continue
            if state.get(dep) == 1:
                return stack[stack.index(dep):] + [dep]
            if state.get(dep) is None:
                found = visit(dep)
                if found:
                    return found
        stack.pop()
        state[node] = 2
        return None

    for node in graph:
        if state.get(node) is None:
            found = visit(node)
            if found:
                return found
    return None


def resolve_task(cfg: dict, manifest: dict, task: dict) -> dict:
    """Resolve the effective task configuration.

    Precedence: task > workstream > worker extension defaults (reviewer, reasoning,
    validation_profile) > manifest defaults > project configuration.
    """
    defaults = manifest.get("defaults") or {}
    ws = (manifest.get("workstreams") or {}).get(task.get("workstream")) or {}
    workflow = cfg["workflow"]
    models = cfg["models"]

    def pick(key: str, fallback: Any = None, ext: dict | None = None) -> Any:
        layers = (task, ws, ext or {}, defaults)
        for layer in layers:
            if layer.get(key) is not None:
                return layer[key]
        return fallback

    worker = pick("worker", models["default_worker"])
    ext = (cfg["agents"]["extensions"] or {}).get(worker) or {}
    reviewer = pick("reviewer", "reviewer", ext)
    review_policy = pick("review_policy", workflow["default_review_policy"])
    reviewer_reasoning = pick("reviewer_reasoning",
                              "high" if review_policy == "strict" else models["default_reviewer_reasoning"])
    profile = pick("validation_profile", cfg["validation"]["default_profile"], ext)
    return {
        "id": task["id"],
        "title": task.get("title"),
        "specification": task["specification"],
        "workstream": task.get("workstream"),
        "depends_on": as_list(task.get("depends_on")),
        "worker": worker,
        "worker_role": agent_role(cfg, worker),
        "worker_skill": ext.get("skill"),
        "reasoning": pick("reasoning", model_profile(cfg, worker)["plan_reasoning"] or models["default_reasoning"], ext),
        "reviewer": reviewer,
        "reviewer_reasoning": reviewer_reasoning,
        "review_policy": review_policy,
        "review_batch": task.get("review_batch"),
        "validation_profile": profile,
        "max_fix_attempts": pick("max_fix_attempts", workflow["max_fix_attempts"]),
        "rereview": defaults.get("rereview") or workflow["rereview"],
        "reuse_worker": bool(defaults.get("reuse_worker", workflow["reuse_worker_sessions"])),
        "reuse_reviewer": bool(defaults.get("reuse_reviewer", workflow["reuse_reviewer_sessions"])),
        "required_context": as_list(task.get("required_context")),
        "optional_context": as_list(task.get("optional_context")),
        "scope": as_list(task.get("scope")),
        "source_ref": task.get("source_ref"),
    }
