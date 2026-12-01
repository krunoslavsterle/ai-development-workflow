# Agent definitions

The four AIDF role profiles each have one source in `agents/<name>.yaml`.
The main session orchestrates using the shared workflow skills. Install and update
render both native files from the selected Git pin and track them in the same
managed manifest. Edit the YAML source when changing a framework agent. Define
project-specific roles separately as [project extensions](EXTENSIONS.md).

| Source field | Codex `.codex/agents/<name>.toml` | Pi `.pi/agents/<name>.md` |
|---|---|---|
| `name`, `description` | TOML fields | YAML frontmatter |
| `instructions` | `developer_instructions` | Markdown body |
| Optional `model`, `reasoning` | `model`, `model_reasoning_effort` | `model`, `thinking` |
| `skills` | Shared discovery with `skills.config` disabling unassigned AIDF skills | `skills` selects from shared discovery |

Use a role name matching the YAML filename and list assigned skill directory names
from `skills/`. Use a YAML block scalar for multiline instructions. A stock profile
inherits model selection from the project's dispatch profile or the runtime default.
An optional source model is one model ID and must be available in the target runtime.
Supported shared reasoning values are `minimal`, `low`, `medium`, `high` and `xhigh`.
The selected model must support the requested effort. See [model selection](MODEL_SELECTION.md).

Both runtimes discover `.agents/skills/`. Planner and both workers use the pinned
Ponytail skill in full. Codex inherits the parent's catalog, preserves discovery
of project skills and disables unassigned AIDF skills for each role.
Pi child definitions inherit project context such as
`AGENTS.md` and select only their assigned skills. The main session's native catalog
can still list Ponytail through shared discovery. AIDF assigns it to Planner and
Worker roles. Project skills assigned to a worker remain explicit paths in its brief.

For an external documentation provider, install and update add the server named
in `documentation.external.mcp_server` to the Pi planner's local tools as an
`mcp:<server>` selector. Configure the server and its credentials in Pi. The planner
uses the provider protocol to read source material and publish authorized plan changes.
Execution status updates belong to the orchestrator.

## Runtime compatibility

Trust the project in your runtime. Pi delegation requires the
[`pi-subagents` extension](https://github.com/nicobailon/pi-subagents/blob/main/docs/agents.md).
The installer manages agent files and shared skills. Pi package installation and
runtime settings are project or operator concerns.

- Codex role selection and fresh-context options vary by surface. See
  [Codex compatibility](CODEX_COMPATIBILITY.md) and the
  [native agent schema](https://learn.chatgpt.com/docs/agent-configuration/subagents).
- Pi loads the shared skill directories through
  [native discovery](https://docs.pi.dev/latest/skills) and supports project context
  and explicit skill selection in fresh child sessions. A forked child can inherit
  the parent's entire prompt, including its skill catalog. The AIDF workflow
  requests fresh context for new assignments.
- AIDF session registration still requires the runtime's actual identity, checkout,
  model and effort when applicable. Pi child run IDs and Codex thread IDs belong
  to their own runtime. Full parallel execution, stop and resume still require
  testing with real packages. Token and cost metrics read Codex rollouts only.
  See [session management](SESSION_MANAGEMENT.md) and [metrics](METRICS.md).

## Smoke test results

In a disposable project, Codex CLI 0.172.0 delegated fresh turns to the generated
planner and reviewer. The planner reported `plan-increment` and `ponytail` in
its project skill catalog and the reviewer reported `review-task`.

Pi 1.7.0 with `pi-subagents` 0.90.0 discovered all four generated roles and the
eight shared skills. Each fresh child sent its role instructions, project
`AGENTS.md` and assigned skills to a local test endpoint. Only the planner and
workers sent Ponytail. This probe used a simulated provider response.
