"""Exercise the coordinator's Git operations in disposable repositories."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cli_fixture import checked, commit_repository, init_repository
from scripts.aidf_lib import gitops
from scripts.aidf_lib.common import AidfError
from scripts.aidf_lib.manifest import owns_path


class GitIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="aidf-git-"))).resolve()
        self.project = self.workspace / "integration"
        self.scratch = self.workspace / "scratch"
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, LC_ALL="C")
        self.enterContext(patch.dict(os.environ, self.env, clear=True))
        init_repository(self.project, self.env)
        (self.project / "src").mkdir()
        (self.project / "src/contract.txt").write_text("one result per line\n")
        self.foundation = commit_repository(self.project, self.env, "Implement shared contract F")
        self.branch = self.git("branch", "--show-current")

    def git(self, *args, cwd=None):
        return checked(cwd or self.project, self.env, "git", *args)

    def worktree(self, task, *, base=None):
        return gitops.ensure_worktree(
            self.project, path=self.workspace / f"worker {task}",
            branch=f"aidf/INC-PAR/{task}/1", base_commit=base or self.foundation,
        )

    def prepare(self, before, worker_commit):
        return gitops.prepare_merge(self.project, before=before, worker_commit=worker_commit,
                                    scratch_path=self.scratch)

    def inspect(self, before, candidate):
        return gitops.inspect_merge(self.project, branch=self.branch, before=before,
                                    candidate_commit=candidate)

    def advance(self, before, candidate):
        return gitops.advance_integration(self.project, branch=self.branch, before=before,
                                          candidate_commit=candidate)

    def test_merges_preserve_worker_history_and_recover_by_exact_commit(self):
        worker_a = self.worktree("A")
        worker_b = self.worktree("B")
        self.assertEqual(self.worktree("A"), worker_a)
        (worker_a / "src/a.txt").write_text("A result\n")
        (worker_b / "src/b.txt").write_text("B result\n")
        a_commit = commit_repository(worker_a, self.env, "Write A")
        b_commit = commit_repository(worker_b, self.env, "Write B")

        a_candidate = self.prepare(self.foundation, a_commit)
        self.assertEqual(self.git("rev-list", "--parents", "-n", "1", a_candidate).split(),
                         [a_candidate, self.foundation, a_commit])
        self.assertEqual(self.git("rev-parse", "HEAD"), self.foundation)
        self.assertEqual(self.git("rev-parse", f"{gitops.MERGE_CANDIDATE_REFS}/{a_candidate}"), a_candidate)
        self.assertEqual(self.inspect(self.foundation, a_candidate), "pending")
        self.assertFalse((self.project / "src/a.txt").exists())

        local_work = self.project / "local-note.txt"
        local_work.write_text("Preserve unresolved work\n")
        with self.assertRaisesRegex(AidfError, "uncommitted changes"):
            self.advance(self.foundation, a_candidate)
        self.assertEqual(local_work.read_text(), "Preserve unresolved work\n")
        self.assertEqual(self.inspect(self.foundation, a_candidate), "pending")
        local_work.unlink()

        exclude = self.project / self.git("rev-parse", "--git-path", "info/exclude")
        with exclude.open("a", encoding="utf-8") as handle:
            handle.write("\n/src/a.txt\n")
        ignored = self.project / "src/a.txt"
        ignored.write_text("Preserve ignored local data\n")
        self.assertEqual(gitops.dirty_files(self.project), [])
        with self.assertRaises(AidfError) as collision:
            self.advance(self.foundation, a_candidate)
        self.assertIn("would be overwritten by merge", collision.exception.details["stderr"])
        self.assertEqual(ignored.read_text(), "Preserve ignored local data\n")
        self.assertEqual(self.inspect(self.foundation, a_candidate), "pending")
        ignored.unlink()

        self.assertEqual(self.advance(self.foundation, a_candidate), a_candidate)
        # The ref moved before the coordinator can persist its integration checkpoint.
        self.assertEqual(self.inspect(self.foundation, a_candidate), "applied")
        self.assertEqual(self.advance(self.foundation, a_candidate), a_candidate)
        worker_c = self.worktree("C", base=a_candidate)
        self.assertEqual((worker_c / "src/a.txt").read_text(), "A result\n")
        self.assertFalse((worker_c / "src/b.txt").exists())

        b_candidate = self.prepare(a_candidate, b_commit)
        self.assertEqual(self.git("rev-list", "--parents", "-n", "1", b_candidate).split(),
                         [b_candidate, a_candidate, b_commit])
        self.assertEqual(self.inspect(a_candidate, b_candidate), "pending")
        self.assertEqual(self.advance(a_candidate, b_candidate), b_candidate)
        self.assertEqual((self.project / "src/a.txt").read_text(), "A result\n")
        self.assertEqual((self.project / "src/b.txt").read_text(), "B result\n")
        self.assertTrue(gitops.is_ancestor(self.project, a_commit, b_candidate))
        self.assertTrue(gitops.is_ancestor(self.project, b_commit, b_candidate))
        self.assertEqual(list(self.scratch.iterdir()), [])
        self.assertEqual(self.git("for-each-ref", "--format=%(refname)", gitops.MERGE_CANDIDATE_REFS), "")

        self.git("commit", "--quiet", "--allow-empty", "-m", "Unexpected commit with the same tree")
        self.assertEqual(self.git("rev-parse", "HEAD^{tree}"), self.git("rev-parse", f"{b_candidate}^{{tree}}"))
        self.assertEqual(self.inspect(a_candidate, b_candidate), "diverged")
        with self.assertRaisesRegex(AidfError, "diverged"):
            self.advance(a_candidate, b_candidate)

    def test_conflict_is_discarded_and_rename_reports_both_scope_paths(self):
        worker_a = self.worktree("A")
        worker_b = self.worktree("B")
        for task, checkout in (("A", worker_a), ("B", worker_b)):
            (checkout / "src/contract.txt").write_text(f"{task} incompatible contract\n")
        a_commit = commit_repository(worker_a, self.env, "Change contract in A")
        b_commit = commit_repository(worker_b, self.env, "Change contract in B")
        first = self.prepare(self.foundation, a_commit)
        self.advance(self.foundation, first)
        with self.assertRaisesRegex(AidfError, "merge conflict") as conflict:
            self.prepare(first, b_commit)
        self.assertEqual(conflict.exception.details["paths"], ["src/contract.txt"])
        self.assertEqual(self.git("rev-parse", "HEAD"), first)
        self.assertEqual(gitops.dirty_files(self.project), [])
        self.assertEqual(list(self.scratch.iterdir()), [])
        self.assertEqual((worker_b / "src/contract.txt").read_text(), "B incompatible contract\n")

        worker_c = self.worktree("C", base=first)
        self.git("mv", "src/contract.txt", "outside.txt", cwd=worker_c)
        renamed = commit_repository(worker_c, self.env, "Move the agreement outside the scope")
        candidate = self.prepare(first, renamed)
        expected = {"src/contract.txt": "deleted", "outside.txt": "added"}
        for start, end in ((first, renamed), (first, candidate)):
            changes = {entry["path"]: entry["change"] for entry in gitops.changed_files(self.project, start, end)}
            self.assertEqual(changes, expected)
            self.assertEqual([path for path in changes if not owns_path("src/", path)], ["outside.txt"])
        self.assertEqual(self.inspect(first, candidate), "pending")

    def test_worktree_retries_reject_foreign_paths_branches_and_uncommitted_work(self):
        checkout = self.worktree("A")
        (checkout / "local-note.txt").write_text("Keep private work\n")
        with self.assertRaisesRegex(AidfError, "uncommitted changes"):
            self.worktree("A")
        self.assertTrue((checkout / "local-note.txt").is_file())
        with self.assertRaisesRegex(AidfError, "branch already exists"):
            gitops.ensure_worktree(self.project, path=self.workspace / "wrong worktree",
                                   branch="aidf/INC-PAR/A/1", base_commit=self.foundation)
        with self.assertRaisesRegex(AidfError, "registration does not match"):
            gitops.ensure_worktree(self.project, path=checkout, branch="aidf/INC-PAR/B/1",
                                   base_commit=self.foundation)

        foreign = self.workspace / "worker Foreign"
        init_repository(foreign, self.env)
        (foreign / "secret-note.txt").write_text("Other checkout's data\n")
        with self.assertRaisesRegex(AidfError, "without a matching Git registration"):
            self.worktree("Foreign")
        self.assertEqual((foreign / "secret-note.txt").read_text(), "Other checkout's data\n")
        alias = self.workspace / "worker Link"
        alias.symlink_to(checkout, target_is_directory=True)
        with self.assertRaisesRegex(AidfError, "symbolic link"):
            self.worktree("Link")
        self.assertFalse(self.git("branch", "--list", "aidf/INC-PAR/Link/1"))

    def test_noop_commit_and_missing_or_wrong_candidate_objects(self):
        checkout = self.worktree("A")
        self.git("commit", "--quiet", "--allow-empty", "-m", "Explicit no-op A", cwd=checkout)
        worker_commit = self.git("rev-parse", "HEAD", cwd=checkout)
        candidate = self.prepare(self.foundation, worker_commit)
        self.assertEqual(self.git("rev-parse", f"{self.foundation}^{{tree}}"),
                         self.git("rev-parse", f"{candidate}^{{tree}}"))
        with self.assertRaisesRegex(AidfError, "already included"):
            self.prepare(self.foundation, self.foundation)
        with self.assertRaisesRegex(AidfError, "object is unavailable"):
            self.inspect(self.foundation, "0" * len(candidate))
        with self.assertRaisesRegex(AidfError, "two-parent merge"):
            self.inspect(self.foundation, worker_commit)
        self.git("switch", "--quiet", "-c", "unrelated")
        self.assertEqual(self.inspect(self.foundation, candidate), "diverged")
        with self.assertRaisesRegex(AidfError, "diverged"):
            self.advance(self.foundation, candidate)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.foundation)
