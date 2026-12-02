---
name: review-increment
description: Manually invoked, detailed review of the complete increment; read-only in Git, with findings published to the increment's documentation.
---

# Review an increment

Review directly in this session with the user's selected model and reasoning. Do not start subagents, switch models, create or switch branches or worktrees, or modify code. If independent review is required, the user must invoke this in a separate session from implementation; distinguish a self-review from independent review.

Read the approved plan directly from the project source. Identify the base and candidate from the request, plan and Git; ask for the missing ref only if the range cannot be determined confidently. Review the entire combined diff against the approved plan. Trace affected behavior across boundaries, including callers, tests and unchanged code where needed. Check correctness, regressions, security and data invariants, error and recovery paths, and verification gaps. Do not stop at the first blocker. Review is static by default. Do not run tests or builds unless asked; inspect existing evidence and state what it actually covers.

Write a detailed report with the base and candidate SHAs, scope reviewed, evidence and its limits, and findings in severity order. For each finding include file/line references, when it occurs, impact, a concrete proposed fix, and how to verify it. Distinguish confirmed defects from risks and unverified checks. State whether any findings block acceptance, including when there are none.

For Salt projects, publish the full report as a subpage of the exact increment record, titled `Review — <candidate short SHA>`. Read workspace rules before writing and follow the project protocol. If a report for the same candidate and review already exists, reuse it rather than creating a duplicate; preserve other reviews and user-authored material. Confirm the parent and return the subpage link with a concise verdict. If publication fails, return the full report in the session and say that it was not published. Do not change the increment or task status, implement fixes, push code, or mark the increment accepted. The user can pass the findings back to `execute-increment`.
