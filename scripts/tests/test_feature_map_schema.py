"""Capability maps share the independent_verification triple, discovered by glob.

Schema alignment is not a re-run receipt. NOT_TESTED/null/null must not
become REPRODUCED because the object was added, and a genuinely verified
status must not be forced back to NOT_TESTED.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import check_repository


class FeatureMapSchemaTest(unittest.TestCase):
    def test_all_capability_maps_pass_the_check(self):
        check_repository.check_capability_feature_maps()

    def test_repository_contract_checks_the_maps(self):
        check_repository.main()

    def test_control_gate_map_rejects_pass_and_this_tree_stays_not_tested(self):
        check_repository.check_control_gate_feature_map()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "control" / "gate"
            target.mkdir(parents=True)
            (target / "feature-map.json").write_text(
                json.dumps(
                    {
                        "independent_verification": {
                            "status": "pass",
                            "verifier": "someone",
                            "head_sha": "abc123",
                        }
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(AssertionError) as caught:
                check_repository.check_control_gate_feature_map(root)
            self.assertIn("NOT_TESTED must not be rewritten as PASS", str(caught.exception))

    def test_contract_entry_checks_the_control_gate_map(self):
        original = check_repository.check_control_gate_feature_map

        def sentinel(root=check_repository.ROOT):
            raise AssertionError("control-gate-map-sentinel")

        check_repository.check_control_gate_feature_map = sentinel
        try:
            with self.assertRaises(AssertionError) as caught:
                check_repository.main()
            self.assertIn("control-gate-map-sentinel", str(caught.exception))
        finally:
            check_repository.check_control_gate_feature_map = original

    def test_readme_must_keep_the_approved_verification_layer(self):
        with self.assertRaises(AssertionError) as caught:
            check_repository.require_approved_verification_layer("no section here")
        self.assertIn("missing approved verification-layer section", str(caught.exception))
        check_repository.require_approved_verification_layer(
            (check_repository.ROOT / "README.md").read_text()
        )
        with self.assertRaises(AssertionError) as caught:
            check_repository.require_verification_layer_reference("no reference here")
        self.assertIn("must reference the approved verification-layer section", str(caught.exception))
        check_repository.require_verification_layer_reference(
            (check_repository.ROOT / "README.en.md").read_text()
        )

    def test_new_capability_map_is_checked_without_hardcoded_list(self):
        # A sixth legal map (three keys, NOT_TESTED/null/null) must pass.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            caps = root / "capabilities"
            for rel in check_repository.glob_capability_maps(check_repository.ROOT):
                data = json.loads((check_repository.ROOT / rel).read_text())
                target = root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(data))
            extra = caps / "new_capability"
            extra.mkdir(parents=True, exist_ok=True)
            (extra / "feature-map.json").write_text(
                json.dumps(
                    {
                        "independent_verification": {
                            "status": "NOT_TESTED",
                            "verifier": None,
                            "head_sha": None,
                        }
                    }
                )
            )
            check_repository.check_capability_feature_maps(root=root)

    def test_reproduced_with_null_verifier_is_rejected(self):
        with self.assertRaises(AssertionError):
            check_repository.require_valid_independent_verification(
                {"status": "REPRODUCED", "verifier": None, "head_sha": "abc"},
                "probe",
            )

    def test_not_tested_with_verifier_is_rejected(self):
        with self.assertRaises(AssertionError):
            check_repository.require_valid_independent_verification(
                {"status": "NOT_TESTED", "verifier": "someone", "head_sha": None},
                "probe",
            )

    def test_pass_status_is_rejected_even_with_a_verifier(self):
        with self.assertRaises(AssertionError) as caught:
            check_repository.require_valid_independent_verification(
                {"status": "PASS", "verifier": "someone", "head_sha": "abc123"},
                "probe",
            )
        self.assertIn("NOT_TESTED must not be rewritten as PASS", str(caught.exception))
        for disguised in ("pass", "Pass", " PASS "):
            with self.assertRaises(AssertionError):
                check_repository.require_valid_independent_verification(
                    {"status": disguised, "verifier": "someone", "head_sha": "abc123"},
                    "probe",
                )

    def test_reproduced_with_verifier_and_head_passes(self):
        check_repository.require_valid_independent_verification(
            {"status": "REPRODUCED", "verifier": "someone", "head_sha": "abc123"},
            "probe",
        )

    def test_extra_or_reordered_keys_are_rejected(self):
        base = {"status": "NOT_TESTED", "verifier": None, "head_sha": None}
        with self.assertRaises(AssertionError):
            check_repository.require_valid_independent_verification(
                {**base, "receipt": "fabricated"},
                "probe",
            )
        with self.assertRaises(AssertionError):
            check_repository.require_valid_independent_verification(
                {"verifier": None, "status": "NOT_TESTED", "head_sha": None},
                "probe",
            )

    def test_message_identity_enforcement_cannot_become_enforced(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in check_repository.glob_capability_maps():
                data = json.loads((check_repository.ROOT / rel).read_text())
                target = root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                if rel.endswith("message_identity/feature-map.json"):
                    data["enforcement"] = "enforced"
                target.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(AssertionError) as caught:
                check_repository.check_capability_feature_maps(root)
            self.assertIn("enforcement must stay text_only", str(caught.exception))

    def test_handoff_conventions_deployment_cannot_be_rewritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in check_repository.glob_capability_maps():
                data = json.loads((check_repository.ROOT / rel).read_text())
                target = root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                if rel.endswith("handoff_conventions/feature-map.json"):
                    data["deployment"] = "DEPLOYED"
                target.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(AssertionError) as caught:
                check_repository.check_capability_feature_maps(root)
            self.assertIn("deployment must stay NOT_DEPLOYED", str(caught.exception))

    def test_isolation_probe_acceptance_cannot_be_rewritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in check_repository.glob_capability_maps():
                data = json.loads((check_repository.ROOT / rel).read_text())
                target = root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                if rel.endswith("isolation_probe/feature-map.json"):
                    data["independent_acceptance"] = "pass"
                target.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(AssertionError) as caught:
                check_repository.check_capability_feature_maps(root)
            self.assertIn(
                "independent_acceptance must stay NOT_TESTED",
                str(caught.exception),
            )

    def test_review_readonly_keeps_its_other_review_fields(self):
        review = json.loads(
            (
                check_repository.ROOT / "capabilities/review_readonly/feature-map.json"
            ).read_text()
        )
        self.assertEqual(review["runtime_bot_integration"], "NOT_TESTED")
        self.assertEqual(review["independent_acceptance"], "NOT_TESTED")
        self.assertEqual(review["scope"], check_repository.REVIEW_READONLY_SCOPE)
        self.assertEqual(
            review["independent_verification"],
            {"status": "NOT_TESTED", "verifier": None, "head_sha": None},
        )


if __name__ == "__main__":
    unittest.main()
