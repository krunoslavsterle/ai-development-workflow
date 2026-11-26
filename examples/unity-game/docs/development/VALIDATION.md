# Validation (illustrative Unity project)

- `compile` (worker): batchmode script compilation, see `scripts/unity-compile.sh`. Fails on
  any compiler error. Workers run it before reporting `ready_for_review`.
- `editmode-tests` (orchestrator): Unity Test Framework EditMode tests after the review
  passes. Results: NUnit-compatible XML in `Logs/TestResults/` (parsed as JUnit-style
  `testcase` elements by `aidf`).
- `player-build` (closeout): one player build per increment, not per task.
- Manual: the play-test checklist in the profile's `manual` list is confirmed by the user
  at acceptance (`aidf package <id> accept --manual-check ...`).
- Never run two Unity editor instances on the same project; the single-writer rule keeps
  validation sequential.
