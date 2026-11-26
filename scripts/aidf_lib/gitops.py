"""Git helpers: repository identity, working-tree snapshots and scoped diffs.

A snapshot is the Git tree object of the complete working tree (tracked
modifications, deletions and untracked non-ignored files). It is produced
with a temporary index, so the user's index, HEAD and branches are never
touched and no commit is required. Identical content always yields the same
snapshot ID, which makes review baselines deterministic.
"""

from __future__ import annotations

import fnmatch
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .common import AidfError

ZERO_TREE_HINT = "snapshot objects are unreachable Git objects; `git gc --prune=now` can remove them"


def git(root: Path, *args: str, env: dict | None = None, check: bool = True, input_text: str | None = None) -> str:
    full_env = os.environ.copy()
    full_env.update({"LC_ALL": "C", "GIT_OPTIONAL_LOCKS": "0"})
    if env:
        full_env.update(env)
    try:
        proc = subprocess.run(
            ["git", *args], cwd=root, env=full_env, input=input_text,
            capture_output=True, text=True, check=False,
        )
    except FileNotFoundError as exc:
        raise AidfError("git executable not found") from exc
    if check and proc.returncode != 0:
        raise AidfError(f"git {' '.join(args[:2])} failed", stderr=proc.stderr.strip()[-2000:])
    return proc.stdout


def repo_toplevel(root: Path) -> Path:
    out = git(root, "rev-parse", "--show-toplevel", check=False).strip()
    if not out:
        raise AidfError(f"not a Git working tree: {root}")
    return Path(out).resolve()


def head_commit(root: Path) -> str | None:
    out = git(root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}", check=False).strip()
    return out or None


def commit_exists(root: Path, sha: str) -> bool:
    if not sha or not all(c in "0123456789abcdef" for c in sha.lower()) or len(sha) < 7:
        return False
    return bool(git(root, "rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}", check=False).strip())


def is_ancestor(root: Path, ancestor: str, descendant: str = "HEAD") -> bool:
    proc = subprocess.run(["git", "merge-base", "--is-ancestor", ancestor, descendant],
                          cwd=root, capture_output=True, check=False)
    return proc.returncode == 0


def object_exists(root: Path, sha: str) -> bool:
    if not sha:
        return False
    proc = subprocess.run(["git", "cat-file", "-e", sha], cwd=root, capture_output=True, check=False)
    return proc.returncode == 0


def capture_snapshot(root: Path, exclude: list[str] | None = None) -> str:
    """Write the working tree into the object database and return its tree ID."""
    index_path = Path(git(root, "rev-parse", "--path-format=absolute", "--git-path", "index").strip())
    with tempfile.TemporaryDirectory(prefix="aidf-index-") as tmp:
        tmp_index = Path(tmp) / "index"
        if index_path.exists():
            # Git uses the index timestamp to detect racy cached file stats.
            shutil.copy2(index_path, tmp_index)
        env = {"GIT_INDEX_FILE": str(tmp_index)}
        git(root, "add", "-A", "--", ".", env=env)
        for pattern in exclude or []:
            git(root, "rm", "-r", "-q", "--cached", "--ignore-unmatch", "--", pattern, env=env)
        return git(root, "write-tree", env=env).strip()


def changed_files(root: Path, base: str, target: str) -> list[dict]:
    """Files that differ between two tree-ish objects (rename detection off)."""
    for ref in (base, target):
        if not object_exists(root, ref):
            raise AidfError(f"snapshot object not available: {ref}", hint=ZERO_TREE_HINT)
    out = git(root, "diff-tree", "-r", "--no-renames", "--name-status", "-z", base, target)
    items = out.split("\x00")
    result = []
    names = {"A": "added", "M": "modified", "D": "deleted", "T": "type_changed"}
    index = 0
    while index + 1 < len(items):
        status, path = items[index], items[index + 1]
        index += 2
        if status:
            result.append({"path": path, "change": names.get(status[0], status)})
    return result


def write_patch(root: Path, base: str, target: str, dest: Path, paths: list[str] | None = None) -> int:
    patch = git(root, "diff", "--no-renames", "--binary", base, target, "--", *(paths or []))
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(patch, encoding="utf-8")
    return len(patch.splitlines())


def dirty_files(root: Path) -> list[str]:
    """Uncommitted changes relative to HEAD (tracked and untracked, not ignored)."""
    out = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    entries = out.split("\x00")
    files = []
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        status, path = entry[:2], entry[3:]
        if status[0] in "RC":
            index += 1  # skip the original path of a rename/copy
        files.append(path)
    return sorted(set(files))


def matches_any(path: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        pattern = pattern.rstrip("/")
        if fnmatch.fnmatch(path, pattern) or path == pattern or path.startswith(pattern + "/"):
            return True
    return False
