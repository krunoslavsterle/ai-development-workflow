---
name: execute-increment
description: Coordinate execution, integration, review, validation and acceptance of an AIDF increment.
---

# Execute increment

The main session orchestrates. Use `.ai-framework/scripts/aidf` as `aidf` from the coordinating checkout. Begin with `aidf resume <id>`. Start a prepared increment with `aidf package <id> start`, or resume a paused or unblocked increment with `aidf package <id> resume`. Use `aidf next <id> --all` to find eligible tasks and package actions.

## Task attempts

1. Reserve with `aidf task <id> <task> start` or `fix-start`. Provide `--runtime-limit` and `--open-sessions` from the runtime when available. Read the assigned branch, cwd, attempt, inputs, result path, and effective spawn profile. Dispatch only a new reservation with verified capacity and a runtime that can use the assigned cwd. A repeated reservation requires checking runtime session identity before dispatch.
2. Give the approved brief to the worker. Confirm its actual cwd and profile and run `aidf session <id> --task <task> --attempt <n> --id <session> --cwd <cwd> --model <model> --reasoning <effort>`. To reuse an eligible idle session, confirm it can adopt the checkout, request `--reuse-session <session>` during reservation and register the confirmed cwd.
3. Wait for the worker to commit and finish writing. Run the assigned checks using `aidf run-validation <id> <task> --attempt <n>` and step options where needed. Check the assigned result artifact and call `aidf task <id> <task> submit --attempt <n>`.
4. Integrate using `aidf task <id> <task> integrate --attempt <n>`. Its checkpoint authorizes dependent tasks. For a pending merge intent, `aidf resume <id>` reconciles the saved exact candidate.
5. For interrupted or conflicted work, record `task … block --attempt <n> --reason … --next-action …`. Use `--writer-stopped` only after verifying the runtime writer stopped or never spawned. Unblock the old attempt and reserve a fresh attempt on the current integration base. Preserve its previous refs and local changes. A paused package retains all attempts.

## Candidate gates

- Run `aidf run-validation <id> --integration --candidate <commit>` with the required steps.
- Open review using `aidf integration <id> start`. Bind the independent session with `aidf session <id> --role integration-reviewer --review-id <review> --id <session>`. Record the candidate verdict via `aidf integration <id> pass` or `fail` after verifying the artifact. Route blocking findings to their owning tasks and use their fix attempts.
- For required acceptance, run `aidf package <id> await-acceptance`, present the candidate and manual checks, then record the user's decision with `aidf package <id> accept --ref <reference>`.
- Follow `close-increment` for synchronization, retention and cleanup.
