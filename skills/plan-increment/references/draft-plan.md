# Draft the implementation plan

Use this procedure in the delegated planning session. Return the local package path, execution ID, task count, source references and decisions that need approval to the coordinating session.

1. Read `.agents/skills/ponytail/SKILL.md` from the installed project. When developing AIDF itself before its distribution pin is available, use verified local references. Read the approved requirements through the configured provider or use the source material supplied by the coordinator. Record source revisions and report any that are unavailable. Check the architecture system map, affected design documents and the code and tests the plan depends on.
2. Use `.ai-framework/scripts/aidf init increment <id> --title "<title>"` for a new package. Add `--small` for one context file. For Standalone, use `aidf init standalone --title "<title>"` and its `task.md` front matter. Reuse the existing draft for revisions.
3. Use the artifact ownership rules in the [planning contracts](../../../../.ai-framework/docs/PLANNING.md). Create one worker-ready spec per Increment task from the `task_template` returned by init. Apply the documented revision procedure when an approved contract changes.
4. Run `aidf validate <id> --draft` in the execution checkout. Compare requested and resolved assignments. Align unintended fallbacks with project routing or surface the configuration decision. Trace each task and final acceptance claim to its planned evidence. Choose the narrowest configured checks that cover the task's acceptance and affected boundaries. Plan the full applicable integration checks against the final candidate. Map every mandatory automated claim to an actual required step in the selected integration profile and confirm the command and owner. Keep manual and user-owned checks separate.
   For new tests, apply `workflow.write_e2e_tests` (false by default). Reserve integration
   tests for behavior that requires a real boundary, and plan unit tests through owning
   behavior or parent methods. Keep assigned execution of existing suites separate.
5. Check prerequisites against the approved Git baseline. For a missing prerequisite or coverage gap, report the affected criterion, missing reference or command, owner and decision needed. Return unresolved decisions and affected tasks with the draft check result.
6. Hand the draft back for publication, approval and preparation. Leave implementation to the workers.
