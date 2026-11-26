# Installation and maintenance

Maintainer/installation reference. Not runtime context for agents.

## Requirements

- Linux (macOS likely works; not tested), Bash, Git, `tar`
- Python 3.11+ with PyYAML (`python3 -m pip install --user pyyaml` or the distribution
  package `python3-yaml`). Nothing is installed automatically.
- Codex CLI 0.149.0+ in the consumer project (see `CODEX_COMPATIBILITY.md`)

## Install

```bash
git clone <framework-repository-url> ~/src/ai-development-framework
cd ~/Projects/consumer-project
~/src/ai-development-framework/install.sh --version v1.0.0
# or: install.sh --version v1.0.0 --target ~/Projects/consumer-project
```

`--version` accepts a tag or commit (any Git revision). The installer exports that revision
with `git archive`, so uncommitted framework changes are never installed. For testing
unreleased work, commit it and pass the commit SHA. Options: `--dry-run`,
`--no-bootstrap` (skip project-owned starter files).

Installed (framework-managed, meant to be committed in the consumer repository):

| Source | Destination |
|---|---|
| `agents/*.toml` | `.codex/agents/` |
| `skills/*` | `.agents/skills/` |
| `templates/`, `schemas/`, `scripts/`, `docs/`, `VERSION` | `.ai-framework/` |
| - | `.ai-framework/managed-files.json` (version, source revision, schema version, path + SHA-256 + mode of each managed file) |

Created once if missing (project-owned, never overwritten): `.ai-framework/project.yaml`,
`AGENTS.md`, `.codex/config.toml`, `.agent-work/.gitignore` (ignores the whole workspace).

After installing: edit `project.yaml`, then `.ai-framework/scripts/aidf doctor`.

## Update

```bash
~/src/ai-development-framework/update.sh --version v1.1.0 --dry-run   # review the plan
~/src/ai-development-framework/update.sh --version v1.1.0
```

Preflight (nothing changes when any check fails):

- target exists, is not the framework repository, and its framework directories are not
  symbolic links;
- managed-files manifest is valid and lists only safe managed paths;
- locally modified managed files -> conflict (never overwritten);
- new managed paths that already exist as project files -> conflict;
- symbolic links or traversal in any destination path -> refused;
- unfinished execution packages (`.agent-work/*/*/execution/state.json` not `completed`)
  -> refused when the version changes;
- obsolete managed files are removed only if unmodified; modified ones are reported.

Missing managed files are restored. Project-owned files (`project.yaml`, `AGENTS.md`,
`.codex/config.toml`, custom agents, custom skills, source code) are never written.

Apply: every change is journaled in `.ai-framework/.txn/` with backups; on any error all
changes are rolled back and the manifest (written last) stays at the old version. If the
process is killed, the next install/update run rolls the interrupted transaction back
first. Install and update are idempotent ("up to date: nothing to do").

Resolving conflicts: restore the managed file (`git restore <path>` or delete it to have it
restored) and move customizations into project extensions (`EXTENSIONS.md`); rename project
files that collide with new framework paths.

## Rollback

- Update to the previous version: `update.sh --version v1.0.0` (same safety checks), or
- restore the project's framework files from Git:
  `git restore --source=<commit> -- .codex/agents .agents/skills .ai-framework` (excluding
  your own extensions if they changed since).

Nothing is committed, pushed or released automatically.

## Uninstall

Delete the paths listed in `.ai-framework/managed-files.json`, then the manifest. Keep or
delete project-owned files as you wish.

## Releasing the framework (maintainers)

1. Update `VERSION` (semantic versioning) and `CHANGELOG.md`.
2. Smoke-check install and update into a scratch project (`install.sh --dry-run`, then a real install).
3. Commit; create the tag `v<VERSION>` (the installer warns if tag and `VERSION` differ).
4. Push and publish only after approval.
