"""The seven ci.yml jobs bind to one head, or the report stays unbound.

A full binding does not grant M2. A red result on this head stays red.
Check names are not executed.
"""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
REPO = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("required_checks", ROOT / "required_checks.py")
checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checks)

HEAD = "ab" * 20
OTHER = "cd" * 20


def row(name, conclusion="success", head=HEAD, status="completed"):
    return {"name": name, "head_sha": head, "status": status, "conclusion": conclusion}


def document(items, head=HEAD):
    return json.dumps({
        "schema_version": "required-checks/v1",
        "head_sha": head,
        "checks": items,
    }).encode()


def workflow_jobs(text):
    jobs = []
    in_jobs = False
    for line in text.splitlines():
        if line == "jobs:":
            in_jobs = True
            continue
        if not in_jobs:
            continue
        if line and not line.startswith(" "):
            break
        if line.startswith("  ") and not line.startswith("   ") and line.endswith(":"):
            jobs.append(line[2:-1])
    return tuple(jobs)


class RequiredChecks(unittest.TestCase):
    def test_the_required_list_is_the_workflow_and_is_not_empty(self):
        found = workflow_jobs((REPO / ".github/workflows/ci.yml").read_text())
        self.assertEqual(found, checks.REQUIRED)
        self.assertGreaterEqual(len(found), 1)

    def test_seven_successes_on_this_head_do_not_grant_m2(self):
        code, report = checks.assess(document([row(job) for job in checks.REQUIRED]))
        self.assertEqual(code, 1)
        self.assertEqual(report["bound"], False)
        self.assertEqual(report["checks_observed"], "NOT_TESTED")
        self.assertIn({"job": "*", "finding": "checks_not_observed"}, report["findings"])
        self.assertIn({"job": HEAD, "finding": "head_not_in_repo"}, report["findings"])
        observed = subprocess.run(
            ["git", "-C", str(REPO), "rev-parse", "--verify", "HEAD"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        self.assertRegex(observed, r"^[0-9a-f]{40}$")
        code, report = checks.assess(
            document([row(job, head=observed) for job in checks.REQUIRED], head=observed),
            root=REPO,
        )
        self.assertEqual(code, 1)
        self.assertEqual(report["bound"], False)
        self.assertEqual(report["findings"], [{"job": "*", "finding": "checks_not_observed"}])
        self.assertEqual(report["m2_granted"], False)
        self.assertEqual(report["stage_granted"], False)
        self.assertEqual(report["s2_judgment"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", report)
        self.assertNotIn("effective_stage", report)

    def test_a_red_job_stays_red_beside_a_later_success(self):
        items = [row(job) for job in checks.REQUIRED]
        items.append(row("review-independence", "failure"))
        code, report = checks.assess(document(items))
        self.assertEqual(code, 1)
        self.assertEqual(report["red_kept"], ["review-independence"])
        self.assertIn({"job": "review-independence", "finding": "red_kept"}, report["findings"])
        self.assertEqual(report["m2_granted"], False)

    def test_another_heads_success_does_not_bind_this_one(self):
        items = [row(job, head=OTHER) for job in checks.REQUIRED]
        code, report = checks.assess(document(items))
        self.assertEqual(code, 1)
        self.assertIn("stale_other_head", {item["finding"] for item in report["findings"]})
        self.assertIn("checks_not_observed", {item["finding"] for item in report["findings"]})
        self.assertEqual(report["bound"], False)

    def test_skipped_neutral_and_unfinished_are_not_success(self):
        items = [row(job) for job in checks.REQUIRED if job != "event-gate"]
        items.append(row("event-gate", "skipped"))
        code, report = checks.assess(document(items))
        self.assertEqual(code, 1)
        self.assertIn({"job": "event-gate", "finding": "not_success"}, report["findings"])
        items[-1] = row("event-gate", "neutral")
        self.assertEqual(checks.assess(document(items))[1]["findings"], [
            {"job": "event-gate", "finding": "not_success"},
            {"job": HEAD, "finding": "head_not_in_repo"},
            {"job": "*", "finding": "checks_not_observed"},
        ])
        items[-1] = row("event-gate", None, status="in_progress")
        self.assertEqual(checks.assess(document(items))[1]["findings"], [
            {"job": "event-gate", "finding": "unfinished"},
            {"job": HEAD, "finding": "head_not_in_repo"},
            {"job": "*", "finding": "checks_not_observed"},
        ])

    def test_a_missing_job_is_not_filled_by_an_extra_check(self):
        items = [row(job) for job in checks.REQUIRED if job != "capability-tests"]
        items.append(row("Paperclip Review"))
        code, report = checks.assess(document(items))
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"], [
            {"job": "capability-tests", "finding": "missing_on_head"},
            {"job": HEAD, "finding": "head_not_in_repo"},
            {"job": "*", "finding": "checks_not_observed"},
        ])

    def test_a_workflow_prefixed_name_binds_the_job(self):
        items = [row(f"bootstrap / {job}") for job in checks.REQUIRED]
        code, report = checks.assess(document(items))
        self.assertEqual(code, 1)
        self.assertEqual(report["bound"], False)
        self.assertIn({"job": "*", "finding": "checks_not_observed"}, report["findings"])
        self.assertNotIn("missing_on_head", {item["finding"] for item in report["findings"]})

    def test_the_payload_is_not_executed(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "marker"
            items = [row(job) for job in checks.REQUIRED]
            items.append(row(f"$(touch {marker})"))
            code, _ = checks.assess(document(items))
            self.assertEqual(code, 1)
            self.assertFalse(marker.exists())

    def test_a_short_log_exits_one(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "log.json"
            path.write_bytes(document([row("repository-contracts")]))
            proc = subprocess.run(
                ["python3", str(ROOT / "required_checks.py"), str(path)],
                capture_output=True, text=True, timeout=10,
            )
        self.assertEqual(proc.returncode, 1)
        report = json.loads(proc.stdout)
        self.assertEqual(report["bound"], False)
        self.assertEqual(report["s2_judgment"], "NOT_TESTED")
        self.assertGreater(len(report["findings"]), 1)

    def test_unreadable_logs_exit_five(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.json"
            proc = subprocess.run(
                ["python3", str(ROOT / "required_checks.py"), str(missing)],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(proc.returncode, 5)
            self.assertEqual(json.loads(proc.stdout)["result"], "INPUT_ERROR")
            bad = Path(directory) / "bad.json"
            bad.write_text("{", encoding="utf-8")
            proc = subprocess.run(
                ["python3", str(ROOT / "required_checks.py"), str(bad)],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(proc.returncode, 5)
            self.assertEqual(json.loads(proc.stdout)["result"], "INPUT_ERROR")
            payload = json.loads(document([row(job) for job in checks.REQUIRED]))
            payload["checks"][0]["conclusion"] = []
            listed = Path(directory) / "conclusion.json"
            listed.write_text(json.dumps(payload), encoding="utf-8")
            proc = subprocess.run(
                ["python3", str(ROOT / "required_checks.py"), str(listed)],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(proc.returncode, 5)
            self.assertEqual(proc.stderr, "")
            report = json.loads(proc.stdout)
            self.assertEqual(report["result"], "INPUT_ERROR")
            self.assertEqual(report["m2_granted"], False)

    def test_nested_log_json_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "log.json"
            path.write_text("[" * 64 + "]" * 64, encoding="utf-8")
            proc = subprocess.run(
                ["python3", str(ROOT / "required_checks.py"), str(path)],
                capture_output=True, timeout=20,
            )
            self.assertEqual(proc.returncode, 5)
            self.assertIn(b"keys must be schema_version", proc.stdout)
            self.assertNotIn(b"nested too deeply", proc.stdout)
            self.assertNotIn(b"Traceback", proc.stderr)
            path.write_text("[" * 65 + "]" * 65, encoding="utf-8")
            proc = subprocess.run(
                ["python3", str(ROOT / "required_checks.py"), str(path)],
                capture_output=True, timeout=20,
            )
            self.assertEqual(proc.returncode, 5)
            self.assertIn(b"nested too deeply", proc.stdout)
            self.assertNotIn(b"Traceback", proc.stderr)
            path.write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
            proc = subprocess.run(
                ["python3", str(ROOT / "required_checks.py"), str(path)],
                capture_output=True, timeout=20,
            )
            self.assertEqual(proc.returncode, 5)
            self.assertTrue(
                b"nested too deeply" in proc.stdout
                or b"RecursionError" in proc.stdout
                or b"Stack overflow" in proc.stdout
            )
            self.assertNotIn(b"Traceback", proc.stderr)
            ordinary = Path(directory) / "ok.json"
            ordinary.write_bytes(document([row("repository-contracts")]))
            proc = subprocess.run(
                ["python3", str(ROOT / "required_checks.py"), str(ordinary)],
                capture_output=True, timeout=20,
            )
            self.assertEqual(proc.returncode, 1)
            report = json.loads(proc.stdout)
            self.assertFalse(report["m2_granted"])
            self.assertFalse(report["stage_granted"])
            self.assertEqual(report["s2_judgment"], "NOT_TESTED")
            self.assertFalse(report["bound"])
