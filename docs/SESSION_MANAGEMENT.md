# Session management

Session reuse, handovers, checkpoints and resume. Codex specifics: `CODEX_COMPATIBILITY.md`.

## Native subagent operations

Agents are Codex subagents. Tool names depend on the runtime's multi-agent version:

| Operation | multi-agent v2 (current models) | multi-agent v1 |
|---|---|---|
| spawn | `spawn_agent` (`task_name`, `message`, `agent_type`, `model`, `reasoning_effort`, `fork_turns`) | `spawn_agent` (`message`, `agent_type`, `model`, `reasoning_effort`, `fork_context`) |
| follow-up | `followup_task` / `send_message` (`target`) | `send_input` (`target`) |
| wait | `wait_agent` | `wait_agent` |
| close | none - sessions end with the parent | `close_agent` |
| resume | follow-up to an existing agent | `resume_agent` |

Rules:

- Use the role from `spawn.agent_type` with the runtime's role parameter. If the
  runtime cannot select the required role, report that limitation.
- Request a fresh context. Use `fork_turns: "none"` where available or turn off
  `fork_context` on surfaces that expose it.
- Map the brief's model and reasoning to the supported runtime arguments. Confirm
  what the runtime actually selected when the surface reports it.
- Use only the tools the runtime actually offers. If subagents are unavailable, the main
  session cannot provide independent review; block and report instead of self-reviewing.

Record every session the orchestrator creates:
`aidf session <exec> --task <task> --role worker|reviewer --id <agent id/path> --model <m> --reasoning <r>`.
Workstream mapping `workstream -> active worker session` lives in the execution state.

## Handovers

Messages carry references, not content:

```text
Implement task T03 of INC-001. Brief:
<YAML brief from `aidf task INC-001 T03 start`>
```

```text
Resolve findings R01-F01 and R01-F02 from
the integration review artifact for the new T03 attempt.
```

Returns are short YAML blocks (see implement-task and review-task skills); details are in
result and review files, which the orchestrator never retells.

## Increment worker reuse and recovery

The project shares a slot lock across its Git worktrees. Reservations, active
workers, active fix workers and open reviews count toward the project limit.
Idle sessions still count against the runtime's open-session limit. Supply the
confirmed runtime cap and open-session count using `--runtime-limit` and `--open-sessions`.
Use `--reuse-session ID` only after confirming the writer is idle and that the
runtime can assign the session the new checkout. Record its confirmed new cwd
on registration. The helper also checks the recorded profile, plan and context.

A repeated `start` returns the same reservation and asks for runtime
reconciliation. Confirm the attempt marker, session and cwd with the runtime.
Recognize an existing verified assignment through `session`; an unknown spawn
retains the slot. If the runtime confirms the writer is gone or never started,
block or unblock the attempt with `--writer-stopped`, then start a fresh attempt.
The prior branch, committed and uncommitted changes, and artifact references
stay available. `checkpoint` writes an attempt-specific snapshot of the
handoff and current branch, HEAD and local paths.

Use `aidf resume <exec>` to inspect the recorded attempts and finish a pending
integration. It can advance a clean checkout from the saved previous HEAD
or checkpoint the exact candidate already present. A divergent HEAD or dirty
integration checkout blocks recovery. The package's pause prevents fresh
reservations while retaining attempts.

Increment lock order is project slots, checkout writer guard where required,
integration branch where required, then short package-state writes. Git and
external runtime or validation calls never require the package-state lock.
Standalone keeps its writer and validation lock ordering.

## Standalone worker reuse

For related tasks, `next` and `start` use the same reuse check. The workstream and
agent must match, and explicit model and reasoning requirements must match recorded
runtime values after fallback. With an inherited default, reuse can keep a session
that originally inherited that setting. The helper cannot tell whether the runtime's
default changed after the session started. An explicitly mapped model with no
recorded actual model requires a fresh session or an updated registration.

A compatible worker gets a short message for its own fix. A replacement gets the
specification and context references, validation steps, findings and checkpoint.
Start a new session (minimal checkpoint, same retry budget) when:

- the task belongs to an unrelated system;
- a different model or reasoning profile is needed that the runtime cannot change in place;
- the session holds much irrelevant or confusing context from earlier attempts;
- technical contracts changed significantly;
- escalation (`escalate` clears the task's worker session).

No fixed token threshold is used for reuse decisions before real measurements exist.

## Reviewer reuse

Register the reviewer after `review-start` and before recording a verdict. A returned
`reuse_session` or explicit `review-start --session ID` already binds the round.
For a batch, register the reviewer once against any member after starting the
batch review. For integration, use
`aidf session <exec> --role integration-reviewer --id <session-id>`.

The helper compares the recorded IDs with active worker sessions and previous
workers on the reviewed tasks. Use the actual runtime session ID throughout.
The CLI trusts the ID supplied by the orchestrator. The session bound to a round
is retained even if the active session is closed. To replace a reviewer, restart
the review after resubmission or start a new integration round.

## Standalone checkpoints

The execution state is saved atomically after every transition. For a fresh session,
`aidf checkpoint <exec> <task>` writes `execution/checkpoints/<task>.yaml` with phase,
result/review references, outstanding findings, attempts, snapshot, touched files and next
action. Give the new session the checkpoint path plus the task brief. `block` and `escalate`
write a checkpoint automatically.

## Standalone resume after interruption

`aidf resume <exec>`:

1. loads the state and verifies package identity;
2. verifies framework and schema compatibility;
3. verifies the approved plan revision matches the executed one;
4. inspects Git (HEAD, current snapshot) and flags tasks whose code changed after
   submission/review (`stale_evidence_tasks`);
5. lists recorded sessions - verify they still exist in the runtime;
6. returns the first unfinished steps.

Check session availability in the runtime before following up. If a worker is
unavailable, clear its active registration with `aidf session <exec> --close <id>`.
For a task already implementing or fixing, `aidf checkpoint <exec> <task>` returns
a replacement brief without taking another fix attempt. Register the replacement
and carry on with that attempt. If the reviewer for an open round is unavailable,
resubmit and start a replacement review. For a batch, resubmit the members
together. Recover stale snapshots through resubmission and review.

## Prompt caching and compaction

Codex prompt caching is automatic; stable instructions and small role-specific context make
it effective. Keep automatic compaction; do not force compaction after each task. There are
no hard token limits that could cut off legitimate complex work.
