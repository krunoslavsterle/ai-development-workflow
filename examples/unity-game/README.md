# Example A - Unity game project (illustrative)

Shows how a Unity project configures the framework **without changing generic agents or
skills**. Everything here is illustrative: the Unity command lines in `scripts/` and the
increment package describe a fictional game; they are not runnable fixtures and the paths
(`Assets/...`) do not exist in this repository.

| File | Shows |
|---|---|
| `.ai-framework/project.yaml` | Unity validation profiles, ownership/order, extensions, model mapping |
| `docs/development/VALIDATION.md` | Unity-specific validation references used by the profiles |
| `scripts/*.sh` | thin wrappers the profiles call (illustrative Unity batchmode invocations) |
| `.codex/agents/asset-generator.toml`, `asset-reviewer.toml` | project extension agents |
| `.agents/skills/generate-game-assets/`, `review-game-assets/` | project extension skills |
| `agent-work-example/increments/INC-014/` | an increment package as the planner would export it (normally in `.agent-work/`, Git-ignored) |

Validation order chosen by this project (not a framework rule): worker compile check ->
independent review -> orchestrator-run EditMode tests -> player build at closeout -> manual
visual check at acceptance.
