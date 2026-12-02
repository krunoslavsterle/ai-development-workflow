# Optional `aidf` utilities

| Command | What it does |
|---|---|
| `aidf doctor` or `aidf config validate` | Read project YAML and report available validation profiles. |
| `aidf run -- <executable> [args...]` | Run an explicit command without a shell. Stream output to stderr and report its exit code. |
| `aidf run-validation --profile NAME` | Run configured checks and return log paths and actual results. Use repeated `--step NAME` to select steps, `--timeout SECONDS` to override a timeout, or `--keep-going` to continue after a failure. |
| `aidf note ID TEXT` / `aidf notes ID` | Append/read checkout-local observations in the checkout's Git metadata. |

Use `--root PATH` before the command to select the working directory. Helpers do not update a task, create a package, establish workflow authority or publish anything. You can always run the project commands directly. Validation logs are kept in a private temporary directory; copy any that are needed as durable evidence. Counts come from fresh configured JUnit reports or an `AIDF_RESULT_FILE` JSON result, never guesses.
