"""Run explicitly selected checks and report fresh results, without workflow state."""

import fcntl
import glob
import hashlib
import json
import os
import re
import signal
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .common import AidfError


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


MAX_ERRORS = 10
MAX_MESSAGE = 300
ERROR_LINE = re.compile(r"error|fail|exception|panic|fatal", re.IGNORECASE)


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


def run_step(root: Path, step: dict, log_path: Path, timeout: int | None) -> dict:
    report_cfg = step.get("report")
    previous = _report_files(root, report_cfg["path"]) if report_cfg else None
    run = step["run"]
    argv = ["bash", "-c", run] if isinstance(run, str) else list(run)
    result_file = log_path.with_suffix(".result.json")
    result_file.unlink(missing_ok=True)
    env = os.environ.copy()
    env.update({"AIDF_RESULT_FILE": str(result_file), "AIDF_PROJECT_ROOT": str(root)})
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
            data = {**data, **report}
        warnings.extend(report_warnings)
    if status == "passed" and (warnings or incomplete):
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


@contextmanager
def resource_lock(resource):
    if not resource:
        yield
        return
    folder = Path.home() / '.cache/aidf/validation-resources'
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = hashlib.sha256(resource.encode()).hexdigest()
    with (folder / f'{key}.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def run_validation(root, profiles, profile, names, timeout, keep_going):
    if profile not in profiles:
        raise AidfError(f'unknown validation profile: {profile!r}', available=sorted(profiles))
    steps = profiles[profile]
    if missing := set(names) - steps.keys():
        raise AidfError('unknown validation steps', steps=sorted(missing))
    if timeout is not None and timeout <= 0:
        raise AidfError('timeout must be a positive number of seconds')
    selected = [s for label, s in steps.items() if not names or label in names]
    if not selected:
        raise AidfError('no validation steps selected')
    folder = Path(tempfile.mkdtemp(prefix='aidf-validation-'))
    records = []
    for step in selected:
        log = folder / (step['name'] + '.log')
        with resource_lock(step['resource']):
            record = run_step(root, step, log, timeout)
        records.append({**record, 'log_ref': str(log)})
        if record['status'] == 'interrupted' or (record['status'] != 'passed' and not keep_going):
            break
    return {'ok': len(records) == len(selected) and all(r['status'] == 'passed' for r in records),
            'profile': profile, 'steps': records}
