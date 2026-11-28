# AI Development Framework

A versioned, technology-agnostic framework for AI-assisted software development with the
**Codex CLI**. It is not an application, a library or an AI harness: it is a small set of
Codex agents, skills, templates and a deterministic helper (`aidf`) that organize planning,
orchestration, implementation, independent review, validation, execution state and closeout.

**Primary goal: lower total token spend until an accepted result, without lowering
quality.** It does that by loading context on demand, reusing analysis and sessions, handing
over references instead of text, and moving every deterministic operation (ids, validation,
state machines, snapshots, test runs, cleanup, metrics) out of the model into a script —
while keeping mandatory review, validation and acceptance gates enforced.

See `VERSION` for the framework version and `CHANGELOG.md` for changes.

## Supported environment

- Linux (primary), Bash, Git, `tar`
- Python 3.11+ with PyYAML (`python3 -m pip install --user pyyaml` or `python3-yaml`)
- Codex CLI **0.149.0+** in the projects that use the framework
  (`docs/CODEX_COMPATIBILITY.md`)
- Any project technology: Unity, .NET, web, CLI, ... (`examples/`)

## Install into a project

Run this from a framework checkout with an existing Git project as the target.

```bash
./install.sh --target /path/to/project
```

The installer selects the highest stable `vMAJOR.MINOR.PATCH` tag on `origin`. Before the first stable release it uses the current tip of the remote default branch. A repository without `origin` uses its local stable tags and falls back to `HEAD`. Use `--dry-run` to preview the installation. For the schema-2 release candidate, pass the
reviewed RC Git commit explicitly with `--version <commit>`.

Result (commit these files in your project):

```text
.codex/agents/{planner,worker-weak,worker-strong,reviewer}.toml   # managed
.agents/skills/{plan-increment,execute-increment,execute-standalone,implement-task,
                review-task,close-increment,close-standalone,ponytail}/SKILL.md        # managed
.ai-framework/{VERSION,managed-files.json,templates/,schemas/,scripts/,docs/}  # managed
.ai-framework/project.yaml, AGENTS.md, .codex/config.toml                      # yours, created once
.agent-work/                                                                   # Git-ignored workspace
```

Framework-managed files are tracked by hash in `.ai-framework/managed-files.json`; your
files, custom agents and custom skills are never overwritten.

## Update or roll back

From the framework checkout:

```bash
./update.sh --target /path/to/project
```

Updates stop without changing anything when a managed file was modified locally, a new
framework path collides with a project file, a path is unsafe (traversal/symlink), or
unfinished execution packages exist. Changes are applied in a journaled transaction and
rolled back on failure. Finish unfinished schema-1 packages using their existing framework pin.
The previous compatible release is `v1.3.0` (`b8067e9f770e8183a6d247db5d4747b352fe71a8`).
After the framework update, migrate the project-owned configuration to schema 2 and run
`aidf config validate`. Save the matching framework and configuration pins for rollback.
See [installation and rollback](docs/INSTALLATION.md).

## Test the framework

```bash
python3 -m unittest discover -s tests -v
```

The suite installs the working sources from a disposable Git revision. The
Unity and .NET example tests exercise configuration, worktree attempts, validation reports,
candidate review and closeout with controlled SDK command stand-ins. See the
[Codex compatibility notes](docs/CODEX_COMPATIBILITY.md) for runtime evidence
and the pilot procedure.

## Quick start

1. Edit `.ai-framework/project.yaml`: project name, documentation locations, validation
   commands, optional model mapping (`docs/CONFIGURATION.md`, `docs/MODEL_SELECTION.md`).
2. Fill `AGENTS.md` with a few lines about your project.
3. Trust the project in Codex (project agents load only in trusted projects) and start Codex
   in the project root.

```text
# Direct Mode - just ask; the session validates with:
#   .ai-framework/scripts/aidf run-validation --profile default
Fix the typo in the login error message.

# Standalone Mode
$execute-standalone Fix invoice total rounding (customer report #123).

# Increment Mode (fresh session per increment recommended)
$plan-increment INC-007 from docs/tasks/INC-007.md
# Review and approve the draft, then authorize execution.
$execute-increment INC-007
# The execution skill routes closeout when all gates are satisfied.
```

Useful helper commands (`docs/HELPER.md`):

```bash
.ai-framework/scripts/aidf status              # all packages and the current writer
.ai-framework/scripts/aidf status INC-007      # task phases and fix budgets
.ai-framework/scripts/aidf next INC-007        # next actionable step
.ai-framework/scripts/aidf resume INC-007      # after an interruption
.ai-framework/scripts/aidf metrics INC-007     # usage metrics
```

## Execution modes

| Mode | For | Uses |
|---|---|---|
| Direct | small, clear changes | current session + project validation; no package |
| Standalone | significant self-contained work outside an increment | `task.md` package, worker, independent review, validation, closeout |
| Increment | planned unit with several related tasks | approved dependency graph, isolated attempts, one integration review per candidate, validation and acceptance |

The simplest sufficient mode is preferred; a Direct change that grows switches to
Standalone. The Increment coordinator reserves ready tasks into separate worktrees up to the
configured project and runtime limits. Each dependency becomes ready after its predecessor's
integration checkpoint.
Rules: `docs/WORKFLOW.md`.

## How it saves tokens without losing quality

- Progressive loading: bootstrap (role + `AGENTS.md`) -> procedure (one skill) -> task
  (spec + required context). Optional context only when needed.
- Planner analysis is written once into context files; workers and reviewers reuse it.
- Compatible idle sessions may resume in a newly assigned worktree when the runtime confirms
  the new checkout. Integration review checks the combined candidate and uses a delta after fixes.
- Handovers carry ids and paths; agents return short YAML; nobody retells reports.
- Delegated roles use fresh contexts and receive the assigned brief, paths and skill references.
- Validation output is a short summary with a log reference; counts are never invented.
- `aidf` enforces review, candidate-bound evidence, fix budgets, acceptance and sync.

Actual savings must be measured in real projects (`docs/METRICS.md`).

## Project extensions

Register your own agents and skills (e.g. an asset generator and asset reviewer) in
`project.yaml` under `agents.extensions`; the planner can assign them and the orchestrator
spawns them with the same protocol and gates. See `docs/EXTENSIONS.md` and
`examples/unity-game/`.

## Documentation

| Document | Content |
|---|---|
| `docs/WORKFLOW.md` | modes, roles, gates, sources of truth, context loading |
| `docs/PLANNING.md` | plans, context, task breakdown, workstreams, manifest |
| `docs/REVIEW.md` | snapshots, full/delta review, findings, retry and escalation |
| `docs/SESSION_MANAGEMENT.md` | Codex subagent tools, reuse, checkpoints, resume |
| `docs/MODEL_SELECTION.md` | profiles, model mapping, fallback |
| `docs/CONFIGURATION.md` | `project.yaml` reference |
| `docs/VALIDATION.md` | validation protocol and evidence |
| `docs/DOCUMENTATION_PROVIDERS.md` | local and external (e.g. salt.md) providers, sync |
| `docs/EXTENSIONS.md` | project agents and skills |
| `docs/HELPER.md` | `aidf` commands and state machine |
| `docs/METRICS.md` | usage measurement |
| `docs/CODEX_COMPATIBILITY.md` | verified Codex behaviour, runtime checklist |
| `docs/INSTALLATION.md` | install, update, rollback, release |

Examples (illustrative): `examples/unity-game/`, `examples/dotnet-service/`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `aidf: PyYAML is required` | install PyYAML for the `python3` on PATH |
| Codex does not list the agents | Codex >= 0.149.0; project must be trusted; files in `.codex/agents/` |
| `managed file was modified locally` on update | `git restore <path>`; move customizations into extensions |
| `working tree is owned by running package X` | `aidf package X pause` (or finish it), or use a separate Git worktree |
| `uncommitted changes of other unfinished packages` | commit/resolve those changes or use a separate worktree; nothing is stashed automatically |
| stale attempt or integration candidate | inspect `aidf resume <exec>` and resolve the recorded checkout or attempt |
| `fix budget exhausted` | block with next action; only the user can extend (`extend-budget`) |
| `validation changed the working tree` | Git-ignore generated worktree output. Standalone snapshot exclusions are also available. |
| `no model mapped for ...` note | add `models.profiles` or accept the runtime default model |
| interrupted install/update | rerun; the interrupted transaction is rolled back first |

## Repository layout

```text
agents/      Codex agent definitions         skills/     Codex skills (SKILL.md)
templates/   artifact templates              schemas/    JSON schemas (editor/CI)
scripts/     aidf helper + wrappers          docs/       reference documentation
installer/   install/update logic            examples/   illustrative integrations
install.sh, update.sh, VERSION, CHANGELOG.md
```

## Maintaining the framework

- Keep agent files and skills short; every rule has one authoritative place
  (`docs/WORKFLOW.md`, "Instruction ownership").
- `aidf` uses only the Python standard library plus PyYAML. Keep it that way.
- Release procedure: `docs/INSTALLATION.md`. Nothing is tagged, pushed or published
  automatically.

## License

No license has been chosen yet; until the repository owner adds one, all rights are
reserved.
