"""Optional checkout-local increment notes. No lifecycle, approvals or task state."""
from datetime import datetime, timezone
from pathlib import Path
import json
import re
import subprocess

from .common import AidfError


def notebook(root, increment, *, note=None, show=False):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,100}', increment):
        raise AidfError('use a simple increment name')
    probe = subprocess.run(['git', 'rev-parse', '--absolute-git-dir'], cwd=root, capture_output=True, text=True)
    if probe.returncode:
        raise AidfError('a notebook needs a Git checkout; the workflow does not need a notebook')
    directory = Path(probe.stdout.strip()) / 'aidf-notes'
    path = directory / (increment + '.jsonl')
    try:
        if show:
            entries = path.read_text().splitlines() if path.exists() else []
            return {'ok': True, 'execution_id': increment, 'entries': [json.loads(e) for e in entries]}
        directory.mkdir(exist_ok=True)
        with path.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'at': datetime.now(timezone.utc).isoformat(), 'text': note}) + '\n')
        return {'ok': True, 'execution_id': increment, 'notebook': str(path)}
    except (ValueError, OSError) as exc:
        raise AidfError(f'notebook unavailable: {exc}; continue using Git and project notes') from exc
