# AI Development Framework

A small set of shared skills for manual increments in **Pi** and **Codex CLI**. The user chooses the model and checkout. There is no orchestrator, subagent requirement or execution state machine.

## Install or update

```bash
./install.sh --version <git-commit> --target /path/to/project
./update.sh --version <git-commit> --target /path/to/project --dry-run
./update.sh --version <git-commit> --target /path/to/project
```

The installer copies the shared skills into `.agents/skills/`. It does not configure a model, delegate work, or create a branch or worktree. Updates preserve project-owned `AGENTS.md` and `.ai-framework/project.yaml`. See [installation and migration](docs/INSTALLATION.md).

## One manual workflow

1. Invoke `plan-increment` in the session you choose. Approve the resulting plan and authorize implementation.
2. Open the intended branch/checkout yourself and invoke `execute-increment` with the plan reference. The current session implements the whole change with `ponytail` and publishes task progress where configured.
3. Invoke `review-increment` in a separate session for independent, detailed review. Send findings back to the implementation session. On Salt projects the reviewer publishes the report under the increment.
4. After accepting the candidate, invoke `close-increment` from the existing `main` checkout with the increment branch and record reference. It merges locally, deletes the merged local branch, closes the Salt record if applicable and removes only temporary AIDF artifacts. It does not push.

See the [workflow](docs/WORKFLOW.md) and [documentation provider setup](docs/DOCUMENTATION_PROVIDERS.md).

## Optional CLI

Use native Git and build commands, or `.ai-framework/scripts/aidf` for `run`, `run-validation`, `note`, `notes` and config diagnostics. No command grants permission to work. See the [utility reference](docs/HELPER.md). Python 3.11+ is needed for the utilities; PyYAML is needed for YAML configuration and updating an installed project.
