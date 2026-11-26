# Example B - .NET backend service (illustrative)

The same generic agents and skills as Example A, configured for a .NET service. The
service, its paths (`src/Billing/...`) and the scripts' target solution are fictional; the
scripts are illustrative wrappers around standard `dotnet` commands and are not executed
by anything in this repository.

| File | Shows |
|---|---|
| `.ai-framework/project.yaml` | build/unit-test/integration-test profiles, local documentation, no extensions |
| `scripts/*.sh` | wrappers producing structured results for `aidf` |
| `agent-work-example/standalone/S-20260115-3f9a-fix-invoice-rounding/task.md` | a standalone task (no external provider) |
| `agent-work-example/increments/INC-007/` | a small increment with one `context.md` |

Validation order chosen by this project: build + unit tests by the worker -> independent
review -> integration tests once per increment (integration profile).
