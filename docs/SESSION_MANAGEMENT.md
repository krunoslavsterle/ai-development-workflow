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

- Always pass `agent_type` (role name) explicitly.
- Never inherit the parent conversation: v2 `fork_turns: "none"` (its default is `"all"`),
  v1 leave `fork_context` false (default).
- Pass `model` and `reasoning_effort` from the helper's `spawn` block. The generic agent
  files lock no model, so these spawn parameters are effective. If the runtime rejects them
  or no model is mapped, the helper output says so; report it, do not assume.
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
.agent-work/increments/INC-001/execution/reviews/T03-R01.md for task T03.
```

Returns are short YAML blocks (see implement-task and review-task skills); details are in
result and review files, which the orchestrator never retells.

## Worker reuse

When the next task is in the same workstream with the same worker and reasoning, `aidf next`
and `start` return `reuse_session`: send the new task reference to that session. The same
worker fixes its own findings. Workers are not closed after each turn.

Start a new session (minimal checkpoint, same retry budget) when:

- the task belongs to an unrelated system;
- a different model or reasoning profile is needed that the runtime cannot change in place;
- the session holds much irrelevant or confusing context from earlier attempts;
- technical contracts changed significantly;
- escalation (`escalate` clears the task's worker session).

No fixed token threshold is used for reuse decisions before real measurements exist.

## Reviewer reuse

Every task gets a reviewer session independent of all worker sessions (`aidf session`
refuses to register a worker session as reviewer). The same reviewer handles all re-reviews
of that task while useful and available; afterwards it can be closed.

## Checkpoints

The execution state is saved atomically after every transition. For a fresh session,
`aidf checkpoint <exec> <task>` writes `execution/checkpoints/<task>.yaml` with phase,
result/review references, outstanding findings, attempts, snapshot, touched files and next
action. Give the new session the checkpoint path plus the task brief. `block` and `escalate`
write a checkpoint automatically.

## Resume after interruption

`aidf resume <exec>`:

1. loads the state and verifies package identity;
2. verifies framework and schema compatibility;
3. verifies the approved plan revision matches the executed one;
4. inspects Git (HEAD, current snapshot) and flags tasks whose code changed after
   submission/review (`stale_evidence_tasks`);
5. lists recorded sessions - verify they still exist in the runtime;
6. returns the first unfinished steps.

Completed steps are never repeated. A session that cannot be resumed is replaced by a new
one with the checkpoint; never claim that earlier context survived. Earlier test results are
never presented as valid for a new snapshot: evidence is bound to its snapshot, and gates
only accept evidence for the current one. Stale tasks are rebound with `resubmit` and
reviewed again.

## Prompt caching and compaction

Codex prompt caching is automatic; stable instructions and small role-specific context make
it effective. Keep automatic compaction; do not force compaction after each task. There are
no hard token limits that could cut off legitimate complex work.
