"""Usage measurement: deterministic aggregation of workflow statistics and Codex session logs.

Token usage is read from local Codex rollout files
($CODEX_HOME/sessions/YYYY/MM/DD/rollout-*.jsonl). The format is not a stable
public contract, so parsing is defensive and every number states its method:

* `token_usage_record` lines are per-response deltas, de-duplicated by
  `response_id` (forked sessions copy parent lines).
* Otherwise `event_msg/token_count` lines are used. Their `total_token_usage`
  is cumulative, so only `last_token_usage` (one response) is summed, and
  copies are de-duplicated by timestamp and cumulative total.

`output_tokens` already includes `reasoning_output_tokens`, and
`input_tokens` already includes `cached_input_tokens`; neither is added twice.
Phase attribution uses state history time windows and is always "estimated".
"""

from __future__ import annotations

import json
import os
from datetime import timedelta
from pathlib import Path

from .common import parse_iso, now_iso
from .packages import Ctx

FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens", "total_tokens")


def _empty() -> dict:
    return {key: 0 for key in FIELDS}


def _add(acc: dict, usage: dict) -> None:
    for key in FIELDS:
        value = usage.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            acc[key] += int(value)


def codex_home(ctx: Ctx) -> Path:
    configured = ctx.cfg["metrics"].get("codex_home")
    if configured:
        return Path(os.path.expanduser(configured))
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _iter_rollouts(home: Path, since) -> list[Path]:
    files = []
    for sub in ("sessions", "archived_sessions"):
        base = home / sub
        if not base.is_dir():
            continue
        for path in base.rglob("rollout-*.jsonl"):
            try:
                if since is None or path.stat().st_mtime >= since.timestamp() - 86400:
                    files.append(path)
            except OSError:
                continue
    return sorted(files)


def parse_rollout(path: Path) -> dict:
    """Extract session metadata and per-response usage deltas from one rollout file."""
    meta: dict = {"file": path.name, "models": set(), "events": [], "rate_limits": []}
    records: list[dict] = []
    counts: list[dict] = []
    try:
        handle = open(path, "r", encoding="utf-8", errors="replace")
    except OSError:
        return meta
    with handle:
        for line in handle:
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(item, dict):
                continue
            kind, payload, ts = item.get("type"), item.get("payload") or {}, item.get("timestamp")
            if not isinstance(payload, dict):
                continue
            if kind == "session_meta" and "id" not in meta:
                meta["id"] = payload.get("id")
                meta["cwd"] = payload.get("cwd")
                source = payload.get("source")
                sub = source.get("subagent") if isinstance(source, dict) else None
                spawn = sub.get("thread_spawn") if isinstance(sub, dict) else None
                meta["subagent"] = bool(sub)
                meta["parent_id"] = payload.get("parent_thread_id") or (spawn or {}).get("parent_thread_id")
                meta["agent_role"] = payload.get("agent_role") or (spawn or {}).get("agent_role")
                meta["agent_path"] = payload.get("agent_path") or (spawn or {}).get("agent_path")
                meta["agent_nickname"] = payload.get("agent_nickname") or (spawn or {}).get("agent_nickname")
                meta["forked_from_id"] = payload.get("forked_from_id")
            elif kind == "turn_context" and isinstance(payload.get("model"), str):
                meta["models"].add(payload["model"])
                meta["last_model"] = payload["model"]
                meta["last_effort"] = payload.get("effort") or payload.get("reasoning_effort")
            elif kind == "token_usage_record":
                usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else None
                if usage and payload.get("response_id"):
                    records.append({"key": f"r:{payload['response_id']}", "at": ts, "usage": usage,
                                    "model": meta.get("last_model")})
            elif kind == "event_msg" and payload.get("type") == "token_count":
                info = payload.get("info") or {}
                last, total = info.get("last_token_usage"), info.get("total_token_usage")
                if isinstance(last, dict) and isinstance(total, dict):
                    key = f"t:{ts}:{total.get('total_tokens')}:{total.get('input_tokens')}"
                    counts.append({"key": key, "at": ts, "usage": last, "model": meta.get("last_model")})
                limits = payload.get("rate_limits")
                if isinstance(limits, dict):
                    meta["rate_limits"].append({"at": ts, **{
                        name: (limits.get(name) or {}).get("used_percent")
                        for name in ("primary", "secondary") if isinstance(limits.get(name), dict)}})
    meta["events"] = records if records else counts
    meta["method"] = "token_usage_record" if records else ("token_count" if counts else None)
    return meta


def _within(path_value: str | None, root: Path) -> bool:
    if not path_value:
        return False
    try:
        Path(path_value).resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _windows(state: dict) -> dict:
    """Time windows per task for implementation/fix and per review."""
    windows = {"worker": [], "reviewer": []}
    open_work: dict[str, tuple] = {}
    for event in state["history"]:
        task, at = event.get("task"), parse_iso(event.get("at"))
        if event["event"] in ("start", "fix-start") and task:
            open_work[task] = ("initial_implementation" if event["event"] == "start" else "fix_implementation", at)
        elif event["event"] in ("submit", "resubmit") and task in open_work:
            phase, begin = open_work.pop(task)
            windows["worker"].append((begin, at, phase))
    for task in state["tasks"].values():
        for review in task["reviews"]:
            begin, end = parse_iso(review.get("started_at")), parse_iso(review.get("finished_at"))
            phase = "initial_review" if review.get("type") == "full" and review["id"] == "R01" else (
                "delta_review" if review.get("type") == "delta" else "full_rereview")
            windows["reviewer"].append((begin, end, phase))
    for review in state["integration"]["reviews"]:
        windows["reviewer"].append((parse_iso(review.get("started_at")), parse_iso(review.get("finished_at")),
                                    "integration_review"))
    return windows


def _phase_for(at, role: str, state: dict, windows: dict, prepared_at, closing_at) -> str:
    if at is None:
        return "unattributed"
    if prepared_at and at < prepared_at:
        return "planning_and_package_generation"
    if role in ("worker", "reviewer"):
        for begin, end, phase in windows[role]:
            if begin and at >= begin and (end is None or at <= end):
                return phase
        return f"{role}_other"
    if closing_at and at >= closing_at:
        return "closeout"
    return "orchestration"


def _workflow_stats(state: dict) -> dict:
    tasks = state["tasks"].values()
    reviewed = [t for t in tasks if any(r.get("verdict") in ("PASS", "FAIL") for r in t["reviews"])]
    first_pass = [t for t in reviewed
                  if next(r["verdict"] for r in t["reviews"] if r.get("verdict") in ("PASS", "FAIL")) == "PASS"]
    return {
        "tasks_total": len(state["tasks"]),
        "accepted_tasks": sum(1 for t in tasks if t["phase"] == "completed"),
        "review_cycles": sum(1 for t in tasks for r in t["reviews"] if r.get("verdict") in ("PASS", "FAIL")),
        "fix_attempts": sum(t["attempts"]["fix"] for t in tasks),
        "escalations": sum(t["attempts"]["escalations"] for t in tasks),
        "blocked_tasks": sum(1 for t in tasks if t["phase"] == "blocked"),
        "first_pass_review_rate": round(len(first_pass) / len(reviewed), 3) if reviewed else None,
        "integration_reviews": len(state["integration"]["reviews"]),
    }


def collect(ctx: Ctx, pkg: Path, state: dict, since: str | None = None) -> dict:
    created = parse_iso(_init_time(pkg) or state.get("created_at"))
    start = parse_iso(since) if since else created
    end = parse_iso(now_iso())
    prepared_at = parse_iso(next((e["at"] for e in state["history"] if e["event"] == "prepare"), None))
    closing_at = parse_iso(next((e["at"] for e in state["history"]
                                 if e["event"] in ("await-acceptance", "closeout")), None))
    result: dict = {
        "execution_id": state["execution_id"], "mode": state["mode"], "status": state["status"],
        "framework_version": state["framework_version"], "collected_at": now_iso(),
        "window": {"start": start.isoformat() if start else None, "end": end.isoformat()},
        "duration_seconds": int((end - created).total_seconds()) if created else None,
        "workflow": _workflow_stats(state),
    }
    home = codex_home(ctx)
    if not home.is_dir():
        result["tokens"] = {"status": "unavailable", "reason": f"Codex home not found ({home.name})"}
        return result

    recorded: dict[str, str] = {}
    requested: dict[str, str] = {}
    for task in state["tasks"].values():
        if task.get("worker_session"):
            recorded[task["worker_session"]] = "worker"
            if task.get("actual_model"):
                requested[task["worker_session"]] = task["actual_model"]
        if task.get("reviewer_session"):
            recorded[task["reviewer_session"]] = "reviewer"
    for info in state["sessions"]["workstreams"].values():
        recorded.setdefault(info.get("session_id"), "worker")
        if info.get("model"):
            requested.setdefault(info.get("session_id"), info["model"])
    for other in state["sessions"]["other"]:
        recorded.setdefault(other.get("session_id"), other.get("role", "main"))

    windows = _windows(state)
    seen: set[str] = set()
    totals = _empty()
    by_model: dict[str, dict] = {}
    by_phase: dict[str, dict] = {}
    sessions = 0
    calls = 0
    methods = set()
    mismatches = []
    limits = []
    for path in _iter_rollouts(home, start - timedelta(hours=1) if start else None):
        meta = parse_rollout(path)
        ids = {meta.get("id"), meta.get("agent_path"), meta.get("agent_nickname")} - {None}
        role = next((recorded[i] for i in ids if i in recorded), None)
        if role is None:
            if not _within(meta.get("cwd"), ctx.root):
                continue
            agent_role = meta.get("agent_role") or ""
            role = "reviewer" if "review" in agent_role else ("worker" if meta.get("subagent") else "main")
        counted = False
        for event in meta["events"]:
            at = parse_iso(event.get("at"))
            if at is None or (start and at < start) or at > end or event["key"] in seen:
                continue
            seen.add(event["key"])
            counted = True
            calls += 1
            _add(totals, event["usage"])
            model = event.get("model") or "unknown"
            _add(by_model.setdefault(model, _empty()), event["usage"])
            phase = _phase_for(at, role, state, windows, prepared_at, closing_at)
            _add(by_phase.setdefault(phase, _empty()), event["usage"])
        if counted:
            sessions += 1
            methods.add(meta["method"])
            limits.extend(meta["rate_limits"])
            for sid in ids:
                if sid in requested and meta.get("last_model") and requested[sid] != meta["last_model"]:
                    mismatches.append({"session": sid, "requested": requested[sid], "actual": meta["last_model"]})
    if not calls:
        result["tokens"] = {"status": "unavailable", "reason": "no matching Codex usage records in the window"}
        return result
    totals["uncached_input_tokens"] = totals["input_tokens"] - totals["cached_input_tokens"]
    result["tokens"] = {
        "status": "measured", "method": sorted(m for m in methods if m),
        "note": "output_tokens include reasoning_output_tokens; input_tokens include cached_input_tokens",
        "sessions": sessions, "model_calls": calls, "totals": totals, "by_model": by_model,
        "by_phase": {"attribution": "estimated", **by_phase},
    }
    if mismatches:
        result["tokens"]["model_mismatches"] = mismatches
    result["cost"] = _cost(ctx, by_model)
    if limits:
        first, last = limits[0], limits[-1]
        result["subscription_usage"] = {"note": "rate-limit window usage percent reported by Codex; "
                                                "separate from token cost", "first": first, "last": last}
    return result


def _cost(ctx: Ctx, by_model: dict) -> dict:
    pricing = ctx.cfg["metrics"].get("pricing") or {}
    if not pricing:
        return {"status": "unavailable", "reason": "metrics.pricing not configured"}
    total = 0.0
    missing = []
    for model, usage in by_model.items():
        price = pricing.get(model)
        if not isinstance(price, dict):
            missing.append(model)
            continue
        uncached = usage["input_tokens"] - usage["cached_input_tokens"]
        total += (uncached * float(price.get("input", 0)) + usage["cached_input_tokens"] *
                  float(price.get("cached_input", price.get("input", 0))) +
                  usage["output_tokens"] * float(price.get("output", 0))) / 1_000_000
    out = {"status": "estimated" if not missing else "partial", "api_cost_estimate": round(total, 4),
           "currency": ctx.cfg["metrics"].get("currency", "USD")}
    if missing:
        out["unpriced_models"] = missing
    return out


def _init_time(pkg: Path) -> str | None:
    path = pkg / "execution" / "init.json"
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("created_at")
    except (OSError, json.JSONDecodeError):
        return None
