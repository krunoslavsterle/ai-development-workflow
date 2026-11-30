"""Execution must follow the prepared plan and its required local context."""

import json

import yaml

from cli_fixture import InstalledCliTestCase, checked, commit_repository
from test_cli_next import IncrementFixture


class PreparedPlanTests(IncrementFixture, InstalledCliTestCase):
    def test_draft_previews_effective_routing_and_final_checks_without_approval(self):
        execution_id, package = self.increment(approved=False)
        config_path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(config_path.read_text())
        config["models"]["profiles"] = {"worker-strong": {"model": "fixture", "reasoning": ["high"]}}
        self.write_yaml(config_path, config)
        path = package / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text())
        manifest["integration"]["validation_profile"] = "default"
        manifest["tasks"][0].update(worker="worker-strong", reasoning="medium")
        self.write_yaml(path, manifest)
        _, preview = self.aidf("validate", execution_id, "--draft")
        self.assertTrue(any("requested medium, resolves to high" in w for w in preview["warnings"]))
        route = next(item for item in preview["assignments"] if "T01" in item["uses"]
                     and item["agent_type"] == "worker-strong")
        self.assertEqual((route["requested_reasoning"], route["reasoning_effort"]), ("medium", "high"))
        self.assertEqual([s["name"] for s in preview["final_validation"]["steps"]], ["build", "test"])
        self.aidf("validate", execution_id, expected_code=1)
        self.aidf("prepare", execution_id, expected_code=1)
        self.assertFalse((package / "execution/state.json").exists())
        manifest["tasks"][0]["specification"] = "missing.md"
        self.write_yaml(path, manifest)
        self.aidf("validate", execution_id, "--draft", expected_code=1)

    def test_fixed_profiles_resolve_before_dispatch_and_reject_planned_escalation(self):
        execution_id, package = self.increment()
        path = package / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text())
        _, preview = self.aidf("validate", execution_id, "--draft")
        workers = {entry["agent_type"]: (entry["model"], entry["reasoning_effort"])
                   for entry in preview["assignments"] if entry["agent_type"].startswith("worker-")}
        self.assertEqual(workers, {"worker-weak": ("gpt-6.2-sol", "low"),
                                   "worker-strong": ("gpt-6.2-sol", "high")})
        manifest["tasks"][0]["reasoning"] = "medium"
        manifest["tasks"][1]["reasoning"] = "high"
        self.write_yaml(path, manifest)
        _, result = self.aidf("prepare", execution_id, expected_code=1)
        self.assertEqual(len([e for e in result["errors"] if "remove the worker reasoning" in e]), 2)

    def test_standalone_worker_change_uses_target_profile_and_audits_escalation(self):
        config_path = self.project / ".ai-framework/project.yaml"
        config = yaml.safe_load(config_path.read_text())
        config["models"]["profiles"]["worker-strong"].update(plan_reasoning="medium", escalation_reasoning="high")
        self.write_yaml(config_path, config)
        execution_id, package = self.standalone()
        spec = package / "task.md"
        text = spec.read_text()
        self.assertNotIn("\nreasoning:", text)
        spec.write_text(text.replace("worker: worker-strong", "worker: worker-weak"))
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, first = self.aidf("task", execution_id, "start")
        self.assertEqual(first["spawn"]["reasoning_effort"], "low")
        self.aidf("task", execution_id, "escalate", "--worker", "worker-strong", "--reason", "Complexity")
        _, handover = self.aidf("task", execution_id, "escalate", "--worker", "worker-strong",
                                "--reasoning", "high", "--reason", "Repeated capability failure")
        self.assertEqual(handover["previous"]["reasoning"], "medium")
        self.assertEqual(handover["spawn"]["reasoning_effort"], "high")
        state = json.loads((package / "execution/state.json").read_text())
        self.assertEqual(state["history"][-1]["reason"], "Repeated capability failure")

    def revise(self, manifest_path, *, approval=True):
        manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
        manifest["source"]["plan_revision"] = "2"
        if approval:
            manifest["source"]["approval_ref"] = "Fixture approver: revision 2"
        self.write_yaml(manifest_path, manifest)

    def test_manifest_edit_cannot_bypass_dependency_until_approved_refresh(self):
        execution_id, package = self.increment()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        self.aidf("task", execution_id, "T02", "start", expected_code=1)
        manifest_path = package / "manifest.yaml"
        manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
        manifest["tasks"][1].update(depends_on=[], dependency_reasons={}, scope=["src/endpoint.py"])
        manifest["tasks"][0]["scope"] = ["app.txt"]
        self.write_yaml(manifest_path, manifest)
        _, resume = self.aidf("resume", execution_id, expected_code=1)
        self.assertIn("manifest changed since prepare", resume["issues"])
        self.aidf("next", execution_id, expected_code=1)
        self.aidf("task", execution_id, "T02", "start", expected_code=1)
        self.aidf("prepare", execution_id, "--refresh", expected_code=1)
        self.revise(manifest_path, approval=False)
        self.aidf("prepare", execution_id, "--refresh", expected_code=1)
        self.revise(manifest_path)
        self.aidf("prepare", execution_id, "--refresh")
        self.aidf("task", execution_id, "T02", "start")

    def test_specification_or_required_context_drift_refuses_execution(self):
        execution_id, package = self.increment()
        self.aidf("prepare", execution_id)
        for path in (package / "tasks/T02.md", package / "context.md"):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                try:
                    path.write_bytes(original + b"\nRevised contract.\n")
                    _, resume = self.aidf("resume", execution_id, expected_code=1)
                    self.assertTrue(any("required context or routing changed" in x for x in resume["issues"]))
                    self.aidf("package", execution_id, "start", expected_code=1)
                    self.aidf("prepare", execution_id, "--refresh", expected_code=1)
                finally:
                    path.write_bytes(original)
        self.aidf("resume", execution_id)

    def integrate_refresh_predecessor(self, execution_id, *, event="start"):
        brief = self.reserve(execution_id, "T01", event=event)
        attempt = str(brief["attempt"])
        self.bind_worker(execution_id, brief, f"refresh-worker-{attempt}")
        worker = self.worker_commit(brief, "app.txt")
        self.aidf("run-validation", execution_id, "T01", "--attempt", attempt)
        _, submitted = self.aidf("task", execution_id, "T01", "submit", "--attempt", attempt)
        self.assertEqual(submitted["worker_commit"], worker)
        _, integrated = self.aidf("task", execution_id, "T01", "integrate", "--attempt", attempt)
        return brief, integrated

    def test_refresh_keeps_unaffected_task_integrated(self):
        execution_id, package = self.increment()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, integrated = self.integrate_refresh_predecessor(execution_id)
        predecessor = self.read_state(package)["tasks"]["T01"]

        with (package / "tasks/T02.md").open("a", encoding="utf-8") as spec:
            spec.write("\nRevised T02 only.\n")
        self.revise(package / "manifest.yaml")
        self.aidf("prepare", execution_id, "--refresh")
        state = self.read_state(package)
        self.assertEqual(state["plan_revision"], "2")
        self.assertEqual(state["tasks"]["T01"]["phase"], "integrated")
        self.assertEqual(state["tasks"]["T01"]["attempt_history"], predecessor["attempt_history"])
        self.assertEqual(state["tasks"]["T01"]["evidence"], predecessor["evidence"])

        dependent = self.reserve(execution_id, "T02")
        self.assertEqual(dependent["plan_revision"], "2")
        self.assertEqual(dependent["base_commit"], integrated["commit"])

    def test_older_state_can_be_diagnosed_and_refreshed(self):
        execution_id, package = self.increment()
        self.aidf("prepare", execution_id)
        state_path = package / "execution/state.json"
        # Model an older state by removing the contract fields introduced in T03.
        state = json.loads(state_path.read_text(encoding="utf-8"))
        del state["package_contract_sha256"]
        for task in state["tasks"].values():
            del task["plan_contract_sha256"]
        state_path.write_text(json.dumps(state), encoding="utf-8")

        self.assertEqual(self.aidf("status", execution_id)[1]["status"], "prepared")
        _, resume = self.aidf("resume", execution_id, expected_code=1)
        self.assertTrue(any("prepare --refresh" in x for x in resume["issues"]))
        self.revise(package / "manifest.yaml")
        self.aidf("prepare", execution_id, "--refresh")
        self.aidf("package", execution_id, "start")

    def test_overview_revision_reopens_integrated_work(self):
        execution_id, package = self.increment()
        self.aidf("prepare", execution_id)
        self.aidf("package", execution_id, "start")
        _, original = self.integrate_refresh_predecessor(execution_id)

        with (package / "implementation-plan.md").open("a", encoding="utf-8") as overview:
            overview.write("New package requirement.")
        self.revise(package / "manifest.yaml")
        _, result = self.aidf("prepare", execution_id, "--refresh")
        self.assertEqual(result["changes"]["reopened"], ["T01"])
        predecessor = self.read_state(package)["tasks"]["T01"]
        self.assertEqual(predecessor["phase"], "fix-needed")
        self.assertEqual(predecessor["integration_commit"], original["commit"])
        _, refused = self.aidf("task", execution_id, "T02", "start", expected_code=1)
        self.assertEqual(refused["waiting_for"], ["T01"])

        brief, repaired = self.integrate_refresh_predecessor(execution_id, event="fix-start")
        self.assertEqual((brief["attempt"], brief["plan_revision"], brief["base_commit"]),
                         (2, "2", original["commit"]))
        state = self.read_state(package)
        self.assertEqual([entry["plan_revision"] for entry in state["tasks"]["T01"]["attempt_history"]], ["1", "2"])
        self.assertEqual(self.reserve(execution_id, "T02")["base_commit"], repaired["commit"])

    def test_refresh_can_reduce_unused_budget(self):
        execution_id, package = self.increment()
        self.aidf("prepare", execution_id)
        path = package / "manifest.yaml"
        manifest = yaml.safe_load(path.read_text())
        manifest["tasks"][0]["max_fix_attempts"] = 0
        self.write_yaml(path, manifest)
        self.revise(path)
        self.aidf("prepare", execution_id, "--refresh")
        self.assertEqual(self.aidf("status", execution_id)[1]["tasks"]["T01"]["fix"], "0/0")


    def test_parallel_plan_validates_and_freezes_one_canonical_state(self):
        execution_id, package = self.parallel_increment(max_parallel_agents=1)
        # Changing the working copy cannot change the approved project reference.
        (self.project / "app.txt").write_text("unapproved context change\n", encoding="utf-8")
        self.aidf("validate", execution_id)
        _, prepared = self.aidf("prepare", execution_id)
        self.assertEqual((prepared["status"], prepared["tasks"]), ("prepared", 4))
        state_path = package / "execution/state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(state["schema_version"], 2)
        self.assertEqual(state["task_order"], ["F", "A", "B", "C"])
        blob = checked(self.project, self.env, "git", "rev-parse", f"{self.base_commit}:app.txt")
        self.assertEqual(state["tasks"]["A"]["context_identities"]["project:app.txt"], f"git-blob:{blob}")
        self.assertTrue(state["integration"]["review_required"])
        self.assertEqual(list((self.project / ".agent-work").rglob("state.json")), [state_path])
        self.aidf("resume", execution_id)
        (self.project / "app.txt").write_text("original\n", encoding="utf-8")

        task = state["tasks"]["A"]
        branch = checked(self.project, self.env, "git", "branch", "--show-current")
        foundation = self.project.parent / "worker-F"
        foundation_branch = "aidf/INC-PAR/F/1"
        checked(self.project, self.env, "git", "worktree", "add", "--quiet", "-b", foundation_branch,
                str(foundation), self.base_commit)
        (foundation / "src").mkdir()
        (foundation / "src/contract.txt").write_text("Use one result per line\n", encoding="utf-8")
        foundation_worker = commit_repository(foundation, self.env, "Implement fixture F")
        checked(self.project, self.env, "git", "merge", "--no-ff", "--quiet", "-m", "Integrate fixture F",
                foundation_worker)
        foundation_commit = checked(self.project, self.env, "git", "rev-parse", "HEAD")
        foundation_tree = checked(self.project, self.env, "git", "rev-parse", "HEAD^{tree}")
        checkout = self.project.parent / "worker-A"
        worker_branch = "aidf/INC-PAR/A/1"
        checked(self.project, self.env, "git", "worktree", "add", "--quiet", "-b", worker_branch,
                str(checkout), foundation_commit)
        (checkout / "src/a.txt").write_text("A result\n", encoding="utf-8")
        worker_commit = commit_repository(checkout, self.env, "Implement fixture A")
        tree = checked(checkout, self.env, "git", "rev-parse", "HEAD^{tree}")
        candidate = checked(self.project, self.env, "git", "commit-tree", tree,
                            "-p", foundation_commit, "-p", worker_commit, "-m", "Integrate fixture A")
        evidence_ref = "execution/logs/A/1/build.log"
        result_ref = "execution/results/A/1.md"
        foundation_result = "execution/results/F/1.md"
        for ref in (evidence_ref, result_ref, foundation_result):
            artifact = package / ref
            artifact.parent.mkdir(parents=True, exist_ok=True)
            artifact.write_text("Fixture evidence\n", encoding="utf-8")
        task.update(phase="implemented", current_attempt=1, attempt_history=[{
            "execution_id": execution_id, "plan_revision": "1", "task_id": "A", "attempt_id": 1,
            "phase": "implemented", "base_commit": foundation_commit, "branch": worker_branch,
            "worktree": str(checkout), "session_id": "fixture-worker-A", "worker_commit": worker_commit,
            "result_ref": result_ref, "evidence_refs": [evidence_ref],
        }])
        state["tasks"]["F"].update(
            phase="integrated", integration_commit=foundation_commit, integration_tree=foundation_tree,
            current_attempt=1, attempt_history=[{
                "execution_id": execution_id, "plan_revision": "1", "task_id": "F", "attempt_id": 1,
                "phase": "integrated", "base_commit": self.base_commit, "branch": foundation_branch,
                "worktree": str(foundation), "session_id": "fixture-worker-F", "worker_commit": foundation_worker,
                "result_ref": foundation_result, "evidence_refs": [],
            }],
        )
        state.update(status="running")
        state["integration"].update(branch=branch, commit=foundation_commit, tree=foundation_tree, intent={
            "task_id": "A", "plan_revision": "1", "attempt_id": 1, "branch": branch, "before": foundation_commit,
            "worker_commit": worker_commit, "candidate_commit": candidate, "candidate_tree": tree, "status": "pending",
        })
        # Validate the linked example through the installed public CLI.
        state_path.write_text(json.dumps(state), encoding="utf-8")
        self.aidf("validate", execution_id)

    def test_invalid_parallel_plan_does_not_create_execution_state(self):
        execution_id, package = self.parallel_increment()
        path = package / "manifest.yaml"
        original = path.read_text(encoding="utf-8")
        config_path = self.project / ".ai-framework/project.yaml"
        config_original = config_path.read_text(encoding="utf-8")
        variants = (
            ("scope collision", "scope overlap between independent tasks B and C"),
            ("prefix collision", "scope overlap between independent tasks B and C"),
            ("unsafe scope", "safe repository paths"),
            ("empty scope", "nonempty scope"),
            ("missing reference", "missing file 'project:unapproved.txt' at repository.base_commit"),
            ("invalid profile", "unknown validation profile 'missing'"),
            ("cycle", "dependency cycle A -> C -> A"),
            ("boolean cap", "max_parallel_agents: must be a positive integer"),
            ("v1 manifest", "reopen it with its compatible v1 framework pin"),
        )
        (self.project / "unapproved.txt").write_text("The approved commit omits this file.\n", encoding="utf-8")
        for variant, reason in variants:
            with self.subTest(variant=variant):
                manifest = yaml.safe_load(original)
                by_id = {task["id"]: task for task in manifest["tasks"]}
                config = yaml.safe_load(config_original)
                if variant == "scope collision":
                    by_id["C"]["scope"] = by_id["B"]["scope"]
                elif variant == "prefix collision":
                    by_id["B"]["scope"], by_id["C"]["scope"] = ["src/future/"], ["src/future/new.txt"]
                elif variant == "unsafe scope":
                    by_id["C"]["scope"] = ["src/../outside.txt"]
                elif variant == "empty scope":
                    by_id["C"]["scope"] = []
                elif variant == "missing reference":
                    by_id["C"]["required_context"] = ["project:unapproved.txt"]
                elif variant == "invalid profile":
                    by_id["C"]["validation_profile"] = "missing"
                elif variant == "cycle":
                    by_id["A"].update(depends_on=["C"], dependency_reasons={"C": "Wait for C"})
                elif variant == "boolean cap":
                    config["execution"]["max_parallel_agents"] = True
                elif variant == "v1 manifest":
                    manifest.update(schema_version=1, framework_version="1.3.0")
                self.write_yaml(path, manifest)
                self.write_yaml(config_path, config)
                for action in ("validate", "prepare"):
                    _, payload = self.aidf(action, execution_id, expected_code=1)
                    self.assertTrue(any(reason in error for error in payload["errors"]), payload)
                self.assertFalse((package / "execution/state.json").exists())

        # Prefix matching respects a complete path component, even for future files.
        manifest = yaml.safe_load(original)
        manifest["tasks"][2]["scope"] = ["src/a/"]
        manifest["tasks"][3]["scope"] = ["src/abc.py"]
        self.write_yaml(config_path, yaml.safe_load(config_original))
        self.write_yaml(path, manifest)
        self.aidf("validate", execution_id)
