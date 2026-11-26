---
name: plan-increment
description: Plan an Increment or complex Standalone task from approved requirements.
---

# Plan increment

Use `.ai-framework/scripts/aidf` for configuration and package checks. Consult [planning contracts](../../../.ai-framework/docs/PLANNING.md) for artifact details in an installed project.

1. Run `aidf config validate`. Read the approved local requirements or follow the configured external provider protocol. Record source revisions. Check the architecture system map first, then the affected system docs and ADRs. Verify only the code and tests the plan depends on.
2. Use `aidf init increment <id> --title "<title>"`. Add `--small` for one context file. For Standalone use `aidf init standalone --title "<title>"` and fill `task.md` with its routing front matter.
3. Put outcomes, scope and decisions in the Increment overview. Place each shared contract and verified entry point in one context file. Use the emitted task template for a single spec per task, including external requirements. A task should be independently verifiable. Put dependencies, role assignments, validation and required or optional context references in the manifest. Refer to existing project files as `project:<path>`.
4. Surface missing contracts and open decisions for approval. Record the authority's reference in `source.approval_ref` or the Standalone front matter when required. Run `aidf validate <id>`, fix errors, then run `aidf prepare <id>`.

Read `.ai-framework/docs/MODEL_SELECTION.md` for a non-default assignment. Project agents can be selected through `agents.extensions`. For a revision, edit the affected files, increment the plan revision, record the new approval and run `aidf prepare <id> --refresh`.

Return the execution ID, package path, task count and open decisions.
