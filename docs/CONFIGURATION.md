# Project configuration reference

`.ai-framework/project.yaml` is the framework configuration of a project (not Codex
configuration). It is project-owned: installation creates it once from
`templates/project.yaml`; updates never touch it. Validate with `aidf config validate`
(errors are fatal; warnings list unknown keys and missing referenced files). Machine
schema for editors: `.ai-framework/schemas/project.schema.json` (the authoritative
validator is `aidf`).

Secrets are rejected: keys containing `api_key`, `token`, `secret`, `password` or
`credential` are errors. Paths are relative to the project root; absolute paths and `..`
are rejected.

| Key | Default | Description |
|---|---|---|
| `schema_version` | required | `2` |
| `project.name` | required | display name |
| `project.type` | - | free text (application, game, library, ...) |
| `documentation.provider` | `local` | `local` or `external` |
| `documentation.requirements`, `.task_source` | - | local requirement/task locations |
| `documentation.external.name` | required if external | provider name, e.g. `salt.md` |
| `documentation.external.mcp_server` | - | MCP server name configured in the harness. Install or update makes it available to the Pi planner. |
| `documentation.external.protocol` | - | project document with id/status mapping rules |
| `architecture.entrypoint`, `.system_map`, `.systems`, `.decisions` | - | durable architecture locations |
| `instructions.project_workflow`, `.coding_standards` (+ any key) | - | project instruction documents |
| `validation.default_profile` | required when profiles exist | profile for tasks without an explicit one |
| `validation.integration_profile` | - | package-level profile (otherwise `closeout`-owned steps of the default profile) |
| `validation.profiles.<name>` | - | see below |
| `validation.resources.<profile>.<step>` | - | stable physical resource ID for shared validation |
| `workflow.single_writer` | `true` | one writing package per working tree |
| `workflow.require_plan_approval` | `true` | increments need `source.approval_ref` |
| `workflow.standalone_requires_approval` | `false` | standalone tasks need `approval_ref` |
| `workflow.require_independent_review` | `true` | forbids review policy `none` |
| `workflow.require_manual_acceptance` | `true` | closeout needs `aidf package accept` |
| `workflow.max_fix_attempts` | `2` | per-task fix budget (0-10) |
| `workflow.reuse_worker_sessions` / `reuse_reviewer_sessions` | `true` | session reuse |
| `workflow.default_review_policy` | `full` | default task review policy, including Standalone |
| `workflow.rereview` | `delta` | `delta` or `full` Standalone re-reviews |
| `workflow.reviewer_runs_validation` | `false` | reviewer-owned steps become task gates and appear in review briefs |
| `workflow.write_e2e_tests` | `false` | allow authoring new end-to-end tests in this project |
| `execution.max_parallel_agents` | `4` | positive integer, including `1` for serial execution. The available runtime slots can lower effective concurrency. |
| `execution.directory` | `.agent-work/` | execution workspace (Git-ignored) |
| `execution.snapshot_exclude` | `[]` | extra pathspecs for legacy snapshot collection. Increment checks use clean worktrees with Git-ignored output. |
| `retention.evidence_dir` | `.agent-work/evidence/` | evidence summaries kept after cleanup (choose a committed path to keep them in Git) |
| `retention.metrics_dir` | `.agent-work/metrics/` | compact metrics per package |
| `retention.keep_logs` | `failed` | `none`, `failed` or `all` logs copied at closeout |
| `retention.cleanup_after_closeout` | `true` | automatically clean a normally completed Increment |
| `retention.generated_worktree_paths` | `[]` | extra exact relative directories to discard when Git ignores them in managed worktrees |
| `models.default_worker` | `worker-strong` | worker when none is assigned |
| `models.default_reasoning` | `medium` | worker reasoning default |
| `models.default_reviewer_reasoning` | `medium` | reviewer reasoning default (`strict` -> `high`) |
| `models.profiles.<agent>` | `{}` | fixed workers use `model`, `plan_reasoning` and optional `escalation_reasoning`; legacy profiles use `reasoning: [levels]`. See `MODEL_SELECTION.md` |
| `models.fallback` | `escalate` | unsupported reasoning: `escalate`, `block`, `parent` |
| `agents.extensions.<name>` | `{}` | project agents - see `EXTENSIONS.md` |
| `metrics.codex_home` | `$CODEX_HOME` or `~/.codex` | where Codex session logs are read |
| `metrics.pricing.<model>` | - | `{input, cached_input, output}` price per 1M tokens for cost estimates |
| `metrics.currency` | `USD` | label for cost estimates |

Reasoning levels: `minimal`, `low`, `medium`, `high`, `xhigh`.

## Validation profiles

```yaml
validation:
  default_profile: default
  integration_profile: integration
  profiles:
    default:
      instructions: docs/development/VALIDATION.md   # optional project document
      steps:
        - name: build                 # lowercase identifier, unique in the profile
          run: scripts/check-build.sh # string -> `bash -c`; list -> argv without shell
          owner: worker               # worker | orchestrator | reviewer | closeout
          timeout_seconds: 900        # default 1800
          required: true              # default true; false = informational
          report: { format: junit, path: "TestResults/**/*.xml" }   # optional
      manual:                         # manual checks confirmed at acceptance
        - Visual check of the main menu
    integration:
      steps:
        - { name: integration-tests, run: scripts/integration-tests.sh, owner: orchestrator }
```

Shorthand: `default: { build: <cmd>, test: <cmd> }` creates worker-owned steps in order.

Ownership defines who runs a step and when it gates:

| Owner | Runs | Gate |
|---|---|---|
| `worker` | assigned task checkout | planned task checks before submission |
| `orchestrator` | assigned task or integration checkout | planned task checks or candidate validation |
| `reviewer` | assigned reviewer for configured checks | configured task or candidate checks |
| `closeout` | orchestrator, once per package | package gates (when no integration profile is set) |

Steps run in the listed order. An Increment manifest lists the check names for each
task. A shared tool or service can use the same `validation.resources.<profile>.<step>`
ID across checkouts. See [validation](VALIDATION.md).

Finish schema-1 packages with their compatible framework pin. After updating the managed
distribution from `v1.3.0`, migrate the project-owned configuration to schema 2 and run
`aidf config validate`.

## Minimal example

```yaml
schema_version: 2
project: { name: Example }
validation:
  default_profile: default
  profiles:
    default: { build: scripts/check-build.sh, test: scripts/run-tests.sh }
```

Everything else takes the defaults above.
