# Manual increment workflow

The user opens the intended checkout and chooses the model in each session. No agent sets up, switches or removes worktrees. No orchestration, subagents or CLI state are required.

| Skill | When and how |
|---|---|
| `plan-increment` | Resolve the exact increment at its authoritative source, read the relevant requirements and record a plan for approval. |
| `execute-increment` | The current session reads the approved plan directly, applies `ponytail`, implements all tasks, publishes progress, and runs authorized checks on the combined candidate. |
| `review-increment` | The user opens a separate session for an independent static review. It reports concrete fixes and, for Salt projects, publishes a subpage under the increment. |
| `close-increment` | After acceptance, the user invokes it from the existing `main` checkout to merge, delete the local increment branch, close the Salt increment and clean its own temporary AIDF files. |

Task boundaries are not approval or test gates. Keep working within approved scope, including related repairs. Security and data contracts, final required verification, independent review and required acceptance still govern what can be called finished. Salt downtime is reported separately from technical progress. Do not push or deploy without authorization.
