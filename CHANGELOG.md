# Changelog

All notable changes are documented here. The project follows semantic versioning.

## [Unreleased]

- Replace managed execution with four manually invoked increment skills. Remove Standalone, generated agents, lifecycle commands and their state artifacts from the distribution. Keep the optional command runner, validation profiles and notes.

## Previous managed workflow (historical)

- Generate Codex and Pi agent files from four shared role definitions. Both outputs
  use the existing installer, managed manifest and rollback.
- Give Pi planners direct access to the project's configured documentation server.
  Planners research source documents and publish authorized plan changes. Orchestrators
  record required execution status updates before dispatch and refresh approved scope
  before releasing affected writes.

- Use one final Increment review. Resolve findings with recorded red/green or procedure
  evidence, with one optional consultation per task. Record the targeted red test
  before applying a code fix. Missing configured evidence can be supplied without
  reopening implementation.
- Reuse compatible integration checks across equivalent commits or unchanged declared
  inputs. Allow exact-commit checks for artifact identity.

- Default to no new end-to-end tests. Prefer parent-level unit tests and add
  integration tests only for essential real boundaries.
- Allow user-directed manual Increment closeout with recorded unmet gates and retained
  worktrees and evidence.

- Clean up closed Increment worktrees and recognized generated output automatically.
  Preserve local work and unclassified data, retain supplemental evidence, and provide
  a cleanup preview. Keep routine resume and sync output concise.

## [2.0.0-rc.3]

- Pin the effective reviewer validation policy in the prepared plan. Changing the
  policy requires an approved refresh.
- Allow an unapplied merge intent to be cancelled after verifying the integration
  branch still points to its saved base. Preserve the attempt and evidence for recovery.

## [2.0.0-rc.2]

- Require passing evidence for assigned reviewer checks and recheck the latest required
  attempt evidence before preparing the merge.
- Bind reviewer sessions exclusively across project packages and reconcile stale or
  lost review rounds with their artifacts and history preserved.

## [2.0.0-rc.1]

- Increment execution reserves dependency-ready attempts in separate Git worktrees,
  enforces capacity across the project, integrates exact worker commits and reconciles
  pending merges after interruptions.
- Integration review, verification and acceptance bind to the same candidate. Blockers
  route fixes to their owners and a later review checks the delta.
- Installation distributes the reviewed Ponytail skill. The Unity and .NET examples use
  the schema-2 configuration and manifest.
- Metrics report confirmed worker activity, peak concurrency, overlap and first-pass
  integration approval alongside the existing rollout usage accounting.
- The previous compatible pin for schema-1 configuration and packages is `v1.3.0`.

## [1.3.0] - 2026-11-27

- New projects map worker-weak and worker-strong to fixed initial assignments. Increment and standalone plans select the worker by name. Conflicting planned effort is rejected for fixed profiles.
- Execution escalation records its reason and can select the configured higher effort. Existing projects retain their legacy profile mappings on update.

## [1.2.0] - 2026-11-27

- Planning inspects effective assignments and final validation commands in the execution checkout with `aidf validate <id> --draft` before requesting approval.

## [1.1.1] - 2026-11-27

- Orchestration runs in the main session through the planning and execution skills. Updates remove the obsolete managed agent and accept legacy project profiles with a migration warning.

## [1.1.0] - 2026-11-27

- The main session coordinates planning and execution. A dedicated planner drafts the package and handles targeted revisions in the same session when possible.
- New increment manifests inherit project routing, validation and recovery defaults.

## [1.0.0]

### Added

- Codex agents: `planner`, `orchestrator`, `worker-weak`, `worker-strong`, `reviewer`
  (no locked models; project mapping applied at spawn time).
- Skills: `plan-increment`, `execute-increment`, `execute-standalone`, `implement-task`,
  `review-task`, `close-increment`, `close-standalone`.
- Templates for plans, context, task specifications, standalone tasks, manifest, execution
  state, worker and review results, plus project bootstrap files (`project.yaml`,
  `AGENTS.md`, `.codex/config.toml`).
- `aidf` deterministic helper: configuration and manifest validation, package
  init/prepare/refresh, writer ownership and conflict detection, task and package state
  machines with enforced gates, Git tree snapshots and scoped diffs, validation runner with
  structured summaries, sessions, checkpoints, resume, documentation sync records,
  closeout with evidence and metrics retention, safe cleanup, Codex log metrics.
- `install.sh` / `update.sh`: installation from Git revisions, managed-files manifest with
  hashes, conflict detection, dry-run, journaled transactions with rollback, idempotence,
  refusal while packages are unfinished.
- JSON schemas, reference documentation, Unity and .NET examples (illustrative).

### Verification

- Run `python3 -m unittest discover -s tests -v` for the installed CLI, lifecycle,
  synthetic usage metrics, example routing, install/update and rollback checks.
- Install or update the latest release with `./install.sh --target /path/to/project` or `./update.sh --target /path/to/project`.
- See `docs/CODEX_COMPATIBILITY.md` for the runtime discovery result and the
  pending model-backed smoke test and pilot.
