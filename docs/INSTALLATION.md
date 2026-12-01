# Installation and maintenance

Maintainer/installation reference. Not runtime context for agents.

## Requirements

- Linux (macOS likely works; not tested), Bash, Git, `tar`
- Python 3.11+ with PyYAML (`python3 -m pip install --user pyyaml` or the distribution
  package `python3-yaml`). Nothing is installed automatically.
- To run the installed agents, use Codex CLI 0.149.0+ or Pi with `pi-subagents`.
  Generation requires only the installation tools above. See [agent definitions](AGENT_DEFINITIONS.md).

## Install

From the framework checkout, run:

```bash
./install.sh --target /path/to/project
```

The installer selects the highest stable `vMAJOR.MINOR.PATCH` tag on `origin`. Before the first stable release it uses the current tip of the remote default branch. A repository without `origin` uses its local stable tags and falls back to `HEAD`. Use `--dry-run` to preview the installation.

Installed (framework-managed, meant to be committed in the consumer repository):

| Source | Destination |
|---|---|
| `agents/*.yaml` | Generated `.codex/agents/*.toml` and `.pi/agents/*.md` |
| `skills/*` | `.agents/skills/` |
| `templates/`, `schemas/`, `scripts/`, `docs/`, `VERSION` | `.ai-framework/` |
| - | `.ai-framework/managed-files.json` (version, source revision, schema version, path + SHA-256 + mode of each managed file) |

Created once if missing (project-owned, never overwritten): `.ai-framework/project.yaml`,
`AGENTS.md`, `.codex/config.toml`, `.agent-work/.gitignore` (ignores the whole workspace).

After installing, edit `project.yaml` and run `.ai-framework/scripts/aidf config validate`
and `.ai-framework/scripts/aidf doctor`. Commit the installation and project skills
before preparing an increment. AIDF 2 pins task skill files to Git blobs at the
approved project baseline.

To start a new project with an external documentation provider, pass its
configured Pi server name on the first install.

```bash
./install.sh --target /path/to/project --documentation-mcp salt-md
```

The installer creates `.ai-framework/project.yaml` with that provider and
generates the Pi planner's MCP tools in the same transaction. For existing
projects, edit `documentation.external.mcp_server` in the project configuration
and run `update.sh`. Pass `--version <installed-commit>` to regenerate the profile
without changing the framework pin.

## Update

From the framework checkout:

```bash
./update.sh --target /path/to/project
```

Preflight (nothing changes when any check fails):

- target exists, is not the framework repository, and its framework directories are not
  symbolic links;
- managed-files manifest is valid and lists only safe managed paths;
- locally modified managed files -> conflict (never overwritten);
- new managed paths that already exist as project files -> conflict;
- symbolic links or traversal in any destination path -> refused;
- changing the Git pin requires completed packages in the configured
  `execution.directory` under `increments/` and `standalone/`. Drafts, active
  packages and unreadable state block the change. The installer reports the
  paths and installed pin;
- obsolete managed files are removed only if unmodified; modified ones are reported.

Missing managed files are restored. Project-owned files include `project.yaml`,
`AGENTS.md`, `.codex/config.toml`, Pi settings and MCP configuration, custom agents,
custom skills and project source code.

Apply: every change is journaled in `.ai-framework/.txn/` with backups; on any error all
changes are rolled back and the manifest (written last) stays at the old version. If the
process is killed, the next install/update run rolls the interrupted transaction back
first. Install and update are idempotent ("up to date: nothing to do").

Resolving conflicts: restore the managed file (`git restore <path>` or delete it to have it
restored) and move customizations into project extensions (`EXTENSIONS.md`); rename project
files that collide with new framework paths.

### Upgrade from 1.3.0 to 2.0

1. Inventory open work in this checkout, other project checkout locations and any
   project-specific runner. Use the installed 1.3.0 CLI and its matching config to
   finish and close out open packages, or explicitly abandon them after preserving
   needed work. Restore unreadable state from backup under the old pin.
2. Save the compatible pair in a verified project commit, including
   `.ai-framework/project.yaml` and the managed distribution. Record its framework
   SHA from `.ai-framework/managed-files.json`. The 1.3.0 release SHA is
   `b8067e9f770e8183a6d247db5d4747b352fe71a8`.
3. From a checkout at the reviewed 2.0 candidate, run
   `./update.sh --version <v2-sha> --target <project> --dry-run` and inspect the
   plan. Rerun without `--dry-run` after resolving every blocker.
4. Review the project-owned config migration against
   `.ai-framework/templates/project.yaml`. For the stock 1.3.0 config, set
   `schema_version: 2` and set `execution.max_parallel_agents` to a positive integer
   appropriate to the project. Preserve your execution directory and project
   settings. Run `.ai-framework/scripts/aidf config validate` from the target,
   then commit the framework, migrated config and assigned project skills
   before preparing work. The managed-files manifest has its own schema and
   remains at version 1.

### Restore the previous framework and config pair

Resolve open packages with the currently installed CLI and config. Use the
current framework checkout to preview `./update.sh --version <previous-sha>
--target <project> --dry-run`, then apply it. The current launcher retains its
package checks for older payloads and removes Pi definitions listed in the manifest
when rolling back to a Codex-only pin. In the target, restore the matching
project config with
`git restore --source=<compatible-project-commit> -- .ai-framework/project.yaml`.
Review and save any newer config edits before restoring it. Run the restored
`.ai-framework/scripts/aidf config validate` and check `source_revision` in
`.ai-framework/managed-files.json` before resuming old work.

## Uninstall

Delete the paths listed in `.ai-framework/managed-files.json`, then the manifest. Keep or
delete project-owned files as you wish.

## Releasing the framework (maintainers)

1. Update `VERSION` (semantic versioning) and `CHANGELOG.md`.
2. Run `python3 -m unittest discover -s tests -v` and the runtime checks in `CODEX_COMPATIBILITY.md`.
3. Commit; create the tag `v<VERSION>` (the installer warns if tag and `VERSION` differ).
4. Push and publish only after approval.
