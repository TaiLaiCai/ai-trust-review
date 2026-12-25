"""The seven-day CI window is counted from the log, in Asia/Shanghai.

A full streak does not grant M2. Red runs stay listed. The payload is not executed.
"""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ci_window", ROOT / "ci_window.py")
window = importlib.util.module_from_spec(spec)
spec.loader.exec_module(window)

SHA = "ab" * 20


def run(day, hour, conclusion, ident, sha=SHA, event=None, branch=None, pull=None):
    row = {
        "id": ident, "sha": sha, "conclusion": conclusion,
        "created_at": f"2026-12-{day:02d}T{hour:02d}:00:00Z",
    }
    if event is not None:
        row["event"] = event
        row["head_branch"] = branch
    if pull is not None:
        row["pull_number"] = pull
    return row


def document(runs, tests=None):
    payload = {"schema_version": "ci-window/v1", "zone": "Asia/Shanghai", "runs": runs}
    if tests is not None:
        payload["tests"] = tests
    return json.dumps(payload).encode()


class WindowRules(unittest.TestCase):
    def test_seven_shanghai_days_do_not_grant_m2(self):
        # 16:00Z is the next calendar day in Asia/Shanghai, so these seven
        # instants are 4 December through 10 December there.
        runs = [run(day, 16, "success", f"d{day}") for day in range(3, 10)]
        code, report = window.assess(document(runs))
        self.assertEqual(code, 1)
        self.assertEqual(report["healthy_streak_days"], 7)
        self.assertFalse(report["window_met"])
        self.assertEqual(report["runs_observed"], "NOT_TESTED")
        self.assertIn("runs_not_observed", report["findings"])
        self.assertFalse(report["m2_granted"])
        self.assertFalse(report["stage_granted"])
        self.assertEqual(report["s2_judgment"], "NOT_TESTED")
        self.assertEqual(report["red_run_ids"], [])
        self.assertEqual(report["flaky_observed"], "NOT_TESTED")
        self.assertEqual(report["denominator"], "unclassified")
        self.assertEqual(report["gate_window_met"], "NOT_TESTED")
        self.assertEqual(report["business_pass_count"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", report)
        self.assertNotIn("effective_stage", report)

    def test_shanghai_midnight_splits_one_utc_day(self):
        # 15:00Z and 16:00Z are the same UTC date and two Asia/Shanghai dates.
        runs = [run(4, 15, "success", "before"), run(4, 16, "success", "after")]
        code, report = window.assess(document(runs))
        self.assertEqual(code, 1)
        self.assertEqual(report["healthy_streak_days"], 2)
        self.assertFalse(report["m2_granted"])

    def test_a_red_day_ends_the_streak_and_stays_listed(self):
        runs = [run(day, 1, "success", f"s{day}") for day in range(1, 8)]
        runs.append(run(4, 2, "failure", "red"))
        runs.append(run(4, 3, "success", "rerun"))
        code, report = window.assess(document(runs))
        self.assertEqual(code, 1)
        self.assertIn("window_short", report["findings"])
        self.assertIn("red", report["red_run_ids"])
        self.assertLess(report["healthy_streak_days"], 7)
        self.assertFalse(report["m2_granted"])

    def test_a_missing_day_and_an_unfinished_run_are_not_healthy(self):
        runs = [run(day, 1, "success", f"s{day}") for day in (1, 2, 3, 5, 6, 7)]
        code, report = window.assess(document(runs))
        self.assertEqual(report["healthy_streak_days"], 3)
        self.assertEqual(code, 1)
        runs = [run(1, 1, "success", "ok"), run(1, 2, None, "open")]
        code, report = window.assess(document(runs))
        self.assertEqual(report["healthy_streak_days"], 0)
        self.assertEqual(report["red_run_ids"], ["open"])

    def test_two_flips_in_fourteen_days_and_a_green_rerun_stay_red(self):
        tests = [
            {"name": "gate", "sha": SHA, "created_at": "2026-12-01T00:00:00Z", "conclusion": "pass"},
            {"name": "gate", "sha": SHA, "created_at": "2026-12-02T00:00:00Z", "conclusion": "fail"},
            {"name": "gate", "sha": SHA, "created_at": "2026-12-03T00:00:00Z", "conclusion": "pass"},
        ]
        runs = [run(day, 16, "success", f"d{day}") for day in range(3, 10)]
        code, report = window.assess(document(runs, tests))
        self.assertEqual(code, 1)
        self.assertEqual(report["flaky_tests"], ["gate"])
        self.assertEqual(report["flaky_observed"], "checked")
        self.assertEqual(report["reruns_kept_red"], [{"name": "gate", "sha": SHA}])
        self.assertIn("flaky", report["findings"])
        self.assertIn("rerun_does_not_erase", report["findings"])
        self.assertFalse(report["m2_granted"])

    def test_one_flip_is_not_flaky(self):
        tests = [
            {"name": "gate", "sha": SHA, "created_at": "2026-12-01T00:00:00Z", "conclusion": "pass"},
            {"name": "gate", "sha": "cd" * 20, "created_at": "2026-12-02T00:00:00Z", "conclusion": "fail"},
        ]
        runs = [run(day, 16, "success", f"d{day}") for day in range(3, 10)]
        code, report = window.assess(document(runs, tests))
        self.assertEqual(report["flaky_tests"], [])
        self.assertEqual(report["reruns_kept_red"], [])
        self.assertEqual(code, 1)
        self.assertIn("runs_not_observed", report["findings"])
        self.assertNotIn("flaky", report["findings"])

    def test_a_pull_request_failure_does_not_restart_the_gate_window(self):
        runs = [run(day, 16, "success", f"g{day}", event="schedule", branch="main") for day in range(3, 10)]
        runs.append(run(6, 2, "failure", "pr-red", sha="cd" * 20, event="pull_request", branch="topic", pull=100))
        runs.append(run(7, 2, "success", "pr-green", sha="ef" * 20, event="pull_request", branch="topic", pull=100))
        code, report = window.assess(document(runs))
        self.assertEqual(code, 1)
        self.assertEqual(report["denominator"], "split")
        self.assertEqual(report["healthy_streak_days"], 7)
        self.assertFalse(report["window_met"])
        self.assertEqual(report["gate_window_met"], "NOT_TESTED")
        self.assertIn("runs_not_observed", report["findings"])
        self.assertEqual(report["candidate_red_run_ids"], ["pr-red"])
        self.assertIn("pr-red", report["red_run_ids"])

    def test_a_later_success_on_the_same_sha_keeps_the_candidate_red(self):
        runs = [run(day, 16, "success", f"g{day}", event="schedule", branch="main") for day in range(3, 10)]
        runs.append(run(6, 2, "failure", "same-red", event="pull_request", branch="topic", pull=100))
        runs.append(run(7, 2, "success", "same-green", event="pull_request", branch="topic", pull=100))
        code, report = window.assess(document(runs))
        self.assertEqual(code, 1)
        self.assertIn("same-red", report["candidate_red_run_ids"])
        self.assertIn("same-red", report["red_run_ids"])
        self.assertFalse(report["m2_granted"])
        self.assertEqual(report["business_pass_count"], 0)
        self.assertEqual(report["stage4_credit"], 0)
        self.assertEqual(report["candidates_seen"], 1)
        self.assertFalse(report["m2_granted"])
        self.assertEqual(report["drill_observed"], "NOT_TESTED")

    def test_pull_request_successes_are_not_the_gate_window(self):
        runs = [run(day, 16, "success", f"p{day}", event="pull_request", branch="topic", pull=day) for day in range(3, 10)]
        code, report = window.assess(document(runs))
        self.assertEqual(code, 1)
        self.assertEqual(report["healthy_streak_days"], 0)
        self.assertIn("window_short", report["findings"])
        self.assertEqual(report["business_pass_count"], 0)
        self.assertEqual(report["stage4_credit"], 0)

    def test_a_dispatch_or_other_branch_does_not_fill_a_gate_day(self):
        runs = [run(day, 16, "success", f"g{day}", event="push", branch="main") for day in range(3, 9)]
        runs.append(run(9, 16, "success", "manual", event="workflow_dispatch", branch="main"))
        runs.append(run(9, 17, "success", "side", event="push", branch="feature"))
        code, report = window.assess(document(runs))
        self.assertEqual(report["healthy_streak_days"], 6)
        self.assertEqual(code, 1)
        self.assertEqual(report["business_pass_count"], 0)

    def test_the_payload_is_not_executed(self):
        marker = Path(tempfile.mkdtemp()) / "marker"
        runs = [run(day, 16, "success", f"id{day} $(touch {marker})") for day in range(3, 10)]
        code, _ = window.assess(document(runs))
        self.assertEqual(code, 1)
        self.assertFalse(marker.exists())


class WindowCli(unittest.TestCase):
    def test_a_short_log_exits_one(self):
        path = Path(tempfile.mkdtemp()) / "log.json"
        path.write_bytes(document([run(1, 1, "failure", "only")]))
        done = subprocess.run([sys.executable, str(ROOT / "ci_window.py"), str(path)],
                              capture_output=True, timeout=20)
        self.assertEqual(done.returncode, 1)
        report = json.loads(done.stdout)
        self.assertEqual(report["healthy_streak_days"], 0)
        self.assertEqual(report["red_run_ids"], ["only"])
        self.assertFalse(report["m2_granted"])
        self.assertEqual(report["s2_judgment"], "NOT_TESTED")

    def test_a_non_string_conclusion_is_an_input_error(self):
        path = Path(tempfile.mkdtemp()) / "log.json"
        payload = json.loads(document([run(1, 1, "success", "only")]))
        payload["runs"][0]["conclusion"] = []
        path.write_text(json.dumps(payload), encoding="utf-8")
        done = subprocess.run([sys.executable, str(ROOT / "ci_window.py"), str(path)],
                              capture_output=True, timeout=20)
        self.assertEqual(done.returncode, 5)
        self.assertEqual(done.stderr, b"")
        report = json.loads(done.stdout)
        self.assertEqual(report["result"], "INPUT_ERROR")
        self.assertFalse(report["m2_granted"])

    def test_unreadable_logs_exit_five(self):
        missing = Path(tempfile.mkdtemp()) / "missing.json"
        done = subprocess.run([sys.executable, str(ROOT / "ci_window.py"), str(missing)],
                              capture_output=True, timeout=20)
        self.assertEqual(done.returncode, 5)
        self.assertEqual(json.loads(done.stdout)["result"], "INPUT_ERROR")
        bad = Path(tempfile.mkdtemp()) / "bad.json"
        bad.write_text("{", encoding="utf-8")
        done = subprocess.run([sys.executable, str(ROOT / "ci_window.py"), str(bad)],
                              capture_output=True, timeout=20)
        self.assertEqual(done.returncode, 5)
        self.assertEqual(json.loads(done.stdout)["result"], "INPUT_ERROR")
        payload = json.loads(document([run(1, 1, "success", "only")]))
        payload["runs"][0]["id"] = 1
        numbered = Path(tempfile.mkdtemp()) / "id.json"
        numbered.write_text(json.dumps(payload), encoding="utf-8")
        done = subprocess.run([sys.executable, str(ROOT / "ci_window.py"), str(numbered)],
                              capture_output=True, timeout=20)
        self.assertEqual(done.returncode, 5)
        self.assertEqual(json.loads(done.stdout)["result"], "INPUT_ERROR")
        self.assertFalse(json.loads(done.stdout)["m2_granted"])

    def test_a_log_over_the_limit_is_an_input_error(self):
        path = Path(tempfile.mkdtemp()) / "log.json"
        path.write_bytes(b"x" * (window.MAX_BYTES + 1))
        done = subprocess.run([sys.executable, str(ROOT / "ci_window.py"), str(path)],
                              capture_output=True, timeout=20)
        self.assertEqual(done.returncode, 5)
        report = json.loads(done.stdout)
        self.assertEqual(report["reason"], "log exceeds size limit")
        self.assertFalse(report["m2_granted"])

    def test_nested_log_json_fail_closed(self):
        path = Path(tempfile.mkdtemp()) / "log.json"
        path.write_text("[" * 64 + "]" * 64, encoding="utf-8")
        done = subprocess.run([sys.executable, str(ROOT / "ci_window.py"), str(path)],
                              capture_output=True, timeout=20)
        self.assertEqual(done.returncode, 5)
        self.assertIn(b"keys must be schema_version", done.stdout)
        self.assertNotIn(b"nested too deeply", done.stdout)
        self.assertNotIn(b"Traceback", done.stderr)
        path.write_text("[" * 65 + "]" * 65, encoding="utf-8")
        done = subprocess.run([sys.executable, str(ROOT / "ci_window.py"), str(path)],
                              capture_output=True, timeout=20)
        self.assertEqual(done.returncode, 5)
        self.assertIn(b"nested too deeply", done.stdout)
        self.assertNotIn(b"Traceback", done.stderr)
        path.write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
        done = subprocess.run([sys.executable, str(ROOT / "ci_window.py"), str(path)],
                              capture_output=True, timeout=20)
        self.assertEqual(done.returncode, 5)
        self.assertTrue(
            b"nested too deeply" in done.stdout
            or b"RecursionError" in done.stdout
            or b"Stack overflow" in done.stdout
        )
        self.assertNotIn(b"Traceback", done.stderr)
        ordinary = Path(tempfile.mkdtemp()) / "ok.json"
        ordinary.write_bytes(document([run(1, 1, "failure", "only")]))
        done = subprocess.run([sys.executable, str(ROOT / "ci_window.py"), str(ordinary)],
                              capture_output=True, timeout=20)
        self.assertEqual(done.returncode, 1)
        report = json.loads(done.stdout)
        self.assertFalse(report["m2_granted"])
        self.assertFalse(report["stage_granted"])
        self.assertEqual(report["s2_judgment"], "NOT_TESTED")


if __name__ == "__main__":
    unittest.main()
