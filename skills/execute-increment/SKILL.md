---
name: execute-increment
description: Implement an approved increment directly in this session with the user's selected model and checkout.
---

# Execute an increment

Before implementation or repairs, read and apply the full installed `.agents/skills/ponytail/SKILL.md`.

**This session is the implementer.** Use the currently selected model and reasoning. Do not delegate, spawn or resume a subagent, switch model, or act as an orchestrator. Read the approved plan directly from the project source and carry out the entire authorized increment, including fixes and formatting.

**The user owns branch and worktree setup.** Stay in the checkout and branch the user selected. Do not create, switch, remove or move branches or worktrees. If the intended checkout is not the current one, explain the mismatch and ask the user to open it. Preserve unrelated changes and do not start a second writer in the checkout.

Commit logical checkpoints as appropriate and continue within scope without waiting between tasks. Do not create a managed AIDF package, register a session, submit checkpoints to a CLI or wait on provider sync. Use native build/test commands or optional AIDF utilities. Run required checks on the combined candidate; no routine suites between tasks. Record actual results and never claim skipped or failing checks passed.

**Publish progress as you work.** When authorized execution begins, set the increment's online record to Active (in Salt for Salt projects) before starting the first task, following the project provider protocol. In Salt, set each task Active when you start it and Done as soon as its implementation is complete. Do not wait for final review or acceptance and do not write a Git SHA to the task. Task Done means implementation is complete, not that the increment has passed review. The increment stays Active until closeout. Confirm updates by readback. If publication fails, record the pending update and continue without waiting.

After an interruption, inspect Git and the approved plan and continue from actual progress. Fix related findings together in the same checkout. Escalate only material scope, safety, access or cost decisions, destructive conflicts, or genuine blockers. Do not push or deploy without authorization.

When implementation and authorized verification are complete, report the candidate SHA, checks and limitations. **Do not start review yourself.** The user invokes `review-increment` manually; if independence is required, they use a separate session. Do not claim independent review or final acceptance before it happens.
