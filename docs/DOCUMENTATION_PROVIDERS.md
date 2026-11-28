# Documentation providers

Where requirements, increments and task records live. The framework never requires an
external provider; Standalone and Direct work never need one unless project rules say so.

## Local provider (`documentation.provider: local`)

Requirements and task sources are files in the repository (`documentation.requirements`,
`documentation.task_source`). If the project tracks status in files, include those edits
in the reviewed task before technical completion. Record the sync reference once the
reviewed update exists.

## External provider (`documentation.provider: external`)

Example: salt.md accessed through an MCP server the project already configured in
`.codex/config.toml`. The framework ships no MCP server and stores no workspace
identifiers; the project's `documentation.external.protocol` document describes its
identifiers and status mapping.

Generic protocol:

1. **Read** only approved requirement records relevant to the increment/task.
2. **Read** the assigned increment and task records.
3. **Retrieve** approved implementation plans (planner exports them into the package).
4. **Preserve** source IDs and revisions in `manifest.yaml` (`source.*`,
   `tasks[].source_ref`, `requirement_refs`) and in task specifications.
5. **Update** execution metadata and statuses as the project protocol allows. Record
   the task's integrated checkpoint when implementation is tracked separately.
6. **Record** accepted status only when the exact integration candidate clears its
   configured gates and the project authorizes the transition.

Who talks to the provider: planner (read, plan export) and orchestrator (status updates).
Workers and reviewers never query it to re-plan.

## Synchronization records

Every required provider update is tracked so it cannot be forgotten or faked:

```bash
aidf sync <exec> add --task T01 --item "record T01 integrated commit"
aidf sync <exec> done --id SYNC-001 --ref "<provider record>@<revision>"
aidf sync <exec> list
```

`done` requires a reference returned by the provider. If the provider is unavailable, leave
the item pending (and block the package if work cannot continue). `aidf closeout` refuses
while sync items are pending; cleanup therefore never removes unsynchronized work.

Never invent provider data, and never report a synchronization that did not happen.
