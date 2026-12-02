"""Optional utilities; no execution packages or workflow transitions."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from .common import AidfError
from .config import load_config, project_root
from .notebook import notebook


def main(argv=None):
    parser = argparse.ArgumentParser(prog='aidf', description='Optional development utilities')
    parser.add_argument('--root', help='project root or working directory')
    parser.add_argument('--json', action='store_true', help='emit compact JSON')
    version = Path(__file__).resolve().parents[2] / 'VERSION'
    parser.add_argument('--version', action='version', version=f'aidf {version.read_text().strip()}')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('doctor', help='check the project configuration and report available profiles')
    cfg = commands.add_parser('config', help='check utility configuration')
    cfg.add_argument('action', choices=['validate'])
    run = commands.add_parser('run', help='run an explicit command, without a shell')
    run.add_argument('argv', nargs=argparse.REMAINDER)
    check = commands.add_parser('run-validation', help='run a configured validation profile')
    check.add_argument('--profile')
    check.add_argument('--step', action='append', default=[])
    check.add_argument('--timeout', type=int)
    check.add_argument('--keep-going', action='store_true')
    note = commands.add_parser('note', help='append a checkout-local observation')
    note.add_argument('increment')
    note.add_argument('text')
    notes = commands.add_parser('notes', help='read checkout-local observations')
    notes.add_argument('increment')
    args = parser.parse_args(argv)
    try:
        result = dispatch(args)
    except (AidfError, OSError) as exc:
        result = {'ok': False, 'error': str(exc), **getattr(exc, 'details', {})}
    except KeyboardInterrupt:
        result = {'ok': False, 'error': 'interrupted'}
    print(json.dumps(result, indent=None if args.json else 2, ensure_ascii=False))
    return 0 if result['ok'] else 1


def dispatch(args):
    if args.command == 'run':
        command = args.argv[1:] if args.argv[:1] == ['--'] else args.argv
        if not command:
            raise AidfError('supply a command after run --')
        code = subprocess.run(command, cwd=args.root or '.', stdout=sys.stderr).returncode
        return {'ok': code == 0, 'exit_code': code, 'command': command}
    if args.command in ('note', 'notes'):
        return notebook(args.root or '.', args.increment, note=getattr(args, 'text', None),
                        show=args.command == 'notes')
    root = project_root(args.root)
    default, profiles = load_config(root)
    if args.command == 'run-validation':
        from .validation import run_validation
        return run_validation(root, profiles, args.profile or default, args.step, args.timeout, args.keep_going)
    return {'ok': True, 'root': str(root), 'default_profile': default, 'profiles': list(profiles)}
