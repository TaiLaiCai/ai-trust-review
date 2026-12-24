import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "final_report.py"
spec = importlib.util.spec_from_file_location("final_report", SCRIPT)
final_report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(final_report)

GATES = [f"S1-0{i}" for i in range(1, 9)]


def document(**over):
    report = {
        "schema_version": "final-report/v1",
        "evidence_stage": None,
        "effective_stage": None,
        "conservative_work_mode": 1,
        "enforcement": "text_only",
        "decision": "NOT_TESTED",
        "decision_layer": "业务合格",
        "layers": {"config": "NOT_TESTED", "files": "NOT_TESTED", "skill": "NOT_TESTED", "business": "NOT_TESTED"},
        "counts_streak": False,
        "upgrade_claimed": False,
        "apply_readback_ref": None,
        "gates_missing": list(GATES),
    }
    report.update(over)
    return report


class FinalReportTests(unittest.TestCase):
    def test_separate_fields_do_not_grant_a_stage(self):
        code, report = final_report.assess(json.dumps(document()).encode())
        self.assertEqual(code, 0)
        self.assertEqual(report["findings"], [])
        self.assertFalse(report["stage_granted"])
        self.assertFalse(report["effective_stage_written"])
        self.assertFalse(report["streak_counted"])
        self.assertEqual(report["s1_judgment"], "NOT_TESTED")
        self.assertEqual(report["s2_judgment"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", report)
        self.assertNotIn("effective_stage", report)

    def test_work_mode_does_not_fill_evidence_stage(self):
        claimed = document(evidence_stage=1, decision="PASS", decision_layer="阶段资格")
        code, report = final_report.assess(json.dumps(claimed).encode())
        self.assertEqual(code, 1)
        self.assertIn("work_mode_is_not_stage", report["findings"])
        self.assertIn("stage_ahead_of_evidence", report["findings"])
        self.assertIn("stage_not_verified_here", report["findings"])
        self.assertFalse(report["stage_granted"])

    def test_a_config_pass_cannot_count(self):
        claimed = document(
            decision="PASS",
            decision_layer="配置",
            layers={"config": "PASS", "files": "PASS", "skill": "PASS", "business": "NOT_TESTED"},
            counts_streak=True,
        )
        code, report = final_report.assess(json.dumps(claimed).encode())
        self.assertEqual(code, 1)
        self.assertIn("non_business_layer_cannot_count", report["findings"])
        self.assertFalse(report["streak_counted"])

    def test_a_business_boolean_is_not_a_qualified_event(self):
        claimed = document(
            decision="PASS",
            layers={"config": "PASS", "files": "PASS", "skill": "PASS", "business": "PASS"},
            counts_streak=True,
            gates_missing=[],
        )
        code, report = final_report.assess(json.dumps(claimed).encode())
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"], ["pass_not_observed", "report_boolean_is_not_a_qualified_event"])
        self.assertFalse(report["streak_counted"])
        self.assertEqual(report["s2_judgment"], "NOT_TESTED")

    def test_upgrade_and_na_are_not_verdicts(self):
        claimed = document(decision="已升级", upgrade_claimed=True, layers={
            "config": "NA", "files": "PASS", "skill": "PASS", "business": "NOT_TESTED",
        })
        code, report = final_report.assess(json.dumps(claimed).encode())
        self.assertEqual(code, 1)
        self.assertIn("not_a_final_verdict", report["findings"])
        self.assertIn("upgrade_without_readback", report["findings"])
        self.assertFalse(report["effective_stage_written"])

    def test_stage_three_is_above_the_ceiling(self):
        claimed = document(evidence_stage=3, gates_missing=[], conservative_work_mode=1)
        code, report = final_report.assess(json.dumps(claimed).encode())
        self.assertEqual(code, 1)
        self.assertIn("above_ceiling", report["findings"])

    def test_report_text_is_not_executed(self):
        marker = Path(tempfile.mkdtemp()) / "ran"
        claimed = document(gates_missing=[f"touch {marker}"])
        code, _ = final_report.assess(json.dumps(claimed).encode())
        self.assertEqual(code, 0)
        self.assertFalse(marker.exists())

    def test_a_pass_word_is_not_an_observation(self):
        code, report = final_report.assess(json.dumps(document(decision="PASS", gates_missing=[])).encode())
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"], ["pass_not_observed"])
        self.assertFalse(report["stage_granted"])
        self.assertEqual(report["s1_judgment"], "NOT_TESTED")
        self.assertEqual(report["s2_judgment"], "NOT_TESTED")
        code, report = final_report.assess(json.dumps(document(
            layers={"config": "PASS", "files": "NOT_TESTED", "skill": "NOT_TESTED", "business": "NOT_TESTED"},
        )).encode())
        self.assertEqual(code, 1)
        self.assertIn("pass_not_observed", report["findings"])
        for verdict in ("FAIL", "BLOCKED", "CONFLICT", "NOT_TESTED"):
            code, report = final_report.assess(json.dumps(document(decision=verdict)).encode())
            self.assertEqual(code, 0, verdict)
            self.assertEqual(report["findings"], [])
            self.assertEqual(report["s1_judgment"], "NOT_TESTED")

    def test_symlink_is_not_followed(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        outside = root / "outside.json"
        outside.write_text(json.dumps(document()), encoding="utf-8")
        link = root / "link.json"
        os.symlink(outside, link)
        with self.assertRaises(final_report.InputError):
            final_report.assess(final_report.read_regular(link))
        real = root / "real"
        real.mkdir()
        (real / "report.json").write_text(json.dumps(document()), encoding="utf-8")
        linked = root / "linked"
        os.symlink(real, linked)
        with self.assertRaises(final_report.InputError):
            final_report.read_regular(linked / "report.json")
        nested_dir = real / "sub"
        nested_dir.mkdir()
        (nested_dir / "report.json").write_text(json.dumps(document()), encoding="utf-8")
        with self.assertRaises(final_report.InputError):
            final_report.read_regular(linked / "sub" / "report.json")
        self.assertEqual(final_report.assess(final_report.read_regular(real / "report.json"))[0], 0)

    def test_cli_exit_codes_match_the_finding(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        clear = root / "clear.json"
        clear.write_text(json.dumps(document()), encoding="utf-8")
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--report", str(clear)],
            capture_output=True, timeout=20)
        self.assertEqual(done.returncode, 0)
        report = json.loads(done.stdout)
        self.assertEqual(report["findings"], [])
        self.assertFalse(report["stage_granted"])
        self.assertEqual(report["s1_judgment"], "NOT_TESTED")
        self.assertEqual(report["s2_judgment"], "NOT_TESTED")
        claimed = root / "pass.json"
        claimed.write_text(json.dumps(document(decision="PASS", gates_missing=[])), encoding="utf-8")
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--report", str(claimed)],
            capture_output=True, timeout=20)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(json.loads(done.stdout)["findings"], ["pass_not_observed"])
        missing = subprocess.run(
            [sys.executable, str(SCRIPT), "--report", str(root / "missing.json")],
            capture_output=True, timeout=20)
        self.assertEqual(missing.returncode, 5)
        self.assertEqual(json.loads(missing.stdout)["result"], "INPUT_ERROR")
        bad = root / "bad.json"
        bad.write_text("{", encoding="utf-8")
        broken = subprocess.run(
            [sys.executable, str(SCRIPT), "--report", str(bad)],
            capture_output=True, timeout=20)
        self.assertEqual(broken.returncode, 5)
        self.assertEqual(json.loads(broken.stdout)["result"], "INPUT_ERROR")
        nested = root / "nested.json"
        nested.write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
        deep = subprocess.run(
            [sys.executable, str(SCRIPT), "--report", str(nested)],
            capture_output=True, timeout=20)
        self.assertEqual(deep.returncode, 5)
        self.assertEqual(json.loads(deep.stdout)["result"], "INPUT_ERROR")
        self.assertEqual(deep.stderr, b"")
        real = root / "real"
        real.mkdir()
        (real / "report.json").write_text(json.dumps(document()), encoding="utf-8")
        nested_dir = real / "sub"
        nested_dir.mkdir()
        (nested_dir / "report.json").write_text(json.dumps(document()), encoding="utf-8")
        linked = root / "linked"
        os.symlink(real, linked)
        redirected = subprocess.run(
            [sys.executable, str(SCRIPT), "--report", str(linked / "report.json")],
            capture_output=True, timeout=20)
        self.assertEqual(redirected.returncode, 5)
        self.assertEqual(json.loads(redirected.stdout)["result"], "INPUT_ERROR")
        deeper = subprocess.run(
            [sys.executable, str(SCRIPT), "--report", str(linked / "sub" / "report.json")],
            capture_output=True, timeout=20)
        self.assertEqual(deeper.returncode, 5)
        self.assertEqual(json.loads(deeper.stdout)["result"], "INPUT_ERROR")


if __name__ == "__main__":
    unittest.main()
