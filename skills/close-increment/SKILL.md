---
name: close-increment
description: Close out an accepted increment - final gates, documentation sync, architecture map updates, evidence and metrics retention, session closeout, safe package cleanup. Use after acceptance of an increment package.
---

# Close increment

`aidf` = `.ai-framework/scripts/aidf`.

1. Gates: `aidf status <id>` shows every task `completed`; integration validation and
   review passed (`aidf next <id>` names anything missing).
2. Acceptance: the package must be `awaiting_acceptance` with acceptance recorded by
   `aidf package <id> accept --ref "<who/where>" [--manual-check "<check>"]...`. Record only
   an acceptance the user actually gave.
3. Documentation sync: update the configured provider (task/increment statuses, execution
   metadata) per `.ai-framework/docs/DOCUMENTATION_PROVIDERS.md`, then mark each
   `aidf sync <id> done --id ... --ref ...`. If the provider is unavailable, leave the
   item pending and stop; never report a sync that did not happen.
4. Durable knowledge: update only architecture documents whose content actually changed
   (system map entry, `systems/<system>.md`, new ADR for a new decision). Product decisions
   go to requirements documentation. Do not copy the execution package into docs.
5. `aidf closeout <id> --architecture updated|unchanged` - verifies the gates again,
   retains evidence and compact metrics, marks the package completed, and lists sessions.
6. Close the listed sessions with the native tool when available (multi-agent v1
   `close_agent`; v2 has no close tool - sessions end with the parent).
7. `aidf cleanup <id>` removes only this completed package. Report: evidence_ref,
   metrics_ref, architecture files changed, anything left for the user (commits are the
   user's decision).
