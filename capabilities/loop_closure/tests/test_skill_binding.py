"""S1-03: a global install is not this profile's skill. S1-01: a reset cannot reuse the old profile id.

A profile_session claim is checked against the file bytes. A matching hash
is not a session. Exit 0 does not open a session and does not write a stage.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("skill_binding", ROOT / "skill_binding.py")
binding = importlib.util.module_from_spec(spec)
spec.loader.exec_module(binding)

SHA = "ab" * 32


def record(**over):
    document = {
        "schema_version": "skill-binding/v2",
        "bot_id": "bot.worker",
        "profile_id": "profile-new",
        "previous_profile_id": "profile-old",
        "reset": True,
        "skill_load_name": "apo-trust-curve",
        "skill_path": "profiles/profile-new/skills/apo-trust-curve",
        "skill_file_sha256": SHA,
        "discovery": "profile_session",
    }
    document.update(over)
    return json.dumps(document).encode()


def parsed(raw, root=None):
    code, body = binding.assess_skill_binding(raw, root=root)
    return code, json.loads(body)


class SkillBindingTest(unittest.TestCase):
    def test_global_install_is_not_this_profile(self):
        code, loaded = parsed(record(discovery="global_install", reset=False, previous_profile_id=None))
        self.assertEqual(code, 1)
        self.assertIn({"finding": "not_this_profile", "detail": "global_install"}, loaded["findings"])
        self.assertEqual(loaded["skill_view"], "NOT_TESTED")
        self.assertIsNone(loaded["observed_file_sha256"])
        self.assertNotIn("evidence_stage", loaded)
        self.assertNotIn("effective_stage", loaded)

    def test_file_exists_is_not_this_profile(self):
        code, loaded = parsed(record(discovery="file_exists", reset=False, previous_profile_id=None))
        self.assertEqual(code, 1)
        self.assertIn({"finding": "not_this_profile", "detail": "file_exists"}, loaded["findings"])
        self.assertEqual(loaded["skill_view"], "NOT_TESTED")

    def test_reset_cannot_reuse_the_same_profile_id(self):
        code, loaded = parsed(record(profile_id="profile-old", previous_profile_id="profile-old"))
        self.assertEqual(code, 1)
        self.assertIn({"finding": "reused_profile", "detail": "profile-old"}, loaded["findings"])
        self.assertIn({"finding": "skill_file_absent", "detail": "skill_path"}, loaded["findings"])
        self.assertEqual(loaded["skill_view"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", loaded)

    def test_a_v1_record_is_not_accepted(self):
        raw = record()
        document = json.loads(raw)
        document["schema_version"] = "skill-binding/v1"
        code, loaded = parsed(json.dumps(document).encode())
        self.assertEqual(code, 5)
        self.assertEqual(loaded["result"], "INPUT_ERROR")
        self.assertEqual(loaded["skill_view"], "NOT_TESTED")

    def test_profile_session_record_does_not_prove_a_load(self):
        code, loaded = parsed(record())
        self.assertEqual(code, 1)
        self.assertEqual(loaded["result"], "REGRESSION")
        self.assertIn({"finding": "skill_file_absent", "detail": "skill_path"}, loaded["findings"])
        self.assertEqual(loaded["skill_view"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", loaded)
        self.assertNotIn("effective_stage", loaded)

    def test_a_matching_file_is_not_a_session(self):
        payload = b"skill bytes\n"
        digest = hashlib.sha256(payload).hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "skills" / "apo-trust-curve"
            path.parent.mkdir()
            path.write_bytes(payload)
            code, loaded = parsed(record(
                skill_path="skills/apo-trust-curve",
                skill_file_sha256=digest,
            ), root=directory)
        self.assertEqual(code, 1)
        self.assertIn({
            "finding": "session_not_observed",
            "detail": "file hash matches; skill_view was not read",
        }, loaded["findings"])
        self.assertEqual(loaded["observed_file_sha256"], digest)
        self.assertEqual(loaded["skill_view"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", loaded)
        self.assertNotIn("effective_stage", loaded)

    def test_a_different_file_is_a_mismatch(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "skills" / "apo-trust-curve"
            path.parent.mkdir()
            path.write_bytes(b"other bytes\n")
            code, loaded = parsed(record(skill_path="skills/apo-trust-curve"), root=directory)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "skill_sha_mismatch", "detail": "skill_file_sha256"}, loaded["findings"])
        self.assertNotEqual(loaded["observed_file_sha256"], SHA)
        self.assertEqual(loaded["skill_view"], "NOT_TESTED")

    def test_a_shell_fragment_in_the_path_is_not_executed(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "marker"
            code, loaded = parsed(record(skill_path=f"$(touch {marker})"), root=directory)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "skill_file_absent", "detail": "skill_path"}, loaded["findings"])
        self.assertFalse(marker.exists())
        self.assertEqual(loaded["skill_view"], "NOT_TESTED")
