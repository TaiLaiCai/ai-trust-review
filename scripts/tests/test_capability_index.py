"""Capability index tables must name every capabilities/* directory.

Commit d0eebff (PR #67) added capabilities/bounded_advance and a row in
capabilities/README.md, and left both root tables without that row. The
fixture tables are those bytes. PR #75 later added the rows by hand.
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import check_repository

ROOT = check_repository.ROOT
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "d0eebff-capability-index"
COMMIT = "d0eebff"
TABLE_HEADERS = {
    "README.md": "| 目录 | 一句话 |",
    "README.en.md": "| Directory | In one sentence |",
    "capabilities/README.md": "| 能力 Capability | 作用 Purpose |",
}
HISTORICAL_CAPS = (
    "bounded_advance",
    "evidence_package",
    "handoff_conventions",
    "handoff_recipient",
    "rerun_receipt",
    "review_readonly",
)
BOUNDED_ADVANCE_ROW = (
    "| [capabilities/bounded_advance](capabilities/bounded_advance/README.md) "
    "| row required by the index check |\n"
)
CONTROL_ROW = "| [control/gate](control/gate/README.md) |"


def extract_table(text, header):
    lines = text.splitlines(keepends=True)
    start = next(index for index, line in enumerate(lines) if line.startswith(header))
    chosen = []
    for line in lines[start:]:
        if line.strip() == "":
            break
        chosen.append(line)
    return "".join(chosen)


def add_bounded_advance_row(text):
    if CONTROL_ROW not in text:
        raise AssertionError("historical table has no control/gate row to anchor the fix")
    return text.replace(CONTROL_ROW, BOUNDED_ADVANCE_ROW + CONTROL_ROW, 1)


class CapabilityIndexTest(unittest.TestCase):
    def test_fixture_tables_are_the_d0eebff_bytes(self):
        probe = subprocess.run(
            ["git", "cat-file", "-e", f"{COMMIT}^{{commit}}"],
            cwd=ROOT,
            capture_output=True,
        )
        if probe.returncode != 0:
            self.skipTest(f"{COMMIT} is not in this clone")
        for rel, header in TABLE_HEADERS.items():
            committed = subprocess.check_output(
                ["git", "show", f"{COMMIT}:{rel}"], cwd=ROOT, text=True
            )
            self.assertEqual((FIXTURE / (rel + ".txt")).read_text(), extract_table(committed, header))

    def test_d0eebff_missing_row_names_the_fix_and_the_fix_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in HISTORICAL_CAPS:
                directory = root / "capabilities" / name
                directory.mkdir(parents=True)
                (directory / "README.md").write_text("# " + name + "\n")
            for rel in TABLE_HEADERS:
                target = root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text((FIXTURE / (rel + ".txt")).read_text())

            with self.assertRaises(AssertionError) as caught:
                check_repository.check_capability_index(root)
            self.assertEqual(
                str(caught.exception),
                "README.md: missing capability table rows for ['bounded_advance']; "
                "add a row linking to capabilities/<name>/README.md for each",
            )

            readme = root / "README.md"
            readme.write_text(add_bounded_advance_row(readme.read_text()))
            with self.assertRaises(AssertionError) as caught:
                check_repository.check_capability_index(root)
            self.assertEqual(
                str(caught.exception),
                "README.en.md: missing capability table rows for ['bounded_advance']; "
                "add a row linking to capabilities/<name>/README.md for each",
            )

            english = root / "README.en.md"
            english.write_text(add_bounded_advance_row(english.read_text()))
            check_repository.check_capability_index(root)

    def test_current_repository_index_matches_capability_directories(self):
        check_repository.check_capability_index()

    def test_repository_contract_calls_the_index_check(self):
        def reached(root=check_repository.ROOT):
            raise AssertionError("index check reached")

        original = check_repository.check_capability_index
        check_repository.check_capability_index = reached
        try:
            with self.assertRaises(AssertionError) as caught:
                check_repository.main()
            self.assertEqual(str(caught.exception), "index check reached")
        finally:
            check_repository.check_capability_index = original


if __name__ == "__main__":
    unittest.main()
