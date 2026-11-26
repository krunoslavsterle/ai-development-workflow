"""Execution packages: identity, creation, preparation, conflicts, closeout and cleanup."""

from __future__ import annotations

import json
import secrets
import shutil
import socket
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import FRAMEWORK_DIR, framework_version, gitops
from .common import (
    AidfError, atomic_write_json, atomic_write_text, ensure_id, file_lock, load_json_file,
    now_iso, rel_to, safe_join, sha256_file, slugify, split_front_matter,
)
from .config import execution_dir, load_config
from .manifest import resolve_ref, validate_manifest
from .state import (
    UNFINISHED, apply_package_transition, evidence_gate, load_state, mutate, new_state,
    new_task_state, package_gate_steps, record, save_state, state_path, validate_state,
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


def _write_init(pkg: Path, execution_id: str, mode: str) -> None:
    atomic_write_json(pkg / "execution" / "init.json",
                      {"execution_id": execution_id, "mode": mode, "created_at": now_iso(),
                       "framework_version": framework_version()})


def _require_head(ctx: Ctx) -> str:
    gitops.repo_toplevel(ctx.root)
    head = gitops.head_commit(ctx.root)
    if not head:
        raise AidfError("repository has no commits; a verified Git baseline is required")
    return head


def init_increment(ctx: Ctx, increment_id: str | None, title: str | None, small: bool) -> dict:
    exec_root = ensure_workspace(ctx)
    increment_id = ensure_id(increment_id) if increment_id else new_id(ctx, "INC")
    pkg = exec_root / "increments" / increment_id
    if pkg.exists():
        raise AidfError(f"package already exists: {ctx.rel(pkg)}")
    head = _require_head(ctx)
    values = {"EXECUTION_ID": increment_id, "FRAMEWORK_VERSION": framework_version(), "BASE_COMMIT": head,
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
    _write_init(pkg, increment_id, "increment")
    return {
        "execution_id": increment_id,
        "package": ctx.rel(pkg),
        "base_commit": head,
        "created": ["implementation-plan.md", context_ref, "manifest.yaml"],
        "task_template": ctx.rel(FRAMEWORK_DIR / "templates" / "task-implementation-plan.md"),
        "next_action": "fill plan, context, tasks/<id>.md and manifest.yaml; then `aidf prepare`",
    }


def init_standalone(ctx: Ctx, title: str, slug: str | None) -> dict:
    exec_root = ensure_workspace(ctx)
    execution_id = new_id(ctx, "S")
    slug = slugify(slug or title)
    pkg = exec_root / "standalone" / f"{execution_id}-{slug}"
    head = _require_head(ctx)
    for sub in ("execution/reviews", "execution/logs"):
        (pkg / sub).mkdir(parents=True, exist_ok=True)
    values = {"EXECUTION_ID": execution_id, "FRAMEWORK_VERSION": framework_version(), "BASE_COMMIT": head,
              "TITLE": title, "WORKER": ctx.cfg["models"]["default_worker"],
              "REASONING": ctx.cfg["models"]["default_reasoning"],
              "VALIDATION_PROFILE": ctx.cfg["validation"].get("default_profile") or "default",
              "REVIEW_POLICY": ctx.cfg["workflow"]["default_review_policy"]}
    atomic_write_text(pkg / "task.md", _render("standalone-task.md", values))
    _write_init(pkg, execution_id, "standalone")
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


def validate_package(ctx: Ctx, execution_id: str) -> dict:
    pkg, mode = locate(ctx, execution_id)
    manifest, errors, warnings = validate_manifest(ctx.root, ctx.cfg, pkg, mode)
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
                if state["manifest_sha256"] != _manifest_sha(pkg, mode):
                    warnings.append("manifest changed since prepare; run `aidf prepare --refresh` after approval")
                if not errors and set(state["tasks"]) != set(manifest["_resolved"]):
                    warnings.append("state tasks differ from manifest tasks; run `aidf prepare --refresh`")
        except AidfError as exc:
            errors.append(f"state: {exc.message}")
    return {"ok": not errors, "execution_id": execution_id, "mode": mode, "state": state_info or "draft",
            "errors": errors, "warnings": warnings}


def prepare(ctx: Ctx, execution_id: str, refresh: bool) -> dict:
    pkg, mode = locate(ctx, execution_id)
    manifest, errors, warnings = validate_manifest(ctx.root, ctx.cfg, pkg, mode)
    if errors:
        raise AidfError("package validation failed", errors=errors, warnings=warnings)
    for sub in ("execution/reviews", "execution/logs") + (("execution/results",) if mode == "increment" else ()):
        (pkg / sub).mkdir(parents=True, exist_ok=True)
    hashes = _spec_hashes(ctx, pkg, manifest)
    msha = _manifest_sha(pkg, mode)
    if not state_path(pkg).exists():
        if refresh:
            raise AidfError("nothing to refresh: package has no execution state")
        state = new_state(execution_id=execution_id, mode=mode, manifest=manifest, cfg=ctx.cfg,
                          spec_hashes=hashes, manifest_sha=msha, baseline_snapshot=ctx.snapshot())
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
        new_rev = str(manifest["source"]["plan_revision"])
        if new_rev == state["plan_revision"] and state["manifest_sha256"] != msha:
            raise AidfError("manifest changed but source.plan_revision was not incremented")
        for task_id in list(state["tasks"]):
            if task_id not in manifest["_resolved"]:
                if state["tasks"][task_id]["phase"] != "pending":
                    raise AidfError(f"task {task_id} was removed from the plan but has execution progress")
                del state["tasks"][task_id]
                changes["removed"].append(task_id)
        for task_id, rt in manifest["_resolved"].items():
            task = state["tasks"].get(task_id)
            if task is None:
                state["tasks"][task_id] = new_task_state(rt, hashes[task_id])
                changes["added"].append(task_id)
                continue
            for key in ("worker", "reasoning", "reviewer", "reviewer_reasoning", "review_policy",
                        "validation_profile", "workstream"):
                if task["phase"] in ("pending", "changes_requested", "blocked") and task[key] != rt[key]:
                    task[key] = rt[key]
                    changes["updated"].append(f"{task_id}.{key}")
            task["attempts"]["max_fix"] = max(rt["max_fix_attempts"], task["attempts"]["fix"])
            if task["spec_sha256"] != hashes[task_id]:
                task["spec_sha256"] = hashes[task_id]
                if task["phase"] not in ("pending",):
                    previous = task["phase"]
                    task["phase"] = "changes_requested" if task["current_snapshot"] else "pending"
                    task["completed_at"] = None
                    task["blocker"] = None
                    task["next_action"] = "specification changed by plan revision; implement the delta"
                    record(state, "reopen", task_id, previous, task["phase"], reason=f"plan revision {new_rev}")
                    changes["reopened"].append(task_id)
        state["task_order"] = list(manifest["_order"])
        state["plan_revision"] = new_rev
        state["manifest_sha256"] = msha
        state["approval"]["ref"] = manifest["source"].get("approval_ref")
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
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"execution_id": "<unreadable>"}


def acquire_writer(ctx: Ctx, execution_id: str) -> None:
    if not ctx.cfg["workflow"]["single_writer"]:
        return
    with file_lock(ctx.exec_root / ".writer.guard"):
        holder = read_writer(ctx)
        if holder and holder.get("execution_id") != execution_id:
            other = holder.get("execution_id")
            try:
                other_state = load_state(locate(ctx, other)[0])["status"]
            except AidfError:
                other_state = "missing"
            if other_state == "running":
                raise AidfError(f"working tree is owned by running package {other}; pause or block it first, "
                                "or use a separate Git worktree")
        atomic_write_json(lock_path(ctx), {"execution_id": execution_id, "acquired_at": now_iso(),
                                           "host": socket.gethostname()})


def release_writer(ctx: Ctx, execution_id: str) -> None:
    with file_lock(ctx.exec_root / ".writer.guard"):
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


# --------------------------------------------------------------------------- package transitions

def package_event(ctx: Ctx, execution_id: str, event: str, *, reason: str | None = None,
                  next_action: str | None = None, ref: str | None = None,
                  manual_checks: list[str] | None = None, allow_conflicts: bool = False) -> dict:
    pkg, mode = locate(ctx, execution_id)
    output: dict = {"ok": True, "execution_id": execution_id}
    if event in ("start", "resume"):
        conflicts = detect_conflicts(ctx, execution_id)
        if conflicts and not allow_conflicts:
            raise AidfError("uncommitted changes of other unfinished packages are present; they cannot be "
                            "isolated in this working tree", conflicts=conflicts,
                            next_action="commit or otherwise resolve those changes, or use a separate Git worktree")
        acquire_writer(ctx, execution_id)
        try:
            with mutate(pkg) as state:
                if event == "start":
                    if state["approval"]["required"] and not state["approval"].get("ref"):
                        raise AidfError("plan approval reference missing")
                    apply_package_transition(state, "start", ("prepared",), "running")
                else:
                    apply_package_transition(state, "resume", ("paused", "blocked"), "running")
                    state["blocker"] = None
                state["next_action"] = "aidf next"
                output["status"] = state["status"]
        except AidfError:
            if event == "start" or read_writer(ctx) and read_writer(ctx).get("execution_id") == execution_id:
                release_writer(ctx, execution_id)
            raise
        if conflicts:
            output["conflicts_acknowledged"] = conflicts
        return output
    with mutate(pkg) as state:
        if event == "pause":
            apply_package_transition(state, "pause", ("running",), "paused", reason=reason)
            state["next_action"] = next_action or "aidf package <id> resume"
        elif event == "block":
            if not reason or not next_action:
                raise AidfError("block requires --reason and --next-action")
            apply_package_transition(state, "block", ("running", "paused", "prepared"), "blocked", reason=reason)
            state["blocker"] = {"reason": reason, "next_action": next_action, "at": now_iso()}
            state["next_action"] = next_action
        elif event == "await-acceptance":
            gates = package_gates(ctx, state, pkg, mode)
            if gates:
                raise AidfError("package gates not satisfied", unmet=gates)
            apply_package_transition(state, "await-acceptance", ("running",), "awaiting_acceptance")
            state["next_action"] = "user acceptance (aidf package <id> accept --ref ...)"
        elif event == "accept":
            if not ref:
                raise AidfError("accept requires --ref (who/where acceptance was given)")
            if state["status"] != "awaiting_acceptance":
                raise AidfError(f"package is '{state['status']}'; accept requires awaiting_acceptance")
            state["acceptance"].update({"ref": ref, "manual_checks": manual_checks or [], "at": now_iso()})
            record(state, "accept", None, ref=ref)
            state["next_action"] = "closeout"
        elif event == "reopen":
            apply_package_transition(state, "reopen", ("awaiting_acceptance",), "running", reason=reason)
            state["acceptance"].update({"ref": None, "at": None})
            state["next_action"] = "reopen affected tasks with `aidf task <id> <task> reopen`"
        else:
            raise AidfError(f"unknown package event: {event}")
        output["status"] = state["status"]
    if event in ("pause", "block"):
        release_writer(ctx, execution_id)
        touched = {f for t in load_state(pkg)["tasks"].values() for f in t["touched_files"]}
        dirty = sorted(touched.intersection(gitops.dirty_files(ctx.root)))
        if dirty:
            output["uncommitted_package_changes"] = dirty
            output["note"] = "changes stay in the working tree; nothing was stashed, discarded or committed"
    return output


def package_gates(ctx: Ctx, state: dict, pkg: Path, mode: str) -> list[str]:
    unmet = []
    unfinished = [tid for tid, t in state["tasks"].items() if t["phase"] != "completed"]
    if unfinished:
        unmet.append(f"unfinished tasks: {', '.join(unfinished)}")
        return unmet
    manifest, errors, _ = validate_manifest(ctx.root, ctx.cfg, pkg, mode, check_git=False)
    if errors:
        unmet.append("manifest no longer validates")
        return unmet
    snapshot = ctx.snapshot()
    integration = state["integration"]
    if integration["review_required"]:
        last = integration["reviews"][-1] if integration["reviews"] else None
        if not last or last.get("verdict") != "PASS":
            unmet.append("integration review has not passed")
        elif last.get("target") != snapshot:
            unmet.append("working tree changed after the integration review")
    profile, steps = package_gate_steps(ctx.cfg, state, manifest)
    if steps:
        unmet.extend(evidence_gate(integration, steps, snapshot))
    return unmet


# --------------------------------------------------------------------------- sync

def sync_event(ctx: Ctx, execution_id: str, action: str, *, item: str | None, task: str | None,
               sync_id: str | None, ref: str | None) -> dict:
    pkg, _ = locate(ctx, execution_id)
    with mutate(pkg) as state:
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
            matches[0].update({"status": "done", "ref": ref, "done_at": now_iso()})
            record(state, "sync-done", matches[0].get("task"), sync=sync_id)
            result = matches[0]
        else:
            result = None
        pending = [s for s in state["pending_sync"] if s["status"] == "pending"]
    return {"ok": True, "execution_id": execution_id, "item": result,
            "pending": [{"id": s["id"], "task": s["task"], "item": s["item"]} for s in pending]}


# --------------------------------------------------------------------------- closeout / cleanup

def closeout(ctx: Ctx, execution_id: str, architecture: str, note: str | None) -> dict:
    from . import metrics as metrics_mod

    pkg, mode = locate(ctx, execution_id)
    if architecture not in ("updated", "unchanged"):
        raise AidfError("--architecture must be 'updated' or 'unchanged'")
    state = load_state(pkg)
    unmet = []
    if state["status"] == "completed":
        raise AidfError("package already closed out; run cleanup")
    if state["acceptance"]["required"]:
        if state["status"] != "awaiting_acceptance" or not state["acceptance"].get("ref"):
            unmet.append("required acceptance has not been recorded (await-acceptance, then accept)")
    elif state["status"] not in ("running", "awaiting_acceptance"):
        unmet.append(f"package is '{state['status']}'")
    unmet.extend(package_gates(ctx, state, pkg, mode))
    pending = [s["id"] for s in state["pending_sync"] if s["status"] == "pending"]
    if pending:
        unmet.append(f"documentation synchronization pending: {', '.join(pending)}")
    if unmet:
        raise AidfError("closeout gates not satisfied", unmet=unmet)

    evidence_dir = safe_join(ctx.root, ctx.cfg["retention"]["evidence_dir"].rstrip("/"))
    metrics_dir = safe_join(ctx.root, ctx.cfg["retention"]["metrics_dir"].rstrip("/"))
    evidence_ref = retain_evidence(ctx, pkg, state, evidence_dir, status="completed")
    metrics = metrics_mod.collect(ctx, pkg, state)
    metrics["status"] = "completed"
    metrics_path = metrics_dir / f"{execution_id}.json"
    atomic_write_json(metrics_path, metrics)
    if not metrics_path.is_file() or not (ctx.root / evidence_ref).is_file():
        raise AidfError("evidence or metrics retention failed; package not marked completed")
    sessions = []
    with mutate(pkg) as state:
        for ws, info in state["sessions"]["workstreams"].items():
            if info.get("status") == "active":
                sessions.append(info.get("session_id"))
                info["status"] = "closed"
        for task in state["tasks"].values():
            for key in ("worker_session", "reviewer_session"):
                if task.get(key) and task[key] not in sessions:
                    sessions.append(task[key])
        previous = state["status"]
        state["status"] = "completed"
        state["closeout"] = {"at": now_iso(), "architecture": architecture, "note": note,
                             "evidence_ref": evidence_ref, "metrics_ref": ctx.rel(metrics_path)}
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
    for entry in all_evidence:
        log_ref = entry.get("log_ref")
        if not log_ref or keep == "none" or (keep == "failed" and entry.get("status") == "passed"):
            continue
        try:
            src = safe_join(pkg, log_ref, allow_missing=False)
        except AidfError:
            continue
        log_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, log_dir / src.name)
        copied.append(ctx.rel(log_dir / src.name))
    summary = {
        "execution_id": execution_id,
        "mode": state["mode"],
        "status": status,
        "framework_version": state["framework_version"],
        "plan_revision": state["plan_revision"],
        "base_commit": state["base_commit"],
        "approval": state["approval"],
        "acceptance": state["acceptance"],
        "retained_at": now_iso(),
        "sync": state["pending_sync"],
        "integration": {"reviews": state["integration"]["reviews"], "evidence": state["integration"]["evidence"]},
        "tasks": {
            task_id: {
                "phase": t["phase"], "worker": t["worker"], "reviewer": t["reviewer"],
                "final_snapshot": t["current_snapshot"],
                "reviews": [{k: r.get(k) for k in ("id", "type", "verdict", "target")} for r in t["reviews"]],
                "evidence": [{k: e.get(k) for k in ("step", "status", "exit_code", "snapshot", "tests_total",
                                                    "tests_failed", "at")} for e in t["evidence"]],
                "attempts": t["attempts"],
            } for task_id, t in state["tasks"].items()
        },
        "retained_logs": copied,
    }
    path = evidence_dir / f"{execution_id}.json"
    atomic_write_json(path, summary)
    return ctx.rel(path)


def cleanup(ctx: Ctx, execution_id: str, *, abandon: bool, confirm: str | None) -> dict:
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
        if state:
            evidence_dir = safe_join(ctx.root, ctx.cfg["retention"]["evidence_dir"].rstrip("/"))
            retain_evidence(ctx, pkg, state, evidence_dir, status="abandoned")
            from . import metrics as metrics_mod
            metrics = metrics_mod.collect(ctx, pkg, state)
            metrics["status"] = "abandoned"
            atomic_write_json(safe_join(ctx.root, ctx.cfg["retention"]["metrics_dir"].rstrip("/"))
                              / f"{execution_id}.json", metrics)
    release_writer(ctx, execution_id)
    shutil.rmtree(pkg)
    return {"ok": True, "execution_id": execution_id, "removed": ctx.rel(pkg),
            "status": "abandoned" if abandon else "removed"}


def status_summary(ctx: Ctx, execution_id: str | None) -> dict:
    if not execution_id:
        holder = read_writer(ctx)
        return {"ok": True, "writer": holder.get("execution_id") if holder else None,
                "packages": [{k: v for k, v in p.items() if k != "touched_files"} for p in list_packages(ctx)]}
    pkg, mode = locate(ctx, execution_id)
    state = load_state(pkg)
    return {
        "ok": True, "execution_id": execution_id, "mode": mode, "status": state["status"],
        "plan_revision": state["plan_revision"], "next_action": state["next_action"],
        "blocker": state["blocker"],
        "tasks": {tid: {"phase": t["phase"], "fix": f"{t['attempts']['fix']}/{t['attempts']['max_fix']}",
                        **({"blocker": t["blocker"]} if t["blocker"] else {})}
                  for tid, t in ((tid, state["tasks"][tid]) for tid in state["task_order"])},
        "pending_sync": [s["id"] for s in state["pending_sync"] if s["status"] == "pending"],
    }

