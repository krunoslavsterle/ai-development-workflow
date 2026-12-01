"""Validation wrapper: run configured project procedures, keep full logs, return concise summaries.

Commands come only from the project configuration (trusted, project-owned),
never from task documents. A procedure may report test counts by writing JSON
to the file named in $AIDF_RESULT_FILE, or through a configured JUnit XML
report. Counts are never guessed.
"""

from __future__ import annotations

from contextlib import nullcontext
import glob
import json
import os
from dataclasses import dataclass
import re
import signal
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from uuid import uuid4

from . import gitops, packages
from .common import AidfError, file_lock, now_iso, safe_join, sha256_bytes
from .packages import Ctx, load_prepared_plan, locate, make_ctx, validation_guard
from .state import check_package_running, load_state, mutate, package_gate_steps, record, validation_step_sha

MAX_ERRORS = 10
MAX_MESSAGE = 300
ERROR_LINE = re.compile(r"error|fail|exception|panic|fatal", re.IGNORECASE)


def _profile(ctx: Ctx, name: str | None) -> tuple[str, dict]:
    profiles = ctx.cfg["validation"]["profiles"]
    name = name or ctx.cfg["validation"].get("default_profile")
    if not name or name not in profiles:
        raise AidfError(f"unknown validation profile: {name!r}", available=sorted(profiles))
    return name, profiles[name]


def _parse_result_file(path: Path) -> tuple[dict, list[str]]:
    warnings: list[str] = []
    if not path.is_file():
        return {}, warnings
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}, ["invalid result data ignored (not JSON)"]
    if not isinstance(data, dict):
        return {}, ["invalid result data ignored (not an object)"]
    result: dict = {}
    keys = ("tests_total", "tests_failed", "tests_skipped")
    counts = {key: data[key] for key in keys if key in data}
    valid_counts = all(type(value) is int and value >= 0 for value in counts.values())
    if not valid_counts or ("tests_total" in counts and sum(
            counts.get(key, 0) for key in ("tests_failed", "tests_skipped")) > counts["tests_total"]):
        warnings.append("invalid result data ignored (test counts)")
    else:
        result.update(counts)
    errors = data.get("errors")
    if errors is not None:
        if isinstance(errors, list) and all(isinstance(e, dict) for e in errors):
            result["errors"] = [{"test": str(e.get("test", ""))[:200], "message": str(e.get("message", ""))[:MAX_MESSAGE]}
                                for e in errors[:MAX_ERRORS]]
        else:
            warnings.append("invalid result data ignored (errors)")
    return result, warnings


def _report_files(root: Path, pattern: str) -> dict[Path, tuple[int, int, int, int]]:
    reports = {}
    for candidate in glob.iglob(str(root / pattern), recursive=True):
        path = Path(candidate).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            continue
        try:
            info = path.stat()
        except FileNotFoundError:
            continue
        reports[path] = (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return reports


def _parse_junit(root: Path, pattern: str, previous: dict | None = None) -> tuple[dict, list[str]]:
    files = _report_files(root, pattern)
    files = sorted(path for path, identity in files.items()
                   if previous is None or previous.get(path) != identity)
    if not files:
        return {}, [f"fresh report not found: {pattern}" if previous is not None else f"report not found: {pattern}"]
    total = failed = skipped = 0
    errors = []
    try:
        for file in files:
            tree = ET.parse(file)
            for case in tree.iter("testcase"):
                total += 1
                if case.find("skipped") is not None:
                    skipped += 1
                    continue
                problem = case.find("failure")
                if problem is None:
                    problem = case.find("error")
                if problem is not None:
                    failed += 1
                    if len(errors) < MAX_ERRORS:
                        name = ".".join(filter(None, [case.get("classname"), case.get("name")]))
                        message = problem.get("message") or (problem.text or "").strip().splitlines()[0:1]
                        message = message if isinstance(message, str) else (message[0] if message else "")
                        errors.append({"test": name, "message": message[:MAX_MESSAGE]})
    except (ET.ParseError, OSError) as exc:
        return {}, [f"invalid JUnit report ignored: {exc}"]
    return {"tests_total": total, "tests_failed": failed, "tests_skipped": skipped,
            **({"errors": errors} if errors else {})}, []


def _excerpt(log_path: Path) -> list[str]:
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    body = [line for line in lines if not line.startswith("# aidf:")]
    matches = [line.strip()[:MAX_MESSAGE] for line in body if ERROR_LINE.search(line)]
    return matches[:20] if matches else [line[:MAX_MESSAGE] for line in body[-10:]]


def _incomplete_counts(data: dict) -> bool:
    return (data.get("tests_failed", 0) > 0 or data.get("tests_skipped", 0) > 0
            or data.get("tests_total") == 0 or ("tests_total" in data) != ("tests_failed" in data))


def run_step(ctx: Ctx, step: dict, log_path: Path, env_extra: dict, timeout: int | None, *,
             checkout: Path | None = None) -> dict:
    root = checkout or ctx.root
    report_cfg = step.get("report")
    previous = _report_files(root, report_cfg["path"]) if checkout is not None and report_cfg else None
    run = step["run"]
    argv = ["bash", "-c", run] if isinstance(run, str) else list(run)
    result_file = log_path.with_suffix(".result.json")
    result_file.unlink(missing_ok=True)
    env = os.environ.copy()
    env.update({"AIDF_RESULT_FILE": str(result_file), "AIDF_PROJECT_ROOT": str(root), **env_extra})
    limit = step["timeout_seconds"] if timeout is None else timeout
    log_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    status, exit_code = "failed", None
    with open(log_path, "w", encoding="utf-8") as log:
        log.write(f"# aidf: step={step['name']} started={now_iso()} timeout={limit}s (stdout and stderr combined)\n")
        log.write(f"# aidf: command={run!r}\n")
        log.flush()
        try:
            proc = subprocess.Popen(argv, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, start_new_session=True)
        except FileNotFoundError:
            status = "unavailable"
            log.write("# aidf: command not found\n")
            proc = None
        except PermissionError:
            status = "unavailable"
            log.write("# aidf: command not executable\n")
            proc = None
        if proc is not None:
            try:
                exit_code = proc.wait(timeout=limit)
                if exit_code == 0:
                    status = "passed"
                elif exit_code < 0 or exit_code in (130, 143):
                    status = "interrupted"
                elif isinstance(run, str) and exit_code in (126, 127):
                    status = "unavailable"
                else:
                    status = "failed"
            except subprocess.TimeoutExpired:
                status = "timeout"
                _kill(proc)
                exit_code = proc.returncode
            except KeyboardInterrupt:
                status = "interrupted"
                _kill(proc)
                exit_code = proc.returncode
        log.write(f"\n# aidf: finished status={status} exit_code={exit_code}\n")
    summary: dict = {"step": step["name"], "status": status, "exit_code": exit_code,
                     "duration_seconds": round(time.monotonic() - started, 1)}
    data, warnings = _parse_result_file(result_file)
    incomplete = _incomplete_counts(data)
    if report_cfg:
        report, report_warnings = _parse_junit(root, report_cfg["path"], previous)
        incomplete = incomplete or _incomplete_counts(report)
        if report:
            data = {**data, **report} if checkout is not None else {**report, **data}
        warnings.extend(report_warnings)
    if checkout is not None and status == "passed" and (warnings or incomplete):
        status = summary["status"] = "failed"
        with log_path.open("a", encoding="utf-8") as log:
            log.write("# aidf: recorded test execution was incomplete or failed\n")
    summary.update(data)
    if status != "passed" and "errors" not in summary:
        summary["log_excerpt"] = _excerpt(log_path)
    if warnings:
        summary["warnings"] = warnings
    result_file.unlink(missing_ok=True)
    return summary


def _kill(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=5)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()


def run_validation(ctx: Ctx, execution_id: str | None, task_id: str | None, *, profile: str | None,
                   steps: list[str] | None, owner: str | None, integration: bool, keep_going: bool,
                   timeout: int | None, attempt: int | None = None, candidate: str | None = None) -> dict:
    if execution_id is None and ctx.root.parent.name == "worktrees" and ctx.root.parent.parent.name == "execution":
        package = ctx.root.parent.parent.parent
        if package.parent.name == "increments" and (package / "execution/state.json").is_file():
            raise AidfError("use bound validation from the coordinating checkout for this Increment worktree",
                            execution_id=package.name, worktree=ctx.root.name)
    if execution_id:
        pkg, mode = locate(ctx, execution_id)
        if mode == "increment" and (attempt is not None or candidate is not None
                                    or load_state(pkg)["integration"].get("branch")):
            return _validate_bound(ctx, pkg, task_id, profile=profile, steps=steps, owner=owner,
                                   integration=integration, keep_going=keep_going, timeout=timeout,
                                   attempt=attempt, candidate=candidate)
    if attempt is not None or candidate is not None:
        raise AidfError("attempt and candidate are available only for increment validation")
    with validation_guard(ctx, execution_id) if execution_id else nullcontext():
        return _run_validation(ctx, execution_id, task_id, profile=profile, steps=steps, owner=owner,
                               integration=integration, keep_going=keep_going, timeout=timeout)


def _run_validation(ctx: Ctx, execution_id: str | None, task_id: str | None, *, profile: str | None,
                   steps: list[str] | None, owner: str | None, integration: bool, keep_going: bool,
                   timeout: int | None) -> dict:
    if timeout is not None and timeout <= 0:
        raise AidfError("validation timeout must be a positive number of seconds")
    target = "direct"
    pkg = state = None
    if execution_id:
        pkg, mode = locate(ctx, execution_id)
        state = load_state(pkg)
        manifest = load_prepared_plan(ctx, pkg, mode, state)
        if state["status"] == "completed":
            raise AidfError("cannot validate a completed package")
        plan_revision = state["plan_revision"]
        if integration:
            profile_name, selected = package_gate_steps(ctx.cfg, state, manifest)
            if not selected:
                raise AidfError("no integration/closeout validation steps configured")
            if profile is not None and profile != profile_name:
                raise AidfError(f"integration must use its configured validation profile '{profile_name}'")
            target = "integration"
        else:
            if not task_id:
                if len(state["tasks"]) != 1:
                    raise AidfError("task id required (or --integration)")
                task_id = next(iter(state["tasks"]))
            if task_id not in state["tasks"]:
                raise AidfError(f"unknown task: {task_id}")
            task = state["tasks"][task_id]
            if task["phase"] in ("pending", "completed"):
                raise AidfError(f"task {task_id} is '{task['phase']}'; validation evidence is recorded only for active tasks")
            profile_name, prof = _profile(ctx, task["validation_profile"])
            if profile is not None and profile != profile_name:
                raise AidfError(f"task {task_id} must use its assigned validation profile '{profile_name}'")
            selected = [s for s in prof["steps"] if s["owner"] != "closeout"]
            target = task_id
    else:
        profile_name, prof = _profile(ctx, profile)
        selected = list(prof["steps"])
    if steps:
        unknown = set(steps) - {s["name"] for s in selected}
        if unknown:
            raise AidfError(f"unknown or out-of-scope steps: {', '.join(sorted(unknown))}")
        selected = [s for s in selected if s["name"] in steps]
    if owner:
        selected = [s for s in selected if s["owner"] == owner]
    if not selected:
        raise AidfError("no validation steps selected")

    snapshot = ctx.snapshot()
    if pkg is not None:
        log_dir = pkg / "execution" / "logs"
    else:
        log_dir = ctx.exec_root / "logs"
        (ctx.exec_root).mkdir(parents=True, exist_ok=True)
        ignore = ctx.exec_root / ".gitignore"
        if not ignore.exists():
            ignore.write_text("*\n", encoding="utf-8")
    results = []
    failed = False
    for step in selected:
        if failed and not keep_going:
            results.append({"step": step["name"], "status": "not_executed"})
            continue
        prefix = target if pkg is not None else f"direct-{time.strftime('%Y%m%d-%H%M%S')}"
        index = 1
        while (log_dir / f"{prefix}-{step['name']}-{index}.log").exists():
            index += 1
        log_path = safe_join(log_dir.parent if pkg is None else pkg,
                             (f"logs/{prefix}-{step['name']}-{index}.log" if pkg is None
                              else f"execution/logs/{prefix}-{step['name']}-{index}.log"))
        env = {"AIDF_SNAPSHOT": snapshot}
        if execution_id:
            env["AIDF_EXECUTION_ID"] = execution_id
        if task_id and target != "integration":
            env["AIDF_TASK_ID"] = task_id
        summary = run_step(ctx, step, log_path, env, timeout)
        summary["step_sha256"] = validation_step_sha(step, timeout)
        summary["log_ref"] = ctx.rel(log_path)
        summary["snapshot_ref"] = snapshot
        results.append(summary)
        if summary["status"] != "passed":
            failed = True
    changed = ctx.snapshot() != snapshot
    if changed and pkg is not None:
        failed = True
    if pkg is not None and not changed:
        with mutate(pkg) as state:
            load_prepared_plan(ctx, pkg, mode, state)
            if state["plan_revision"] != plan_revision:
                raise AidfError("plan revision changed during validation; rerun against the prepared revision")
            holder = state["integration"] if target == "integration" else state["tasks"][task_id]
            for summary in results:
                if summary["status"] == "not_executed":
                    continue
                holder["evidence"].append({
                    "step": summary["step"], "profile": profile_name, "step_sha256": summary["step_sha256"],
                    "status": summary["status"], "exit_code": summary["exit_code"],
                    "snapshot": snapshot, "log_ref": os.path.relpath(ctx.root / summary["log_ref"], pkg),
                    "tests_total": summary.get("tests_total"), "tests_failed": summary.get("tests_failed"),
                    "duration_seconds": summary["duration_seconds"], "at": now_iso(),
                })
            record(state, "validation", None if target == "integration" else task_id,
                   profile=profile_name, result="passed" if not failed else "failed")
    out: dict = {"ok": not failed, "target": target, "profile": profile_name,
                 "status": "passed" if not failed else "failed", "snapshot_ref": snapshot, "steps": results}
    if changed:
        out["warning"] = ("validation changed the working tree (non-ignored files); no package evidence was recorded. "
                          "Ignore generated outputs or configure execution.snapshot_exclude.")
    return out



@dataclass(frozen=True)
class ValidationTarget:
    checkout: Path
    branch: str
    commit: str
    snapshot: str
    plan_revision: str
    task_id: str | None = None
    attempt_id: int | None = None

    def identity(self) -> dict:
        result = {"plan_revision": self.plan_revision, "commit": self.commit, "snapshot": self.snapshot}
        if self.attempt_id is not None:
            result.update(attempt_id=self.attempt_id, task_id=self.task_id)
        return result


def _verify_checkout(ctx: Ctx, checkout: Path, branch: str, state: dict) -> tuple[str, str]:
    integration = state.get("integration", {})
    adopted = (state.get("lean") and integration.get("checkout_owner") == "project"
               and integration.get("worktree") == str(ctx.root) and integration.get("branch") == branch
               and packages._lean_increment_branch(branch, state["execution_id"]))
    if (not checkout.is_absolute() or (checkout == ctx.root and not adopted) or ".." in checkout.parts
            or any(parent.is_symlink() for parent in (checkout, *checkout.parents))
            or not checkout.is_dir() or gitops.repo_toplevel(checkout) != checkout):
        raise AidfError(f"invalid assigned checkout: {checkout}")
    def common_dir(path: Path) -> Path:
        return Path(gitops.git(path, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()).resolve()
    if common_dir(ctx.root) != common_dir(checkout):
        raise AidfError(f"assigned checkout belongs to a different repository: {checkout}")
    registered = gitops.git(ctx.root, "worktree", "list", "--porcelain", "-z").split("\0")
    if f"worktree {checkout}" not in registered:
        raise AidfError(f"assigned checkout has no matching Git worktree registration: {checkout}")
    actual = gitops.git(checkout, "symbolic-ref", "--quiet", "HEAD", check=False).strip()
    if actual != f"refs/heads/{branch}":
        raise AidfError(f"assigned checkout is not on its recorded branch: {checkout}")
    commit = gitops.head_commit(checkout)
    if not commit:
        raise AidfError(f"assigned checkout has no commit: {checkout}")
    dirty = gitops.dirty_files(checkout)
    if dirty:
        raise AidfError(f"assigned checkout has uncommitted changes: {checkout}", paths=dirty)
    snapshot = gitops.git(checkout, "rev-parse", f"{commit}^{{tree}}").strip()
    return commit, snapshot


def integration_target(ctx: Ctx, pkg: Path, state: dict, candidate: str | None = None) -> ValidationTarget:
    integration = state["integration"]
    if not all(integration.get(key) for key in ("branch", "commit", "tree")):
        raise AidfError("integration candidate has no confirmed Git checkpoint")
    if candidate is not None and candidate != integration["commit"]:
        raise AidfError("requested validation candidate is not the current integration commit",
                        expected=integration["commit"], candidate=candidate)
    path = integration.get("worktree")
    checkout = Path(path) if path else packages.integration_worktree(pkg)
    branch = integration["branch"]
    commit, tree = _verify_checkout(ctx, checkout, branch, state)
    if (commit, tree) != (integration["commit"], integration["tree"]):
        raise AidfError("integration checkout no longer matches its confirmed commit and tree")
    return ValidationTarget(checkout, branch, commit, tree, state["plan_revision"])


def _active_attempt(state: dict, task_id: str, number: int) -> dict:
    task = state["tasks"].get(task_id)
    if task is None:
        raise AidfError(f"unknown task: {task_id}")
    if type(number) is not int or number != task["current_attempt"]:
        raise AidfError(f"attempt {number!r} is not the current attempt for task {task_id}")
    attempt = next((entry for entry in task["attempt_history"] if entry["attempt_id"] == number), None)
    if (not attempt or attempt["phase"] not in ("running", "implemented")
            or task["phase"] != attempt["phase"] or attempt["plan_revision"] != state["plan_revision"]):
        raise AidfError(f"attempt {number} for task {task_id} is not active on the prepared revision")
    return attempt


def _task_target(ctx: Ctx, state: dict, task_id: str, number: int) -> ValidationTarget:
    attempt = _active_attempt(state, task_id, number)
    checkout, branch = Path(attempt["worktree"]), attempt["branch"]
    commit, tree = _verify_checkout(ctx, checkout, branch, state)
    if not gitops.is_ancestor(checkout, attempt["base_commit"], commit):
        raise AidfError(f"worker commit is outside the assigned attempt history: {task_id}/{number}")
    if attempt["worker_commit"] not in (None, commit):
        raise AidfError("assigned checkout moved after implementation")
    from .tasks import _check_worker_changes
    _check_worker_changes(ctx, [change["path"] for change in gitops.changed_files(checkout, attempt["base_commit"], commit)])
    return ValidationTarget(checkout, branch, commit, tree, state["plan_revision"], task_id, number)


def _bound_plan(ctx: Ctx, pkg: Path, state: dict, task_id: str | None) -> tuple[str | None, list[dict]]:
    check_package_running(state, "candidate validation")
    manifest = load_prepared_plan(ctx, pkg, "increment", state)
    if task_id is None:
        return package_gate_steps(ctx.cfg, state, manifest)
    if task_id not in manifest["_resolved"]:
        raise AidfError(f"unknown task: {task_id}")
    task = manifest["_resolved"][task_id]
    return task["validation_profile"], task["validation_steps"]


def _physical_resource(ctx: Ctx, profile: str, step: str) -> str | None:
    by_profile = ctx.cfg["validation"].get("resources", {})
    if not isinstance(by_profile, dict) or not isinstance(by_profile.get(profile, {}), dict):
        raise AidfError("validation.resources must map profiles to step-to-resource mappings")
    value = by_profile.get(profile, {}).get(step)
    if value is not None and (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}", value)):
        raise AidfError(f"invalid physical resource ID for validation step {profile}/{step}")
    return value


def _resource_guard(resource: str | None):
    if resource is None:
        return nullcontext()
    # A project-independent lock also covers colocated repositories sharing the same tool or database.
    key = sha256_bytes(resource.encode("utf-8"))
    path = Path.home() / ".cache" / "aidf" / "validation-resources" / f"{key}.lock"
    return file_lock(path)


def bound_validation_guard(pkg: Path, checkout: Path):
    key = sha256_bytes(str(checkout).encode("utf-8"))
    return file_lock(safe_join(pkg, f"execution/validation-locks/{key}.lock"))


def _validate_bound(ctx: Ctx, pkg: Path, task_id: str | None, *, profile: str | None,
                    steps: list[str] | None, owner: str | None, integration: bool, keep_going: bool,
                    timeout: int | None, attempt: int | None, candidate: str | None) -> dict:
    if type(timeout) is bool or (timeout is not None and timeout <= 0):
        raise AidfError("validation timeout must be a positive number of seconds")
    if integration:
        if not candidate or task_id is not None or attempt is not None:
            raise AidfError("integration validation requires --candidate and no task attempt")
    elif not task_id or attempt is None or candidate is not None:
        raise AidfError("increment task validation requires a task and --attempt")
    state = load_state(pkg)
    if state.get('lean') and not integration:
        active = _active_attempt(state, task_id, attempt)
        if not active.get('finding_ids') and 'repair_checks' not in active:
            raise AidfError('ordinary Lean tasks are checkpoints; run validation on the final integration candidate')
    profile_name, selected = _bound_plan(ctx, pkg, state, task_id)
    if profile is not None and profile != profile_name:
        raise AidfError(f"validation must use its assigned validation profile '{profile_name}'")
    if unknown := set(steps or ()) - {step["name"] for step in selected}:
        raise AidfError(f"unknown or out-of-scope steps: {', '.join(sorted(unknown))}")
    selected = [step for step in selected if (not steps or step["name"] in steps)
                and (not owner or step["owner"] == owner)]
    if not profile_name or not selected:
        raise AidfError("no validation steps selected")
    target_for = (lambda refreshed, current: integration_target(refreshed, pkg, current, candidate)) if integration else (
        lambda refreshed, current: _task_target(refreshed, current, task_id, attempt))
    target = target_for(ctx, state)
    resources = {step["name"]: _physical_resource(ctx, step.get('_source_profile', profile_name),
                                                   step.get('_source_step', step['name'])) for step in selected}
    label = task_id or "integration"
    with bound_validation_guard(pkg, target.checkout):
        current = load_state(pkg)
        if target_for(ctx, current) != target:
            raise AidfError("assigned checkout changed before validation could run")
        reused = []
        if integration and not steps and timeout is None:
            manifest = load_prepared_plan(ctx, pkg, "increment", current)
            missing = {item["name"] for item in packages.integration_validation_missing(ctx, current, manifest)}
            _, _, available = packages.integration_evidence(ctx, current, manifest)
            reusable = {entry["step"]: entry for entry in available
                        if entry["step"] not in missing and entry["status"] == "passed"}
            reused = [{**reusable[step["name"]], "reused": True}
                      for step in selected if step["name"] in reusable]
            selected = [step for step in selected if step["name"] not in reusable]
            resources = {step["name"]: resources[step["name"]] for step in selected}
        records = _execute_bound(ctx, pkg, target, selected, resources, timeout, keep_going, label, target_for)
        stale = bool(records) and _save_bound(ctx, pkg, target, target_for, profile_name, selected, resources, records)
    failed = stale or any(entry["status"] != "passed" for entry in records) or len(records) != len(selected)
    return {"ok": not failed, "target": label, "profile": profile_name, **target.identity(),
            "snapshot_ref": target.snapshot, "status": "stale" if stale else "failed" if failed else "passed",
            "steps": [*reused, *records]}


def _execute_bound(ctx: Ctx, pkg: Path, target: ValidationTarget, selected: list[dict],
                   resources: dict, timeout: int | None, keep_going: bool, label: str, target_for) -> list[dict]:
    results, failed = [], False
    for step in selected:
        name = step["name"]
        if failed and not keep_going:
            results.append({"step": name, "status": "not_executed"})
            continue
        log_ref = f"execution/logs/{label}-{name}-{uuid4().hex}.log"
        log_path = safe_join(pkg, log_ref)
        env = {"AIDF_EXECUTION_ID": pkg.name, "AIDF_SNAPSHOT": target.snapshot,
               "AIDF_COMMIT": target.commit, "AIDF_PLAN_REVISION": target.plan_revision}
        if target.task_id is not None:
            env.update(AIDF_TASK_ID=target.task_id, AIDF_ATTEMPT_ID=str(target.attempt_id))
        with _resource_guard(resources[name]):
            try:
                stable = target_for(ctx, load_state(pkg)) == target
            except AidfError:
                stable = False
            if not stable:
                results.append({"step": name, "status": "not_executed"})
                break
            summary = run_step(ctx, step, log_path, env, timeout, checkout=target.checkout)
        summary.update(step_sha256=validation_step_sha(step, timeout), log_ref=log_ref, snapshot_ref=target.snapshot)
        results.append(summary)
        failed = failed or summary["status"] != "passed"
    return results


def _save_bound(ctx: Ctx, pkg: Path, target: ValidationTarget, target_for, profile: str,
                steps: list[dict], resources: dict, results: list[dict]) -> bool:
    checked_state = load_state(pkg)
    try:
        fresh = make_ctx(ctx.root)
        target_profile, current_steps = _bound_plan(fresh, pkg, checked_state, target.task_id)
        current_by_name = {step["name"]: validation_step_sha(step) for step in current_steps}
        stale = (target_for(fresh, checked_state) != target or target_profile != profile
                 or any(current_by_name.get(step["name"]) != validation_step_sha(step) for step in steps)
                 or any(_physical_resource(fresh, step.get('_source_profile', profile), step.get('_source_step', step['name']))
                        != resources[step['name']] for step in steps))
    except AidfError:
        stale = True
    with mutate(pkg) as state:
        if state["revision"] != checked_state["revision"]:
            # Concurrent runs on other task attempts can append evidence without changing this target.
            if target.task_id:
                previous = checked_state["tasks"].get(target.task_id, {})
                current = state["tasks"].get(target.task_id, {})
                fields = ("phase", "current_attempt", "attempt_history", "plan_contract_sha256")
            else:
                previous, current = checked_state["integration"], state["integration"]
                fields = ("branch", "commit", "tree", "worktree", "intent")
            stale = (stale or state["plan_revision"] != checked_state["plan_revision"]
                     or state["status"] != checked_state["status"]
                     or state["manifest_sha256"] != checked_state["manifest_sha256"]
                     or any(previous.get(key) != current.get(key) for key in fields))
        holder = state["integration"] if target.task_id is None else state["tasks"].get(target.task_id)
        for summary in results:
            if summary["status"] == "not_executed":
                continue
            entry = {key: value for key, value in summary.items()
                     if key in ("step", "step_sha256", "status", "exit_code", "tests_total", "tests_failed",
                                "tests_skipped", "duration_seconds", "log_ref")}
            if stale:
                entry.update(status="interrupted", stale=True, observed_status=summary["status"])
                summary["stale"] = True
            if holder is not None:
                holder["evidence"].append({**entry, **target.identity(), "profile": profile, "at": now_iso()})
            if target.task_id is not None and holder is not None:
                for attempt in holder["attempt_history"]:
                    if attempt["attempt_id"] == target.attempt_id and attempt["plan_revision"] == target.plan_revision:
                        attempt["evidence_refs"].append(summary["log_ref"])
                        break
        result = "stale" if stale else "passed" if all(step["status"] == "passed" for step in results) else "failed"
        record(state, "validation", target.task_id, profile=profile, result=result, **{
            key: value for key, value in target.identity().items() if key != "task_id"
        })
    return stale
