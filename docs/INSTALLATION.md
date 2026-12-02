# Installation and migration

Run `install.sh --version <commit> --target <project>` for a fresh checkout, and `update.sh` with the same arguments for an installed project. Use `--dry-run` first to inspect changes. Without a pin, the installer follows the framework's default source selection; pin a commit for reproducible updates.

The installer manages shared skills, templates, utilities and their documentation. On first install it can seed `AGENTS.md` and `.ai-framework/project.yaml` if absent. Updates never overwrite these project-owned files. No runtime configuration, role definitions, state directory, branch or worktree is created. For Salt on first install, `--documentation-mcp salt_md` seeds a provider pointer; configure the actual MCP connection in Pi or Codex separately.

## Migrate from a managed-package release

1. Finish active packages with the original pin, or deliberately archive unfinished work and evidence outside the old execution directory. Do not remove live worktrees, stored evidence or unknown files just to pass an update.
2. Dry-run the update. The updater removes obsolete managed files whose hashes still match the old manifest, including generated agents and obsolete scripts. It reports locally modified managed files as conflicts instead of deleting them. Untracked files, provider records, local artifacts and project-owned files are not cleaned by the installer.
3. Update project-owned instructions to the [manual workflow](WORKFLOW.md). Existing validation profiles can still run; old lifecycle and model-routing settings no longer control this framework. Remove them at your discretion, not by replacing the project configuration wholesale.

Use a new session or explicitly reload the updated skill in an existing session. Older checkouts still have the skill revision they were created with.
