# AGENTS.md

<One-line project description.>

## Workflow

- The user invokes `plan-increment`, `execute-increment`, `review-increment` and `close-increment` manually. Each uses the current session's model; no delegation. The user sets up branches and worktrees. `close-increment` may merge and delete the approved local increment branch when invoked.
- One session implements the whole approved increment with `ponytail`. Suggested paths and implementation steps are advisory. Preserve explicit restrictions, security contracts and required verification. Run independent review in a separate session.
- Never push or deploy without explicit authorization. AIDF CLI utilities are optional.

## Project

- Project settings are in `.ai-framework/project.yaml`.
- Start architecture lookup at `docs/architecture/SYSTEM_MAP.md`.
- Coding standards are in `docs/development/CODING_STANDARDS.md`.
- <Project-wide rules.>
