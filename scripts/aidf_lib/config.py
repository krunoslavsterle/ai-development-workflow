"""Project configuration (.ai-framework/project.yaml): loading, defaults, validation."""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

from .common import NAME_RE, REASONING_LEVELS, AidfError, is_safe_relative, load_yaml_file

CONFIG_SCHEMA_VERSION = 2
CONFIG_REL = ".ai-framework/project.yaml"

BUILTIN_AGENTS = {
    "planner": "planner",
    "worker-weak": "worker",
    "worker-strong": "worker",
    "reviewer": "reviewer",
}
EXTENSION_ROLES = ("worker", "reviewer", "specialist")
STEP_OWNERS = ("worker", "orchestrator", "reviewer", "closeout")
REVIEW_POLICIES = ("none", "batch", "full", "strict")
PROVIDERS = ("local", "external")
KEEP_LOGS = ("none", "failed", "all")
FALLBACKS = ("escalate", "block", "parent")

DEFAULTS: dict[str, Any] = {
    "documentation": {"provider": "local"},
    "validation": {"default_profile": None, "integration_profile": None, "profiles": {}},
    "workflow": {
        "single_writer": True,
        "require_plan_approval": True,
        "require_independent_review": True,
        "require_manual_acceptance": True,
        "standalone_requires_approval": False,
        "max_fix_attempts": 2,
        "reuse_worker_sessions": True,
        "reuse_reviewer_sessions": True,
        "default_review_policy": "full",
        "rereview": "delta",
        "reviewer_runs_validation": False,
        "write_e2e_tests": False,
    },
    "execution": {"directory": ".agent-work/", "snapshot_exclude": [], "max_parallel_agents": 4},
    "retention": {
        "evidence_dir": ".agent-work/evidence/",
        "metrics_dir": ".agent-work/metrics/",
        "keep_logs": "failed",
        "cleanup_after_closeout": True,
        "generated_worktree_paths": [],
    },
    "models": {
        "default_worker": "worker-strong",
        "default_reasoning": "medium",
        "default_reviewer_reasoning": "high",
        "profiles": {},
        "fallback": "escalate",
    },
    "agents": {"extensions": {}},
    "metrics": {"codex_home": None, "pricing": {}, "currency": "USD"},
}

KNOWN_TOP_LEVEL = {
    "schema_version", "project", "documentation", "architecture", "instructions", "validation",
    "workflow", "execution", "retention", "models", "agents", "metrics",
}
SECRET_HINTS = ("api_key", "apikey", "token", "secret", "password", "credential")


def _merge(defaults: dict, data: dict) -> dict:
    result = copy.deepcopy(defaults)
    for key, value in (data or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = value
    return result


def find_project_root(explicit: str | None = None) -> Path:
    """Locate the consumer project root.

    Order: explicit argument, AIDF_PROJECT_ROOT, the project owning this helper
    (when installed under <root>/.ai-framework/scripts), then the nearest
    ancestor of the working directory containing .ai-framework/project.yaml.
    """
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    elif os.environ.get("AIDF_PROJECT_ROOT"):
        candidates.append(Path(os.environ["AIDF_PROJECT_ROOT"]))
    else:
        here = Path(__file__).resolve()
        if here.parent.parent.name == "scripts" and here.parent.parent.parent.name == ".ai-framework":
            candidates.append(here.parent.parent.parent.parent)
        cwd = Path.cwd().resolve()
        candidates.extend([cwd, *cwd.parents])
    for candidate in candidates:
        if (candidate / CONFIG_REL).is_file():
            return candidate.resolve()
    if explicit or os.environ.get("AIDF_PROJECT_ROOT"):
        raise AidfError(f"project configuration not found: {candidates[0] / CONFIG_REL}")
    raise AidfError(f"project root not found: no {CONFIG_REL} in the current directory or its parents")


def _normalize_profile(name: str, raw: Any, errors: list[str]) -> dict:
    if not isinstance(raw, dict):
        errors.append(f"validation.profiles.{name}: must be a mapping")
        return {"steps": [], "manual": [], "instructions": None}
    manual = raw.get("manual") or []
    instructions = raw.get("instructions")
    if "steps" in raw:
        raw_steps = raw.get("steps") or []
        if not isinstance(raw_steps, list):
            errors.append(f"validation.profiles.{name}.steps: must be a list")
            raw_steps = []
    else:
        # Shorthand: `build: cmd` entries become worker-owned steps in order.
        raw_steps = [
            {"name": key, "run": value}
            for key, value in raw.items()
            if key not in ("manual", "instructions")
        ]
    steps = []
    seen = set()
    for index, step in enumerate(raw_steps):
        where = f"validation.profiles.{name}.steps[{index}]"
        if not isinstance(step, dict):
            errors.append(f"{where}: must be a mapping")
            continue
        step_name = step.get("name")
        if not isinstance(step_name, str) or not NAME_RE.match(step_name):
            errors.append(f"{where}.name: required lowercase identifier")
            continue
        if step_name in seen:
            errors.append(f"{where}.name: duplicate step '{step_name}'")
        seen.add(step_name)
        run = step.get("run")
        if isinstance(run, list):
            if not run or not all(isinstance(item, str) and item for item in run):
                errors.append(f"{where}.run: argv list must contain non-empty strings")
        elif not isinstance(run, str) or not run.strip():
            errors.append(f"{where}.run: required command string or argv list")
        owner = step.get("owner", "worker")
        if owner not in STEP_OWNERS:
            errors.append(f"{where}.owner: must be one of {', '.join(STEP_OWNERS)}")
        timeout = step.get("timeout_seconds", 1800)
        if not isinstance(timeout, int) or timeout <= 0:
            errors.append(f"{where}.timeout_seconds: must be a positive integer")
        report = step.get("report")
        if report is not None:
            if not isinstance(report, dict) or report.get("format") not in ("junit",) or not isinstance(report.get("path"), str):
                errors.append(f"{where}.report: expected {{format: junit, path: <relative glob>}}")
            elif not is_safe_relative(report["path"]):
                errors.append(f"{where}.report.path: unsafe path")
        inputs = step.get("inputs")
        if inputs is not None and (not isinstance(inputs, list) or not inputs
                                   or not all(is_safe_relative(path) and not path.startswith(":") for path in inputs)):
            errors.append(f"{where}.inputs: expected nonempty repository-relative Git pathspecs")
        exact_commit = step.get("exact_commit")
        if exact_commit is not None and not isinstance(exact_commit, bool):
            errors.append(f"{where}.exact_commit: must be a boolean")
        steps.append({
            "name": step_name,
            "run": run,
            "owner": owner,
            "timeout_seconds": timeout,
            "required": bool(step.get("required", True)),
            "report": report,
            **({"inputs": inputs} if inputs is not None else {}),
            **({"exact_commit": exact_commit} if exact_commit is not None else {}),
        })
    if not isinstance(manual, list) or not all(isinstance(item, str) for item in manual):
        errors.append(f"validation.profiles.{name}.manual: must be a list of strings")
        manual = []
    if instructions is not None and (not isinstance(instructions, str) or not is_safe_relative(instructions)):
        errors.append(f"validation.profiles.{name}.instructions: must be a safe relative path")
    return {"steps": steps, "manual": manual, "instructions": instructions}


def _check_secrets(node: Any, path: str, errors: list[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            lowered = str(key).lower()
            if any(hint in lowered for hint in SECRET_HINTS) and lowered not in ("max_tokens",):
                errors.append(f"{path}{key}: secrets must not be stored in project configuration")
            _check_secrets(value, f"{path}{key}.", errors)
    elif isinstance(node, list):
        for index, item in enumerate(node):
            _check_secrets(item, f"{path}[{index}].", errors)


def validate_config(raw: Any) -> tuple[dict, list[str], list[str]]:
    """Return (normalized config, errors, warnings)."""
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(raw, dict):
        return {}, ["configuration must be a mapping"], warnings

    version = raw.get("schema_version")
    if version is None:
        errors.append("schema_version: required")
    elif type(version) is not int or version != CONFIG_SCHEMA_VERSION:
        errors.append(f"schema_version: unsupported value {version!r} (supported: {CONFIG_SCHEMA_VERSION})")

    if type(version) is int and version == 1:
        errors.append("schema_version: use the compatible AIDF v1 pin (v1.3.0 at the v2 baseline) for v1 projects and packages")

    for key in raw:
        if key not in KNOWN_TOP_LEVEL:
            warnings.append(f"{key}: unknown top-level key (ignored)")
    _check_secrets(raw, "", errors)

    project = raw.get("project")
    if not isinstance(project, dict) or not isinstance(project.get("name"), str) or not project.get("name").strip():
        errors.append("project.name: required")

    cfg = _merge(DEFAULTS, {k: v for k, v in raw.items() if k in KNOWN_TOP_LEVEL})

    docs = cfg["documentation"]
    if docs.get("provider") not in PROVIDERS:
        errors.append(f"documentation.provider: must be one of {', '.join(PROVIDERS)}")
    if docs.get("provider") == "external":
        external = docs.get("external")
        if not isinstance(external, dict) or not isinstance(external.get("name"), str):
            errors.append("documentation.external.name: required when provider is external")
        elif external.get("protocol") is not None and not is_safe_relative(str(external.get("protocol"))):
            errors.append("documentation.external.protocol: must be a safe relative path")

    for section in ("documentation", "architecture", "instructions"):
        node = cfg.get(section) or {}
        if not isinstance(node, dict):
            errors.append(f"{section}: must be a mapping")
            continue
        for key, value in node.items():
            if key in ("provider", "external"):
                continue
            values = value if isinstance(value, list) else [value]
            for item in values:
                if item is not None and (not isinstance(item, str) or not is_safe_relative(item)):
                    errors.append(f"{section}.{key}: must be a safe relative path")

    workflow = cfg["workflow"]
    for key in ("single_writer", "require_plan_approval", "require_independent_review",
                "require_manual_acceptance", "standalone_requires_approval",
                "reuse_worker_sessions", "reuse_reviewer_sessions", "reviewer_runs_validation", "write_e2e_tests"):
        if not isinstance(workflow.get(key), bool):
            errors.append(f"workflow.{key}: must be true or false")
    attempts = workflow.get("max_fix_attempts")
    if not isinstance(attempts, int) or isinstance(attempts, bool) or not 0 <= attempts <= 10:
        errors.append("workflow.max_fix_attempts: must be an integer between 0 and 10")
    if workflow.get("default_review_policy") not in REVIEW_POLICIES:
        errors.append(f"workflow.default_review_policy: must be one of {', '.join(REVIEW_POLICIES)}")
    if workflow.get("rereview") not in ("delta", "full"):
        errors.append("workflow.rereview: must be delta or full")
    if workflow.get("single_writer") is False:
        warnings.append("workflow.single_writer: disabled; concurrent writers in one working tree are not detected")

    execution = cfg["execution"]
    if not isinstance(execution, dict):
        errors.append("execution: must be a mapping")
        execution = DEFAULTS["execution"]
    cap = execution.get("max_parallel_agents")
    if type(cap) is not int or cap < 1:
        errors.append("execution.max_parallel_agents: must be a positive integer")
    directory = execution.get("directory")
    if not isinstance(directory, str) or not is_safe_relative(directory.rstrip("/")):
        errors.append("execution.directory: must be a safe relative path")
    elif directory.rstrip("/").split("/")[0] in (".git", ".ai-framework", ".codex", ".agents"):
        errors.append("execution.directory: must not be inside framework or Git directories")
    if not isinstance(execution.get("snapshot_exclude"), list):
        errors.append("execution.snapshot_exclude: must be a list of glob patterns")

    retention = cfg["retention"]
    for key in ("evidence_dir", "metrics_dir"):
        value = retention.get(key)
        if not isinstance(value, str) or not is_safe_relative(value.rstrip("/")):
            errors.append(f"retention.{key}: must be a safe relative path")
    if retention.get("keep_logs") not in KEEP_LOGS:
        errors.append(f"retention.keep_logs: must be one of {', '.join(KEEP_LOGS)}")
    if not isinstance(retention.get("cleanup_after_closeout"), bool):
        errors.append("retention.cleanup_after_closeout: must be true or false")
    generated = retention.get("generated_worktree_paths")
    if not isinstance(generated, list) or not all(is_safe_relative(path) and Path(path).as_posix() == path
                                                  for path in generated):
        errors.append("retention.generated_worktree_paths: must be exact canonical paths relative to a worktree")

    # Validation profiles
    validation = cfg["validation"]
    profiles_raw = validation.get("profiles") or {}
    if not isinstance(profiles_raw, dict):
        errors.append("validation.profiles: must be a mapping")
        profiles_raw = {}
    profiles = {}
    for name, profile in profiles_raw.items():
        if not isinstance(name, str) or not NAME_RE.match(name):
            errors.append(f"validation.profiles.{name}: invalid profile name")
            continue
        profiles[name] = _normalize_profile(name, profile, errors)
    validation["profiles"] = profiles
    for key in ("default_profile", "integration_profile"):
        value = validation.get(key)
        if value is not None and value not in profiles:
            errors.append(f"validation.{key}: unknown profile '{value}'")
    if profiles and validation.get("default_profile") is None:
        errors.append("validation.default_profile: required when profiles are defined")
    if not profiles:
        warnings.append("validation.profiles: no validation profiles defined; tasks cannot record build/test evidence")

    # Agents
    extensions = cfg["agents"].get("extensions") or {}
    if not isinstance(extensions, dict):
        errors.append("agents.extensions: must be a mapping")
        extensions = {}
    normalized_ext = {}
    for name, ext in extensions.items():
        where = f"agents.extensions.{name}"
        if not isinstance(name, str) or not NAME_RE.match(name):
            errors.append(f"{where}: invalid agent name (lowercase letters, digits, '-')")
            continue
        if name == "orchestrator" or name in BUILTIN_AGENTS:
            errors.append(f"{where}: name collides with a framework agent")
            continue
        ext = ext or {}
        if not isinstance(ext, dict):
            errors.append(f"{where}: must be a mapping")
            continue
        role = ext.get("role", "worker")
        if role not in EXTENSION_ROLES:
            errors.append(f"{where}.role: must be one of {', '.join(EXTENSION_ROLES)}")
        if not isinstance(ext.get("purpose"), str) or not ext.get("purpose").strip():
            errors.append(f"{where}.purpose: required")
        skill = ext.get("skill")
        if skill is not None and (not isinstance(skill, str) or not NAME_RE.match(skill)):
            errors.append(f"{where}.skill: invalid skill name")
        profile = ext.get("validation_profile")
        if profile is not None and profile not in profiles:
            errors.append(f"{where}.validation_profile: unknown profile '{profile}'")
        reasoning = ext.get("reasoning")
        if reasoning is not None and reasoning not in REASONING_LEVELS:
            errors.append(f"{where}.reasoning: must be one of {', '.join(REASONING_LEVELS)}")
        normalized_ext[name] = {**ext, "role": role}
    cfg["agents"]["extensions"] = normalized_ext
    for name, ext in normalized_ext.items():
        reviewer = ext.get("reviewer")
        if reviewer is not None and agent_role(cfg, reviewer) != "reviewer":
            errors.append(f"agents.extensions.{name}.reviewer: '{reviewer}' is not a reviewer agent")

    # Models
    models = cfg["models"]
    if agent_role(cfg, models.get("default_worker")) not in ("worker", "specialist"):
        errors.append(f"models.default_worker: '{models.get('default_worker')}' is not a worker agent")
    for key in ("default_reasoning", "default_reviewer_reasoning"):
        if models.get(key) not in REASONING_LEVELS:
            errors.append(f"models.{key}: must be one of {', '.join(REASONING_LEVELS)}")
    if models.get("fallback") not in FALLBACKS:
        errors.append(f"models.fallback: must be one of {', '.join(FALLBACKS)}")
    model_profiles = models.get("profiles") or {}
    if not isinstance(model_profiles, dict):
        errors.append("models.profiles: must be a mapping")
    else:
        if "orchestrator" in model_profiles:
            model_profiles.pop("orchestrator")
            warnings.append("models.profiles.orchestrator is obsolete; configure the main session in the runtime's project settings")
        for agent, profile in model_profiles.items():
            if agent_role(cfg, agent) is None:
                errors.append(f"models.profiles.{agent}: unknown agent")
            if not isinstance(profile, dict):
                errors.append(f"models.profiles.{agent}: must be a mapping")
                continue
            if profile.get("model") is not None and not isinstance(profile.get("model"), str):
                errors.append(f"models.profiles.{agent}.model: must be a string")
            if "plan_reasoning" in profile or "escalation_reasoning" in profile:
                base = profile.get("plan_reasoning")
                extra = profile.get("escalation_reasoning")
                if not is_worker(cfg, agent) or base not in REASONING_LEVELS or "reasoning" in profile:
                    errors.append(f"models.profiles.{agent}: fixed workers require plan_reasoning and omit reasoning")
                elif extra is not None and extra not in REASONING_LEVELS[REASONING_LEVELS.index(base) + 1:]:
                    errors.append(f"models.profiles.{agent}.escalation_reasoning: must exceed plan_reasoning")
            for level in as_levels(profile.get("reasoning")):
                if level not in REASONING_LEVELS:
                    errors.append(f"models.profiles.{agent}.reasoning: invalid level '{level}'")

    pricing = cfg["metrics"].get("pricing") or {}
    if not isinstance(pricing, dict):
        errors.append("metrics.pricing: must be a mapping of model -> per-million token prices")

    return cfg, errors, warnings


def as_levels(value: Any) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def agent_role(cfg: dict, name: Any) -> str | None:
    if not isinstance(name, str):
        return None
    if name in BUILTIN_AGENTS:
        return BUILTIN_AGENTS[name]
    ext = (cfg.get("agents", {}).get("extensions") or {}).get(name)
    return ext.get("role", "worker") if isinstance(ext, dict) else None


def is_worker(cfg: dict, name: Any) -> bool:
    return agent_role(cfg, name) in ("worker", "specialist")


def is_reviewer(cfg: dict, name: Any) -> bool:
    return agent_role(cfg, name) == "reviewer"


def load_config(root: Path, *, strict: bool = True) -> dict:
    raw = load_yaml_file(root / CONFIG_REL)
    cfg, errors, _warnings = validate_config(raw)
    if errors and strict:
        raise AidfError("invalid project configuration", errors=errors)
    return cfg


def check_config_files(root: Path, cfg: dict) -> list[str]:
    """Warnings for referenced project files that do not exist (non-fatal)."""
    warnings = []
    for section in ("architecture", "instructions"):
        for key, value in (cfg.get(section) or {}).items():
            for item in (value if isinstance(value, list) else [value]):
                if isinstance(item, str) and is_safe_relative(item) and not (root / item).exists():
                    warnings.append(f"{section}.{key}: '{item}' does not exist")
    for name, ext in cfg["agents"]["extensions"].items():
        if not any((root / path).is_file() for path in (f".codex/agents/{name}.toml", f".pi/agents/{name}.md")):
            warnings.append(f"agents.extensions.{name}: no native agent definition found in .codex/agents or .pi/agents")
        skill = ext.get("skill")
        if skill and not (root / ".agents" / "skills" / skill / "SKILL.md").is_file():
            warnings.append(f"agents.extensions.{name}.skill: .agents/skills/{skill}/SKILL.md not found")
    for name, profile in cfg["validation"]["profiles"].items():
        for step in profile["steps"]:
            run = step["run"]
            first = run[0] if isinstance(run, list) else (run.split()[0] if run.strip() else "")
            if "/" in first and is_safe_relative(first) and not (root / first).exists():
                warnings.append(f"validation.profiles.{name}.{step['name']}: '{first}' does not exist")
    return warnings


def execution_dir(root: Path, cfg: dict) -> Path:
    return root / cfg["execution"]["directory"].rstrip("/")


def model_profile(cfg: dict, agent: str) -> dict:
    profile = (cfg["models"].get("profiles") or {}).get(agent) or {}
    return {"model": profile.get("model"), "reasoning": as_levels(profile.get("reasoning")),
            "plan_reasoning": profile.get("plan_reasoning"), "escalation_reasoning": profile.get("escalation_reasoning")}
