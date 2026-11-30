---
name: close-increment
description: Synchronize records and retain evidence for a completed Increment.
---

# Close increment

Use `.ai-framework/scripts/aidf next <id>` to identify the next gate. For checks, finding verification or acceptance, follow `../execute-increment/SKILL.md`. Include tracked documentation changes in the reviewed task before technical completion.

- For `sync`, follow the project's provider protocol and record verified updates with `aidf sync <id> done --id <sync-id> --ref <reference>`. Leave unresolved sync items pending.
- For `closeout`, run `aidf closeout <id> --architecture updated|unchanged`. Close any listed sessions with the native tool if available.
- Normal closeout cleans up automatically by default. Report its cleanup result and retained
  evidence references. If cleanup was partial, retain the listed protected worktrees. Use
  `aidf cleanup <id> --dry-run` for a later inventory or `aidf cleanup <id>` to retry.

Closeout binds the single final review, verified blocker resolutions and applicable validation
evidence to the integrated deliverable, and records any required acceptance on that candidate.
Cleanup removes clean registered worktrees after retention. Preserve dirty worktrees and
reconcile active assignments before retrying.

When the user explicitly directs closure despite unmet gates, run
`aidf closeout <id> --architecture updated|unchanged --override --reason "<user decision>"`.
Report the recorded exceptions. Keep worktrees and evidence. Use the provider's rules for
any separate status synchronization and preserve the distinction between manual closure
and technical acceptance.
