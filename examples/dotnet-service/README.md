# .NET billing service example

A schema-2 configuration for a fictional .NET billing service. The repository includes
the plan and command wrappers. Adapt the scope paths, solution, filters and JUnit logger
to your service.

1. Install the framework into a Git project. Copy this example's project configuration,
   validation scripts and relevant ignore rules. Commit them alongside the installed skills.
2. Copy `agent-work-example/increments/INC-007/` to `.agent-work/increments/INC-007/`.
   Replace the illustrative baseline with the full project commit and record your plan approval.
3. From the coordinating checkout run `.ai-framework/scripts/aidf config validate`, then
   `aidf validate INC-007`, `aidf prepare INC-007` and `aidf package INC-007 start`.
   Use the installed script for all commands.
4. Reserve T01 and run its build and unit tests for the registered attempt. Submit and
   integrate its commit. T02 starts from that integration checkpoint.
5. Run `aidf run-validation INC-007 --integration --candidate <commit>` for the final
   candidate. Record the independent integration decision and close out. This project's
   separate PR process supplies user acceptance.

The Standalone example under `agent-work-example/standalone/` uses its own task review.
Copy it to `.agent-work/standalone/` and set the front matter baseline before preparing it.

Unit tests emit JUnit XML. Integration tests emit TRX under `TestResults/`. AIDF retains
validation summaries at closeout. Cleanup protects files left in worktrees, including
ignored build outputs. Preserve any required reports or build artifacts and remove
confirmed disposable outputs before retrying cleanup.
