# Documentation providers

The project declares the authoritative source for increment plans, requirements and task records in `AGENTS.md` or `.ai-framework/project.yaml`. The helpers do not connect to it. Each skill reads the relevant record directly from the project source available in its session.

For Salt, configure the MCP server in Pi or Codex and document the workspace, increment and task collections and allowed status transitions in a project-owned protocol. Resolve numeric labels by exact ID in the configured collection. The implementation session updates task progress directly; review publishes its report as an increment subpage; closeout marks the accepted increment Done. Read applicable workspace rules before writing, preserve unrelated fields, and distinguish confirmed writes from pending ones. Provider downtime does not stop local implementation.

Local projects can use Markdown for plans, evidence and review reports. Do not invent a remote update when none is configured.
