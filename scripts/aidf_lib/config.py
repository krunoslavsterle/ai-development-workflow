"""Read the project-owned configuration used by optional CLI helpers."""

import os
import re
from pathlib import Path

from .common import AidfError

CONFIG = Path('.ai-framework/project.yaml')
NAME = re.compile(r'[a-z][a-z0-9_-]*')


def project_root(explicit=None):
    root = explicit or os.environ.get('AIDF_PROJECT_ROOT')
    here = Path(__file__).resolve().parents[2]
    cwd = Path.cwd()
    candidates = [Path(root)] if root else [cwd, *cwd.parents, here.parent]
    for directory in candidates:
        if (directory / CONFIG).is_file():
            return directory.resolve()
    raise AidfError(f'no {CONFIG} found; use --root or run project commands directly')


def load_config(root):
    try:
        import yaml
        cfg = yaml.safe_load((root / CONFIG).read_text(encoding='utf-8'))
    except ImportError as exc:
        raise AidfError('PyYAML is required to read project.yaml') from exc
    except (OSError, yaml.YAMLError) as exc:
        raise AidfError(f'cannot read project.yaml: {exc}') from exc
    if not isinstance(cfg, dict):
        raise AidfError('project.yaml must be a mapping')
    # Other project-owned settings are not workflow controls for the helper.
    validation = cfg.get('validation', {})
    if not isinstance(validation, dict):
        raise AidfError('validation must be a mapping')
    profiles = validation.get('profiles', {})
    resources = validation.get('resources', {})
    if not isinstance(profiles, dict) or not isinstance(resources, dict):
        raise AidfError('validation.profiles and validation.resources must be mappings')
    normalized = {}
    for name, profile in profiles.items():
        if not isinstance(name, str) or not NAME.fullmatch(name) or not isinstance(profile, dict):
            raise AidfError('validation profiles need a lowercase name and mapping')
        steps = profile.get('steps') if 'steps' in profile else [
            {'name': k, 'run': v} for k, v in profile.items() if k not in ('manual', 'instructions')]
        if not isinstance(steps, list):
            raise AidfError(f'validation.profiles.{name}.steps must be a list')
        locks = resources.get(name, {})
        if not isinstance(locks, dict):
            raise AidfError(f'validation.resources.{name} must be a mapping')
        normalized[name] = {}
        for step in steps:
            if not isinstance(step, dict):
                raise AidfError(f'{name}: each step must be a mapping')
            label, command = step.get('name'), step.get('run')
            if not isinstance(label, str) or not NAME.fullmatch(label) or label in normalized[name]:
                raise AidfError(f'{name}: invalid or duplicate validation step name: {label!r}')
            if not ((isinstance(command, str) and command.strip()) or
                    (isinstance(command, list) and command and all(isinstance(s, str) and s for s in command))):
                raise AidfError(f'{name}/{label}: run needs a command or argv list')
            timeout = step.get('timeout_seconds', 1800)
            if type(timeout) is not int or timeout <= 0:
                raise AidfError(f'{name}/{label}: timeout must be a positive integer')
            report = step.get('report')
            if report is not None:
                pattern = report.get('path') if isinstance(report, dict) else None
                if (not isinstance(pattern, str) or not pattern or Path(pattern).is_absolute()
                        or '..' in Path(pattern).parts or report.get('format') != 'junit'):
                    raise AidfError(f'{name}/{label}: report needs a relative JUnit glob')
            lock = locks.get(label)
            if lock is not None and (not isinstance(lock, str) or not lock):
                raise AidfError(f'{name}/{label}: resource must be a nonempty string')
            normalized[name][label] = {**step, 'timeout_seconds': timeout, 'resource': lock}
    default = validation.get('default_profile')
    if default is not None and (not isinstance(default, str) or default not in normalized):
        raise AidfError(f'unknown default validation profile: {default!r}')
    return default, normalized
