# Workflow

The generic development workflow of the AI Development Framework: modes, roles, gates,
sources of truth and context rules. Procedures live in the skills; contracts live in the
other reference documents. Read this document when choosing or changing a mode.

## Principles

1. Context on demand - load a document only when the current step needs it.
2. Deterministic operations first - `aidf` (`.ai-framework/scripts/aidf`) does ids,
   validation, state, snapshots, validation runs, metrics and cleanup.
3. AI reasoning only where judgment is needed: planning, implementation, review, failure
   classification.
4. Reuse acquired knowledge - planner analysis goes into context files; workers and
   reviewers do not repeat it; sessions are reused per workstream.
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

1. Requirements analysis and 2. planning (plan-increment skill, planner)
3. Approval (project rules)
4. Execution package generation (`aidf prepare`)
5. Orchestration, 6. implementation, 7. independent review, 8. project validation
   (execute-increment skill)
9. Integration validation / review (package gates)
10. Acceptance (`aidf package <id> accept`)
11. Closeout and 12. cleanup (close-increment skill)

Prefer a fresh main Codex session per increment. Plan once per increment.

## Roles

| Role | Agent | Owns | Never |
|---|---|---|---|
| Planner | `planner` | analysis, plan, tasks, context, package | implements project code, makes unapproved product decisions |
| Orchestrator | `orchestrator` (usually the main session) | preflight, delegation, state, validation runs, retries, sync, closeout | implements or reviews when those roles are required, retells reports |
| Worker | `worker-weak`, `worker-strong`, project worker extensions | implementation, tests, worker validation, result file | widens scope, re-plans, queries the provider |
| Reviewer | `reviewer`, project reviewer extensions | independent PASS/FAIL, findings | edits code, re-plans |

Role instructions are behavioural. Codex subagents inherit the parent's sandbox, approval
policy and tools, so they are not a security boundary (see `CODEX_COMPATIBILITY.md`).

## Gates (enforced by `aidf`)

| Gate | Enforced at |
|---|---|
| Valid configuration and manifest, verified Git baseline | `aidf prepare`, `aidf validate` |
| Plan approval reference (if required) | `aidf prepare`, `aidf package start` |
| Single writer per working tree | `aidf package start/resume`, writer-dependent transitions |
| Dependencies completed | `aidf task ... start` |
| Independent review passed on the current snapshot (unless policy `none`, which is invalid while review is mandatory) | `aidf task ... complete` |
| Passing validation evidence for every required step at the current snapshot | `aidf task ... complete`, package gates |
| Fix budget | `aidf task ... fix-start` |
| All tasks completed, integration gates, acceptance (if required), documentation sync done | `aidf package ... await-acceptance`, `aidf closeout` |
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

The execution workspace (`.agent-work/`, Git-ignored) is temporary. It is not documentation
and not an archive: completed packages are removed after closeout.

## Execution workspace

- One directory per package: `increments/<id>/` or `standalone/<id>-<slug>/`. No global
  `active/` directory. Several unfinished packages may coexist.
- Agents receive explicit package/task paths and must not scan `.agent-work/`, load other
  packages, all tasks, all reviews or complete logs. The orchestrator may read minimal
  metadata of other packages (`aidf status`) for conflict checks.
- One active writer per Git working tree. Pausing or switching work never stashes,
  discards or commits; if changes of different packages cannot be isolated, `aidf` reports a
  blocker. Parallel work belongs in separate Git worktrees (not automated in v1).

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
| `.codex/agents/*.toml` | role responsibilities and constraints |
| `SKILL.md` | activity procedure |
| `.ai-framework/docs/*` | detailed contracts |
| `.ai-framework/templates/*` | artifact structure |
| `.ai-framework/project.yaml` | project-specific behaviour |

Each rule has one authoritative place; other places reference it.
