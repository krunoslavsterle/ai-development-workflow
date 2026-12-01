"""Execution manifest: parsing, validation and task resolution.

Increment packages keep the manifest in `manifest.yaml`. A standalone package
keeps the equivalent (single-task) execution metadata in the YAML front matter
of `task.md`; both are normalized into the same structure.
"""

from __future__ import annotations

import re
from itertools import combinations
from pathlib import Path
from typing import Any

from . import framework_version, gitops
from .common import (
    REASONING_LEVELS, TASK_ID_RE, AidfError, as_list, ensure_id, is_safe_relative,
    load_yaml_file, safe_join, sha256_file, split_front_matter,
)
from .config import REVIEW_POLICIES, agent_role, is_reviewer, is_worker, model_profile

MANIFEST_SCHEMA_VERSION = 2
COMMIT_SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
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
        "required_context": front.get("required_context", []),
        "optional_context": front.get("optional_context", []),
    }
    for key in ("worker", "reasoning", "reviewer", "reviewer_reasoning", "review_policy",
                "validation_profile", "max_fix_attempts", "scope", "read_only", "pinned_context", "skills", "checks", "title"):
        if key in front:
            task[key] = front[key]
    return {
        "schema_version": front.get("schema_version"),
        "framework_version": front.get("framework_version"),
        "mode": "standalone",
        "execution_id": execution_id,
        "source": {
            "provider": front.get("provider", "local"),
            "plan_revision": front.get("plan_revision", "1"),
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


def _canonical_path(path: str) -> bool:
    return (
        is_safe_relative(path)
        and all(part not in ("", ".", "..", ".git") for part in path.split("/"))
        and not any(ord(char) < 32 or ord(char) == 127 for char in path)
    )


def _project_ref_path(root: Path, exec_dir: Path, ref: str) -> str:
    rel = ref[len(PROJECT_PREFIX):]
    if not _canonical_path(rel):
        raise AidfError(f"unsafe project reference: {ref!r}")
    exec_rel = exec_dir.relative_to(root).as_posix()
    if rel == exec_rel or rel.startswith(exec_rel + "/"):
        raise AidfError(f"project reference into the execution workspace is not allowed: {ref}")
    return rel


def resolve_ref(root: Path, pkg: Path, ref: str, exec_dir: Path) -> Path:
    """Resolve a package file or an explicit project file in the supplied checkout."""
    if not isinstance(ref, str):
        raise AidfError(f"invalid reference: {ref!r}")
    if ref.startswith(PROJECT_PREFIX):
        return safe_join(root, _project_ref_path(root, exec_dir, ref))
    return safe_join(pkg, ref)


def editable_project_context(ref: str) -> bool:
    return ref.startswith(PROJECT_PREFIX) and not ref.startswith(PROJECT_PREFIX + ".agents/skills/")


def current_context_path(root: Path, pkg: Path, ref: str, exec_dir: Path) -> Path | None:
    """Return a safe current entrypoint, or omit editable source that moved."""
    if not editable_project_context(ref):
        return resolve_ref(root, pkg, ref, exec_dir)
    try:
        path = resolve_ref(root, pkg, ref, exec_dir)
    except AidfError:
        return None  # Do not follow a replacement symlink.
    return path if path.is_file() else None


def verify_contracts(root: Path, pkg: Path, exec_dir: Path, refs, identities: dict) -> None:
    for ref in refs:
        path = resolve_ref(root, pkg, ref, exec_dir)
        if not path.is_file():
            raise AidfError("required contract missing in checkout", reference=ref)
        actual = ("git-blob:" + gitops.git(root, "hash-object", "--no-filters", "--", str(path)).strip()
                  if ref.startswith(PROJECT_PREFIX) else "sha256:" + sha256_file(path))
        if actual != identities.get(ref):
            raise AidfError("required contract differs from approved content", reference=ref)


def _reference_identity(root: Path, pkg: Path, exec_dir: Path, base: str, ref: str) -> str | None:
    if not isinstance(ref, str):
        raise AidfError(f"invalid reference: {ref!r}")
    if ref.startswith(PROJECT_PREFIX):
        rel = _project_ref_path(root, exec_dir, ref)
        if not isinstance(base, str) or not COMMIT_SHA.fullmatch(base):
            return None
        entry = gitops.git(root, "ls-tree", "-z", base, "--", f":(literal){rel}", check=False)
        if entry:
            metadata, _ = entry.split("\t", 1)
            mode, kind, oid = metadata.split()
            if kind == "blob" and mode in ("100644", "100755"):
                return f"git-blob:{oid}"
        return None
    path = resolve_ref(root, pkg, ref, exec_dir)
    return f"sha256:{sha256_file(path)}" if path.is_file() else None


def valid_scope_path(scope: Any) -> bool:
    """Accept exact repository paths and directory prefixes ending in a slash."""
    return (isinstance(scope, str) and _canonical_path(scope.removesuffix("/"))
            and not any(char in scope for char in "*?[]"))


def owns_path(scope: str, path: str) -> bool:
    """Match a repository-relative path against a file or directory prefix."""
    return path == scope or (scope.endswith("/") and path.startswith(scope))


def _scope_overlaps(left: str, right: str) -> bool:
    return owns_path(left, right) or owns_path(right, left) or left.rstrip("/") == right.rstrip("/")


def _scope_collisions(tasks: dict[str, dict]) -> list[str]:
    ancestors: dict[str, set[str]] = {}

    def collect(task_id: str) -> set[str]:
        if task_id not in ancestors:
            deps = tasks[task_id]["depends_on"]
            ancestors[task_id] = set(deps).union(*(collect(dep) for dep in deps))
        return ancestors[task_id]

    for task_id in tasks:
        collect(task_id)

    errors = []
    for left, right in combinations(tasks, 2):
        if left in ancestors[right] or right in ancestors[left]:
            continue
        for a in tasks[left]["scope"]:
            for b in tasks[right]["scope"]:
                if _scope_overlaps(a, b):
                    errors.append(f"scope overlap between independent tasks {left} and {right}: {a!r} and {b!r}")
    return errors


def validate_manifest(root: Path, cfg: dict, pkg: Path, mode: str, *, check_git: bool = True, draft: bool = False) -> tuple[dict, list[str], list[str]]:
    """Validate the package manifest. Returns (normalized, errors, warnings)."""
    from .config import execution_dir

    errors: list[str] = []
    warnings: list[str] = []
    raw = load_raw(pkg, mode)
    manifest = raw if mode == "increment" else standalone_to_manifest(raw)
    exec_root = execution_dir(root, cfg)
    workspace_scope = exec_root.relative_to(root).as_posix() + "/"

    schema = manifest.get("schema_version")
    if type(schema) is not int or schema != MANIFEST_SCHEMA_VERSION:
        errors.append(f"schema_version: unsupported value {manifest.get('schema_version')!r} "
                      f"(supported: {MANIFEST_SCHEMA_VERSION})")
    fw = manifest.get("framework_version")
    if (type(schema) is int and schema == 1) or (isinstance(fw, str) and _major(fw) == "1"):
        errors.append("v1 package: reopen it with its compatible v1 framework pin "
                      f"(package version: {fw or 'unknown'}; v2 baseline: v1.3.0)")
    if not isinstance(fw, str) or not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?", fw):
        errors.append("framework_version: required version in MAJOR.MINOR.PATCH form")
    elif _major(fw) != _major(framework_version()):
        errors.append(f"framework_version: package was created for {fw}; installed framework is "
                      f"{framework_version()} (major versions differ)")
    if manifest.get("mode") != mode:
        errors.append(f"mode: expected '{mode}'")

    strategy = manifest.get("execution_strategy", "task")
    if strategy not in ("task", "lean"):
        errors.append("execution_strategy: expected task or lean")
    lean = strategy == "lean"
    if lean and mode != "increment":
        errors.append("execution_strategy: lean is only supported for increments")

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
    if lean and source.get("provider") == "external":
        from .progress import progress_preflight
        errors.extend(progress_preflight(manifest))
    revision = source.get("plan_revision")
    if type(revision) not in (str, int) or not str(revision).strip():
        errors.append("source.plan_revision: required")
    approval_required = cfg["workflow"]["require_plan_approval"] if mode == "increment" \
        else cfg["workflow"]["standalone_requires_approval"]
    if approval_required and (not isinstance(source.get("approval_ref"), str) or _is_placeholder(source["approval_ref"])):
        (warnings if draft else errors).append("source.approval_ref: approval reference required by project policy")
    if mode == "increment" and (not isinstance(source.get("increment_id"), str) or _is_placeholder(source["increment_id"])):
        errors.append("source.increment_id: required")

    base = (manifest.get("repository") or {}).get("base_commit") if isinstance(manifest.get("repository"), dict) else None
    if not isinstance(base, str) or not COMMIT_SHA.fullmatch(base):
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
    identities: dict[str, str | None] = {}

    def check_ref(where: str, ref: Any, *, required: bool = True) -> None:
        try:
            if not isinstance(ref, str):
                raise AidfError(f"invalid reference: {ref!r}")
            if ref not in identities:
                identities[ref] = _reference_identity(root, pkg, exec_root, base, ref)
            if identities[ref] is None:
                suffix = " at repository.base_commit" if ref.startswith(PROJECT_PREFIX) else ""
                destination = errors if required else warnings
                destination.append(f"{where}: missing {'file' if required else 'optional file'} '{ref}'{suffix}")
        except (AidfError, OSError) as exc:
            errors.append(f"{where}: {exc}")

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
        if node.get("validation_profile") is not None and (not isinstance(node["validation_profile"], str) or node["validation_profile"] not in profiles):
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
        if not isinstance(task.get("workstream"), str) or task["workstream"] not in workstreams:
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
                check_ref(f"{where}.{key}", ref, required=key == "required_context")
        pinned = task.get("pinned_context", [])
        if not isinstance(pinned, list) or not all(isinstance(ref, str) and ref in as_list(task.get("required_context")) for ref in pinned):
            errors.append(f"{where}.pinned_context: must list references from required_context")
        deps = task.get("depends_on", [])
        valid_deps = isinstance(deps, list) and all(isinstance(dep, str) for dep in deps)
        if not valid_deps or len(deps) != len(set(deps)):
            errors.append(f"{where}.depends_on: must be a list of unique task IDs")
        if mode == "increment" and valid_deps:
            reasons = task.get("dependency_reasons", {})
            if (not isinstance(reasons, dict) or set(reasons) != set(deps)
                    or any(not isinstance(reason, str) or _is_placeholder(reason) for reason in reasons.values())):
                errors.append(f"{where}.dependency_reasons: provide a reason for each declared dependency")
        scope = task.get("scope", [])
        read_only = task.get("read_only", False)
        if type(read_only) is not bool:
            errors.append(f"{where}.read_only: must be a boolean")
        if not isinstance(scope, list) or not all(valid_scope_path(entry) for entry in scope):
            errors.append(f"{where}.scope: use safe repository paths or directory prefixes ending in '/'")
        elif any(_scope_overlaps(workspace_scope, entry) for entry in scope):
            errors.append(f"{where}.scope: cannot include the execution workspace")
        elif read_only and scope:
            errors.append(f"{where}.scope: omit write-path hints for a read-only task")
        skills = task.get("skills", [])
        if not isinstance(skills, list):
            errors.append(f"{where}.skills: must be a list")
        else:
            for skill in skills:
                if (not isinstance(skill, dict) or not isinstance(skill.get("path"), str)
                        or not re.fullmatch(r"\.agents/skills/[^/]+/SKILL\.md", skill["path"])
                        or not isinstance(skill.get("reason"), str) or _is_placeholder(skill["reason"])):
                    errors.append(f"{where}.skills: each skill requires .agents/skills/<name>/SKILL.md and a reason")
                    continue
                check_ref(f"{where}.skills", PROJECT_PREFIX + skill["path"])
        review_batch = task.get("review_batch")
        if review_batch is not None and (not isinstance(review_batch, str) or not review_batch.strip()):
            errors.append(f"{where}.review_batch: must be a nonempty string")
        checks = task.get("checks")
        if checks is not None and (not isinstance(checks, list)
                                   or not all(isinstance(name, str) and name for name in checks)
                                   or len(checks) != len(set(checks))):
            errors.append(f"{where}.checks: must be a list of unique validation step names")

    for task in tasks:
        if not isinstance(task, dict) or not isinstance(task.get("id"), str) or task["id"] not in seen:
            continue
        for dep in as_list(task.get("depends_on")):
            if not isinstance(dep, str):
                continue
            if dep not in seen:
                errors.append(f"tasks.{task['id']}.depends_on: unknown task '{dep}'")
            elif dep == task["id"]:
                errors.append(f"tasks.{task['id']}.depends_on: task depends on itself")
    cycle = find_cycle(tasks)
    if cycle:
        errors.append(f"tasks: dependency cycle {' -> '.join(cycle)}")

    integration = manifest.get("integration")
    if mode == "increment" and (not isinstance(integration, dict) or not integration.get("review")):
        errors.append("integration.review: v2 increments require a configured integration review")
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
                    if mode == "increment" and "early_gate" in review:
                        errors.append("integration.review.early_gate: remove this field; review starts after all tasks integrate")
                    focus = review.get("focus", [])
                    if not isinstance(focus, list):
                        errors.append("integration.review.focus: must be a list")
                    else:
                        for ref in focus:
                            check_ref("integration.review.focus", ref)
            profile = integration.get("validation_profile")
            if profile is not None and (not isinstance(profile, str) or profile not in profiles):
                errors.append(f"integration.validation_profile: unknown validation profile '{profile}'")

    resolved = {}
    if not errors:
        for task in tasks:
            resolved[task["id"]] = resolve_task(cfg, manifest, task)
        for task_id, rt in resolved.items():
            if rt["worker_skill"]:
                check_ref(f"tasks.{task_id}.worker_skill",
                          PROJECT_PREFIX + f".agents/skills/{rt['worker_skill']}/SKILL.md")
            known_steps = {step["name"] for step in profiles.get(rt["validation_profile"], {}).get("steps", [])}
            for name in rt["checks"]:
                if name not in known_steps:
                    errors.append(f"tasks.{task_id}.checks: unknown validation step '{name}' in profile '{rt['validation_profile']}'")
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
        if lean:
            if len(workstreams) != 1 or len({(rt['worker'], rt['reasoning']) for rt in resolved.values()}) != 1:
                errors.append("lean requires one workstream and one worker profile for the increment")
        elif mode == "increment":
            warnings.extend(_scope_collisions(resolved))
        for rt in resolved.values():
            refs = rt["required_context"] + rt["optional_context"]
            refs += [PROJECT_PREFIX + skill["path"] for skill in rt["skills"]]
            if rt["worker_skill"]:
                refs += [PROJECT_PREFIX + f".agents/skills/{rt['worker_skill']}/SKILL.md"]
            rt["context_identities"] = {ref: identities[ref] for ref in refs if identities.get(ref) is not None}
    manifest["_context_identities"] = identities
    manifest["_resolved"] = resolved
    manifest["_order"] = ids
    return manifest, errors, warnings


def find_cycle(tasks: list) -> list[str] | None:
    graph = {t["id"]: [d for d in as_list(t.get("depends_on")) if isinstance(d, str)] for t in tasks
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
    steps = cfg["validation"]["profiles"].get(profile, {}).get("steps", [])
    checks = task.get("checks")
    if checks is None:
        checks = [step["name"] for step in steps if step["owner"] != "closeout"]
    return {
        "id": task["id"],
        "title": task.get("title"),
        "specification": task["specification"],
        "workstream": task.get("workstream"),
        "depends_on": as_list(task.get("depends_on")),
        "dependency_reasons": task.get("dependency_reasons", {}),
        "worker": worker,
        "worker_role": agent_role(cfg, worker),
        "worker_model": model_profile(cfg, worker),
        "worker_skill": ext.get("skill"),
        "reasoning": pick("reasoning", model_profile(cfg, worker)["plan_reasoning"] or models["default_reasoning"], ext),
        "reviewer": reviewer,
        "reviewer_reasoning": reviewer_reasoning,
        "review_policy": review_policy,
        "review_batch": task.get("review_batch"),
        "validation_profile": profile,
        "checks": checks,
        "validation_steps": [step for step in steps if step["name"] in checks],
        "max_fix_attempts": pick("max_fix_attempts", workflow["max_fix_attempts"]),
        "rereview": defaults.get("rereview") or workflow["rereview"],
        "reuse_worker": bool(defaults.get("reuse_worker", workflow["reuse_worker_sessions"])),
        "reuse_reviewer": bool(defaults.get("reuse_reviewer", workflow["reuse_reviewer_sessions"])),
        "required_context": as_list(task.get("required_context")),
        "optional_context": as_list(task.get("optional_context")),
        **({"pinned_context": task["pinned_context"]} if task.get("pinned_context") else {}),
        "scope": as_list(task.get("scope")),
        "read_only": task.get("read_only", False),
        "skills": task.get("skills", []),
        "source_ref": task.get("source_ref"),
    }
