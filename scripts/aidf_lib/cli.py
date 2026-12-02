"""Command-line interface of the deterministic helper (`aidf`).

Output is compact YAML (or JSON with --json). Exit codes: 0 success,
1 refused/failed check, 2 usage error.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from json import JSONDecodeError, loads

from . import framework_version, gitops
from .common import AidfError, dump, load_yaml_file
from .config import BUILTIN_AGENTS, CONFIG_REL, check_config_files, find_project_root, validate_config
from .models import spawn_parameters
from .packages import (
    Ctx, cleanup, closeout, init_increment, init_standalone, locate, make_ctx, new_id, package_event,
    prepare, status_summary, sync_event, validate_package,
)
from .review import integration_review
from .state import FAILURE_CAUSES, TASK_EVENTS, load_state
from .tasks import (
    checkpoint_cmd, diff_cmd, next_tasks, resume_cmd, set_session, snapshot_cmd,
    task_event, task_info,
)

MIN_CODEX = (0, 149, 0)


def _csv(value: str | None) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aidf", description="AI Development Framework deterministic helper.")
    parser.add_argument("--root", help="project root (default: auto-detect)")
    parser.add_argument("--json", action="store_true", help="JSON output instead of YAML")
    parser.add_argument("--version", action="version", version=f"aidf {framework_version()}")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="check environment, configuration and installation")
    cfg = sub.add_parser("config", help="project configuration")
    cfg.add_argument("action", choices=["validate"])

    init = sub.add_parser("init", help="create a package skeleton from templates")
    init_sub = init.add_subparsers(dest="mode", required=True)
    inc = init_sub.add_parser("increment")
    inc.add_argument("execution_id", nargs="?", help="increment id (default: generated INC-<date>-<hex>)")
    inc.add_argument("--title")
    inc.add_argument('--legacy-package', action='store_true', help='create an old gated package instead of optional notes')
    run = sub.add_parser('run', help='run an explicit build/test command in the current checkout; no package or state')
    run.add_argument('argv', nargs=argparse.REMAINDER, help='-- executable and arguments')
    note = sub.add_parser('note', help='append an observation; no workflow state')
    note.add_argument('execution_id'); note.add_argument('text')
    notes = sub.add_parser('notes', help='read optional checkout-local notes')
    notes.add_argument('execution_id')
    inc.add_argument("--small", action="store_true", help="single context.md instead of context/")
    sa = init_sub.add_parser("standalone")
    sa.add_argument("--title", required=True)
    sa.add_argument("--slug")
    for mode in (inc, sa):
        mode.add_argument("--metrics-since", help="ISO timestamp for the start of measured work")

    nid = sub.add_parser("new-id", help="generate a unique execution id")
    nid.add_argument("mode", choices=["increment", "standalone"])

    prep = sub.add_parser("prepare", help="validate a planned package and create/refresh its execution state")
    prep.add_argument("execution_id")
    prep.add_argument("--refresh", action="store_true", help="apply an approved plan revision")

    val = sub.add_parser("validate", help="validate package structure, manifest and state")
    val.add_argument("execution_id")
    val.add_argument("--draft", action="store_true", help="inspect routing and final checks before approval")

    st = sub.add_parser("status", help="package list, or minimal status of one package")
    st.add_argument("execution_id", nargs="?")

    nxt = sub.add_parser("next", help="next actionable step(s)")
    nxt.add_argument("execution_id")
    nxt.add_argument("--all", action="store_true")

    info = sub.add_parser("info", help="resolved configuration and state of one task")
    info.add_argument("execution_id")
    info.add_argument("task", nargs="?")

    task = sub.add_parser("task", help="task transition: aidf task <exec> [<task>[,<task>]] <event>")
    task.add_argument("execution_id")
    task.add_argument("args", nargs="+", metavar="[TASKS] EVENT")
    task.add_argument("--findings", help="comma-separated finding IDs")
    task.add_argument("--cause", choices=sorted(FAILURE_CAUSES))
    task.add_argument("--reason")
    task.add_argument("--next-action")
    task.add_argument("--attempt", type=int, help="task attempt ID")
    task.add_argument("--cancel-intent", action="store_true", help="cancel an unapplied merge intent while blocking its attempt")
    task.add_argument("--runtime-limit", type=int, help="confirmed runtime session ceiling")
    task.add_argument("--open-sessions", type=int, help="confirmed count of open runtime sessions")
    task.add_argument("--reuse-session", help="verified idle runtime session that can adopt the assigned cwd")
    task.add_argument("--writer-stopped", action="store_true", help="runtime confirmed the previous writer relinquished the checkout")
    task.add_argument("--attempted", help="attempted solutions (block)")
    task.add_argument("--worker")
    task.add_argument("--reasoning")
    task.add_argument("--session", help="reviewer session id (review-start)")
    task.add_argument("--full", action="store_true", help="force a full re-review (review-start)")
    task.add_argument("--evidence", help="failed validation step name (fail)")
    task.add_argument("--by", type=int, help="extend-budget amount")

    ses = sub.add_parser("session", help="record or close agent sessions")
    ses.add_argument("execution_id")
    ses.add_argument("--task")
    ses.add_argument("--role", choices=["worker", "reviewer", "integration-reviewer", "planner", "orchestrator", "main"], default="worker")
    ses.add_argument("--id", dest="session_id")
    ses.add_argument("--model")
    ses.add_argument("--reasoning")
    ses.add_argument("--close", metavar="SESSION_ID")
    ses.add_argument("--writer-stopped", action="store_true", help="runtime confirmed the Lean writer stopped")
    ses.add_argument("--attempt", type=int)
    ses.add_argument("--cwd", help="absolute working directory confirmed by the runtime")
    ses.add_argument("--review-id", help="current integration review ID")

    pkg = sub.add_parser("package", help="package lifecycle event")
    pkg.add_argument("execution_id")
    pkg.add_argument("event", choices=["start", "pause", "resume", "block", "await-acceptance", "accept", "reopen"])
    pkg.add_argument("--reason")
    pkg.add_argument("--next-action")
    pkg.add_argument("--ref", help="acceptance reference")
    pkg.add_argument("--manual-check", action="append", default=[], help="confirmed manual verification")
    pkg.add_argument("--allow-conflicts", action="store_true",
                     help="start although other packages have uncommitted changes (user decision)")

    integ = sub.add_parser("integration", help="package-level integration review")
    integ.add_argument("execution_id")
    integ.add_argument("action", choices=["start", "pass", "fail", "reconcile"])
    integ.add_argument("--findings")
    integ.add_argument("--review-id")
    integ.add_argument("--reviewer-stopped", action="store_true")
    integ.add_argument("--reason")
    integ.add_argument("--session", help="expected bound reviewer session ID")
    integ.add_argument("--runtime-limit", type=int)
    integ.add_argument("--open-sessions", type=int)

    finding = sub.add_parser("finding", help="verify or consult on a final integration review finding")
    finding.add_argument("execution_id")
    finding.add_argument("finding_id")
    finding.add_argument("action", choices=["red", "green", "consult", "withdraw", "amend"])
    finding.add_argument("--spec", help="package-relative repair specification")
    finding.add_argument("--approval-ref", help="user approval of the repair specification")
    finding.add_argument("--task", help="repair participant requesting a consultation")
    finding.add_argument("--attempt", type=int, help="assigned worker fix attempt")
    finding.add_argument("--command", dest="verification_command", help="test or verification command")
    finding.add_argument("--expect", help="text identifying the expected test failure")
    finding.add_argument("--timeout", type=int)
    finding.add_argument("--session", help="original reviewer session ID")
    finding.add_argument("--reference", help="reference to the consultation request or withdrawal reply")

    sync = sub.add_parser("sync", help="documentation synchronization records")
    sync.add_argument("execution_id")
    sync.add_argument("action", choices=["add", "done", "list", "check"])
    sync.add_argument("--observed", help="JSON read-back of a Lean progress row")
    sync.add_argument("--item")
    sync.add_argument("--task")
    sync.add_argument("--id", dest="sync_id")
    sync.add_argument("--ref")

    snap = sub.add_parser("snapshot", help="capture the working-tree snapshot id")
    snap.add_argument("execution_id", nargs="?")
    snap.add_argument("task", nargs="?")

    diff = sub.add_parser("diff", help="task-scoped changed files between snapshots")
    diff.add_argument("execution_id")
    diff.add_argument("task", nargs="?")
    diff.add_argument("--from", dest="base")
    diff.add_argument("--to", dest="target")
    diff.add_argument("--patch", action="store_true", help="write the patch to the package logs")

    run = sub.add_parser("run-validation", help="run configured validation and record evidence")
    run.add_argument("execution_id", nargs="?", help="omit for Direct Mode")
    run.add_argument("task", nargs="?")
    run.add_argument("--profile")
    run.add_argument("--step", action="append", default=[])
    run.add_argument("--owner", choices=["worker", "orchestrator", "reviewer", "closeout"])
    run.add_argument("--integration", action="store_true")
    run.add_argument("--attempt", type=int, help="current worker attempt")
    run.add_argument("--candidate", help="integration candidate commit")
    run.add_argument("--keep-going", action="store_true")
    run.add_argument("--timeout", type=int)

    chk = sub.add_parser("checkpoint", help="write a minimal task checkpoint for a fresh session")
    chk.add_argument("execution_id")
    chk.add_argument("task", nargs="?")

    res = sub.add_parser("resume", help="resume preflight after interruption")
    res.add_argument("execution_id")

    close = sub.add_parser("closeout", help="verify gates, retain evidence and metrics, mark completed")
    close.add_argument("execution_id")
    close.add_argument("--architecture", required=True, choices=["updated", "unchanged"])
    close.add_argument("--note")
    close.add_argument("--override", action="store_true", help="close an increment on an explicit user decision despite unmet gates")
    close.add_argument("--reason", help="user decision and reason for --override")

    clean = sub.add_parser("cleanup", help="remove a closed-out package (or an explicitly abandoned one)")
    clean.add_argument("execution_id")
    clean.add_argument("--abandon", action="store_true")
    clean.add_argument("--confirm", metavar="EXECUTION_ID")
    clean.add_argument("--dry-run", action="store_true", help="show disposable artifacts and preserved worktrees")

    met = sub.add_parser("metrics", help="aggregate usage metrics for a package")
    met.add_argument("execution_id", nargs="?")
    met.add_argument("--session", action="append", help="stable session ID for Direct mode; repeat for each session")
    met.add_argument("--since", help="ISO timestamp; default: configured start or package creation")
    met.add_argument("--until", help="ISO acceptance timestamp for Direct mode")

    mod = sub.add_parser("model", help="resolve spawn parameters for an agent")
    mod.add_argument("agent")
    mod.add_argument("--reasoning", default=None)
    return parser


def _doctor(args) -> dict:
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"check": name, "ok": ok, **({"detail": detail} if detail else {})})

    add("python>=3.11", sys.version_info >= (3, 11), sys.version.split()[0])
    add("git", shutil.which("git") is not None)
    codex = shutil.which("codex")
    if codex:
        try:
            out = subprocess.run([codex, "--version"], capture_output=True, text=True, timeout=20).stdout
            match = re.search(r"(\d+)\.(\d+)\.(\d+)", out)
            version = tuple(int(x) for x in match.groups()) if match else None
            add("codex>=0.149.0", bool(version and version >= MIN_CODEX), out.strip())
        except (OSError, subprocess.TimeoutExpired) as exc:
            add("codex>=0.149.0", False, str(exc))
    else:
        add("codex>=0.149.0", False, "codex not found on PATH (helpers work without it)")
    add("pi", shutil.which("pi") is not None, "Pi delegation uses the pi-subagents extension")
    try:
        root = find_project_root(args.root)
    except AidfError as exc:
        add("project", False, exc.message)
        return {"ok": False, "framework_version": framework_version(), "checks": checks}
    raw = load_yaml_file(root / CONFIG_REL)
    cfg, errors, warnings = validate_config(raw)
    add("project.yaml", not errors, "; ".join(errors[:5]))
    try:
        gitops.repo_toplevel(root)
        add("git repository", True)
    except AidfError as exc:
        add("git repository", False, exc.message)
    for agent in BUILTIN_AGENTS:
        for rel in (f".codex/agents/{agent}.toml", f".pi/agents/{agent}.md"):
            if not (root / rel).is_file():
                add(f"agent {agent}", False, f"missing {rel}")
    skills = ("plan-increment", "execute-increment", "execute-standalone", "implement-task", "review-task",
              "close-increment", "close-standalone", "ponytail")
    missing = [s for s in skills if not (root / ".agents" / "skills" / s / "SKILL.md").is_file()]
    add("skills", not missing, ", ".join(missing))
    if not errors:
        exec_dir = cfg["execution"]["directory"].rstrip("/")
        ignored = subprocess.run(["git", "check-ignore", "-q", f"{exec_dir}/probe"], cwd=root).returncode == 0
        add(f"{exec_dir}/ ignored by git", ignored or not (root / exec_dir).exists(),
            "" if ignored else "create it with `aidf status` or add it to .gitignore")
        warnings.extend(check_config_files(root, cfg))
    result = {"ok": all(c["ok"] for c in checks if c["check"] not in ("codex>=0.149.0", "pi")),
              "framework_version": framework_version(), "project_root": str(root), "checks": checks}
    if warnings:
        result["warnings"] = warnings
    return result


def _task_args(values: list[str]) -> tuple[list[str], str]:
    if len(values) == 1:
        return [], values[0]
    if len(values) == 2:
        return _csv(values[0]), values[1]
    raise AidfError("usage: aidf task <exec> [<task>[,<task>]] <event>")


def dispatch(args) -> dict:
    if args.command == "doctor":
        return _doctor(args)
    if args.command == 'run':
        import subprocess
        command = args.argv[1:] if args.argv[:1] == ['--'] else args.argv
        if not command:
            raise AidfError('supply a command after run --')
        try:
            # Keep JSON output parseable while streaming the child output live.
            code = subprocess.run(command, cwd=args.root or '.', stdout=sys.stderr).returncode
        except OSError as exc:
            raise AidfError(f'could not start command: {exc}') from exc
        return {'ok': code == 0, 'exit_code': code, 'command': command}
    if args.command in ('note', 'notes') or (args.command == 'init' and args.mode == 'increment' and not args.legacy_package):
        from .notebook import notebook
        return notebook(args.root or '.', args.execution_id, title=getattr(args, 'title', None),
                        note=getattr(args, 'text', None), show=args.command == 'notes')
    root = find_project_root(args.root)
    if args.command == "config":
        raw = load_yaml_file(root / CONFIG_REL)
        _cfg, errors, warnings = validate_config(raw)
        if not errors:
            warnings = warnings + check_config_files(root, _cfg)
        return {"ok": not errors, "errors": errors, "warnings": warnings}
    ctx: Ctx = make_ctx(root)
    cmd = args.command
    if cmd == "init":
        if args.mode == "increment":
            return {"ok": True, **init_increment(ctx, args.execution_id, args.title, args.small, args.metrics_since)}
        return {"ok": True, **init_standalone(ctx, args.title, args.slug, args.metrics_since)}
    if cmd == "new-id":
        return {"ok": True, "execution_id": new_id(ctx, "INC" if args.mode == "increment" else "S")}
    if cmd == "prepare":
        return prepare(ctx, args.execution_id, args.refresh)
    if cmd == "validate":
        return validate_package(ctx, args.execution_id, draft=args.draft)
    if cmd == "status":
        return status_summary(ctx, args.execution_id)
    if cmd == "next":
        return next_tasks(ctx, args.execution_id, args.all)
    if cmd == "info":
        return task_info(ctx, args.execution_id, args.task)
    if cmd == "task":
        tasks, event = _task_args(args.args)
        if event not in TASK_EVENTS:
            raise AidfError(f"unknown task event '{event}'", events=sorted(TASK_EVENTS))
        opts = {"findings": _csv(args.findings) if args.findings is not None else None, "cause": args.cause, "reason": args.reason,
                "next_action": args.next_action, "attempted": args.attempted, "worker": args.worker,
                "reasoning": args.reasoning, "session": args.session, "full": args.full,
                "evidence": args.evidence, "by": args.by, "attempt": args.attempt,
                "runtime_limit": args.runtime_limit, "open_sessions": args.open_sessions,
                "reuse_session": args.reuse_session, "writer_stopped": args.writer_stopped,
                "cancel_intent": args.cancel_intent}
        return task_event(ctx, args.execution_id, tasks, event, opts)
    if cmd == "session":
        return set_session(ctx, args.execution_id, args.task, args.role, args.session_id, args.model,
                           args.reasoning, args.close, attempt=args.attempt, cwd=args.cwd, review_id=args.review_id,
                           writer_stopped=args.writer_stopped)
    if cmd == "package":
        return package_event(ctx, args.execution_id, args.event, reason=args.reason, next_action=args.next_action,
                             ref=args.ref, manual_checks=args.manual_check, allow_conflicts=args.allow_conflicts)
    if cmd == "integration":
        return integration_review(ctx, args.execution_id, args.action,
                                  {"findings": _csv(args.findings) if args.findings is not None else None,
                                   "runtime_limit": args.runtime_limit, "open_sessions": args.open_sessions,
                                   "review_id": args.review_id, "reviewer_stopped": args.reviewer_stopped,
                                   "reason": args.reason, "session": args.session})
    if cmd == "finding":
        from .findings import finding_event
        return finding_event(ctx, args.execution_id, args.finding_id, args.action,
                             {**vars(args), "command": args.verification_command})
    if cmd == "sync":
        try:
            observed = loads(args.observed) if args.observed else None
        except JSONDecodeError as exc:
            raise AidfError("--observed requires a JSON object") from exc
        if args.observed and not isinstance(observed, dict):
            raise AidfError("--observed requires a JSON object")
        return sync_event(ctx, args.execution_id, args.action, item=args.item, task=args.task,
                          sync_id=args.sync_id, ref=args.ref, observed=observed)
    if cmd == "snapshot":
        return snapshot_cmd(ctx, args.execution_id, args.task)
    if cmd == "diff":
        return diff_cmd(ctx, args.execution_id, args.task, args.base, args.target, args.patch)
    if cmd == "run-validation":
        from .validation import run_validation
        identity = {}
        if args.attempt is not None:
            identity["attempt"] = args.attempt
        if args.candidate is not None:
            identity["candidate"] = args.candidate
        return run_validation(ctx, args.execution_id, args.task, profile=args.profile, steps=args.step,
                              owner=args.owner, integration=args.integration, keep_going=args.keep_going,
                              timeout=args.timeout, **identity)
    if cmd == "checkpoint":
        return checkpoint_cmd(ctx, args.execution_id, args.task)
    if cmd == "resume":
        return resume_cmd(ctx, args.execution_id)
    if cmd == "closeout":
        if args.override != bool((args.reason or "").strip()):
            raise AidfError("manual closeout requires both --override and --reason")
        return closeout(ctx, args.execution_id, args.architecture, args.note, override_reason=args.reason if args.override else None)
    if cmd == "cleanup":
        return cleanup(ctx, args.execution_id, abandon=args.abandon, confirm=args.confirm, dry_run=args.dry_run)
    if cmd == "metrics":
        from .metrics import collect, collect_direct
        if args.session:
            if args.execution_id:
                raise AidfError("metrics takes either a package ID or --session for Direct mode")
            return {"ok": True, **collect_direct(ctx, args.session, args.since, args.until)}
        if not args.execution_id or args.until is not None:
            raise AidfError("specify a package ID, or use --session with --since and --until")
        pkg, _ = locate(ctx, args.execution_id)
        return {"ok": True, **collect(ctx, pkg, load_state(pkg), args.since)}
    if cmd == "model":
        from .config import agent_role, model_profile
        if agent_role(ctx.cfg, args.agent) is None:
            if args.agent == "orchestrator":
                raise AidfError("The main session orchestrates. Configure its model and reasoning in the runtime's project settings.")
            raise AidfError(f"unknown agent: {args.agent}")
        reasoning = args.reasoning or model_profile(ctx.cfg, args.agent)["plan_reasoning"] or ctx.cfg["models"]["default_reasoning"]
        return {"ok": True, **spawn_parameters(ctx, args.agent, reasoning)}
    raise AidfError(f"unknown command: {cmd}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = dispatch(args)
    except AidfError as exc:
        result = {"ok": False, "error": exc.message, **exc.details}
    except KeyboardInterrupt:
        result = {"ok": False, "error": "interrupted"}
    print(dump(result, as_json=args.json))
    return 0 if result.get("ok") else 1
