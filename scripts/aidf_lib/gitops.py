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
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Literal

from .common import AidfError

COMMIT_SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
GIT_CHECKOUT_ENV = {
    "GIT_ALTERNATE_OBJECT_DIRECTORIES": None,
    "GIT_COMMON_DIR": None,
    "GIT_DIR": None,
    "GIT_INDEX_FILE": None,
    "GIT_NAMESPACE": None,
    "GIT_OBJECT_DIRECTORY": None,
    "GIT_REPLACE_REF_BASE": None,
    "GIT_WORK_TREE": None,
    "GIT_NO_REPLACE_OBJECTS": "1",
}
MERGE_CANDIDATE_REFS = "refs/aidf/merge-candidates"
NO_GIT_HOOKS = ("-c", "core.hooksPath=/dev/null")
ZERO_TREE_HINT = "snapshot objects are unreachable Git objects; `git gc --prune=now` can remove them"


def _run_git(root: Path, *args: str, env: dict | None = None,
             input_text: str | None = None) -> subprocess.CompletedProcess:
    full_env = os.environ.copy()
    full_env.update({"LC_ALL": "C", "GIT_OPTIONAL_LOCKS": "0"})
    for name, value in (env or {}).items():
        if value is None:
            full_env.pop(name, None)
        else:
            full_env[name] = value
    try:
        return subprocess.run(
            ["git", *args], cwd=root, env=full_env, input=input_text,
            capture_output=True, encoding="utf-8", errors="surrogateescape", check=False,
        )
    except FileNotFoundError as exc:
        if not root.is_dir():
            raise AidfError(f"Git working directory not found: {root}") from exc
        raise AidfError("git executable not found") from exc


def git(root: Path, *args: str, env: dict | None = None, check: bool = True, input_text: str | None = None) -> str:
    proc = _run_git(root, *args, env=env, input_text=input_text)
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


def _checkout_git(root: Path, *args: str, check: bool = True) -> str:
    return git(root, *args, env=GIT_CHECKOUT_ENV, check=check)


def _checkout_root(root: Path) -> Path:
    root = Path(root).resolve()
    actual = _checkout_git(root, "rev-parse", "--show-toplevel", check=False).removesuffix("\n")
    if not actual or Path(actual).resolve() != root:
        raise AidfError(f"expected a Git worktree root: {root}")
    return root


def _git_directory(root: Path, option: str) -> Path:
    out = _checkout_git(root, "rev-parse", "--path-format=absolute", option)
    return Path(out.removesuffix("\n")).resolve()


def _authorized_aux_path(root: Path, path: Path) -> Path:
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise AidfError(f"worktree and scratch paths must be absolute and canonical: {path}")
    for item in (path, *path.parents):
        if item.is_symlink():
            raise AidfError(f"symbolic link in worktree or scratch path: {item}")
    if path == root or path in root.parents or ".git" in path.parts:
        raise AidfError(f"invalid worktree or scratch path: {path}")
    for directory in (_git_directory(root, "--git-common-dir"), _git_directory(root, "--git-dir")):
        if path.is_relative_to(directory):
            raise AidfError(f"worktree or scratch path is inside Git metadata: {path}")
    return path


def _require_commit(root: Path, commit: str) -> str:
    if not isinstance(commit, str) or not COMMIT_SHA.fullmatch(commit):
        raise AidfError(f"expected full Git commit ID: {commit!r}")
    actual = _checkout_git(root, "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}", check=False).strip()
    if actual != commit:
        raise AidfError(f"Git commit object is unavailable in this repository: {commit}")
    return commit


def _branch_ref(root: Path, branch: str) -> str:
    if not isinstance(branch, str) or not branch or branch.startswith(("-", "refs/")):
        raise AidfError(f"invalid branch name: {branch!r}")
    ref = f"refs/heads/{branch}"
    status = _run_git(root, "check-ref-format", ref, env=GIT_CHECKOUT_ENV)
    if status.returncode != 0:
        raise AidfError(f"invalid branch name: {branch!r}")
    return ref


def _registered_worktree(root: Path, path: Path) -> dict[str, str] | None:
    entries = _checkout_git(root, "worktree", "list", "--porcelain", "-z")
    for entry in entries.split("\0\0"):
        parts = (part.partition(" ") for part in entry.split("\0") if part)
        fields = {key: value for key, _, value in parts}
        if fields.get("worktree") == str(path):
            return fields
    return None


def _require_clean(root: Path) -> None:
    paths = _dirty_files(root, env=GIT_CHECKOUT_ENV)
    if paths:
        raise AidfError(f"worktree has uncommitted changes: {root}", paths=paths)
    in_progress = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-apply", "rebase-merge", "sequencer")
    git_dir = _git_directory(root, "--git-dir")
    if any((git_dir / name).exists() for name in in_progress):
        raise AidfError(f"worktree has a Git operation in progress: {root}")


def ensure_worktree(root: Path, *, path: Path, branch: str, base_commit: str) -> Path:
    """Make or verify a reserved worker checkout at the exact planned branch and base."""
    root = _checkout_root(root)
    path = _authorized_aux_path(root, path)
    base_commit = _require_commit(root, base_commit)
    ref = _branch_ref(root, branch)
    registration = _registered_worktree(root, path)
    if registration is None:
        if path.exists():
            raise AidfError(f"worktree path already exists without a matching Git registration: {path}")
        old_ref = _checkout_git(root, "show-ref", "--verify", "--hash", ref, check=False).strip()
        if old_ref:
            raise AidfError(f"worker branch already exists without a matching worktree: {branch}")
        _checkout_git(root, *NO_GIT_HOOKS, "worktree", "add", "-b",
                      branch, "--", str(path), base_commit)
        registration = _registered_worktree(root, path)
    if (registration is None or registration.get("branch") != ref
            or registration.get("HEAD") != base_commit or "prunable" in registration):
        raise AidfError(f"worktree registration does not match the reserved branch and base: {path}",
                        expected_branch=branch, expected_commit=base_commit)
    if (_checkout_root(path) != path
            or _git_directory(path, "--git-common-dir") != _git_directory(root, "--git-common-dir")):
        raise AidfError(f"worktree belongs to a different repository: {path}")
    actual_branch = _checkout_git(path, "symbolic-ref", "--quiet", "HEAD", check=False).strip()
    actual_commit = _checkout_git(path, "rev-parse", "--verify", "HEAD").strip()
    if actual_branch != ref or actual_commit != base_commit:
        raise AidfError(f"worktree HEAD does not match the reserved branch and base: {path}")
    _require_clean(path)
    return path


def _candidate_parents(root: Path, before: str, candidate: str) -> tuple[str, str]:
    _require_commit(root, before)
    _require_commit(root, candidate)
    # Read the actual commit header so shallow history or replacement refs cannot change the parents.
    header = _checkout_git(root, "cat-file", "commit", candidate).split("\n\n", 1)[0]
    parents = [line[len("parent "):] for line in header.splitlines() if line.startswith("parent ")]
    if len(parents) != 2 or parents[0] != before or parents[0] == parents[1]:
        raise AidfError("integration candidate must be a two-parent merge of the expected integration head",
                        before=before, candidate_commit=candidate, parents=parents)
    _require_commit(root, parents[1])
    tree = _checkout_git(root, "rev-parse", "--verify", f"{candidate}^{{tree}}").strip()
    if _checkout_git(root, "cat-file", "-t", tree, check=False).strip() != "tree":
        raise AidfError(f"integration candidate tree is unavailable: {tree}")
    return parents[0], parents[1]


def prepare_merge(root: Path, *, before: str, worker_commit: str, scratch_path: Path) -> str:
    """Build a merge outside the integration checkout and retain its exact commit for recovery."""
    root = _checkout_root(root)
    scratch_path = _authorized_aux_path(root, scratch_path)
    before = _require_commit(root, before)
    worker_commit = _require_commit(root, worker_commit)
    already_merged = _run_git(root, "merge-base", "--is-ancestor", worker_commit, before, env=GIT_CHECKOUT_ENV)
    if already_merged.returncode == 0:
        raise AidfError("worker commit is already included in the integration head", worker_commit=worker_commit)
    if already_merged.returncode != 1:
        raise AidfError("cannot compare worker and integration history", stderr=already_merged.stderr.strip())

    try:
        scratch_path.mkdir(parents=True, exist_ok=True)
        directory = tempfile.TemporaryDirectory(prefix="aidf-merge-", dir=scratch_path)
    except OSError as exc:
        raise AidfError(f"cannot create isolated merge directory under {scratch_path}: {exc}") from exc
    with directory as workspace:
        checkout = Path(workspace) / "worktree"
        _checkout_git(root, *NO_GIT_HOOKS, "worktree", "add", "--detach", "--",
                      str(checkout), before)
        try:
            git_config = (*NO_GIT_HOOKS, "-c", "rerere.enabled=false", "-c", "commit.gpgSign=false")
            merged = _run_git(checkout, *git_config, "merge", "--no-ff", "--no-commit", "--no-edit",
                              "--no-overwrite-ignore", "--no-autostash", "--no-verify-signatures",
                              worker_commit, env=GIT_CHECKOUT_ENV)
            if merged.returncode != 0:
                conflicts = _checkout_git(checkout, "diff", "--name-only", "--diff-filter=U", "-z")
                raise AidfError("merge conflict in isolated checkout" if conflicts else "cannot prepare integration merge",
                                paths=[path for path in conflicts.split("\0") if path],
                                stderr=merged.stderr.strip()[-2000:], worker_commit=worker_commit, before=before)
            merge_head = _checkout_git(checkout, "rev-parse", "--verify", "MERGE_HEAD").strip()
            if merge_head != worker_commit:
                raise AidfError("isolated merge does not contain the expected worker commit")
            tree = _checkout_git(checkout, "write-tree").strip()
            candidate = _checkout_git(checkout, *git_config, "commit-tree", tree,
                                      "-p", before, "-p", worker_commit,
                                      "-m", f"Integrate worker commit {worker_commit}").strip()
            if _candidate_parents(root, before, candidate) != (before, worker_commit):
                raise AidfError("prepared candidate does not contain the expected worker commit")
            # The scratch checkout can be discarded before the coordinator saves its intent.
            _checkout_git(root, *NO_GIT_HOOKS, "update-ref", "--no-deref",
                          f"{MERGE_CANDIDATE_REFS}/{candidate}", candidate)
        finally:
            _checkout_git(root, "worktree", "remove", "--force", "--", str(checkout))
    return candidate


def inspect_merge(integration_root: Path, *, branch: str, before: str,
                  candidate_commit: str, fast_forward: bool = False) -> Literal["pending", "applied", "diverged"]:
    """Classify the integration checkout by its exact branch and HEAD commit."""
    root = _checkout_root(integration_root)
    ref = _branch_ref(root, branch)
    if fast_forward:
        _require_commit(root, candidate_commit)
        _require_commit(root, before)
        ancestry = _run_git(root, "merge-base", "--is-ancestor", before, candidate_commit, env=GIT_CHECKOUT_ENV)
        if before == candidate_commit or ancestry.returncode != 0:
            raise AidfError("Lean candidate must advance from the recorded integration head")
    else:
        _candidate_parents(root, before, candidate_commit)
    actual_branch = _checkout_git(root, "symbolic-ref", "--quiet", "HEAD", check=False).strip()
    if actual_branch != ref:
        return "diverged"
    actual = _checkout_git(root, "rev-parse", "--verify", "HEAD").strip()
    if actual == candidate_commit:
        return "applied"
    if actual == before:
        return "pending"
    return "diverged"


def advance_integration(integration_root: Path, *, branch: str, before: str, candidate_commit: str,
                        fast_forward: bool = False) -> str:
    """With the caller holding the integration lock, apply the saved candidate once."""
    root = _checkout_root(integration_root)
    status = inspect_merge(root, branch=branch, before=before, candidate_commit=candidate_commit,
                           fast_forward=fast_forward)
    if status == "diverged":
        raise AidfError("integration checkout diverged from the saved intent", expected_branch=branch,
                        before=before, candidate_commit=candidate_commit)
    _require_clean(root)
    if status == "pending":
        _checkout_git(root, *NO_GIT_HOOKS, "merge", "--ff-only", "--no-edit",
                      "--no-overwrite-ignore", "--no-autostash", "--no-verify-signatures", candidate_commit)
        if inspect_merge(root, branch=branch, before=before, candidate_commit=candidate_commit,
                         fast_forward=fast_forward) != "applied":
            raise AidfError("integration did not reach the saved candidate", candidate_commit=candidate_commit)
    # The integration branch now keeps the object reachable.
    hold_ref = f"{MERGE_CANDIDATE_REFS}/{candidate_commit}"
    held = _checkout_git(root, "show-ref", "--verify", "--hash", hold_ref, check=False).strip()
    if held == candidate_commit:
        _checkout_git(root, *NO_GIT_HOOKS, "update-ref", "--no-deref", "-d", hold_ref, candidate_commit)
    return candidate_commit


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
    return _dirty_files(root)


def _dirty_files(root: Path, *, env: dict | None = None) -> list[str]:
    out = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", env=env)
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
