"""Check fingerprint changes independently of Git snapshot changes."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from aidf_lib.state import evidence_gate, validation_step_sha


class EvidenceGateTests(unittest.TestCase):
    def test_requires_matching_profile_definition_and_snapshot(self):
        step = {
            "name": "test",
            "run": ["runner", "first", "second"],
            "owner": "worker",
            "timeout_seconds": 30,
            "required": True,
            "report": {"format": "junit", "path": "results.xml"},
        }
        snapshot = "test-snapshot"
        evidence = {
            "profile": "default",
            "step": "test",
            "step_sha256": validation_step_sha(step),
            "snapshot": snapshot,
            "status": "passed",
        }
        holder = {"evidence": [evidence]}
        self.assertEqual(evidence_gate(holder, "default", [step], snapshot), [])
        self.assertTrue(evidence_gate(holder, "quick", [step], snapshot))
        self.assertTrue(evidence_gate(holder, "default", [step], "different-snapshot"))
        for key, changed in {
            "run": ["runner", "second", "first"],
            "owner": "orchestrator",
            "timeout_seconds": 31,
            "report": {"format": "junit", "path": "other.xml"},
        }.items():
            with self.subTest(key=key):
                self.assertTrue(evidence_gate(holder, "default", [{**step, key: changed}], snapshot))
        self.assertNotEqual(validation_step_sha(step), validation_step_sha({**step, "run": "runner first second"}))
        self.assertNotEqual(validation_step_sha(step), validation_step_sha({**step, "required": False}))

        legacy = {key: evidence[key] for key in ("step", "snapshot", "status")}
        self.assertTrue(evidence_gate({"evidence": [legacy]}, "default", [step], snapshot))
