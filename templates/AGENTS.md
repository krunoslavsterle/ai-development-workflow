# AGENTS.md

<One-line project description.>

## Workflow

- **Direct** for small, clear changes. Implement in the current session and run `.ai-framework/scripts/aidf run-validation --profile <profile>`.
- **Standalone** for one task with execution gates. Use `$execute-standalone`.
- **Increment** for coordinated tasks. The main session orchestrates. Use `$plan-increment` for delegated planning, then authorize execution with `$execute-increment`.
- Read-only questions use ordinary repository inspection.

## Project

- Configuration is in `.ai-framework/project.yaml`.
- Start architecture lookup at `docs/architecture/SYSTEM_MAP.md`.
- Coding standards are in `docs/development/CODING_STANDARDS.md`.
- <Project-wide rules.>
