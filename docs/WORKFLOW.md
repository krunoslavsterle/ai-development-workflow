# Workflow

## Current increment workflow

The user invokes planning, execution and review manually, with the selected model in each session. Execute directly without orchestration or subagents in the checkout the user opened. The user alone creates or switches branches and worktrees. Validate the combined candidate, then use `review-increment` in a separate session for independence, and obtain required acceptance. No CLI command is mandatory. Git is the record of code, and actual test outputs and reviewer findings are evidence. Native commands remain fully supported even when a helper fails. Optional checkout-local notes do not own work or authorize transitions. See the installed plan-, execute- and close-increment skills for this default.

## Historical managed protocol

Increment package instructions below apply only to existing or explicitly legacy packages, not to the current workflow. Standalone and Direct remain available.

The generic development workflow of the AI Development Framework: modes, roles, gates,
sources of truth and context rules. Procedures live in the skills; contracts live in the
other reference documents. Read this document when choosing or changing a mode.

## Principles

1. Context on demand - load a document only when the current step needs it.
2. Deterministic operations first - `aidf` (`.ai-framework/scripts/aidf`) does ids,
   validation, state, snapshots, validation runs, metrics and cleanup.
3. AI reasoning only where judgment is needed: planning, implementation, review, failure
   classification.
4. Put planner analysis in shared context files. Reuse a compatible idle session only
   after confirming its assigned checkout and runtime profile.
5. Optimize total cost until an accepted result (including failed attempts), never by
   skipping mandatory gates.
6. Never invent requirements, results or validation evidence.

## Modes

Choose the simplest mode that still produces a quality result. The user may choose the mode
explicitly. Read-only research or advice starts no workflow.

| Mode | Use for | Artifacts | Agents |
|---|---|---|---|
| Direct | Small, clear change: minor bug fix, configuration, text, simple UI tweak, small doc change | none | the current session |
| Standalone | Self-contained significant change outside an increment: refactor, complex bug fix, standalone feature, optimization | `.agent-work/standalone/<id>-<slug>/` with `task.md` | worker, reviewer (if required), planner only if complex |
| Increment | Planned unit with several related tasks | `.agent-work/increments/<id>/` with plan, context, tasks, manifest | planner, orchestrator, workers, reviewers |

Selection criteria: complexity, scope, risk, number of technical responsibilities, required
validation and approval procedures.

In every mode, the approved functional scope, requirements, restrictions, security contracts and mandatory project gates are binding. Suggested paths and implementation steps are not. The implementer can change necessary files or adapt the solution within scope without a new approval, plan, package or session. In Direct mode this does not create a package or trigger a mode change by itself.

### Direct Mode rules

- No planner, orchestrator, package or provider task.
- Still apply every project rule: coding standards, security rules, required validation
  (`aidf run-validation --profile <profile>`, logs under `.agent-work/logs/`) and, when the
  project requires independent review for all changes, a reviewer subagent.
- If the change turns out significantly larger (several responsibilities, unclear design,
  risky state changes), stop and switch to Standalone: create the task with
  `aidf init standalone`, write what you already learned into `task.md`, continue with the
  execute-standalone skill. Do not discard useful context.

### Standalone Mode

Short local task specification (front matter carries routing), targeted analysis, one
worker, independent review when required, validation, retry/escalation, checkpoint,
closeout, cleanup. No workstreams, no increment manifest, no online task unless the project
requires one.

### Increment Mode

1. Plan the dependency graph and task responsibilities. Pin specifications, project
   references, skills, checks and the Git baseline. Suggest likely files if useful.
2. Approve the plan according to project policy, then validate and prepare the canonical
   package. Start it from the coordinating checkout.
3. Reserve ready tasks up to the available project and runtime slots. Record the attempt,
   worktree and branch before dispatch. Register the actual worker session and cwd.
4. Validate each committed attempt in its assigned worktree. Submit and integrate it.
   The integration checkpoint releases its dependents.
5. Open one full independent review and run the configured final candidate checks.
   Route code blockers to their owning tasks. Confirm the test or procedure evidence
   for each fix on the integrated candidate and repeat affected checks.
6. Record required user acceptance, complete provider sync and retain evidence before
   safe cleanup.

Prefer a fresh main session per increment. See the `execute-increment` skill for
the installed CLI commands. Standalone continues to use its task-level review, and
Direct uses applicable project checks.

## Roles

| Role | Agent | Owns | Never |
|---|---|---|---|
| Planner | `planner` | analysis, plan, tasks, context, package | implements project code, makes unapproved product decisions |
| Orchestrator | Main session | preflight, delegation, state, validation runs, retries, sync, closeout | implements or reviews when those roles are required, retells reports |
| Worker | `worker-weak`, `worker-strong`, project worker extensions | implementation decisions within functional scope, tests, worker validation, result file | changes functional scope or contracts without approval, re-plans, queries the provider |
| Reviewer | `reviewer`, project reviewer extensions | independent decision and findings for the assigned candidate or Standalone task | edits code, re-plans |

Role instructions describe agent behaviour. Enforce access and isolation through the
harness and the assigned checkout. See [runtime compatibility](AGENT_DEFINITIONS.md).

## Gates (enforced by `aidf`)

| Gate | Enforced at |
|---|---|
| Valid configuration and manifest, verified Git baseline | `aidf prepare`, `aidf validate` |
| Plan approval reference (if required) | `aidf prepare`, `aidf package start` |
| Single writer per working tree | `aidf package start/resume`, writer-dependent transitions |
| Dependencies integrated and a slot available | Increment `aidf task ... start` or `fix-start` |
| One independent final review and verified resolutions for its blockers | Increment package gate |
| Independent task review on the current snapshot when required | Standalone `aidf task ... complete` |
| Required checks on the bound attempt or final candidate | Increment submit and package gates |
| Required checks on the current snapshot | Standalone completion and package gates |
| Fix budget | `aidf task ... fix-start` |
| Final candidate gates, required acceptance and provider synchronization | `aidf package ... await-acceptance`, `aidf closeout` |
| Only closed-out packages are removed | `aidf cleanup` |

Agent status messages are claims. Only evidence recorded by `aidf` satisfies a gate.

## Sources of truth

| Information | Authoritative place |
|---|---|
| Product requirements and decisions | project requirements (local docs or external provider) |
| Architecture | `docs/architecture/` (ARCHITECTURE, SYSTEM_MAP, systems/, decisions/) |
| Task status (when tracked externally) | configured documentation provider |
| Approved plan for execution | the execution package (derived, temporary) |
| Runtime progress | `execution/state.json` (via `aidf` only) |
| Code and tests | Git |
| Evidence and metrics after closeout | `retention.evidence_dir`, `retention.metrics_dir` |

The execution workspace (`.agent-work/`, Git-ignored) is temporary. Normal Increment closeout
archives the relevant results and removes clean worktrees and ignored generated outputs by
default. Keep temporary drafts under the canonical package's `execution/scratch/` so they
are removed with it. See [cleanup and retention](HELPER.md).

## Execution workspace

- One directory per package: `increments/<id>/` or `standalone/<id>-<slug>/`. No global
  `active/` directory. Several unfinished packages may coexist.
- Agents receive explicit package/task paths and must not scan `.agent-work/`, load other
  packages, all tasks, all reviews or complete logs. The orchestrator may read minimal
  metadata of other packages (`aidf status`) for conflict checks.
- Each Increment has one integration worktree and an isolated worktree for each worker
  attempt. The coordinator owns state and Git integration. On interruption, it resumes the
  saved exact merge candidate or records the discrepancy with the existing work preserved.
- Worker, fix and review assignments consume project slots. Open idle sessions still count
  against the runtime's thread allowance. The main orchestrator remains outside the
  project limit.
- Cleanup protects existing worktree data, including ignored output. Preserve needed
  artifacts and remove confirmed disposable output before retrying cleanup.

## Progressive context loading

| Level | When | Content |
|---|---|---|
| L0 bootstrap | session start | `AGENTS.md`, the agent's role instructions, skill descriptions |
| L1 procedure | while performing an activity | the assigned skill; a referenced section of one reference document; the project's validation instructions |
| L2 task | for a concrete task | task specification, required context, optional context when needed, targeted source, scoped diff, relevant findings |

A document's existence is not a reason to read it. Reviewers do not read planning or
installation documents; workers do not read model selection; the orchestrator does not
study system internals.

## Instruction ownership

| Place | Contains |
|---|---|
| `AGENTS.md` (project) | minimal project entry information and global rules |
| `.codex/agents/*.toml`, `.pi/agents/*.md` | generated role responsibilities and constraints |
| `SKILL.md` | activity procedure |
| `.ai-framework/docs/*` | detailed contracts |
| `.ai-framework/templates/*` | artifact structure |
| `.ai-framework/project.yaml` | project-specific behaviour |

Each rule has one authoritative place; other places reference it.
