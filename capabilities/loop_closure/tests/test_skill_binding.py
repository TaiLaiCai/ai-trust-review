"""S1-03: a global install is not this profile's skill. S1-01: a reset cannot reuse the old profile id.

Exit 0 does not open a session and does not write a stage.
"""
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("skill_binding", ROOT / "skill_binding.py")
binding = importlib.util.module_from_spec(spec)
spec.loader.exec_module(binding)

SHA = "ab" * 32


def record(**over):
    document = {
        "schema_version": "skill-binding/v1",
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


def parsed(raw):
    code, body = binding.assess_skill_binding(raw)
    return code, json.loads(body)


class SkillBindingTest(unittest.TestCase):
    def test_global_install_is_not_this_profile(self):
        code, loaded = parsed(record(discovery="global_install", reset=False, previous_profile_id=None))
        self.assertEqual(code, 1)
        self.assertIn({"finding": "not_this_profile", "detail": "global_install"}, loaded["findings"])
        self.assertEqual(loaded["skill_view"], "NOT_TESTED")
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
        self.assertEqual(loaded["skill_view"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", loaded)

    def test_profile_session_record_does_not_prove_a_load(self):
        code, loaded = parsed(record())
        self.assertEqual(code, 0)
        self.assertEqual(loaded["result"], "NO_REGRESSION")
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["skill_view"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", loaded)
        self.assertNotIn("effective_stage", loaded)


if __name__ == "__main__":
    unittest.main()
