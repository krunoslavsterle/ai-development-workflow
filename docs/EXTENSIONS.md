# Project extensions

Projects add their own agents, skills and validation without changing framework files.
Extensions are project-owned and never touched by updates.

## Registering an agent

1. Create a project-owned definition for the harness you use. Codex reads
   `.codex/agents/<name>.toml` with `name`, `description` and `developer_instructions`.
   Pi with `pi-subagents` reads `.pi/agents/<name>.md` with YAML frontmatter and a
   Markdown role prompt. Choose a name distinct from the managed roles.
2. Optional skill: `.agents/skills/<skill>/SKILL.md` with `name` and `description`.
3. Register it in `.ai-framework/project.yaml`:

```yaml
agents:
  extensions:
    asset-generator:
      purpose: Generate visual assets.
      role: worker                     # worker | reviewer | specialist (default worker)
      skill: generate-game-assets      # passed to the worker in its task brief
      reviewer: asset-reviewer         # default reviewer for its tasks
      validation_profile: visual-assets
      reasoning: medium
    asset-reviewer:
      purpose: Independently review generated assets.
      role: reviewer
      skill: review-game-assets
    technology-specialist:
      purpose: Resolve technology-specific problems.
      role: specialist                 # assignable like a worker
```

4. `aidf config validate` and `aidf doctor` check configuration and report missing
   native agent or skill files. Confirm discovery in the harness you use.

## Using extensions

The managed Ponytail core lives at `.agents/skills/ponytail/SKILL.md`. Workers
read it in full in the assigned checkout and load the project skills and context
references assigned in their brief. Commit project skills and their references
before setting the approved baseline so AIDF can pin each assigned skill file
by its Git blob. Use a distinct directory name for a project skill.

The planner assigns them like framework agents:

```yaml
workstreams:
  assets: { worker: asset-generator, reasoning: medium }
tasks:
  - id: T04
    workstream: assets
    reviewer: asset-reviewer            # optional; defaults to the extension's reviewer
    validation_profile: visual-assets   # optional; defaults to the extension's profile
```

The orchestrator has no hard-coded worker list: it spawns the `agent_type` returned by
`aidf`. Model mapping works the same way (`models.profiles.asset-generator`).

## Shared protocol

Extension agents follow the same contracts as framework agents:

- workers: implement-task skill semantics (brief, result file, YAML status, no scope
  widening); the project skill adds the technology-specific procedure;
- reviewers: review-task semantics (snapshot-bound, stable finding IDs, PASS/FAIL);
- retry budget, escalation, evidence and completion gates are enforced by `aidf` for every
  agent.

Put technology-specific rules in the extension skill or project documents, not in framework
files. Keep extension instructions short; they are loaded per task.

## Ponytail provenance

Reviewed on 2026-11-28 at commit
[`ebd8654c2c627f721eb8f9c0d1bd4090a29f9e10`](https://github.com/DietrichGebert/ponytail/tree/ebd8654c2c627f721eb8f9c0d1bd4090a29f9e10).

| Upstream path | Framework path | Installed path |
|---|---|---|
| `skills/ponytail/SKILL.md` | `skills/ponytail/SKILL.md` | `.agents/skills/ponytail/SKILL.md` |
| `LICENSE` | `skills/ponytail/LICENSE` | `.agents/skills/ponytail/LICENSE` |

The skill is self-contained. AIDF distributes these two files from its pinned
Git revision and records their hashes and modes in the managed-files manifest.
