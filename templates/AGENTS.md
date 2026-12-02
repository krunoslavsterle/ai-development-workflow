# AGENTS.md

<One-line project description.>

## Workflow

- **Direct** for small, clear changes. Implement in the current session and run `.ai-framework/scripts/aidf run-validation --profile <profile>`.
- **Standalone** for one task with execution gates. Use the `execute-standalone` skill.
- **Increment** for coordinated tasks. The user invokes `plan-increment`, `execute-increment` and `review-increment` manually. Each runs in its current session with the selected model, without orchestration or subagents. Only the user creates or switches branches and worktrees. Use a separate session for independent review. Use ordinary Git and project commands; AIDF utilities are optional. Never wait for CLI registration, per-task validation, status or permission to continue. Keep final validation, independent review and required acceptance.
- In every mode, suggested implementation steps and paths are advisory. Adapt them within approved functional scope without a new plan or session; preserve explicit restrictions, security contracts and required gates.
- Do not merge to a delivery branch or push unsolicited. When explicitly asked to publish, use normal Git integration of the verified commit, or a PR if branch protection requires it. Do not include unrelated working changes.
- Read-only questions use ordinary repository inspection.

## Project

- Configuration is in `.ai-framework/project.yaml`.
- Start architecture lookup at `docs/architecture/SYSTEM_MAP.md`.
- Coding standards are in `docs/development/CODING_STANDARDS.md`.
- <Project-wide rules.>

## Test authoring

- Skip new end-to-end tests by default. A project can enable them with
  `workflow.write_e2e_tests: true` in `.ai-framework/project.yaml`.
- Write integration tests only when a real boundary is essential to prove the behavior.
- Unit-test the owning parent method or public entry point. Test a helper directly only
  for a distinct contract that the parent cannot cover.
- Keep running existing checks assigned by the workflow.
