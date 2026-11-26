# Installation and maintenance

Maintainer/installation reference. Not runtime context for agents.

## Requirements

- Linux (macOS likely works; not tested), Bash, Git, `tar`
- Python 3.11+ with PyYAML (`python3 -m pip install --user pyyaml` or the distribution
  package `python3-yaml`). Nothing is installed automatically.
- Codex CLI 0.149.0+ in the consumer project (see `CODEX_COMPATIBILITY.md`)

## Install

From the framework checkout, run:

```bash
./install.sh --target /path/to/project
```

The installer selects the highest stable `vMAJOR.MINOR.PATCH` tag on `origin`. Before the first stable release it uses the current tip of the remote default branch. A repository without `origin` uses its local stable tags and falls back to `HEAD`. Use `--dry-run` to preview the installation.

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

- Select an earlier locally available tag with `./update.sh --target /path/to/project --version <tag>` (same safety checks), or
- restore the project's framework files from Git:
  `git restore --source=<commit> -- .codex/agents .agents/skills .ai-framework` (excluding
  your own extensions if they changed since).

Nothing is committed, pushed or released automatically.

## Uninstall

Delete the paths listed in `.ai-framework/managed-files.json`, then the manifest. Keep or
delete project-owned files as you wish.

## Releasing the framework (maintainers)

1. Update `VERSION` (semantic versioning) and `CHANGELOG.md`.
2. Run `python3 -m unittest discover -s tests -v` and the runtime checks in `CODEX_COMPATIBILITY.md`.
3. Commit; create the tag `v<VERSION>` (the installer warns if tag and `VERSION` differ).
4. Push and publish only after approval.
