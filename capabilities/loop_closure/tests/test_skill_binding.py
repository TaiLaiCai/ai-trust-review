"""S1-03: a global install is not this profile's skill. S1-01: a reset cannot reuse the old profile id.

A profile_session claim is checked against the file bytes. A matching hash
is not a session. Exit 0 does not open a session and does not write a stage.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skill_binding.py"
spec = importlib.util.spec_from_file_location("skill_binding", SCRIPT)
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

    def test_reset_compares_normalized_profile_ids(self):
        variants = (
            "profile-old ",
            " profile-old",
            "Profile-old",
            "profile-old\u200b",
            "ｐｒｏｆｉｌｅ－ｏｌｄ",
        )
        for profile_id in variants:
            code, loaded = parsed(record(profile_id=profile_id, previous_profile_id="profile-old"))
            self.assertEqual(code, 1, profile_id)
            self.assertIn(
                {"finding": "reused_profile", "detail": profile_id},
                loaded["findings"],
                profile_id,
            )
            self.assertEqual(loaded["skill_view"], "NOT_TESTED")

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

    def test_a_symlink_is_not_followed(self):
        payload = b"skill bytes\n"
        digest = hashlib.sha256(payload).hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            real = root / "real"
            real.mkdir()
            target = real / "apo-trust-curve"
            target.write_bytes(payload)
            os.symlink(target, root / "leaf")
            code, loaded = parsed(record(
                skill_path="leaf",
                skill_file_sha256=digest,
            ), root=root)
            self.assertEqual(code, 1)
            self.assertIn({"finding": "skill_file_not_regular", "detail": "skill_path"}, loaded["findings"])
            os.symlink(real, root / "linked")
            code, loaded = parsed(record(
                skill_path="linked/apo-trust-curve",
                skill_file_sha256=digest,
            ), root=root)
            self.assertEqual(code, 1)
            self.assertIn({"finding": "skill_file_not_regular", "detail": "skill_path"}, loaded["findings"])
            self.assertIsNone(loaded["observed_file_sha256"])
            self.assertEqual(loaded["skill_view"], "NOT_TESTED")

    def test_an_oversize_skill_file_is_not_regular(self):
        payload = b"x" * (1024 * 1024 + 1)
        digest = hashlib.sha256(payload).hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "skills" / "big"
            path.parent.mkdir()
            path.write_bytes(payload)
            code, loaded = parsed(record(
                skill_path="skills/big",
                skill_file_sha256=digest,
            ), root=directory)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "skill_file_not_regular", "detail": "skill_path"}, loaded["findings"])
        self.assertIsNone(loaded["observed_file_sha256"])
        self.assertEqual(loaded["skill_view"], "NOT_TESTED")

    def test_a_nul_in_the_skill_path_is_an_input_error(self):
        code, loaded = parsed(record(skill_path="\u0000bad"))
        self.assertEqual(code, 5)
        self.assertEqual(loaded["result"], "INPUT_ERROR")
        self.assertEqual(loaded["skill_view"], "NOT_TESTED")

    def test_a_non_string_discovery_is_an_input_error(self):
        code, loaded = parsed(record(discovery=["profile_session"]))
        self.assertEqual(code, 5)
        self.assertEqual(loaded["result"], "INPUT_ERROR")
        self.assertEqual(loaded["skill_view"], "NOT_TESTED")

    def test_cli_exit_codes_match_the_finding(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        record_path = root / "record.json"
        record_path.write_bytes(record(discovery="global_install", reset=False, previous_profile_id=None))
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--record", str(record_path), "--root", str(root)],
            capture_output=True, timeout=20)
        self.assertEqual(done.returncode, 1)
        report = json.loads(done.stdout)
        self.assertEqual(report["skill_view"], "NOT_TESTED")
        self.assertIn({"finding": "not_this_profile", "detail": "global_install"}, report["findings"])
        bad = root / "bad.json"
        bad.write_bytes(record(discovery=["profile_session"]))
        broken = subprocess.run(
            [sys.executable, str(SCRIPT), "--record", str(bad), "--root", str(root)],
            capture_output=True, timeout=20)
        self.assertEqual(broken.returncode, 5)
        self.assertEqual(json.loads(broken.stdout)["result"], "INPUT_ERROR")
        self.assertEqual(broken.stderr, b"")
        nul = root / "nul.json"
        nul.write_bytes(record(skill_path="\u0000bad"))
        nulled = subprocess.run(
            [sys.executable, str(SCRIPT), "--record", str(nul), "--root", str(root)],
            capture_output=True, timeout=20)
        self.assertEqual(nulled.returncode, 5)
        self.assertEqual(json.loads(nulled.stdout)["result"], "INPUT_ERROR")
        self.assertEqual(nulled.stderr, b"")
        missing = subprocess.run(
            [sys.executable, str(SCRIPT), "--record", str(root / "missing.json"), "--root", str(root)],
            capture_output=True, timeout=20)
        self.assertEqual(missing.returncode, 5)
        self.assertEqual(json.loads(missing.stdout)["result"], "INPUT_ERROR")
        payload = b"skill bytes\n"
        skill = root / "skills" / "apo-trust-curve"
        skill.parent.mkdir()
        skill.write_bytes(payload)
        matched = root / "matched.json"
        matched.write_bytes(record(
            skill_path="skills/apo-trust-curve",
            skill_file_sha256=hashlib.sha256(payload).hexdigest(),
        ))
        hit = subprocess.run(
            [sys.executable, str(SCRIPT), "--record", str(matched), "--root", str(root)],
            capture_output=True, timeout=20)
        self.assertEqual(hit.returncode, 1)
        self.assertIn(
            {"finding": "session_not_observed", "detail": "file hash matches; skill_view was not read"},
            json.loads(hit.stdout)["findings"],
        )
        real_root = root / "real-root"
        real_root.mkdir()
        linked_root = root / "linked-root"
        os.symlink(real_root, linked_root)
        rooted = subprocess.run(
            [sys.executable, str(SCRIPT), "--record", str(matched), "--root", str(linked_root)],
            capture_output=True, timeout=20)
        self.assertEqual(rooted.returncode, 5)
        self.assertEqual(json.loads(rooted.stdout)["result"], "INPUT_ERROR")
        self.assertEqual(rooted.stderr, b"")
        nested = root / "deep.json"
        nested.write_bytes(b"[" * 100000 + b"]" * 100000)
        deep = subprocess.run(
            [sys.executable, str(SCRIPT), "--record", str(nested), "--root", str(root)],
            capture_output=True, timeout=20)
        self.assertEqual(deep.returncode, 5)
        self.assertEqual(json.loads(deep.stdout)["result"], "INPUT_ERROR")
        self.assertEqual(deep.stderr, b"")


if __name__ == "__main__":
    unittest.main()
