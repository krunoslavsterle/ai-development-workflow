"""Lean task progress on the existing provider sync queue (no remote client)."""

from .common import AidfError, now_iso, sha256_bytes
from .state import record


STATUSES = ("planned", "active", "implemented", "done")


def progress_preflight(manifest: dict) -> list[str]:
    contract = manifest["source"].get("progress_sync")
    options = contract.get("status_options") if isinstance(contract, dict) else None
    if (not isinstance(options, dict) or set(options) != set(STATUSES)
            or not all(isinstance(v, str) and v.strip() for v in options.values())
            or len(set(options.values())) != len(STATUSES)
            or not isinstance(contract.get("schema_ref"), str) or not contract["schema_ref"].strip()):
        return ["Lean external progress requires an approved project or pilot schema with Planned, Active, Implemented and Done; "
                "verify or migrate it before recording source.progress_sync."]
    tasks = manifest.get("tasks")
    refs = [t.get("source_ref") if isinstance(t, dict) else None for t in tasks] if isinstance(tasks, list) else []
    if not all(isinstance(ref, str) and ref.strip() for ref in refs) or len(set(refs)) != len(refs):
        return ["Lean external progress requires a distinct existing source_ref for each task row"]
    return []


def transition(state: dict, task_id: str, status: str, commit: str | None, *, completed_at: str | None = None) -> None:
    lean = state.get("lean")
    if not lean:
        return
    task = state["tasks"][task_id]
    progress = {"status": status, "commit": commit, "completed_at": completed_at}
    if task.get("progress") == progress:
        return
    task["progress"] = progress
    if not (contract := lean.get("progress_sync")):
        return
    rows = [s for s in state["pending_sync"] if s.get("progress") and s["task"] == task_id]
    for row in rows:
        if row["status"] == "pending":
            row["status"] = "superseded"
    sync_id = f"SYNC-{len(state['pending_sync']) + 1:03d}"
    target = task["source_ref"]
    key = sha256_bytes(f"{target}\n{state['execution_id']}\n{state['created_at']}\n{task_id}\n{sync_id}".encode())
    desired = {**progress, "status": contract["status_options"][status], "operation": key}
    state["pending_sync"].append({"id": sync_id, "task": task_id, "item": f"publish {status}",
                                  "target": target, "progress": desired, "status": "pending", "at": now_iso()})
    record(state, "sync-add", task_id, sync=sync_id)


def check(state: dict, item: dict, observed: dict | None) -> str:
    if item["status"] == "superseded":
        return "discard"
    if item["status"] == "done":
        return "confirmed"
    if not isinstance(observed, dict) or observed.get("target") != item["target"]:
        raise AidfError("read the exact provider row and supply its state with --observed before synchronization")
    actual = {field: observed.get(field) for field in item["progress"]}
    if actual == item["progress"]:
        return "acknowledge"
    prior = [row for row in state["pending_sync"] if row["task"] == item["task"] and row.get("progress")]
    prior = prior[:prior.index(item)]
    # A superseded operation may have reached the provider before its local acknowledgement.
    # Never accept a predecessor older than the last confirmed write for this row.
    last_done = max((i for i, row in enumerate(prior) if row["status"] == "done"), default=-1)
    expected = [row["progress"] for row in prior[max(0, last_done):]]
    if last_done == -1:
        planned = state["lean"]["progress_sync"]["status_options"]["planned"]
        expected.append({"status": planned, "commit": None, "completed_at": None, "operation": None})
    if actual not in expected:
        raise AidfError("provider progress conflicts with the checkpoint; reconcile before writing", actual=actual,
                        target=item["target"])
    return "write"
