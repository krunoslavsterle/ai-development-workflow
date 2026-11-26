"""Deterministic helper library for the AI Development Framework (aidf).

The library performs operations that must not consume AI reasoning tokens:
configuration and manifest validation, execution state transitions, Git
snapshots, validation wrappers, cleanup and metrics aggregation.
"""

from pathlib import Path

FRAMEWORK_DIR = Path(__file__).resolve().parent.parent.parent


def framework_version() -> str:
    """Return the version of the framework this library belongs to."""
    version_file = FRAMEWORK_DIR / "VERSION"
    try:
        return version_file.read_text(encoding="utf-8").strip()
    except OSError:
        return "0.0.0"
