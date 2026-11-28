---
name: close-increment
description: Synchronize records and retain evidence for a completed Increment.
---

# Close increment

Use `.ai-framework/scripts/aidf next <id>` to identify the next gate. For integration checks or acceptance, follow Package actions in `../execute-increment/SKILL.md`. Include tracked documentation changes in the reviewed task before technical completion.

- For `sync`, follow the project's provider protocol and record verified updates with `aidf sync <id> done --id <sync-id> --ref <reference>`. Leave unresolved sync items pending.
- For `closeout`, run `aidf closeout <id> --architecture updated|unchanged`. Close any listed sessions with the native tool if available.
- For `cleanup`, run `aidf cleanup <id>` and report the retained evidence and metrics references.

Closeout binds final APPROVED and validation evidence to the committed integration candidate and records any required acceptance on that candidate. Cleanup removes the package's clean registered worktrees after retention. Preserve dirty worktrees and reconcile active assignments before retrying.
