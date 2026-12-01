"""Install, update and roll back Git revisions in disposable projects."""

import hashlib
import json
from pathlib import Path
import shutil
import stat
import tempfile
import tomllib
from unittest.mock import patch

import yaml

from cli_fixture import (
    SOURCE_ROOT, InstalledCliTestCase, checked, commit_repository, diagnostics, init_repository, run,
)


MANIFEST = ".ai-framework/managed-files.json"
CONFIG = ".ai-framework/project.yaml"
V1_RELEASE = "b8067e9f770e8183a6d247db5d4747b352fe71a8"
CODEX_ONLY_RELEASE = "46f9adafe647c027045156455726cf940baaacc9"
PONYTAIL = ".agents/skills/ponytail/"


def project_snapshot(target):
    return {
        path.relative_to(target).as_posix(): (hashlib.sha256(path.read_bytes()).hexdigest(),
                                             stat.S_IMODE(path.stat().st_mode))
        for path in target.rglob("*")
        if ".git" not in path.relative_to(target).parts and path.is_file()
    }


class InstallationTests(InstalledCliTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.base_version = (cls.framework / "VERSION").read_text().strip()
        (cls.framework / "docs/fixture-release.md").write_text("Second revision\n", encoding="utf-8")
        (cls.framework / "VERSION").write_text("1.0.1\n", encoding="utf-8")
        planner = cls.framework / "agents/planner.yaml"
        updated = yaml.safe_load(planner.read_text(encoding="utf-8"))
        updated.update(
            model="fixture-model", reasoning="high",
            description='Plans: "increment" or standalone → draft\nUses the team\'s brief.',
            instructions='Read "the brief", then C:\\draft.\n\n---\n\tReturn the plan → ✓.\n',
        )
        updated["skills"].append("review-task")
        planner.write_text(yaml.safe_dump(updated, allow_unicode=True), encoding="utf-8")
        cls.update_revision = commit_repository(cls.framework, cls.git_env, "Second fixture release")

    def install_command(self, script, revision, *options, target=None, expected=0):
        target = target or self.project
        result = run(target, self.env, "bash", str(self.framework / script),
                     "--version", revision, "--target", str(target), *options)
        self.assertEqual(result.returncode, expected, diagnostics(result))
        return result.stdout + result.stderr

    def assert_managed_manifest(self, revision, version):
        manifest = json.loads((self.project / MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(manifest["source_revision"], revision)
        self.assertEqual(manifest["framework_version"], version)
        for ref, info in manifest["files"].items():
            with self.subTest(ref=ref):
                path = self.project / ref
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), info["sha256"])
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), int(info["mode"], 8))
        return manifest

    def installed_files(self):
        manifest = (self.project / MANIFEST).read_bytes()
        return {MANIFEST: manifest, **{
            ref: (self.project / ref).read_bytes() for ref in json.loads(manifest)["files"]
        }}

    def assert_native_agents(self, revision):
        expected_skills = {
            "planner": ["plan-increment", "ponytail"],
            "reviewer": ["review-task"],
            "worker-strong": ["implement-task", "ponytail"],
            "worker-weak": ["implement-task", "ponytail"],
        }
        if revision == self.update_revision:
            expected_skills["planner"].append("review-task")
        all_skills = sorted(path.parent.name for path in (self.project / ".agents/skills").glob("*/SKILL.md")
                            if path.parent.name != "custom")
        for role, skills in expected_skills.items():
            with self.subTest(role=role):
                source = run(self.framework, self.env, "git", "show", f"{revision}:agents/{role}.yaml")
                self.assertEqual(source.returncode, 0, diagnostics(source))
                agent = yaml.safe_load(source.stdout)
                codex = tomllib.loads((self.project / f".codex/agents/{role}.toml").read_text(encoding="utf-8"))
                pi = (self.project / f".pi/agents/{role}.md").read_text(encoding="utf-8")
                opening, frontmatter, instructions = pi.split("---\n", 2)
                self.assertEqual(opening, "")
                config = yaml.safe_load(frontmatter)
                for field in ("name", "description", "model"):
                    self.assertEqual(codex.get(field), agent.get(field))
                    self.assertEqual(config.get(field), agent.get(field))
                self.assertEqual(codex.get("model_reasoning_effort"), agent.get("reasoning"))
                self.assertEqual(config.get("thinking"), agent.get("reasoning"))
                self.assertEqual(codex["developer_instructions"], agent["instructions"])
                # The Markdown body may contain its own YAML delimiters.
                self.assertEqual(instructions, "\n" + agent["instructions"])
                self.assertEqual(config["skills"].split(", "), skills)
                self.assertIs(config["inheritProjectContext"], True)
                self.assertIs(config["inheritSkills"], False)
                self.assertNotIn("tools", config)
                self.assertEqual(codex["skills"]["config"], [
                    {"name": skill, "enabled": False} for skill in all_skills if skill not in skills
                ])
                for skill in skills:
                    self.assertTrue((self.project / f".agents/skills/{skill}/SKILL.md").is_file())

    def test_dry_run_leaves_empty_target_untouched(self):
        target = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="aidf-install-preview-")))
        preview = self.install_command("install.sh", self.revision, "--dry-run", target=target)
        self.assertIn("dry-run", preview)
        self.assertEqual(list(target.iterdir()), [])

    def test_first_install_can_bootstrap_external_documentation_and_planner_together(self):
        project = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="aidf-external-bootstrap-")))
        options = ("--documentation-mcp", "salt-md")
        self.install_command("install.sh", self.revision, *options, "--dry-run", target=project)
        self.assertEqual(list(project.iterdir()), [])
        self.install_command("install.sh", self.revision, *options, target=project)

        config = yaml.safe_load((project / CONFIG).read_text(encoding="utf-8"))
        self.assertEqual(config["documentation"]["provider"], "external")
        self.assertEqual(config["documentation"]["external"], {"name": "salt-md", "mcp_server": "salt-md"})
        planner = (project / ".pi/agents/planner.md").read_text(encoding="utf-8")
        self.assertIn('tools: "read, bash, edit, write, mcp:salt-md"', planner)

    def test_external_documentation_server_follows_project_config_on_install_and_update(self):
        project = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="aidf-external-docs-")))
        (project / CONFIG).parent.mkdir()
        config = yaml.safe_load((self.project / CONFIG).read_text(encoding="utf-8"))
        config["documentation"] = {
            "provider": "external",
            "external": {"name": "salt.md", "mcp_server": "salt_md"},
        }
        project_config = project / CONFIG
        project_config.write_text(yaml.safe_dump(config), encoding="utf-8")
        self.install_command("install.sh", self.revision, target=project)
        planner = project / ".pi/agents/planner.md"
        self.assertIn('tools: "read, bash, edit, write, mcp:salt_md"', planner.read_text())
        self.assertNotIn("mcp:salt_md", (project / ".pi/agents/worker-strong.md").read_text())

        config["documentation"]["external"]["mcp_server"] = "design-docs"
        updated_config = yaml.safe_dump(config)
        project_config.write_text(updated_config, encoding="utf-8")
        self.install_command("update.sh", self.update_revision, target=project)
        self.assertIn('tools: "read, bash, edit, write, mcp:design-docs"', planner.read_text())
        self.assertEqual(project_config.read_text(), updated_config)

        config["documentation"]["provider"] = "local"
        project_config.write_text(yaml.safe_dump(config), encoding="utf-8")
        self.install_command("update.sh", self.update_revision, target=project)
        self.assertNotIn("tools:", planner.read_text().split("---\n", 2)[1])

    def test_update_and_rollback_preserve_project_files_and_match_hashes(self):
        before = self.assert_managed_manifest(self.revision, self.base_version)
        self.assert_native_agents(self.revision)
        self.assertIn("up to date: nothing to do", self.install_command("install.sh", self.revision))
        managed_contents = self.installed_files()
        owned = {
            ".ai-framework/project.yaml": (self.project / ".ai-framework/project.yaml").read_text(),
            ".codex/config.toml": "# Project settings\n",
            "AGENTS.md": "# Project rules\n",
            ".codex/agents/custom.toml": 'name = "custom"\n',
            ".pi/agents/custom.md": "---\nname: custom\ndescription: Project agent\n---\n",
            ".pi/settings.json": '{"subagents": {"defaultModel": "project-only"}}\n',
            ".pi/mcp.json": '{"mcpServers": {}}\n',
            ".agents/skills/custom/SKILL.md": "# Project skill\n",
        }
        for ref, contents in owned.items():
            (self.project / ref).parent.mkdir(parents=True, exist_ok=True)
            self.write_artifact(ref, contents)
        preview = self.install_command("update.sh", self.update_revision, "--dry-run")
        self.assertIn("dry-run", preview)
        self.assertIn("update    .codex/agents/planner.toml", preview)
        self.assertIn("update    .pi/agents/planner.md", preview)
        self.assertEqual(self.installed_files(), managed_contents)
        self.assertFalse((self.project / ".ai-framework/docs/fixture-release.md").exists())

        # The Pi and Codex replacements have both been applied when the manifest write fails.
        self.env["AIDF_INSTALL_FAIL_AFTER"] = "4"
        failed = self.install_command("update.sh", self.update_revision, expected=1)
        self.assertIn("all changes were rolled back", failed)
        self.assertEqual(self.installed_files(), managed_contents)
        del self.env["AIDF_INSTALL_FAIL_AFTER"]
        self.install_command("update.sh", self.update_revision)
        self.assert_native_agents(self.update_revision)
        updated = self.assert_managed_manifest(self.update_revision, "1.0.1")
        self.assertIn(".ai-framework/docs/fixture-release.md", updated["files"])
        self.assertIn("up to date: nothing to do", self.install_command("update.sh", self.update_revision))
        self.install_command("update.sh", self.revision)
        self.assertEqual(self.assert_managed_manifest(self.revision, self.base_version), before)
        self.assertEqual(self.installed_files(), managed_contents)
        self.assertFalse((self.project / ".ai-framework/docs/fixture-release.md").exists())
        for ref, contents in owned.items():
            self.assertEqual((self.project / ref).read_text(), contents)

    def test_upgrade_from_codex_only_preserves_ownership_and_can_roll_back(self):
        checked(self.framework, self.env, "git", "fetch", "--quiet", "--no-tags",
                str(SOURCE_ROOT), CODEX_ONLY_RELEASE)
        with tempfile.TemporaryDirectory(prefix="aidf-codex-only-") as target:
            self.project = Path(target)
            self.install_command("install.sh", CODEX_ONLY_RELEASE)
            original = project_snapshot(self.project)
            collision = self.project / ".pi/agents/planner.md"
            collision.parent.mkdir(parents=True)
            collision.write_text("# Project-owned agent\n", encoding="utf-8")
            before = project_snapshot(self.project)
            output = self.install_command("update.sh", self.revision, expected=1)
            self.assertIn(".pi/agents/planner.md: exists but is not framework-managed", output)
            self.assertEqual(project_snapshot(self.project), before)
            collision.unlink()
            self.install_command("update.sh", self.revision)
            self.assert_native_agents(self.revision)
            saved = collision.read_bytes()
            collision.write_bytes(saved + b"Project-local edit\n")
            before = project_snapshot(self.project)
            output = self.install_command("update.sh", CODEX_ONLY_RELEASE, expected=1)
            self.assertIn(".pi/agents/planner.md: obsolete managed file was modified locally", output)
            self.assertEqual(project_snapshot(self.project), before)
            collision.write_bytes(saved)
            self.install_command("update.sh", CODEX_ONLY_RELEASE)
            self.assertEqual(project_snapshot(self.project), original)

    def test_modified_managed_file_refuses_update_without_partial_writes(self):
        self.write_artifact(".ai-framework/docs/HELPER.md", "Project-local edit\n")
        before = self.installed_files()
        result = self.install_command("update.sh", self.update_revision, expected=1)
        self.assertIn("managed file was modified locally", result)
        self.assertEqual(self.installed_files(), before)
        self.assertFalse((self.project / ".ai-framework/docs/fixture-release.md").exists())

    def test_prepared_package_refuses_update_without_partial_writes(self):
        config_path = self.project / CONFIG
        config = yaml.safe_load(config_path.read_bytes())
        config["execution"]["directory"] = "local/work/"
        self.write_yaml(config_path, config)
        execution_id, package = self.standalone()
        self.aidf("prepare", execution_id)
        before = self.installed_files()
        result = self.install_command("update.sh", self.update_revision, expected=1)
        self.assertIn("unfinished execution packages exist", result)
        self.assertIn(str(package / "execution/state.json"), result)
        self.assertEqual(self.installed_files(), before)
        self.assertFalse((self.project / ".ai-framework/docs/fixture-release.md").exists())

    def test_committed_v1_v2_upgrade_and_rollback(self):
        workspace = self.project.parent
        candidate = checked(SOURCE_ROOT, self.env, "git", "rev-parse", "HEAD")
        self.framework = workspace / "committed-framework"
        init_repository(self.framework, self.env)
        checked(self.framework, self.env, "git", "fetch", "--quiet", "--no-tags", str(SOURCE_ROOT), candidate)
        checked(self.framework, self.env, "git", "checkout", "--quiet", "--detach", candidate)
        version = (self.framework / "VERSION").read_text().strip()
        self.assertTrue(version.startswith("2."), version)
        self.project = workspace / "v1-project"
        init_repository(self.project, self.env)
        self.install_command("install.sh", V1_RELEASE)
        old_manifest = self.assert_managed_manifest(V1_RELEASE, "1.3.0")
        owned = {
            ".codex/config.toml": "# Project-only settings\n",
            "AGENTS.md": "# Project rules\n",
            ".codex/agents/custom.toml": 'name = "custom"\n',
            ".agents/skills/custom/SKILL.md": "---\nname: custom\ndescription: Project skill\n---\n",
        }
        for ref, contents in owned.items():
            (self.project / ref).parent.mkdir(parents=True, exist_ok=True)
            self.write_artifact(ref, contents)
        self.write_artifact(".gitignore", ".env\n")
        self.write_artifact(".env", "FIXTURE_TOKEN=fixture-only\n")
        self.write_artifact("app.txt", "original\n")
        config = yaml.safe_load((self.project / CONFIG).read_bytes())
        config["workflow"].update(default_review_policy="none", require_independent_review=False)
        config["validation"]["profiles"]["default"]["steps"] = [
            {"name": "check", "run": ["true"], "owner": "worker"},
        ]
        self.write_yaml(self.project / CONFIG, config)
        compatible_project = commit_repository(self.project, self.env, "Save v1 framework and matching config")
        self.aidf("config", "validate")
        owned_paths = {*owned, ".env"}
        original = project_snapshot(self.project)

        def assert_refused(target, revision, pin, *messages):
            before = project_snapshot(target)
            for options in (("--dry-run",), ()):
                with self.subTest(target=target.name, messages=messages, options=options):
                    output = self.install_command("update.sh", revision, *options, target=target, expected=1)
                    for message in (*messages, pin, "matching project.yaml"):
                        self.assertIn(message, output)
                    self.assertEqual(project_snapshot(target), before)
                    self.assertFalse((target / ".ai-framework/.txn").exists())

        preview = self.install_command("update.sh", candidate, "--dry-run")
        for line in ("dry-run: no files were changed", "update    .ai-framework/VERSION",
                     f"add       {PONYTAIL}SKILL.md", f"add       {PONYTAIL}LICENSE"):
            self.assertIn(line, preview)
        self.assertEqual(project_snapshot(self.project), original)

        blocked = workspace / "blocked"
        shutil.copytree(self.project, blocked, ignore=shutil.ignore_patterns(".git"))
        drift = blocked / ".ai-framework/VERSION"
        drift.write_text(version + "\n", encoding="utf-8")
        assert_refused(blocked, candidate, V1_RELEASE, ".ai-framework/VERSION", "modified locally")
        shutil.copy2(self.project / ".ai-framework/VERSION", drift)
        collision = blocked / (PONYTAIL + "SKILL.md")
        collision.parent.mkdir()
        shutil.copy2(self.framework / "skills/ponytail/SKILL.md", collision)
        assert_refused(blocked, candidate, V1_RELEASE, PONYTAIL + "SKILL.md", "project-owned file conflict")
        collision.unlink()

        execution_id, package = self.standalone()
        relative_package = package.relative_to(self.project)
        blocked_package = blocked / relative_package
        shutil.copytree(package, blocked_package)
        assert_refused(blocked, candidate, V1_RELEASE, str(relative_package), "draft")
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, brief = self.aidf("task", execution_id, "start")
        state_ref = relative_package / "execution/state.json"
        shutil.copy2(self.project / state_ref, blocked / state_ref)
        assert_refused(blocked, candidate, V1_RELEASE, str(state_ref), "running")
        for malformed in (b"{", b"[]", b"\xff"):
            (blocked / state_ref).write_bytes(malformed)
            assert_refused(blocked, candidate, V1_RELEASE, str(state_ref), "unreadable")

        self.write_artifact("app.txt", "accepted fixture content\n")
        self.write_artifact(brief["result_ref"], "# Completed under the v1 pin\n")
        self.aidf("task", execution_id, "submit")
        self.aidf("run-validation", execution_id)
        self.aidf("task", execution_id, "complete")
        self.aidf("package", execution_id, "await-acceptance")
        self.aidf("package", execution_id, "accept", "--ref", "fixture-user")
        _, closed = self.aidf("closeout", execution_id, "--architecture", "unchanged")
        self.assertEqual(closed["status"], "completed")

        before_update = project_snapshot(self.project)
        with patch.dict(self.env, AIDF_INSTALL_FAIL_AFTER="2"):
            failed = self.install_command("update.sh", candidate, expected=1)
        self.assertIn("all changes were rolled back", failed)
        self.assertEqual(project_snapshot(self.project), before_update)
        self.assertFalse((self.project / ".ai-framework/.txn").exists())

        self.install_command("update.sh", candidate)
        updated = self.assert_managed_manifest(candidate, version)
        self.assertEqual(updated["manifest_schema_version"], 1)
        self.assertEqual({path for path in updated["files"] if path.startswith(PONYTAIL)},
                         {PONYTAIL + "SKILL.md", PONYTAIL + "LICENSE"})
        self.assertTrue(({CONFIG} | owned_paths).isdisjoint(updated["files"]))
        installed = project_snapshot(self.project)
        self.assertEqual({ref: installed[ref] for ref in owned_paths | {CONFIG}},
                         {ref: original[ref] for ref in owned_paths | {CONFIG}})
        self.aidf("config", "validate", expected_code=1)
        config["schema_version"] = 2
        config["execution"]["max_parallel_agents"] = 2
        self.write_yaml(self.project / CONFIG, config)
        self.aidf("config", "validate")
        upgraded_project = commit_repository(self.project, self.env, "Review v2 config and pin framework skills")

        original_project = self.project
        clone = workspace / "fresh-clone"
        checked(workspace, self.env, "git", "clone", "--quiet", "--no-local", str(original_project), str(clone))
        checked(clone, self.env, "git", "remote", "remove", "origin")
        offline_framework = self.framework.rename(workspace / "framework-offline")
        self.project = clone
        try:
            self.base_commit = upgraded_project
            self.aidf("config", "validate")
            probe, _ = self._increment("INC-PONYTAIL", [
                self._task("T01", "Change the app", ["app.txt"], {},
                           skills=[{"path": PONYTAIL + "SKILL.md", "reason": "Use the managed core"},
                                   {"path": ".agents/skills/custom/SKILL.md", "reason": "Use the project skill"}],
                           checks=["check"]),
            ])
            self.aidf("validate", probe)
            self.aidf("prepare", probe)
        finally:
            self.project = original_project
            offline_framework.rename(self.framework)

        draft_id, draft = self.standalone()
        assert_refused(self.project, V1_RELEASE, candidate, str(draft), "draft")
        self.aidf("cleanup", draft_id, "--abandon", "--confirm", draft_id)
        preview = self.install_command("update.sh", V1_RELEASE, "--dry-run")
        self.assertIn(f"remove    {PONYTAIL}SKILL.md", preview)
        self.install_command("update.sh", V1_RELEASE)
        self.aidf("config", "validate", expected_code=1)
        checked(self.project, self.env, "git", "restore", f"--source={compatible_project}", "--", CONFIG)
        self.aidf("config", "validate")
        self.assertEqual(self.assert_managed_manifest(V1_RELEASE, "1.3.0"), old_manifest)
        self.assertFalse((self.project / PONYTAIL).exists())
        restored = project_snapshot(self.project)
        self.assertEqual({ref: restored[ref] for ref in owned_paths | {CONFIG}},
                         {ref: original[ref] for ref in owned_paths | {CONFIG}})

    def test_default_install_and_update_read_latest_from_origin(self):
        workspace = Path(self.enterContext(tempfile.TemporaryDirectory()))
        remote = workspace / "remote"
        checkout = workspace / "checkout"
        target = workspace / "consumer"
        target.mkdir()
        checked(workspace, self.env, "git", "clone", "-q", str(self.framework), str(remote))
        checked(workspace, self.env, "git", "clone", "-q", str(remote), str(checkout))
        checked(checkout, self.env, "git", "checkout", "--detach", self.revision)
        checked(target, self.env, str(checkout / "install.sh"))
        def installed():
            return json.loads((target / MANIFEST).read_text())
        self.assertEqual(installed()["source_revision"], self.update_revision)
        self.assertEqual(installed()["source_ref"], "origin/HEAD")

        checked(remote, self.env, "git", "tag", "v1.0.9", self.update_revision)
        checked(remote, self.env, "git", "tag", "v1.0.10", self.revision)
        checked(remote, self.env, "git", "tag", "v2.0.0-rc.1", self.update_revision)
        checked(checkout, self.env, "./update.sh", "--target", str(target))
        self.assertEqual(installed()["source_ref"], "v1.0.10")
        self.assertEqual(installed()["source_revision"], self.revision)

    def test_update_without_origin_or_tags_uses_local_head(self):
        checked(self.project, self.env, str(self.framework / "update.sh"))
        self.assert_managed_manifest(self.update_revision, "1.0.1")
