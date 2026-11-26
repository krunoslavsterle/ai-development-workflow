---
# Illustrative standalone task (normally .agent-work/standalone/<id>-<slug>/task.md).
schema_version: 1
framework_version: "1.0.0"
execution_id: "S-20260115-3f9a"
base_commit: "89abcdef0123456789abcdef0123456789abcdef"
provider: local
plan_revision: "1"
approval_ref: null
source_ref: null
worker: worker-weak
reasoning: medium
reviewer: reviewer
review_policy: full
validation_profile: default
required_context: []
optional_context: []
scope: ["src/Billing/**", "tests/Billing.Tests/**"]
---

# Fix invoice total rounding

## Objective

Invoice totals equal the sum of rounded line totals (banker's rounding is wrong here).

## Background

Customer report: totals differ by 0.01 from line sums. `InvoiceCalculator.Total` rounds the
raw sum with `MidpointRounding.ToEven`; the accounting rule (ADR-0012) requires rounding
each line with `AwayFromZero` before summing.

## Code entry points

- `src/Billing/InvoiceCalculator.cs` `Total`, `LineTotal`
- `tests/Billing.Tests/InvoiceCalculatorTests.cs` - existing test pattern

## Required changes

1. Round each line total with `MidpointRounding.AwayFromZero` to 2 decimals; sum rounded lines.

## Scope boundaries

- Out of scope: tax calculation, currency conversion.

## Acceptance criteria

- [ ] AC1: Lines 0.125 + 0.125 produce total 0.26.
- [ ] AC2: Existing calculator tests still pass.

## Tests

- Add a parameterized test for AC1 and a regression case from the customer report.
