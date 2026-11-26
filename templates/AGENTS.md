# AGENTS.md

<!-- Project-owned. Keep this file short: it is loaded into every session. -->

<One-line description of the project and its main technology.>

## AI Development Framework

- Configuration: `.ai-framework/project.yaml`. Deterministic helper: `.ai-framework/scripts/aidf`
  (ids, validation, state, snapshots, validation runs, cleanup) - use it instead of reasoning
  about those operations.
- Modes - choose the simplest that keeps quality; read-only questions start no workflow:
  - Direct: small, clear change. Implement, then `.ai-framework/scripts/aidf run-validation
    --profile <profile>`. No package. Switch to Standalone if it grows.
  - Standalone: `$execute-standalone`. Increment: `$plan-increment`, `$execute-increment`,
    `$close-increment`. Rules: `.ai-framework/docs/WORKFLOW.md` (only when choosing a mode).
- Open only the execution package and task paths you were given; never scan `.agent-work/`.
- One writer per working tree. Never stash, discard or commit changes unless the user asks.

## Project

- Architecture: `docs/architecture/SYSTEM_MAP.md` (read only the relevant entries).
- Coding standards: `docs/development/CODING_STANDARDS.md`.
- <Project-specific global rules, e.g. "Never edit generated files under X".>
