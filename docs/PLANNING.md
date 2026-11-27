# Planning

Contracts for planning and execution packages. The `plan-increment` skill delegates drafting and coordinates approval and preparation. The planner returns local artifacts to the coordinating session.

## Inputs, in this order

1. Approved requirements and the increment/task records (configured provider).
2. Durable architecture knowledge: `SYSTEM_MAP.md`, the relevant `systems/*.md`, ADRs.
3. Project constraints, coding standards, validation procedures (`project.yaml` references).
4. Targeted verification of the current code (only what the plan depends on).

Do not re-investigate what is documented; verify it where the plan depends on it.

## Artifacts

| File | Template | Purpose |
|---|---|---|
| `implementation-plan.md` | `implementation-overview.md` | one global overview per increment; no per-task implementation detail |
| `context.md` or `context/<name>.md` | `implementation-context.md` | the planner's reusable analysis |
| `tasks/<id>.md` | `task-implementation-plan.md` | one per task |
| `manifest.yaml` | `execution-manifest.yaml` | approved execution plan (routing, dependencies, context) |
| `execution/state.json` | `execution-state.json` | runtime state, created by `aidf prepare` |

Use the same task specification for local and external providers. For external
requirements, record the approved source ID and revision in that specification.
The manifest holds routing and required or optional context references. Keep
shared contracts in the context file used by the affected worker and reviewer.

Keep identity, acceptance criteria, task-specific contracts, scope and required tests. Omit inapplicable sections.

## Task breakdown

A task is a coherent, independently verifiable technical unit. Do not split per DTO, method,
enum, class or test to delegate to cheaper models. Split when a task:

- spans unrelated responsibilities,
- has natural intermediate stages that can be verified on their own,
- is too large to implement or review reliably,
- has parts that can be implemented and validated independently in a meaningful way.

## Implementation context

Record once, for reuse by workers and reviewers: relevant paths, classes/methods/interfaces
and their responsibilities and why they matter; existing architecture, state ownership,
lifecycle, integration points; implementation and testing patterns; risks; approved
constraints; source references. Reference code, never copy classes or whole requirement
documents. Mark *existing* versus *planned*. Workers still verify current code.

### Split context

For larger increments split by subsystem or workstream:

```text
context/shared.md        # contracts and invariants every task needs
context/persistence.md   # subsystem detail
```

Per task, `required_context` must be read; `optional_context` is read only when needed.
Every fact a task needs must be reachable through its required context and specification
without reading the rest of the increment. Project documents can be referenced directly
(`project:docs/architecture/systems/persistence.md`) instead of being copied.

## Workstreams

A workstream groups tasks that share technical context (same subsystem, same contracts).
Tasks in one workstream with the same worker and reasoning reuse one worker session
(`SESSION_MANAGEMENT.md`). Unrelated systems get separate workstreams. Select the worker profile per workstream. Override the worker per task when its complexity differs. Fixed workers get their initial reasoning from project configuration.

## Manifest contract (schema v1)

Required: `schema_version`, `framework_version` (same major as installed), `mode`,
`execution_id` (= directory name), `source.provider`, `source.increment_id`,
`source.plan_revision`, `source.approval_ref` (when plan approval is required),
`repository.base_commit` (must exist in Git), `workstreams` (>=1), `tasks` (>=1).

Task fields: `id` (unique, `[A-Za-z0-9_-]`), `specification` (inside the package),
`workstream` (declared), `depends_on` (known ids, no cycles), `required_context`
(existing files), `optional_context`, and overrides `worker`, legacy `reasoning`, `reviewer`,
`reviewer_reasoning`, `review_policy` (`none|batch|full|strict`), `review_batch`,
`validation_profile`, `max_fix_attempts`, `scope` (expected path globs; changes outside
are reported at submit), `source_ref`, `title`.

Resolution order for each field: task > workstream > the worker extension's own defaults
(`reviewer`, `reasoning`, `validation_profile`) > `defaults` > project configuration.
Workers must be worker/specialist agents, reviewers must be reviewer agents (framework or
`agents.extensions`). Validation profiles must exist in `project.yaml`.

Optional `integration`: `validation_profile` and/or `review` (`reviewer`, `reasoning`,
`focus` files) - checked after all tasks complete.

Path safety: references are relative to the package; `project:<path>` may point at
project files except `.git/` and the execution workspace. Absolute paths, `..` and
symbolic links are rejected.

Standalone packages carry the same fields in the front matter of `task.md`
(single task, workstream `main`).

## Approval and preparation

Before presenting the draft, run `aidf validate <id> --draft` in the execution checkout. Match its final commands to the overview’s acceptance claims, including the contents of referenced scripts. Resolve unintended model fallbacks and distinguish missing prerequisites that require an owner decision.

1. Obtain approval per project rules and record `source.approval_ref`.
2. Run `aidf validate <id>` and fix errors.
3. `aidf prepare <id>`: validates again, records spec hashes, manifest hash, Git baseline
   snapshot, plan revision and approval, and creates `execution/state.json` (`prepared`).

The package is derived working content, never a new requirements source.

## Plan revisions

Change only the affected files, increment `source.plan_revision`, get approval, run
`aidf prepare <id> --refresh`. Effects: new tasks are added; untouched pending tasks are
removed when dropped from the plan. Tasks with progress remain in the package. A changed
task contract or routing reopens affected tasks and their dependents. Attempt counters and
retry budgets carry forward. Changed plan inputs require a new revision.

## Durable architecture knowledge

Recommended project layout:

```text
docs/architecture/
  ARCHITECTURE.md      # overview and principles
  SYSTEM_MAP.md        # short index: systems, responsibilities, links between them
  systems/<system>.md  # purpose, responsibilities, components, state ownership,
                       # public contracts, integration points, key paths, related ADRs
  decisions/           # ADRs
```

Include updates to affected architecture documents in the reviewed task before technical completion.
Execution context is temporary; the architecture map is permanent. There is no memory
agent and packages are not archived.

Refreshing a changed increment overview reopens all tasks with progress. Reflect revised requirements in their specifications or required context. A revised fix limit includes previously approved extensions and preserves attempts already spent.
