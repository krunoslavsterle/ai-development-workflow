---
# Execution metadata (schema v1). Validate with: .ai-framework/scripts/aidf validate {{EXECUTION_ID}}
schema_version: 1
framework_version: "{{FRAMEWORK_VERSION}}"
execution_id: "{{EXECUTION_ID}}"
base_commit: "{{BASE_COMMIT}}"
provider: local
plan_revision: "1"
approval_ref: null              # required only if workflow.standalone_requires_approval is true
source_ref: null                # optional external task/issue id
worker: {{WORKER}}
reasoning: {{REASONING}}
reviewer: reviewer
review_policy: {{REVIEW_POLICY}}
validation_profile: {{VALIDATION_PROFILE}}
required_context: []            # e.g. [context.md] or ["project:docs/architecture/systems/x.md"]
optional_context: []
scope: []                       # optional expected path globs, e.g. ["src/Billing/**"]
---

# {{TITLE}}

## Objective

<One or two sentences: the verifiable outcome.>

## Background

<Only what the worker cannot cheaply find: cause of the bug, relevant decision, links.>

## Code entry points

- `<path>` `<symbol>` — <why>

## Required changes

1. <Change and the contract it must satisfy>

## Scope boundaries

- Out of scope: <...>

## Acceptance criteria

- [ ] AC1: <exact, observable criterion>

## Tests

- <Required tests>
