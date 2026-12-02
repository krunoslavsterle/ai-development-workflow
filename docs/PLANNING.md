# Planning

For new increments use the current [workflow](WORKFLOW.md): an ordinary approved plan, one writer, no package preparation. The manifest, freeze and revision procedures below describe the legacy managed protocol; they are not prerequisites for implementation.

Contracts for planning and execution packages. The `plan-increment` skill delegates drafting and coordinates approval and preparation. The planner returns local artifacts to the coordinating session.

The orchestrator sends the objective, approved constraints and source references.
The planner locates and reads the authoritative documentation and resolves routine
technical planning decisions within the approved contract. It follows the project
protocol for authorized publication and returns the published references.

## Inputs, in this order

1. Approved requirements and the increment/task records (configured provider).
2. Durable architecture knowledge: `SYSTEM_MAP.md`, the relevant `systems/*.md`, ADRs.
3. Project constraints, coding standards, validation procedures (`project.yaml` references).
4. Targeted verification of the current code (only what the plan depends on).

Do not re-investigate what is documented; verify it where the plan depends on it.

## Artifacts

| File | Template | Purpose |
|---|---|---|
| `implementation-plan.md` | `implementation-overview.md` | increment outcome, boundaries, decisions and final acceptance |
| `context.md` or `context/<name>.md` | `implementation-context.md` | shared contracts and relevant findings |
| `tasks/<id>.md` | `task-implementation-plan.md` | one implementation and acceptance spec per task |
| `manifest.yaml` | `execution-manifest.yaml` | plan identity, routing, dependencies, ownership and context selection |
| `execution/state.json` | `execution-state.json` | runtime state, created by `aidf prepare` |

`aidf init increment` creates the overview, context and manifest. It returns
`task_template` for creating the task specs. Use that template for either
provider and cite the approved requirement IDs and revisions that apply to the task.
Record each shared contract once and link to it from the affected specs. Keep
command definitions and validation owners in the selected project profiles. Map automated
final acceptance claims to named integration steps; keep manual acceptance separate.
Use the smallest task-level checks and put whole-product checks in the integration profile.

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
context/shared.md        # contracts every task needs
context/output-format.md # contract for the output producers and consumers
```

Per task, `required_context` must be read; `optional_context` is read only when needed.
Every fact a task needs must be reachable through its required context and specification
without reading the rest of the increment. Reference existing project documents with
`project:<path>`. For a broad document, record the relevant invariant and section in
the shared context and make the full document optional.

### Example task A

F owns `src/contract.txt`. The planner records the planned format in
`context/output-format.md`, with a reference to F's path for verification after integration.
For example, if F specifies a single `key=value` line ending in a newline, A's spec
asks A to read the integrated `src/contract.txt` and write `status=ready\n` to
`src/a.txt`. C consumes that exact line. A's dependency on F ensures the format
is available in A's assigned checkout. C depends on A for the committed output.

```yaml
id: A
specification: tasks/A.md
workstream: core
depends_on: [F]
dependency_reasons: {F: Read the integrated output format before writing src/a.txt}
scope: [src/a.txt]
required_context: [context/output-format.md]
optional_context: []
skills:
  - path: .agents/skills/ponytail/SKILL.md
    reason: Guide the scoped implementation
validation_profile: default
checks: [test]
```

The spec ties A's acceptance to the worker-owned `test` step and its passing
log against A's commit. The overview assigns C's consumption check to a
shared final step such as `output-round-trip`, with the orchestrator as
owner and a passing log on the integrated candidate as evidence. Add other project
references only when A needs a specific fact from them. B's private result
belongs to B's attempt.

## Workstreams

A workstream groups tasks that share technical context (same subsystem, same contracts).
Use the DAG to express execution prerequisites. Choose the worker profile per
workstream and override it when a task's complexity differs. Fixed workers get
their initial reasoning from project configuration. See
[session management](SESSION_MANAGEMENT.md) for reuse conditions.

## Manifest contract (schema v2)

Required: `schema_version`, `framework_version` (same major as installed), `mode`,
`execution_id` (= directory name), `source.provider`, `source.increment_id`,
`source.plan_revision`, `source.approval_ref` (when plan approval is required),
`repository.base_commit` (must exist in Git), `workstreams` (>=1), `tasks` (>=1).

Each task has a unique `id` matching `[A-Za-z0-9_-]`, an in-package
`specification` and a declared `workstream`. Every ID in `depends_on` has a
reason in `dependency_reasons`. The DAG must be acyclic. Optional `scope` entries (exact paths or directory prefixes ending in `/`) are suggested starting points, not write permissions. For parallel tasks, overlapping hints produce a planning warning; coordinate actual shared edits before integration. Use `read_only: true` without write hints for a task that makes no repository changes.

Select `required_context` and `optional_context` per task. List binding project documents (security rules, API contracts, mandatory project policies) in both `required_context` and `pinned_context`, e.g. `pinned_context: [project:docs/security.md]`. These files must match the approved content in the assigned checkout and at final acceptance. Ordinary source entrypoints stay editable. Existing plans with project contracts should explicitly classify them; package-local required documents remain pinned by default. Identify each skill
by name and project-relative `SKILL.md` path, and record its path and task-specific
reason in `skills`. Use `checks` for step names from the resolved
`validation_profile`. If omitted, checks default to the profile's non-closeout
steps. Each acceptance criterion should identify the check, its owner and the
expected evidence, or identify the owner and evidence of manual verification.

Other overrides include `worker`, legacy `reasoning`, `reviewer`,
`reviewer_reasoning`, `review_policy` (`none|batch|full|strict`), `review_batch`,
`max_fix_attempts`, `source_ref` and `title`.

Resolution order for each field: task > workstream > the worker extension's own defaults
(`reviewer`, `reasoning`, `validation_profile`) > `defaults` > project configuration.
Workers must be worker/specialist agents, reviewers must be reviewer agents (framework or
`agents.extensions`). Validation profiles must exist in `project.yaml`.

An Increment needs `integration.review` with the reviewer route and any focus
references. Configure `integration.validation_profile` or use the project's
final validation settings for checks of the integrated candidate. In the overview,
map shared final steps to their acceptance claims and identify manual acceptance.

Path safety: references are relative to the package; `project:<path>` may point at
project files except `.git/` and the execution workspace. Absolute paths, `..` and
symbolic links are rejected.

Standalone packages carry the same fields in the front matter of `task.md`
(single task, workstream `main`).

## Worker handoff

The orchestrator hands off the execution, revision, task and attempt IDs with
the assigned baseline, branch and worktree. The brief includes the selected
specification and `spec_sha256`, context paths and identities, assigned skills,
resolved `validation_steps` and the attempt's result path.

Resolve package references from the canonical package and project references
and skills from the assigned worktree. Canonical package context and assigned skills remain pinned. `git-blob:<OID>` records project context at `repository.base_commit`; normal editable project files are read at their current checkout path. If an entrypoint moved, inspect the current code or refer to the baseline rather than refreshing the plan. If the runtime cannot read the canonical package, transfer only the assigned inputs and verify their SHA-256s before dispatch.

## Approval and preparation

Before presenting the draft, run `aidf validate <id> --draft` in the execution checkout. Match its final commands to the overview’s acceptance claims, including the contents of referenced scripts. Resolve unintended model fallbacks and distinguish missing prerequisites that require an owner decision.

1. Obtain approval per project rules and record `source.approval_ref`.
2. Run `aidf validate <id>` and fix errors.
3. `aidf prepare <id>`: validates again, records spec hashes, manifest hash, Git baseline
   snapshot, plan revision and approval, and creates `execution/state.json` (`prepared`).

The package is derived working content, never a new requirements source.

## Plan revisions

When a worker discovers a material fact missing from the brief, the worker
adds a short note to their result with the source, affected contract and impact.
The planner routes it to the affected owner through the orchestrator. If it
changes an approved contract, hold affected work. Record the decision and its
source in the affected specifications or required context, update source references,
increment `source.plan_revision`, record approval for the revised plan and run
`aidf prepare <id> --refresh` before dispatching or resuming affected work.
Changing the implementation approach or touching unlisted files within approved functional scope does not require a plan change, reapproval, a new package or a new session. Record material technical deviations in the normal result. New tasks are added; untouched pending tasks are
removed when dropped from the plan. Tasks with progress remain in the package. A changed
task contract or routing reopens affected tasks and their dependents. Attempt counters and
retry budgets carry forward. Changed plan inputs require a new revision.
An explicit task, workstream or manifest default for a fix budget takes
precedence over the project's workflow default. Use the prepared plan and state
to check the effective limit.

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
