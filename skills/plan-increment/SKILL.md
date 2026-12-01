---
name: plan-increment
description: Delegate planning of an Increment or complex Standalone task and coordinate plan approval and preparation.
---

# Plan increment

The main session is the orchestrator for planning and execution. The planner session authors the draft.

Give the planner the objective, approved constraints and source entry points. The planner owns discovery and reading of the authoritative documentation. The orchestrator uses the planner's summary and source references for coordination and consults a specific section when a decision or discrepancy requires it.

1. Run `.ai-framework/scripts/aidf config validate`. Pass the available increment ID or source link, project checkout, provider protocol path and existing local package path to the planner. Have the planner locate the source and any existing external draft.
2. For a revision of the same increment, follow up with its live planner using the package path, affected task IDs and requested changes. For a new draft, a material change of scope or an unavailable planner, start one planner with fresh context (disable conversation inheritance). Use the runtime's named `planner` role when available. Resolve the assignment with `aidf model planner --reasoning high` and pass the supported model and reasoning settings. Give it [the draft procedure](references/draft-plan.md) and wait for the local draft. When the runtime lacks named roles, give the same brief and procedure to a fresh session with access to the checkout and documentation provider, and record the fallback. If provider access is missing, resolve that runtime capability so the planner can continue its research. If no separate session can do the work, report the blocker.
3. Keep the planner's actual session ID if available. Use the planner’s draft check summary. Return correctable routing or coverage gaps to the same planner. Ask the decision owner to resolve material scope or configuration choices before seeking approval of the affected plan. When publication is authorized, have the planner publish and reconcile the plan under the provider protocol and return the source link and revision. Present the draft and open decisions. Wait for actual plan approval if required. A follow-up approving the same draft continues from this step.
4. Record the approval reference in `source.approval_ref` or in the Standalone front matter. Run `aidf validate <id>`, then `aidf prepare <id>`. For a prepared package with an approved revision, use `aidf prepare <id> --refresh`. Register the recorded planner ID with `aidf session <id> --role planner --id <session-id>` after preparation. Report the execution ID, package path and status. Execution begins through the execution skill when authorized.
5. Route a worker's context addendum to the planner with the task and plan revision. Use the [revision procedure](../../../.ai-framework/docs/PLANNING.md#plan-revisions) when the finding changes the approved contract.

Use the canonical package for new plans. Put temporary revision and recovery drafts in
its `execution/scratch/`, then remove them once the revision is applied. Pass the approved
source IDs, changed sections and relevant local paths in handoffs. Read full source
material only when the assignment needs it.
