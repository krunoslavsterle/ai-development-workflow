# Project configuration

`.ai-framework/project.yaml` is project-owned. `project` and `documentation` describe the project for agents. The CLI uses only `validation`; other settings do not control session models, roles or workflow. Set models and MCP access in your runtime. Do not put credentials in the project YAML.

Under `validation.profiles`, define named profiles with ordered `steps`. Each step has a lowercase `name`, `run` (argv list, or a string run with `bash -c`), optional positive `timeout_seconds`, and optional `report: {format: junit, path: relative/glob.xml}`. The path must stay inside the checkout. `validation.default_profile` sets the default. Optional `validation.resources.<profile>.<step>` names a local cross-project lock for a shared resource. Run only trusted, project-owned commands.

`aidf config validate` checks the utility config. Older validation profiles remain usable; fields relating to previous state or evidence policy are not interpreted.
