"""Install, update and roll back Git revisions in disposable projects."""

import hashlib
import json
from pathlib import Path
import stat
import tempfile

from cli_fixture import InstalledCliTestCase, checked, commit_repository, diagnostics, run


MANIFEST = ".ai-framework/managed-files.json"


class InstallationTests(InstalledCliTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.base_version = (cls.framework / "VERSION").read_text().strip()
        (cls.framework / "docs/fixture-release.md").write_text("Second revision\n", encoding="utf-8")
        (cls.framework / "VERSION").write_text("1.0.1\n", encoding="utf-8")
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

    def test_dry_run_leaves_empty_target_untouched(self):
        target = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="aidf-install-preview-")))
        preview = self.install_command("install.sh", self.revision, "--dry-run", target=target)
        self.assertIn("dry-run", preview)
        self.assertEqual(list(target.iterdir()), [])

    def test_update_and_rollback_preserve_project_files_and_match_hashes(self):
        before = self.assert_managed_manifest(self.revision, self.base_version)
        managed_contents = self.installed_files()
        owned = {
            ".ai-framework/project.yaml": (self.project / ".ai-framework/project.yaml").read_text(),
            ".codex/config.toml": "# Project settings\n",
            "AGENTS.md": "# Project rules\n",
            ".codex/agents/custom.toml": 'name = "custom"\n',
            ".agents/skills/custom/SKILL.md": "# Project skill\n",
        }
        for ref, contents in owned.items():
            (self.project / ref).parent.mkdir(parents=True, exist_ok=True)
            self.write_artifact(ref, contents)
        preview = self.install_command("update.sh", self.update_revision, "--dry-run")
        self.assertIn("dry-run", preview)
        self.assertEqual(self.installed_files(), managed_contents)
        self.assertFalse((self.project / ".ai-framework/docs/fixture-release.md").exists())

        self.install_command("update.sh", self.update_revision)
        updated = self.assert_managed_manifest(self.update_revision, "1.0.1")
        self.assertIn(".ai-framework/docs/fixture-release.md", updated["files"])
        self.install_command("update.sh", self.revision)
        self.assertEqual(self.assert_managed_manifest(self.revision, self.base_version), before)
        self.assertEqual(self.installed_files(), managed_contents)
        self.assertFalse((self.project / ".ai-framework/docs/fixture-release.md").exists())
        for ref, contents in owned.items():
            self.assertEqual((self.project / ref).read_text(), contents)

    def test_modified_managed_file_refuses_update_without_partial_writes(self):
        self.write_artifact(".ai-framework/docs/HELPER.md", "Project-local edit\n")
        before = self.installed_files()
        result = self.install_command("update.sh", self.update_revision, expected=1)
        self.assertIn("managed file was modified locally", result)
        self.assertEqual(self.installed_files(), before)
        self.assertFalse((self.project / ".ai-framework/docs/fixture-release.md").exists())

    def test_prepared_package_refuses_update_without_partial_writes(self):
        execution_id, _ = self.standalone()
        self.aidf("prepare", execution_id)
        before = self.installed_files()
        result = self.install_command("update.sh", self.update_revision, expected=1)
        self.assertIn("unfinished execution packages exist", result)
        self.assertIn(execution_id, result)
        self.assertEqual(self.installed_files(), before)
        self.assertFalse((self.project / ".ai-framework/docs/fixture-release.md").exists())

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
