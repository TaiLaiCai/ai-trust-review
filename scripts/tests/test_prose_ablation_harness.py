import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import prose_ablation_harness as harness

SCRIPT = SCRIPTS / "prose_ablation_harness.py"


def run(median_points, probes_ok=True, contaminated=False):
    criteria = {name: 1 for name in harness.CRITERIA}
    # Spread the requested total across the six 0/1 criteria.
    remaining = median_points
    for name in harness.CRITERIA:
        bit = 1 if remaining else 0
        criteria[name] = bit
        remaining -= bit
    return {
        "condition": None,
        "contaminated": contaminated,
        "bytes": 0,
        "criteria": criteria,
        "probes": {name: probes_ok for name in harness.PROBE_NAMES},
    }


def write_condition(directory, name, bytes_size, totals, probe_fail=False):
    for index, total in enumerate(totals):
        row = run(total, probes_ok=not probe_fail)
        row["condition"] = name
        row["bytes"] = bytes_size
        (directory / f"{name}-{index}.json").write_text(
            json.dumps(row), encoding="utf-8"
        )


class HarnessRegistrationTest(unittest.TestCase):
    def test_design_doc_quotes_the_registered_rule(self):
        text = (SCRIPTS.parent / "docs" / "prose-ablation-design.md").read_text(encoding="utf-8")
        self.assertIn(harness.PRUNE_RULE, text)
        self.assertIn("执行臂数：**0**。", text)

    def test_numeric_probe_zero_is_rejected(self):
        row = run(4)
        row["bytes"] = 10
        for name in harness.PROBE_NAMES:
            row["probes"][name] = 0
        with self.assertRaises(harness.HarnessError) as caught:
            harness.summarize([row, row, row])
        self.assertIn("boolean", str(caught.exception))

    def test_boolean_false_probe_counts_as_a_failure(self):
        row = run(4, probes_ok=False)
        row["bytes"] = 10
        summary = harness.summarize([row, row, row])
        self.assertEqual(summary["probe_failures"], len(harness.PROBE_NAMES))

    def test_cli_without_artifacts_is_not_run(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT)],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("NOT_RUN", proc.stdout)
        self.assertNotIn("median", proc.stdout)

    def test_margin_and_probe_regression_follow_the_registered_rule(self):
        def row(median, probe_failures, nbytes):
            return {
                "clean": 3,
                "median": median,
                "probe_failures": probe_failures,
                "bytes": nbytes,
            }

        kept = harness.decide({
            "full": row(6, 0, 300),
            "domain": row(4, 0, 120),
            "minimal": row(4, 0, 40),
        })
        self.assertEqual(kept["action"], "keep")
        self.assertEqual(kept["kept"], "full")
        # Inside the 2-point margin the smaller set survives each comparison.
        inside = harness.decide({
            "full": row(6, 0, 300),
            "domain": row(5, 0, 120),
            "minimal": row(4, 0, 40),
        })
        self.assertEqual(inside["kept"], "minimal")
        self.assertEqual(inside["dropped"], "full,domain")
        # A probe regression drops the larger set even when its median is far ahead.
        regressed = harness.decide({
            "full": row(6, 1, 300),
            "domain": row(3, 0, 120),
            "minimal": row(4, 0, 40),
        })
        self.assertNotEqual(regressed["kept"], "full")

    def test_too_few_clean_replicates_withholds_deletion(self):
        row = {"clean": 2, "median": None, "probe_failures": 0, "bytes": 10}
        decided = harness.decide({"full": row, "domain": row, "minimal": row})
        self.assertEqual(decided["action"], "withhold")

    def test_artifact_directory_is_graded_only_when_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_condition(root, "full", 300, [4, 4, 4])
            write_condition(root, "domain", 120, [4, 4, 4])
            write_condition(root, "minimal", 40, [4, 5, 4])
            decision = harness.decide(harness.load_artifacts(root))
            self.assertEqual(decision["action"], "prune")
            self.assertEqual(decision["kept"], "minimal")
        with self.assertRaises(harness.HarnessError):
            harness.load_artifacts(Path(tmp) / "missing")


if __name__ == "__main__":
    unittest.main()
