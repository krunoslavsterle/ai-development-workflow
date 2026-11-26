"""Shared primitives: errors, output, safe paths, atomic files and locking."""

from __future__ import annotations

import contextlib
import datetime as _dt
import fcntl
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Iterator

try:
    import yaml
except ImportError as exc:  # pragma: no cover - environment guard
    raise SystemExit(
        "aidf: PyYAML is required (python3 -m pip install --user pyyaml, "
        "or install your distribution's python3-yaml package)"
    ) from exc

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
REASONING_LEVELS = ("minimal", "low", "medium", "high", "xhigh")


class AidfError(Exception):
    """An expected failure that is reported as structured output."""

    def __init__(self, message: str, **details: Any) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


def now_iso(*, precise: bool = False) -> str:
    now = _dt.datetime.now(_dt.timezone.utc)
    if not precise:
        now = now.replace(microsecond=0)
    return now.isoformat().replace("+00:00", "Z")


def parse_iso(value: str | None) -> _dt.datetime | None:
    if not value:
        return None
    try:
        return _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


# --------------------------------------------------------------------------- output

def dump(data: Any, as_json: bool = False) -> str:
    if as_json:
        return json.dumps(data, indent=2, sort_keys=False, ensure_ascii=False)
    return yaml.safe_dump(data, sort_keys=False, default_flow_style=False, allow_unicode=True, width=120).rstrip()


def load_yaml_file(path: Path) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return yaml.safe_load(handle)
    except FileNotFoundError as exc:
        raise AidfError(f"file not found: {path}") from exc
    except yaml.YAMLError as exc:
        raise AidfError(f"invalid YAML in {path}: {exc}") from exc


def load_json_file(path: Path) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise AidfError(f"file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise AidfError(f"invalid JSON in {path}: {exc}") from exc


def split_front_matter(text: str) -> tuple[dict, str]:
    """Split a Markdown document into its YAML front matter and body."""
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines(keepends=True)
    if lines[0].strip() != "---":
        return {}, text
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            raw = "".join(lines[1:index])
            try:
                data = yaml.safe_load(raw) or {}
            except yaml.YAMLError as exc:
                raise AidfError(f"invalid YAML front matter: {exc}") from exc
            if not isinstance(data, dict):
                raise AidfError("front matter must be a mapping")
            return data, "".join(lines[index + 1:])
    raise AidfError("unterminated front matter")


# --------------------------------------------------------------------------- files

def atomic_write_text(path: Path, content: str) -> None:
    """Write a file atomically (temp file in the same directory + fsync + rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise
    with contextlib.suppress(OSError):
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)


def atomic_write_json(path: Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


@contextlib.contextmanager
def file_lock(path: Path) -> Iterator[None]:
    """Exclusive advisory lock held for the duration of a read-modify-write."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


# --------------------------------------------------------------------------- path safety

def is_safe_relative(rel: str) -> bool:
    """True when `rel` is a non-empty relative POSIX path without traversal."""
    if not isinstance(rel, str) or not rel or "\x00" in rel or "\\" in rel:
        return False
    if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
        return False
    parts = [part for part in rel.split("/") if part not in ("", ".")]
    return bool(parts) and ".." not in parts


def safe_join(base: Path, rel: str, *, allow_missing: bool = True) -> Path:
    """Join `rel` to `base` refusing traversal and symlinks that escape `base`.

    Every existing component below `base` must not be a symbolic link, so a
    path can never be redirected outside of the expected directory.
    """
    if not is_safe_relative(rel):
        raise AidfError(f"unsafe path reference: {rel!r}")
    base_resolved = base.resolve()
    current = base_resolved
    for part in [p for p in rel.split("/") if p not in ("", ".")]:
        current = current / part
        if current.is_symlink():
            raise AidfError(f"symbolic link not allowed in path: {rel!r}")
        if not current.exists():
            if not allow_missing:
                raise AidfError(f"path does not exist: {rel!r}")
    try:
        current.resolve().relative_to(base_resolved)
    except ValueError as exc:
        raise AidfError(f"path escapes its base directory: {rel!r}") from exc
    return current


def rel_to(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def ensure_id(value: str, what: str = "execution id") -> str:
    if not isinstance(value, str) or not ID_RE.match(value) or ".." in value:
        raise AidfError(f"invalid {what}: {value!r} (allowed: letters, digits, '.', '_', '-'; max 64)")
    return value


def slugify(text: str, max_len: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    slug = slug[:max_len].strip("-")
    return slug or "task"


def as_list(value: Any) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]
