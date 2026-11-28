"""Run the installed CLI against disposable project repositories."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml


SOURCE_ROOT = Path(__file__).resolve().parents[1]
DISTRIBUTION_PATHS = (
    "install.sh", "update.sh", "VERSION", "installer", "agents",
    "skills", "templates", "schemas", "scripts", "docs",
)


def run(cwd, env, *args):
    return subprocess.run(
        args, cwd=cwd, env=env, capture_output=True, text=True, timeout=30,
    )


def diagnostics(result):
    return (
        f"{result.args!r} exited with {result.returncode}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


def checked(cwd, env, *args):
    result = run(cwd, env, *args)
    if result.returncode != 0:
        raise AssertionError(diagnostics(result))
    return result.stdout.strip()


def init_repository(path, env):
    path.mkdir()
    checked(path, env, "git", "init", "--quiet")
    checked(path, env, "git", "config", "--local", "user.name", "AIDF tests")
    checked(path, env, "git", "config", "--local", "user.email", "aidf-tests@example.invalid")


def commit_repository(path, env, message):
    checked(path, env, "git", "add", "--all")
    checked(path, env, "git", "commit", "--quiet", "-m", message)
    return checked(path, env, "git", "rev-parse", "HEAD")


def stage_framework(destination, env):
    init_repository(destination, env)
    # Read the source worktree using its own Git configuration and index.
    files = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard",
         "--", *DISTRIBUTION_PATHS],
        cwd=SOURCE_ROOT, timeout=30,
    )
    for name in dict.fromkeys(os.fsdecode(files).split("\0")):
        if not name:
            continue
        source = SOURCE_ROOT / name
        if not (source.is_file() or source.is_symlink()):
            continue
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target, follow_symlinks=False)
    return commit_repository(destination, env, "Stage current framework sources")


class InstalledCliTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        workspace = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix="aidf-suite-")))
        cls.framework = workspace / "framework"
        cls.git_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        cls.git_env.update(
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0="init.templateDir",
            GIT_CONFIG_VALUE_0=str(workspace / "empty-git-template"),
            LC_ALL="C",
        )
        Path(cls.git_env["GIT_CONFIG_VALUE_0"]).mkdir()
        cls.revision = stage_framework(cls.framework, cls.git_env)

    def setUp(self):
        workspace = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="aidf-case-")))
        self.project = workspace / "project"
        self.env = dict(self.git_env, CODEX_HOME=str(workspace / "codex"), PYTHONDONTWRITEBYTECODE="1")
        self.env.pop("AIDF_INSTALL_MODE", None)
        init_repository(self.project, self.env)
        checked(
            self.project, self.env, "bash", str(self.framework / "install.sh"),
            "--version", self.revision, "--target", str(self.project),
        )
        config_path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["validation"]["profiles"]["default"]["steps"] = [
            {"name": "build", "run": ["bash", "-c", "echo fixture-build"], "owner": "worker"},
            {"name": "test", "run": ["bash", "-c", "echo fixture-test"], "owner": "worker"},
        ]
        self.write_yaml(config_path, config)
        (self.project / "app.txt").write_text("original\n", encoding="utf-8")
        self.base_commit = commit_repository(self.project, self.env, "Initialize fixture project")

    @staticmethod
    def write_yaml(path, data):
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    def aidf(self, *args, expected_code=0):
        result = run(
            self.project, self.env, ".ai-framework/scripts/aidf",
            "--root", str(self.project), "--json", *args,
        )
        self.assertEqual(result.returncode, expected_code, diagnostics(result))
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError:
            self.fail(diagnostics(result))
        self.assertIsInstance(payload, dict, diagnostics(result))
        self.assertEqual(payload.get("ok"), expected_code == 0, diagnostics(result))
        return result.returncode, payload

    def standalone(self):
        _, package = self.aidf("init", "standalone", "--title", "Fixture change")
        spec = self.project / package["task"]
        front_matter = spec.read_text(encoding="utf-8").split("---\n", 2)[1]
        spec.write_text(
            f"---\n{front_matter}---\n# Fixture change\n\n"
            "Update app.txt to contain the accepted fixture content.\n",
            encoding="utf-8",
        )
        return package["execution_id"], self.project / package["package"]

    def _increment(self, execution_id, tasks, *, approved=True):
        package = self.project / ".agent-work/increments" / execution_id
        (package / "tasks").mkdir(parents=True)
        (package / "implementation-plan.md").write_text(f"# Plan for {execution_id}\n", encoding="utf-8")
        (package / "context.md").write_text("# Shared fixture context\n", encoding="utf-8")
        manifest = {
            "schema_version": 2,
            "framework_version": (SOURCE_ROOT / "VERSION").read_text(encoding="utf-8").strip(),
            "mode": "increment",
            "execution_id": execution_id,
            "title": f"Fixture {execution_id}",
            "source": {
                "provider": "local", "increment_id": execution_id, "plan_revision": "1",
                "approval_ref": f"Fixture approver: {execution_id} revision 1" if approved else None,
            },
            "repository": {"base_commit": self.base_commit},
            "defaults": {"review_policy": "full", "validation_profile": "default"},
            "workstreams": {"export": {"worker": "worker-strong"}},
            "integration": {"review": {"reviewer": "reviewer", "focus": ["context.md"]}},
            "tasks": tasks,
        }
        for task in tasks:
            (package / task["specification"]).write_text(f"# {task['title']}\n", encoding="utf-8")
        self.write_yaml(package / "manifest.yaml", manifest)
        return execution_id, package

    @staticmethod
    def _task(task_id, title, scope, dependency_reasons, **overrides):
        return {
            "id": task_id, "title": title, "specification": f"tasks/{task_id}.md",
            "workstream": "export", "depends_on": list(dependency_reasons),
            "dependency_reasons": dependency_reasons, "scope": scope,
            "required_context": ["context.md"], "optional_context": [],
            **overrides,
        }

    def increment(self, *, approved=True):
        return self._increment("INC-007", [
            self._task("T01", "PDF rendering service", ["app.txt", "src/"], {}),
            self._task("T02", "Export endpoint", ["app.txt", "src/"], {"T01": "Use the rendering service"},
                       worker="worker-weak"),
        ], approved=approved)

    def parallel_increment(self, *, approved=True, max_parallel_agents=4):
        config_path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        config["execution"]["max_parallel_agents"] = max_parallel_agents
        self.write_yaml(config_path, config)
        routes = [
            ("F", "Define the shared contract", "src/contract.txt", {}),
            ("A", "Write the first result", "src/a.txt", {"F": "Use the shared output format"}),
            ("B", "Write the independent result", "src/b.txt", {"F": "Use the shared output format"}),
            ("C", "Consume A's integrated result", "src/c.txt", {"A": "Read A's committed result"}),
        ]
        return self._increment("INC-PAR", [
            self._task(task_id, title, [path], dependencies,
                       required_context=["context.md", "project:app.txt"],
                       skills=[{"path": ".agents/skills/implement-task/SKILL.md", "reason": "Read the task procedure"}],
                       checks=["build", "test"])
            for task_id, title, path, dependencies in routes
        ], approved=approved)

    def write_artifact(self, ref, text):
        (self.project / ref).write_text(text, encoding="utf-8")

    def write_review(self, brief, **overrides):
        metadata = {
            **brief["review_metadata"], "verdict": "PASS", "blocking_finding_ids": [],
            **overrides,
        }
        front = yaml.safe_dump(metadata, sort_keys=False)
        self.write_artifact(brief["review_ref"], f"---\n{front}---\n# Fixture review\n")
