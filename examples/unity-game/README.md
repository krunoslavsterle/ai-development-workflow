# Unity tower upgrade example

A schema-2 configuration and plan for a fictional Unity game. The wrappers expect an
installed Unity Editor, a suitable project and a project-owned player build method.
Set `UNITY_PATH` to the authorized Editor binary.

1. Install the framework into the Git project. Copy this example's project configuration,
   agent extensions, skills and validation scripts. Merge the ignore rules for generated
   Unity files. Commit the configuration and assigned skill files.
2. Configure the external provider in the project and copy
   `agent-work-example/increments/INC-014/` to `.agent-work/increments/INC-014/`.
   Set the exact approved project baseline and plan reference.
3. Run the installed `.ai-framework/scripts/aidf config validate`, followed by
   `aidf validate INC-014`, `aidf prepare INC-014` and `aidf package INC-014 start`.
4. T01 and T03 can be active in different worktrees. T02 starts after T01 integrates.
   Confirm each worker's actual cwd and model before validation, submission and integration.
5. Run integration checks on the final commit. Register `asset-reviewer` for the independent
   candidate review. Record manual gameplay and art acceptance before closeout.

The resource ID `unity-editor:local` serializes procedures that share the same local Editor
resource. Cleanup protects files left in worktrees. Preserve needed output and remove
confirmed disposable artifacts before retrying cleanup.
