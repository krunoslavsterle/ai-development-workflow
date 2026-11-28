---
name: generate-game-assets
description: Project procedure for generating and importing visual assets from an approved art brief (illustrative example). Use only when a task brief names this skill.
---

# Generate game assets (illustrative)

1. Read the art brief referenced in the task specification.
2. Generate assets at the sizes listed there; name them `<feature>_<asset>_<variant>`.
3. Place them under the folder named in the task; apply the import preset `Sprites/Default`.
4. Ask the orchestrator to run `.ai-framework/scripts/aidf run-validation <exec> <task> --attempt <n> --step asset-import` for the committed asset attempt.
5. List every created asset in the worker result.
