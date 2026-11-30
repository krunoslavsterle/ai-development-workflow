---
name: plan-increment
description: Delegate planning of an Increment or complex Standalone task and coordinate plan approval and preparation.
---

# Plan increment

The main session is the orchestrator for planning and execution. The planner session authors the draft.

Give the planner the configured model and the context needed for a detailed plan. In the main session, use the planner's summary, decisions, and source references. Read the relevant sections when checking a finding or preparing an approval decision.

1. Run `.ai-framework/scripts/aidf config validate`. Resolve the increment ID or source link and locate any existing package or external draft. For an external source, read the configured provider protocol.
2. For a revision of the same increment, follow up with its live planner using the package path, affected task IDs and requested changes. For a new draft, a material change of scope or an unavailable planner, start one planner with fresh context (disable conversation inheritance). Use the runtime's named `planner` role when available. Resolve the assignment with `aidf model planner --reasoning high` and pass the supported model and reasoning settings. Give the planner the source reference, project checkout, existing package location if any, and [the draft procedure](references/draft-plan.md). Send references instead of copying documents. Request the local draft and wait for it before presenting or publishing it. When the runtime lacks named roles, give the same brief and procedure to a fresh session with access to the checkout and record the fallback. If no separate session can do the work, report the blocker. An existing draft without planner involvement can be handed to the planner for review and revision.
3. Keep the planner's actual session ID if available. Use the planner’s draft check summary. Return correctable routing or coverage gaps to the same planner. Ask the decision owner to resolve material scope or configuration choices before seeking approval of the affected plan. Follow the provider protocol for any authorized publication and reconciliation, and present the draft, source link and open decisions. Wait for actual plan approval if required. A follow-up approving the same draft continues from this step.
4. Record the approval reference in `source.approval_ref` or in the Standalone front matter. Run `aidf validate <id>`, then `aidf prepare <id>`. For a prepared package with an approved revision, use `aidf prepare <id> --refresh`. Register the recorded planner ID with `aidf session <id> --role planner --id <session-id>` after preparation. Report the execution ID, package path and status. Execution begins through the execution skill when authorized.
5. Route a worker's context addendum to the planner with the task and plan revision. Use the [revision procedure](../../../.ai-framework/docs/PLANNING.md#plan-revisions) when the finding changes the approved contract.

Use the canonical package for new plans. Put temporary revision and recovery drafts in
its `execution/scratch/`, then remove them once the revision is applied. Pass the approved
source IDs, changed sections and relevant local paths in handoffs. Read full source
material only when the assignment needs it.
