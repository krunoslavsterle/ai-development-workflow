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
import re
import signal
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from .common import AidfError, now_iso, safe_join
from .packages import Ctx, load_prepared_plan, locate, validation_guard
from .state import load_state, mutate, package_gate_steps, record, validation_step_sha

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
    total, failed = data.get("tests_total"), data.get("tests_failed")
    ints_ok = all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in (total, failed) if v is not None)
    if not ints_ok or (isinstance(total, int) and isinstance(failed, int) and failed > total):
        warnings.append("invalid result data ignored (test counts)")
    else:
        if total is not None:
            result["tests_total"] = total
        if failed is not None:
            result["tests_failed"] = failed
    errors = data.get("errors")
    if errors is not None:
        if isinstance(errors, list) and all(isinstance(e, dict) for e in errors):
            result["errors"] = [{"test": str(e.get("test", ""))[:200], "message": str(e.get("message", ""))[:MAX_MESSAGE]}
                                for e in errors[:MAX_ERRORS]]
        else:
            warnings.append("invalid result data ignored (errors)")
    return result, warnings


def _parse_junit(root: Path, pattern: str) -> tuple[dict, list[str]]:
    files = sorted(glob.glob(str(root / pattern), recursive=True))
    if not files:
        return {}, [f"report not found: {pattern}"]
    total = failed = 0
    errors = []
    try:
        for file in files:
            tree = ET.parse(file)
            for case in tree.iter("testcase"):
                total += 1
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
    return {"tests_total": total, "tests_failed": failed, **({"errors": errors} if errors else {})}, []


def _excerpt(log_path: Path) -> list[str]:
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    body = [line for line in lines if not line.startswith("# aidf:")]
    matches = [line.strip()[:MAX_MESSAGE] for line in body if ERROR_LINE.search(line)]
    return matches[:20] if matches else [line[:MAX_MESSAGE] for line in body[-10:]]


def run_step(ctx: Ctx, step: dict, log_path: Path, env_extra: dict, timeout: int | None) -> dict:
    run = step["run"]
    argv = ["bash", "-c", run] if isinstance(run, str) else list(run)
    result_file = log_path.with_suffix(".result.json")
    result_file.unlink(missing_ok=True)
    env = os.environ.copy()
    env.update({"AIDF_RESULT_FILE": str(result_file), "AIDF_PROJECT_ROOT": str(ctx.root), **env_extra})
    limit = step["timeout_seconds"] if timeout is None else timeout
    log_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    status, exit_code = "failed", None
    with open(log_path, "w", encoding="utf-8") as log:
        log.write(f"# aidf: step={step['name']} started={now_iso()} timeout={limit}s (stdout and stderr combined)\n")
        log.write(f"# aidf: command={run!r}\n")
        log.flush()
        try:
            proc = subprocess.Popen(argv, cwd=ctx.root, env=env, stdout=log, stderr=subprocess.STDOUT,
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
    if step.get("report"):
        report, report_warnings = _parse_junit(ctx.root, step["report"]["path"])
        data = {**report, **data} if report else data
        warnings.extend(report_warnings)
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
                   timeout: int | None) -> dict:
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

