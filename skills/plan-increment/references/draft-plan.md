# Draft the implementation plan

Use this procedure in the delegated planning session. Return the local package path, execution ID, task count, source references and decisions that need approval to the coordinating session.

1. Read the approved requirements through the configured provider, or use source material supplied by the coordinator. Record source revisions and report any that are unavailable. Check the architecture system map, affected design documents and the code and tests the plan depends on.
2. Use `.ai-framework/scripts/aidf init increment <id> --title "<title>"` for a new package. Add `--small` for one context file. For Standalone, use `aidf init standalone --title "<title>"` and its `task.md` front matter. Reuse the existing draft for revisions.
3. Follow the [planning contracts](../../../../.ai-framework/docs/PLANNING.md). Put outcomes, scope and decisions in the overview. Write each shared contract once and reference it from individual task specifications. Put dependencies, role assignments, validation and context references in the manifest. Use `project:<path>` for existing project files. Increment the plan revision when revising an approved plan.
4. Hand the draft back for publication, approval and preparation. Leave implementation to the workers.
