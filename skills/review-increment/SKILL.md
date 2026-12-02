---
name: review-increment
description: Manually invoked, read-only review of the complete increment in the checkout the user opened.
---

# Review an increment

Review directly in this session with the user's selected model and reasoning. Do not start subagents, switch models, create or switch branches or worktrees, or modify code. If independent review is required, the user must invoke this in a separate session from implementation; distinguish a self-review from independent review.

Read the approved plan directly from the project source. Identify the base and candidate from the request, plan and Git; ask for the missing ref only if the range cannot be determined confidently. Inspect the combined diff against the plan, paying particular attention to regressions, security and data invariants, and verification gaps. Review is static by default. Do not run tests or builds unless asked; inspect existing evidence and state what it actually covers.

Return findings in severity order with file/line references, impact and what would verify a fix. Say when there are no blocking findings and list relevant unverified checks. Do not implement fixes, change provider records, publish or mark the increment accepted. The user can pass findings back to `execute-increment` in the implementation session.
