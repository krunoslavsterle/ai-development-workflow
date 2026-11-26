# Codex compatibility

Facts verified against the Codex CLI source at tag `rust-v0.172.0` (November 2026) and
its release notes. Not yet verified by running Codex against this framework; see "Runtime
verification" below.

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
  ignored by Codex. Subagents inherit the parent's sandbox, approval policy, working
  directory and MCP tools.

**Consequence:** reviewer "read-only" and worker "do not query the provider" rules are
behavioural instructions, not isolation. The only real capability restriction an agent file
can express is disabling features such as `[features] shell_tool = false`, which a reviewer
cannot use because it needs `git diff`. Projects needing hard isolation must run reviews in
a separate sandboxed session or worktree.

## Subagent tools

See `SESSION_MANAGEMENT.md` for the v1/v2 tool table. Important defaults:

- v2 `spawn_agent` forks the **whole parent conversation** unless `fork_turns: "none"` is
  passed - the framework always passes it.
- `agent_type` must be passed explicitly (the tool description tells models to omit it
  otherwise).
- Model precedence: agent file > spawn `model`/`reasoning_effort` >
  `agents.default_subagent_model`/`default_subagent_reasoning_effort` > parent.
- `[agents] max_depth` (v1) limits nesting; the template sets `1` (main session -> workers
  and reviewers).

## Skills

`SKILL.md` front matter `name` (max 64 chars) and `description` (required; catalog shows at
most 1024 chars). Codex lists name/description up front and loads the body when the skill is
used, which matches the framework's progressive loading. Invoke explicitly with
`$skill-name`.

## Session logs

`$CODEX_HOME/sessions/YYYY/MM/DD/rollout-*.jsonl`; subagents have their own files with
`session_meta.source.subagent`. Used by `aidf metrics` (`METRICS.md`).

## Runtime verification checklist

Automated tests cover the helper, installer and contracts with fixtures. Before relying on
the framework in a project, run these smoke checks with a real Codex runtime and record
the results:

1. Agent discovery: `/agents` (or ask Codex to list agent types) shows the five agents.
2. Skill discovery: `/skills` lists the seven framework skills.
3. Model mapping: `aidf model worker-weak --reasoning medium`, spawn with those parameters,
   compare with `aidf metrics` (`model_mismatches`).
4. Delegation: spawn `worker-strong` with `fork_turns: "none"`; confirm the child does not
   see the parent conversation.
5. Worker follow-up and reviewer follow-up on existing sessions.
6. Context isolation: the worker reads only the brief's paths.
7. Resume: interrupt the main session, start a new one, run `aidf resume <exec>`.

Non-interactive smoke runs: `codex exec --json -C <project> "<prompt>"` (JSONL events
include `collab_tool_call` items for subagent activity).
