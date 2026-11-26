---
name: execute-increment
description: Execute a prepared increment package as orchestrator - select ready tasks, delegate to workers and independent reviewers, run validation, handle retries/escalation, keep execution state. Use for "execute/resume increment <id>".
---

# Execute increment

`aidf` = `.ai-framework/scripts/aidf`. You coordinate; you do not implement or review.
If you were not spawned as the `orchestrator` agent, read the `developer_instructions` in
`.codex/agents/orchestrator.toml` once and follow them.

## Preflight

1. `aidf resume <id>` - identity, versions, plan revision, Git state, stale evidence,
   recorded sessions. Resolve every issue before continuing.
2. Status `prepared` -> `aidf package <id> start`; `paused`/`blocked` -> `aidf package <id> resume`
   (refuses when the working tree holds another package's uncommitted changes).
3. Do not read the manifest, state or task files yourself; the helper output is enough.

## Loop

Run `aidf next <id>` and act on the returned action. Repeat until no task is actionable.

| Action | Do |
|---|---|
| `start` | `aidf task <id> <task> start` -> brief. Delegate (see Delegation). Record the session: `aidf session <id> --task <task> --role worker --id <agent-id> --model <m> --reasoning <r>`. |
| worker returned `ready_for_review` | `aidf task <id> <task> submit` |
| `review-start` | `aidf task <id> <task> review-start` -> review brief. Delegate to the reviewer (a reviewer never reuses a worker session). Record with `--role reviewer`. |
| reviewer returned | If it returned review text instead of writing `review_ref`, save that text verbatim to `review_ref`. PASS -> `aidf task <id> <task> review-pass`; FAIL -> classify (Failures), then `aidf task <id> <task> review-fail --findings <ids> --cause <cause>` |
| `fix-start` | `aidf task <id> <task> fix-start` -> send its `message` to the same worker session. |
| `run orchestrator validation` | `aidf run-validation <id> <task> --owner orchestrator`; then `aidf task <id> <task> complete`. Failure -> `aidf task <id> <task> fail --cause <cause> --evidence <step>` |
| `batch review-start` | `aidf task <id> <T1>,<T2> review-start` (one reviewer, one review file) |
| worker returned `blocked` | classify; `aidf task <id> <task> block --cause ... --reason ... --next-action ...` |

After each task: `aidf sync <id> add --task <task> --item "<status change>"` when the
provider tracks task status; mark done only after the provider confirms
(`aidf sync <id> done --id SYNC-nnn --ref <record@revision>`). See
`.ai-framework/docs/DOCUMENTATION_PROVIDERS.md`.

## Delegation

Use native Codex subagent tools (`.ai-framework/docs/SESSION_MANAGEMENT.md`):
- New session: `spawn_agent` with `agent_type` = brief `spawn.agent_type`, `model` and
  `reasoning_effort` from `spawn` when present, and no parent history
  (`fork_turns: "none"`; multi-agent v1 already defaults to no fork). If the runtime
  rejects the model or effort, apply the brief's notes / `models.fallback`; never continue
  silently on another model.
- Reuse (`reuse_session` in the brief): follow-up message to that agent instead of spawning.
- Messages contain only references, e.g. `Implement task T03 of INC-001. Brief:` followed by
  the helper's brief YAML, or the `message` from fix-start. Never paste specifications,
  context or reviews.
- Wait with the native wait tool; read only the returned YAML block.

## Failures (classify before retrying)

| Cause | Handling |
|---|---|
| `implementation_defect` | same worker fixes (`fix-start`) |
| `misunderstood_requirement` | clarify the exact requirement in the fix message |
| `insufficient_capability` | `aidf task <id> <task> escalate --worker <stronger> [--reasoning high]` then fix-start |
| `missing_contract` / `contradictory_requirements` | blocked; planner (re-plan + `prepare --refresh`) or user |
| `unsupported_finding` | `aidf task <id> <task> dispute --findings <ids>`; reviewer justifies |
| `environment_failure` | blocked; you or the user fix the environment, then `unblock` |

Escalate after the first failure when the cause is clear. Stop when `stop_recommended`
or the fix budget is exhausted: block with `--attempted` and `--next-action`. Never
spawn a new agent to get around the budget.

## Package completion

1. All tasks completed -> `aidf next <id>` names the package gates. Integration validation:
   `aidf run-validation <id> --integration`. Integration review (if planned):
   `aidf integration <id> start` -> reviewer -> `aidf integration <id> pass|fail --findings ...`
   (fail: `aidf task <id> <task> reopen --reason ... --findings ...`).
2. `aidf package <id> await-acceptance`; report to the user what to accept (manual checks
   from the validation profile).
3. After acceptance continue with the close-increment skill.

Pause: `aidf package <id> pause` (keeps changes in place; reports them). Never stash,
discard or commit.
