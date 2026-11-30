# Codex compatibility

From the framework checkout,
run `./install.sh --version <reviewed-commit> --target /path/to/smoke-project`.
Record the installed `source_revision` and the Codex version with the results.

## Minimum version

**Codex CLI 0.149.0** or newer.

| Capability | Since |
|---|---|
| Repository skills in `.agents/skills/<name>/SKILL.md` | 0.94.0 |
| Custom agent files `.codex/agents/*.toml` | 0.115.0 |
| Multi-agent v2 stable | 0.145.0 |
| Agent files limited to bounded overrides (current semantics) | 0.149.0 |

`aidf doctor` checks the installed `codex --version`.

## Agents

- Discovered from `.codex/agents/**/*.toml` in the project (also `~/.codex/agents/`); the
  `name` field identifies the agent. The project must be trusted, otherwise its agents do
  not load.
- Required fields: `name`, `description`, `developer_instructions`. The framework uses only
  these; it sets no `model` so that spawn-time selection works (an agent-file `model`
  cannot be overridden at spawn).
- Keys such as `sandbox_mode`, `approval_policy` or `mcp_servers` in agent files are
  ignored by Codex. Use the runtime's actual checkout capability and confirm cwd
  separately from the declared assignment.

**Consequence:** reviewer "read-only" and worker "do not query the provider" rules are
behavioural instructions, not isolation. The only real capability restriction an agent file
can express is disabling features such as `[features] shell_tool = false`, which a reviewer
cannot use because it needs `git diff`. Projects needing hard isolation must run reviews in
a separate sandboxed session or worktree.

## Subagent tools

Read the tool descriptions on the target surface and pass the role from
`spawn.agent_type` through its role selector. Use the surface's fresh-context
argument where available. See [session management](SESSION_MANAGEMENT.md) for
the shared lifecycle. The stock agent TOMLs leave model selection
to the project mapping and runtime. Record the actual model and reasoning when
the surface exposes them. Confirm the actual absolute cwd and branch before registering
an Increment attempt. A surface that cannot establish the assigned worktree identity
leaves the reservation unregistered. Track open runtime threads separately from the
configured project cap, including idle sessions.

| Operation | Multi-agent v2 | Multi-agent v1 |
|---|---|---|
| Spawn | `spawn_agent` with `fork_turns: "none"` | `spawn_agent` with `fork_context: false` |
| Follow up | `followup_task` / `send_message` | `send_input` |
| Wait | `wait_agent` | `wait_agent` |
| Close | Ends with the parent | `close_agent` |
| Resume | Follow up with the open agent | `resume_agent` |

## Skills

`SKILL.md` front matter `name` (max 64 chars) and `description` (required; catalog shows at
most 1024 chars). Codex lists name/description up front and loads the body when the skill is
used, which matches the framework's progressive loading. Invoke explicitly with
`$skill-name`.

## Session logs

`$CODEX_HOME/sessions/YYYY/MM/DD/rollout-*.jsonl`; subagents have their own files with
`session_meta.source.subagent`. Used by `aidf metrics` (`METRICS.md`).

## Verification for 2.0

Run the installed fixtures on the exact candidate. The suite checks schema 2, worktree
reservations, merge recovery, review and validation. A runtime smoke test additionally
verifies overlapping worker sessions with distinct cwd and branch, reuse after a
confirmed stop, and actual loading of the installed Ponytail and assigned project skills.
Use the reported runtime capability to choose the project's effective parallel limit.

## Historical verification for 1.0

Run `python3 -m unittest discover -s tests -v`. The suite covers the installed
helper and synthetic execution and metrics fixtures. It also checks install,
update, rollback, and .NET/Unity example routing. Fixture checks use real Git
commits and synthetic project data.

| Check | Observed result |
|---|---|
| Local CLI version | `codex-cli 0.172.0` |
| Local feature flags | `multi_agent=true`, `multi_agent_v2=false` |
| Local trust and skill discovery | `config/read` showed `trust_level=trusted` for the temporary project. `skills/list` returned all seven enabled framework skills. |
| Local role discovery | The agent TOMLs passed syntax and fixture checks. The stdio app-server accepted skill and configuration queries. This probe found no `agents/list` method. Runtime discovery of custom roles remains pending. |
| Collaboration tool on the implementation surface | `spawn_agent` exposes `model`, `reasoning_effort` and `fork_turns`. Follow-up uses `followup_task(target, message)`. The available spawn tool has no `agent_type` field. |
| Live delegated turns | Pending on a surface with custom role selection and an approved model budget. |

The setup checks used local metadata and fixtures. Unity, .NET project builds,
external provider operations and model-backed delegation each require their own
runtime verification.

## Bounded model-backed smoke test

Use one disposable consumer project and a small budget approved for that surface.

1. Check the runtime role catalog for all five framework roles. Record the
   actual role selector, fresh-context argument and follow-up command.
2. Put a harmless marker in the parent context. Start `worker-strong` in a fresh
   context using a role selected by the runtime. Send a tiny brief with a fixed
   response request. Keep the marker out of the brief. Ask the worker whether
   it can identify the marker and inspect the result.
3. Start a distinct reviewer. Send each agent one short follow-up using its
   existing ID. Verify the worker and reviewer IDs differ. Compare the runtime's
   reported model and reasoning with the assignment where those fields are available.
4. Record results by check. Leave unobservable fields pending and report any
   missing role or fresh-context capability before the pilot.

## Pilot and release decision

The technical fixture checks support a local release candidate. Start the
controlled pilot once the target surface passes the bounded delegation smoke.
Start with a small correction to a domain rule with a deterministic regression
test. Use Direct as the baseline and a Standalone package for the framework run.
For Increment, use a small task graph with independent work and a dependent task plus a cross-task check. Compare it with the project's ordinary execution flow for that change.
Use separate sessions and clean worktrees from the same base. Keep the criteria
and validation scope equal within each comparison.

Record the task, difficulty, mode, revision, contributing session IDs, start
before planning and accepted snapshot or result. Include fixes, reviews,
escalations, and blocked or abandoned attempts. Compare total and cached tokens,
first-pass review rate and coverage limitations. See [measurement instructions](METRICS.md).

Record results before making claims about token savings or recommending model,
reuse or batch changes. Record the exact tested commit in the release notes.
