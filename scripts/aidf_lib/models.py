"""Resolve the same agent assignment for draft inspection and dispatch."""

from __future__ import annotations

import tomllib
from typing import TYPE_CHECKING

from .common import AidfError
from .config import REASONING_LEVELS, model_profile

if TYPE_CHECKING:
    from .packages import Ctx


def spawn_parameters(ctx: Ctx, agent: str, reasoning: str) -> dict:
    """Resolve the native Codex spawn parameters for a logical agent/profile.

    Generic agent files do not lock a model; the selection is passed explicitly
    at spawn time (`model`, `reasoning_effort`). A missing mapping is reported,
    never silently replaced.
    """
    profile = model_profile(ctx.cfg, agent)
    if profile["plan_reasoning"] and reasoning not in (profile["plan_reasoning"], profile["escalation_reasoning"]):
        raise AidfError(f"reasoning '{reasoning}' is not configured for fixed worker {agent}")
    supported = profile["reasoning"]
    effective = reasoning
    notes = []
    if supported and reasoning not in supported:
        policy = ctx.cfg["models"]["fallback"]
        higher = [lvl for lvl in REASONING_LEVELS[REASONING_LEVELS.index(reasoning) + 1:] if lvl in supported]
        if policy == "escalate" and higher:
            effective = higher[0]
            notes.append(f"reasoning '{reasoning}' unsupported for {agent}; escalated to '{effective}'")
        elif policy == "parent":
            effective = None
            notes.append(f"reasoning '{reasoning}' unsupported for {agent}; inheriting the runtime default")
        else:
            raise AidfError(f"reasoning '{reasoning}' is not available for {agent} "
                            f"(supported: {', '.join(supported)}); re-plan or change models.profiles")
    model = profile["model"]
    agent_file = ctx.root / ".codex/agents" / f"{agent}.toml"
    if agent_file.is_file():
        try:
            agent_settings = tomllib.loads(agent_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise AidfError(f"cannot read configuration for agent '{agent}': {exc}") from exc
        for key, wanted in (("model", model), ("model_reasoning_effort", effective)):
            locked = agent_settings.get(key)
            if locked is not None and wanted is not None and locked != wanted:
                raise AidfError(f"agent '{agent}' locks {key} to '{locked}', but the assignment requires '{wanted}'")
        model = agent_settings.get("model", model)
        effective = agent_settings.get("model_reasoning_effort", effective)
    params = {"agent_type": agent, "fork_turns": "none", "reasoning_effort": effective}
    if model:
        params["model"] = model
    else:
        notes.append(f"no model mapped for {agent} in models.profiles; the runtime default subagent/parent "
                     "model will be used")
    if notes:
        params["notes"] = notes
    return params


def check_spawn_receipt(spawn: dict, model: str | None, reasoning: str | None) -> None:
    """Verify that the actual runtime assignment satisfies the reserved profile."""
    for key, actual in (("model", model), ("reasoning_effort", reasoning)):
        expected = spawn.get(key)
        if expected is not None and actual != expected:
            raise AidfError(f"reported {key} differs from the reserved worker profile",
                            expected=expected, actual=actual)
