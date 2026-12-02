---
name: execute-increment
description: Complete the whole approved increment with one continuous writer; AIDF utilities are optional.
---

# Execute an increment

Hand off once: send one writer the increment ID, a link or path identifying the approved plan revision, confirmation that execution is authorized, and the intended checkout path. The coordinator does not load, copy, or summarize the full plan. The writer reads it directly from the configured provider or repository and uses it for the whole increment. The reviewer reads the relevant criteria directly and reviews the actual candidate. The coordinator opens only the specific passage needed to resolve a blocker or scope question. Use the existing intended checkout regardless of branch spelling; if isolation is needed create one increment checkout, not a coordinator branch plus worker branch. Confirm no other writer owns it. Do not initialize a legacy execution package, reserve tasks, register write turns, submit to a helper, or poll `next`. A task boundary is not a handoff. The writer implements, commits logically, formats and fixes the entire change without waiting for the coordinator. Track progress in the plan, Git or optional `aidf note`; provider publication is separate from permission to write.

Use native build/test commands from the project or the optional unbound `aidf run-validation --profile NAME`. Run required suites on the combined candidate, not once per task. If a helper fails, inspect the cause, use the equivalent native operation, and record its actual result. An unavailable helper is not a failed product test, nor is it a passing one. Keep build, database and deployment restrictions. Never run destructive commands merely because a wrapper failed.

On interruption inspect HEAD, diff, notes and actual runtime ownership. Resume the known writer, or replace it only after confirming it stopped. Preserve its checkout and existing work. No reapproval for recovery, changing technical steps, collaborating on a fix or using different files within scope.

Arrange independent review of the exact combined candidate. Route all related findings to the same writer together; it may fix interdependent parts in the order that works. Retain individual proof, including a targeted regression when applicable, and rerun affected checks on the final SHA. Do not impose retry counts or require a green intermediate commit. A known failing required gate blocks claiming success, not further repair. The coordinator handles remaining review, CI and provider updates without prompting at task boundaries. Follow close-increment. Escalate only a material scope/security/budget decision, destructive conflict, missing indispensable access, genuine exhausted alternatives or explicitly required human acceptance.
