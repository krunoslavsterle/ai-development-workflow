#!/usr/bin/env python3
"""Install or update framework-managed files in a consumer project.

Invoked by install.sh / update.sh with the content of an exported Git
revision (never the framework working tree). The procedure is:

1. recover an interrupted transaction (automatic rollback),
2. preflight: path safety, managed-file manifest, local modifications,
   project-owned conflicts, unfinished execution packages,
3. print the plan (and stop for --dry-run or conflicts),
4. apply through a journaled transaction with backups; any failure rolls
   every change back, and the managed-files manifest is written last.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import sys
import tempfile
from pathlib import Path

MANIFEST_REL = ".ai-framework/managed-files.json"
PROJECT_CONFIG_REL = ".ai-framework/project.yaml"
MANIFEST_SCHEMA_VERSION = 1
TXN_REL = ".ai-framework/.txn"
# source prefix -> destination prefix
DISTRIBUTION = (
    ("skills/", ".agents/skills/"),
    ("templates/", ".ai-framework/templates/"),
    ("schemas/", ".ai-framework/schemas/"),
    ("scripts/", ".ai-framework/scripts/"),
    ("docs/", ".ai-framework/docs/"),
    ("VERSION", ".ai-framework/VERSION"),
)
MANAGED_PREFIXES = (".codex/agents/", ".pi/agents/", ".agents/skills/", ".ai-framework/")
PROJECT_OWNED = {".codex/config.toml", PROJECT_CONFIG_REL, "AGENTS.md", MANIFEST_REL}
BOOTSTRAP = (
    ("templates/project.yaml", PROJECT_CONFIG_REL),
    ("templates/AGENTS.md", "AGENTS.md"),
    ("templates/codex-config.toml", ".codex/config.toml"),
)
SKIP_PARTS = {"__pycache__", ".gitkeep", ".DS_Store"}


class InstallError(Exception):
    pass


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_hash(path: Path) -> str:
    return sha256(path.read_bytes())


def safe_rel(rel: str) -> bool:
    if not isinstance(rel, str) or not rel or rel.startswith("/") or "\\" in rel or "\x00" in rel:
        return False
    parts = rel.split("/")
    return all(part not in ("", ".", "..") for part in parts)


def check_dest(target: Path, rel: str) -> Path:
    """Refuse traversal and any symbolic link on the destination path."""
    if not safe_rel(rel):
        raise InstallError(f"unsafe path: {rel!r}")
    current = target
    for part in rel.split("/"):
        current = current / part
        if current.is_symlink():
            raise InstallError(f"symbolic link in destination path: {rel}")
    try:
        current.resolve().relative_to(target.resolve())
    except ValueError as exc:
        raise InstallError(f"path escapes the project: {rel}") from exc
    return current


# --------------------------------------------------------------------------- source

def toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False).replace("\x7f", r"\u007f")


def render_codex_agent(agent: dict, shared_skills: list[str]) -> str:
    fields = {"name": agent["name"], "description": agent["description"],
              "developer_instructions": agent["instructions"]}
    for source, native in (("model", "model"), ("reasoning", "model_reasoning_effort")):
        if source in agent:
            fields[native] = agent[source]
    lines = [f"{key} = {toml_string(value)}" for key, value in fields.items()]
    # Codex inherits the catalog and supports per-role exclusions. Keep project
    # skills and the parent configuration for the assigned AIDF skills.
    disabled_skills = [f"  {{ name = {toml_string(skill)}, enabled = false }},"
                       for skill in shared_skills if skill not in agent["skills"]]
    if disabled_skills:
        lines.extend(("", "skills.config = [", *disabled_skills, "]"))
    return "\n".join(lines) + "\n"


def render_pi_agent(agent: dict, documentation_server: str | None) -> str:
    lines = ["---", f'name: "{agent["name"]}"', "description: |-"]
    # Pi's frontmatter parser supports literal blocks and reads quoted scalars
    # without decoding YAML escapes.
    lines.extend(f"  {line}" for line in agent["description"].strip().split("\n"))
    lines.extend(("inheritProjectContext: true", "inheritSkills: false"))
    if agent["name"] == "planner" and documentation_server:
        lines.append(f'tools: "read, bash, edit, write, mcp:{documentation_server}"')
    if agent["skills"]:
        lines.append(f'skills: "{", ".join(agent["skills"])}"')
    if "model" in agent:
        lines.extend(("model: |-", f'  {agent["model"]}'))
    if "reasoning" in agent:
        lines.append(f'thinking: {agent["reasoning"]}')
    lines.extend(("---", "", agent["instructions"]))
    return "\n".join(lines)


def collect_agents(source: Path, paths: list[Path], documentation_server: str | None) -> dict[str, dict]:
    try:
        import yaml
    except ImportError as exc:
        raise InstallError("PyYAML is required to generate agent definitions") from exc
    shared_skills = sorted(path.parent.name for path in (source / "skills").glob("*/SKILL.md"))
    files = {}
    required = {"name", "description", "instructions", "skills"}
    optional = {"model", "reasoning"}
    for path in paths:
        try:
            agent = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            raise InstallError(f"cannot read {path.relative_to(source)}: {exc}") from exc
        label = path.relative_to(source)
        if not isinstance(agent, dict) or not required <= agent.keys() <= required | optional:
            raise InstallError(f"{label}: expected name, description, instructions, skills, and optional model and reasoning")
        for key in agent.keys() - {"skills"}:
            if not isinstance(agent[key], str) or not agent[key].strip():
                raise InstallError(f"{label}: {key} must be a nonempty string")
        name = agent["name"]
        if name != path.stem or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
            raise InstallError(f"{label}: name must be a lowercase slug matching the file name")
        skills = agent["skills"]
        if not isinstance(skills, list) or any(skill not in shared_skills for skill in skills):
            raise InstallError(f"{label}: skills must list names of shared AIDF skills")
        if "reasoning" in agent and agent["reasoning"] not in ("minimal", "low", "medium", "high", "xhigh"):
            raise InstallError(f"{label}: reasoning must be minimal, low, medium, high or xhigh")
        if "model" in agent and any(char.isspace() for char in agent["model"]):
            raise InstallError(f"{label}: model must be a single model ID")
        codex = render_codex_agent(agent, shared_skills)
        files[f".codex/agents/{name}.toml"] = {"content": codex.encode(), "mode": "644"}
        pi = render_pi_agent(agent, documentation_server)
        files[f".pi/agents/{name}.md"] = {"content": pi.encode(), "mode": "644"}
    return files


def collect_source(source: Path, documentation_server: str | None) -> dict[str, dict]:
    agents_dir = source / "agents"
    if agents_dir.is_symlink():
        raise InstallError("symbolic link in distribution source: agents")
    agent_paths = sorted(agents_dir.glob("*.yaml"))
    distribution = DISTRIBUTION
    if agent_paths:
        if any(path.is_symlink() for path in agent_paths):
            raise InstallError("symbolic link in canonical agent definitions")
        if any(agents_dir.glob("*.toml")):
            raise InstallError("canonical agent definitions coexist with legacy Codex files")
        files = collect_agents(source, agent_paths, documentation_server)
    else:
        # Older pins ship ready-made Codex definitions.
        files = {}
        distribution = (("agents/", ".codex/agents/"), *distribution)
    for src_prefix, dest_prefix in distribution:
        src = source / src_prefix.rstrip("/")
        if src.is_file():
            files[dest_prefix] = {"content": src.read_bytes(), "mode": "644"}
            continue
        if not src.is_dir():
            raise InstallError(f"distribution source missing in revision: {src_prefix}")
        for path in sorted(src.rglob("*")):
            if path.is_symlink():
                raise InstallError(f"symbolic link in distribution source: {path.relative_to(source)}")
            if not path.is_file() or SKIP_PARTS.intersection(path.parts) or path.suffix == ".pyc":
                continue
            rel = dest_prefix + path.relative_to(src).as_posix()
            files[rel] = {"content": path.read_bytes(), "mode": "755" if os.access(path, os.X_OK) else "644"}
    for rel in files:
        if rel in PROJECT_OWNED or not rel.startswith(MANAGED_PREFIXES) or not safe_rel(rel):
            raise InstallError(f"distribution would manage a forbidden path: {rel}")
    for info in files.values():
        info["sha256"] = sha256(info["content"])
    return files


# --------------------------------------------------------------------------- manifest

def load_manifest(target: Path) -> dict | None:
    path = target / MANIFEST_REL
    if path.is_symlink():
        raise InstallError("managed-files manifest must not be a symbolic link")
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InstallError(f"unreadable managed-files manifest: {exc}") from exc
    if not isinstance(data, dict) or data.get("manifest_schema_version") != MANIFEST_SCHEMA_VERSION:
        raise InstallError("unsupported managed-files manifest schema version")
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", str(data.get("source_revision", ""))):
        raise InstallError("managed-files manifest has an invalid source revision")
    files = data.get("files")
    if not isinstance(files, dict):
        raise InstallError("managed-files manifest has no file list")
    for rel, info in files.items():
        if not safe_rel(rel) or not rel.startswith(MANAGED_PREFIXES) or rel in PROJECT_OWNED:
            raise InstallError(f"managed-files manifest lists an unsafe or project-owned path: {rel!r}")
        if not isinstance(info, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(info.get("sha256", ""))):
            raise InstallError(f"managed-files manifest has an invalid hash for {rel}")
    return data


# --------------------------------------------------------------------------- unfinished packages

def read_project_config(target: Path) -> dict:
    config = check_dest(target, PROJECT_CONFIG_REL)
    if not config.exists():
        return {}
    if not config.is_file():
        raise InstallError(f"expected a configuration file at {config}")
    try:
        import yaml
    except ImportError as exc:
        raise InstallError(f"PyYAML is required to read {config}") from exc
    try:
        data = yaml.safe_load(config.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise InstallError(f"cannot read {config}: {exc}") from exc
    if not isinstance(data, dict):
        raise InstallError(f"expected a configuration mapping in {config}")
    return data


def validate_documentation_server(server: object, field: str) -> str:
    if not isinstance(server, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", server):
        raise InstallError(f"{field}: expected an MCP server name")
    return server


def planner_documentation_server(config: dict) -> str | None:
    docs = config.get("documentation")
    if not isinstance(docs, dict) or docs.get("provider") != "external":
        return None
    external = docs.get("external")
    if not isinstance(external, dict) or "mcp_server" not in external:
        return None
    return validate_documentation_server(external["mcp_server"], "documentation.external.mcp_server")


def unfinished_packages(target: Path, config: dict) -> list[str]:
    execution = config.get("execution", {})
    if not isinstance(execution, dict):
        raise InstallError("invalid execution configuration in .ai-framework/project.yaml")
    configured = execution.get("directory", ".agent-work")
    if not isinstance(configured, str) or not safe_rel(configured.rstrip("/")):
        raise InstallError("invalid execution.directory in .ai-framework/project.yaml")
    exec_dir = configured.rstrip("/")

    found = []
    for sub in ("increments", "standalone"):
        base = check_dest(target, f"{exec_dir}/{sub}")
        try:
            packages = sorted(base.iterdir())
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise InstallError(f"cannot inspect execution packages in {base}: {exc}") from exc
        for package in packages:
            if not package.is_symlink() and not package.is_dir():
                continue
            rel = (package / "execution/state.json").relative_to(target).as_posix()
            try:
                state = check_dest(target, rel)
                if not stat.S_ISREG(state.stat().st_mode):
                    raise ValueError("state is not a regular file")
                data = json.loads(state.read_text(encoding="utf-8"))
                status = data.get("status") if isinstance(data, dict) else None
                if not isinstance(status, str) or not status:
                    raise ValueError("state has no status")
            except FileNotFoundError:
                found.append(f"{package} (draft; missing {rel})")
                continue
            except (InstallError, OSError, ValueError) as exc:
                found.append(f"{target / rel} (unreadable: {exc})")
                continue
            if status != "completed":
                found.append(f"{state} ({status})")
    return found


# --------------------------------------------------------------------------- planning

def plan(target: Path, files: dict, old: dict | None) -> tuple[list[dict], list[str]]:
    ops: list[dict] = []
    conflicts: list[str] = []
    old_files = (old or {}).get("files", {})
    for rel, info in sorted(files.items()):
        try:
            dest = check_dest(target, rel)
        except InstallError as exc:
            conflicts.append(str(exc))
            continue
        recorded = old_files.get(rel)
        if not dest.exists():
            ops.append({"action": "restore" if recorded else "add", "path": rel})
            continue
        if not dest.is_file():
            conflicts.append(f"{rel}: exists and is not a regular file")
            continue
        current = file_hash(dest)
        if not recorded:
            conflicts.append(f"{rel}: exists but is not framework-managed (project-owned file conflict)")
        elif current != recorded["sha256"]:
            conflicts.append(f"{rel}: managed file was modified locally")
        elif current == info["sha256"]:
            mode_ok = (os.stat(dest).st_mode & 0o777) == int(info["mode"], 8)
            ops.append({"action": "unchanged" if mode_ok else "chmod", "path": rel})
        else:
            ops.append({"action": "update", "path": rel})
    for rel, recorded in sorted(old_files.items()):
        if rel in files:
            continue
        try:
            dest = check_dest(target, rel)
        except InstallError as exc:
            conflicts.append(str(exc))
            continue
        if not dest.exists():
            ops.append({"action": "forget", "path": rel})
        elif not dest.is_file():
            conflicts.append(f"{rel}: obsolete managed path is not a regular file")
        elif file_hash(dest) == recorded["sha256"]:
            ops.append({"action": "remove", "path": rel})
        else:
            conflicts.append(f"{rel}: obsolete managed file was modified locally (not removed)")
    return ops, conflicts


# --------------------------------------------------------------------------- transaction

class Transaction:
    def __init__(self, target: Path) -> None:
        self.target = target
        self.dir = target / TXN_REL
        self.journal: list[dict] = []
        self.created_dirs: list[str] = []
        self.fail_after = int(os.environ.get("AIDF_INSTALL_FAIL_AFTER", "0") or 0)  # test hook

    def begin(self) -> None:
        check_dest(self.target, TXN_REL)
        self._mkdirs(self.dir.parent)
        (self.dir / "backup").mkdir(parents=True)
        self._save()

    def _save(self) -> None:
        tmp = self.dir / "journal.json.tmp"
        tmp.write_text(json.dumps({"ops": self.journal, "created_dirs": self.created_dirs}), encoding="utf-8")
        os.replace(tmp, self.dir / "journal.json")

    def _mkdirs(self, path: Path) -> None:
        missing = []
        current = path
        while not current.exists():
            missing.append(current)
            current = current.parent
        for item in reversed(missing):
            item.mkdir()
            self.created_dirs.append(item.relative_to(self.target).as_posix())

    def _backup(self, rel: str) -> str | None:
        dest = self.target / rel
        if not dest.exists():
            return None
        backup = self.dir / "backup" / f"{len(self.journal):05d}"
        shutil.copy2(dest, backup)
        return backup.name

    def apply(self, rel: str, content: bytes | None, mode: str | None) -> None:
        if self.fail_after and len(self.journal) >= self.fail_after:
            raise InstallError("simulated failure (AIDF_INSTALL_FAIL_AFTER)")
        dest = check_dest(self.target, rel)
        entry = {"path": rel, "backup": self._backup(rel), "existed": dest.exists()}
        self.journal.append(entry)
        self._mkdirs(dest.parent)
        self._save()
        if content is None:
            dest.unlink()
            return
        fd, tmp = tempfile.mkstemp(prefix=".aidf-", dir=dest.parent)
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
        os.chmod(tmp, int(mode or "644", 8))
        os.replace(tmp, dest)

    def commit(self) -> None:
        shutil.rmtree(self.dir)

    def rollback(self) -> None:
        rollback_dir(self.target, self.dir)


def rollback_dir(target: Path, txn: Path) -> int:
    journal_file = txn / "journal.json"
    data = {"ops": [], "created_dirs": []}
    if journal_file.is_file():
        data = json.loads(journal_file.read_text(encoding="utf-8"))
    restored = 0
    for entry in reversed(data["ops"]):
        dest = target / entry["path"]
        if dest.is_symlink():
            raise InstallError(f"refusing rollback through symbolic link: {entry['path']}")
        if entry.get("backup"):
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(txn / "backup" / entry["backup"], dest)
        elif not entry.get("existed") and dest.exists():
            dest.unlink()
        restored += 1
    shutil.rmtree(txn)
    for rel in reversed(data.get("created_dirs", [])):
        path = target / rel
        if path.is_dir() and not path.is_symlink() and not any(path.iterdir()):
            path.rmdir()
    return restored


# --------------------------------------------------------------------------- main

def render_bootstrap(source: Path, src_rel: str, target: Path, documentation_server: str | None) -> bytes:
    text = (source / src_rel).read_text(encoding="utf-8")
    if src_rel.endswith("project.yaml"):
        name = re.sub(r"[^A-Za-z0-9._-]+", "-", target.name).strip("-") or "MyProject"
        text = text.replace("name: MyProject", f"name: {name}", 1)
        if documentation_server:
            server = json.dumps(documentation_server)
            text = re.sub(r"^  provider: local\b.*$", "  provider: external", text, count=1, flags=re.MULTILINE)
            text = re.sub(
                r"^  # external:.*\n  #   name:.*\n  #   mcp_server:.*$",
                f"  external:\n    name: {server}\n    mcp_server: {server}",
                text, count=1, flags=re.MULTILINE,
            )
    return text.encode("utf-8")


def run(args: argparse.Namespace) -> int:
    source = Path(args.source).resolve()
    target = Path(args.target).resolve()
    if not target.is_dir():
        raise InstallError(f"target project directory does not exist: {target}")
    if (target / ".ai-framework").is_symlink() or (target / ".codex").is_symlink() or (target / ".agents").is_symlink():
        raise InstallError("framework directories in the target must not be symbolic links")
    version = (source / "VERSION").read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?", version):
        raise InstallError(f"invalid VERSION in revision: {version!r}")

    txn = check_dest(target, TXN_REL)
    if txn.exists():
        if args.dry_run:
            raise InstallError("an interrupted installation transaction exists; run without --dry-run to roll it back")
        count = rollback_dir(target, txn)
        print(f"recovered: rolled back an interrupted transaction ({count} operations)")

    old = load_manifest(target)
    if args.mode == "install" and old and old.get("source_revision") != args.revision:
        raise InstallError(f"framework {old.get('framework_version')} ({str(old.get('source_revision'))[:12]}) is "
                           "already installed; use update.sh to change versions")
    if args.mode == "update" and not old:
        raise InstallError("framework is not installed in the target (no managed-files manifest); use install.sh")
    config = read_project_config(target)
    current_pin = f"Continue with installed pin {old['source_revision']} and its matching project.yaml." if old else None
    if old and old.get("source_revision") != args.revision:
        try:
            unfinished = unfinished_packages(target, config)
        except InstallError as exc:
            raise InstallError(f"{exc}\n{current_pin}") from exc
        if unfinished:
            cli = shlex.quote(str(target / ".ai-framework/scripts/aidf"))
            raise InstallError(
                "unfinished execution packages exist:\n  " + "\n  ".join(unfinished)
                + f"\n{current_pin}\nUse {cli} --root {shlex.quote(str(target))} to finish and close out "
                "the work or explicitly abandon it before changing pins. Recover unreadable state from a backup."
            )

    bootstrap = []
    if args.mode == "install" and not old and not args.no_bootstrap:
        for src_rel, dest_rel in BOOTSTRAP:
            dest = check_dest(target, dest_rel)
            if not dest.exists() and (source / src_rel).is_file():
                bootstrap.append(dest_rel)
    if args.documentation_mcp:
        if PROJECT_CONFIG_REL not in bootstrap:
            raise InstallError("--documentation-mcp requires a first installation that creates project.yaml; "
                               "for an existing configuration, edit project.yaml and use update.sh")
        documentation_server = validate_documentation_server(args.documentation_mcp, "--documentation-mcp")
    else:
        documentation_server = planner_documentation_server(config)
    files = collect_source(source, documentation_server)
    ops, conflicts = plan(target, files, old)
    ignore_rel = ".agent-work/.gitignore"
    if not (target / ".agent-work").exists():
        bootstrap.append(ignore_rel)

    changes = [op for op in ops if op["action"] != "unchanged"]
    old_version = old.get("framework_version") if old else None
    print(f"framework: {old_version or 'not installed'} -> {version} ({args.revision[:12]}, ref {args.ref})")
    for op in changes:
        print(f"  {op['action']:<9} {op['path']}")
    for rel in bootstrap:
        print(f"  {'bootstrap':<9} {rel} (project-owned, created once)")
    unchanged = len(ops) - len(changes)
    print(f"summary: {len(changes)} managed change(s), {unchanged} unchanged, {len(bootstrap)} bootstrap file(s), "
          f"{len(conflicts)} conflict(s)")
    if conflicts:
        print("conflicts (nothing was changed):")
        for item in conflicts:
            print(f"  - {item}")
        print("resolve: restore modified managed files (e.g. `git restore <path>`), move customizations into "
              "project-owned extensions, or rename project files that collide with framework paths")
        if current_pin:
            print(current_pin)
        return 1
    if args.dry_run:
        print("dry-run: no files were changed")
        return 0
    manifest = {
        "manifest_schema_version": MANIFEST_SCHEMA_VERSION,
        "framework_version": version,
        "source_revision": args.revision,
        "source_ref": args.ref,
        "files": {rel: {"sha256": info["sha256"], "mode": info["mode"]} for rel, info in sorted(files.items())},
    }
    if not changes and not bootstrap and old == manifest:
        print("up to date: nothing to do")
        return 0

    transaction = Transaction(target)
    transaction.begin()
    try:
        for op in ops:
            info = files.get(op["path"])
            if op["action"] in ("add", "restore", "update", "chmod"):
                transaction.apply(op["path"], info["content"], info["mode"])
            elif op["action"] == "remove":
                transaction.apply(op["path"], None, None)
        for rel in bootstrap:
            if rel == ignore_rel:
                content = b"# Local AI execution workspace: never committed.\n*\n"
            else:
                src_rel = next(s for s, d in BOOTSTRAP if d == rel)
                content = render_bootstrap(source, src_rel, target, documentation_server)
            transaction.apply(rel, content, "644")
        transaction.apply(MANIFEST_REL, (json.dumps(manifest, indent=2) + "\n").encode("utf-8"), "644")
        for op in ops:
            if op["action"] == "remove":
                parent = (target / op["path"]).parent
                while parent != target and parent.is_dir() and not any(parent.iterdir()) \
                        and (parent.relative_to(target).as_posix() + "/").startswith(MANAGED_PREFIXES):
                    parent.rmdir()
                    parent = parent.parent
    except BaseException as exc:
        transaction.rollback()
        print(f"error: {exc}; all changes were rolled back", file=sys.stderr)
        return 1
    transaction.commit()
    print(f"done: framework {version} installed into {target}")
    if bootstrap and args.mode == "install":
        print("next: review .ai-framework/project.yaml, then run .ai-framework/scripts/aidf doctor")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", required=True, help="exported framework revision")
    parser.add_argument("--target", required=True)
    parser.add_argument("--mode", choices=["install", "update"], required=True)
    parser.add_argument("--revision", required=True, help="source Git commit SHA")
    parser.add_argument("--ref", required=True, help="requested Git reference")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-bootstrap", action="store_true")
    parser.add_argument("--documentation-mcp", metavar="SERVER", help="bootstrap external documentation using this MCP server")
    args = parser.parse_args(argv)
    try:
        return run(args)
    except InstallError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
