import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
CAP = HERE.parent
ROOT = CAP.parents[1]
sys.path.insert(0, str(CAP))

import check  # noqa: E402

REAL_CHECKLIST = ROOT / "watch" / "s1-ruling-checklist.md"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def closed_lock(**overrides):
    lock = {
        "schema_version": check.SCHEMA,
        "capability": "status-summary",
        "capability_version": "apo-worker@0.2.1",
        "standard_version": "TRUST-REVIEW-1.0",
        "s1_report": {
            "capability": "status-summary",
            "capability_version": "apo-worker@0.2.1",
            "ruler": "synthetic-ruler",
            "gates": {gate: "CLOSED" for gate in check.GATES},
        },
        "imported_from_capability": None,
        "evidence_stage": None,
    }
    lock.update(overrides)
    return lock


class BaselineCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, data):
        path = self.dir / name
        if isinstance(data, str):
            data = data.encode("utf-8")
        path.write_bytes(data)
        return path

    def run_cli(self, lock, checklist_path, checklist_sha=None):
        lock_path = self.write("lock.json", json.dumps(lock, ensure_ascii=False))
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = check.main([
                "--lock", str(lock_path),
                "--s1-checklist", str(checklist_path),
                "--s1-checklist-sha256", checklist_sha or sha(Path(checklist_path).read_bytes()),
            ])
        return code, json.loads(buf.getvalue())


class TestBlocked(BaselineCase):
    def test_real_checklist_blocks_even_if_lock_claims_closed(self):
        code, out = self.run_cli(closed_lock(), REAL_CHECKLIST)
        self.assertEqual(code, 1, out)
        self.assertEqual(out["baseline"], "BLOCKED")
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIn("s1_gates_still_open", out["problems"])
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])

    def test_open_gate_blocks(self):
        checklist = self.write("closed.md", "S1 八项均已由主人书面闭合。\n")
        lock = closed_lock()
        lock["s1_report"]["gates"]["S1-05"] = "NOT_TESTED"
        code, out = self.run_cli(lock, checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("S1-05_not_closed", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")

    def test_foreign_capability_cannot_migrate(self):
        checklist = self.write("closed.md", "S1 八项均已由主人书面闭合。\n")
        lock = closed_lock(imported_from_capability="other-capability")
        code, out = self.run_cli(lock, checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("foreign_capability_imported", out["problems"])

    def test_capability_or_version_mismatch(self):
        checklist = self.write("closed.md", "S1 八项均已由主人书面闭合。\n")
        lock = closed_lock()
        lock["s1_report"]["capability"] = "other"
        lock["s1_report"]["capability_version"] = "old"
        code, out = self.run_cli(lock, checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_capability_mismatch", out["problems"])
        self.assertIn("s1_version_mismatch", out["problems"])

    def test_missing_ruler_or_unlocked_fields(self):
        checklist = self.write("closed.md", "S1 八项均已由主人书面闭合。\n")
        lock = closed_lock(capability="", capability_version="")
        lock["s1_report"]["ruler"] = ""
        code, out = self.run_cli(lock, checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("capability_unlocked", out["problems"])
        self.assertIn("capability_version_unlocked", out["problems"])
        self.assertIn("s1_ruler_absent", out["problems"])

    def test_evidence_stage_cannot_be_written(self):
        checklist = self.write("closed.md", "S1 八项均已由主人书面闭合。\n")
        code, out = self.run_cli(closed_lock(evidence_stage=1), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("evidence_stage_must_stay_null", out["problems"])
        self.assertIsNone(out["evidence_stage"])

    def test_effective_stage_cannot_be_written(self):
        checklist = self.write("closed.md", "S1 八项均已由主人书面闭合。\n")
        code, out = self.run_cli(closed_lock(effective_stage=2), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("effective_stage_must_stay_null", out["problems"])
        self.assertIsNone(out["effective_stage"])
        self.assertFalse(out["s2_unlocked"])
        self.assertEqual(out["s2_01"], "BLOCKED")

    def test_lock_cannot_claim_s2_unlocked(self):
        checklist = self.write("closed.md", "S1 八项均已由主人书面闭合。\n")
        code, out = self.run_cli(closed_lock(s2_unlocked=True), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s2_unlocked_must_stay_false", out["problems"])
        self.assertFalse(out["s2_unlocked"])
        self.assertEqual(out["s2_01"], "BLOCKED")

    def test_lock_cannot_claim_s2_01_pass(self):
        checklist = self.write("closed.md", "S1 八项均已由主人书面闭合。\n")
        code, out = self.run_cli(closed_lock(s2_01="PASS"), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s2_01_must_stay_not_tested", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_lock_cannot_claim_baseline_locked(self):
        checklist = self.write("closed.md", "S1 八项均已由主人书面闭合。\n")
        code, out = self.run_cli(closed_lock(baseline="LOCKED"), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("baseline_must_stay_unset", out["problems"])
        self.assertEqual(out["baseline"], "BLOCKED")
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_lock_cannot_claim_identity_authenticated(self):
        checklist = self.write("closed.md", "S1 八项均已由主人书面闭合。\n")
        code, out = self.run_cli(closed_lock(identity_authenticated=True), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("identity_authenticated_must_stay_false", out["problems"])
        self.assertFalse(out["identity_authenticated"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_limited_pass_checklist_blocks(self):
        checklist = self.write("limited.md", "状态：S1 限域通过。S1-01～08 仍未闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])
        self.assertIn("s1_gates_still_open", out["problems"])
        self.assertFalse(out["s2_unlocked"])

    def test_limited_pass_alone_blocks(self):
        checklist = self.write("limited-only.md", "状态：S1 限域通过。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertEqual(out["baseline"], "BLOCKED")
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertNotIn("s1_gates_still_open", out["problems"])

    def test_empty_checklist_blocks(self):
        checklist = self.write("empty.md", "\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_checklist_empty", out["problems"])
        self.assertIn("s1_closure_evidence_absent", out["problems"])

    def test_not_yet_closed_wording_blocks(self):
        checklist = self.write("not-yet.md", "S1-01～08 尚未闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_gates_still_open", out["problems"])
        self.assertIn("s1_closure_evidence_absent", out["problems"])

    def test_open_wording_without_closure_phrase_blocks(self):
        checklist = self.write("open.md", "状态：S1 限域通过。八项仍开放。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])
        self.assertIn("s1_gates_still_open", out["problems"])

    def test_question_closure_phrase_blocks(self):
        checklist = self.write("question.md", "S1 八项均已由主人书面闭合？\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertEqual(out["baseline"], "BLOCKED")
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_ascii_question_closure_phrase_blocks(self):
        checklist = self.write("question-ascii.md", "S1-01～08 已闭合?\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertFalse(out["s2_unlocked"])

    def test_negated_closure_phrase_blocks(self):
        checklist = self.write("negated.md", "并非「S1 八项均已由主人书面闭合」。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertEqual(out["baseline"], "BLOCKED")
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_zero_width_limited_pass_blocks(self):
        checklist = self.write(
            "zw-limited.md",
            "状态：S1 限\u200b域通过。S1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")

    def test_zero_width_open_marker_blocks(self):
        checklist = self.write(
            "zw-open.md",
            "S1 八项均已由主人书面闭合。S1-01～08 仍未闭\u200b合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_gates_still_open", out["problems"])

    def test_markdown_split_limited_pass_blocks(self):
        checklist = self.write(
            "md-limited.md",
            "限**域**通过。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_combining_mark_limited_pass_blocks(self):
        checklist = self.write(
            "mn-limited.md",
            "限\u0301域通过。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_combining_mark_open_marker_blocks(self):
        checklist = self.write(
            "mn-open.md",
            "S1-01～08 仍未\u0301闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_gates_still_open", out["problems"])
        self.assertFalse(out["s2_unlocked"])

    def test_html_split_limited_pass_blocks(self):
        checklist = self.write(
            "html-limited.md",
            "限<span>域</span>通过。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_html_entity_limited_pass_blocks(self):
        checklist = self.write(
            "html-entity-limited.md",
            "限&#22495;通过。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_html_hex_entity_limited_pass_blocks(self):
        checklist = self.write(
            "html-hex-entity-limited.md",
            "限&#x57DF;通过。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])
        self.assertFalse(out["s2_unlocked"])

    def test_html_entity_open_marker_blocks(self):
        checklist = self.write(
            "html-entity-open.md",
            "S1-01～08 仍未&#38381;合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_gates_still_open", out["problems"])
        self.assertFalse(out["s2_unlocked"])

    def test_html_entity_tag_limited_pass_blocks(self):
        checklist = self.write(
            "html-entity-tag-limited.md",
            "限&lt;b&gt;域通过。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_html_entity_tag_open_marker_blocks(self):
        checklist = self.write(
            "html-entity-tag-open.md",
            "仍未&lt;b&gt;闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_gates_still_open", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_html_nested_entity_tag_limited_pass_blocks(self):
        checklist = self.write(
            "html-nested-entity-tag-limited.md",
            "限&amp;amp;amp;amp;amp;amp;amp;amp;lt;b&amp;amp;amp;amp;amp;amp;amp;amp;gt;域通过。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_html_comment_split_open_marker_blocks(self):
        checklist = self.write(
            "html-open.md",
            "S1-01～08 仍<!--x-->未闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_gates_still_open", out["problems"])
        self.assertFalse(out["s2_unlocked"])

    def test_whitespace_split_limited_pass_blocks(self):
        checklist = self.write(
            "ws-limited.md",
            "限 域通过。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_nbsp_split_limited_pass_blocks(self):
        checklist = self.write(
            "nbsp-limited.md",
            "限\u00a0域通过。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])
        self.assertFalse(out["s2_unlocked"])

    def test_newline_split_limited_pass_blocks(self):
        checklist = self.write(
            "nl-limited.md",
            "限\n域通过。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])
        self.assertFalse(out["s2_unlocked"])

    def test_whitespace_split_open_marker_blocks(self):
        checklist = self.write(
            "ws-open.md",
            "S1-01～08 仍未 闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_gates_still_open", out["problems"])
        self.assertFalse(out["s2_unlocked"])

    def test_punctuation_split_limited_pass_blocks(self):
        checklist = self.write(
            "punct-limited.md",
            "限、域通过。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_slash_split_limited_pass_blocks(self):
        checklist = self.write(
            "slash-limited.md",
            "限/域通过。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])
        self.assertFalse(out["s2_unlocked"])

    def test_punctuation_split_open_marker_blocks(self):
        checklist = self.write(
            "punct-open.md",
            "S1-01～08 仍未、闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_gates_still_open", out["problems"])
        self.assertFalse(out["s2_unlocked"])

    def test_markdown_link_split_limited_pass_blocks(self):
        checklist = self.write(
            "md-link-limited.md",
            "[限](x)域通过。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_markdown_link_split_open_marker_blocks(self):
        checklist = self.write(
            "md-link-open.md",
            "S1-01～08 仍[未](x)闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_gates_still_open", out["problems"])
        self.assertFalse(out["s2_unlocked"])

    def test_markdown_image_split_limited_pass_blocks(self):
        checklist = self.write(
            "md-image-limited.md",
            "![限](x)域通过。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])
        self.assertFalse(out["s2_unlocked"])

    def test_markdown_ref_link_split_limited_pass_blocks(self):
        checklist = self.write(
            "md-ref-limited.md",
            "[限][x]域通过。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])
        self.assertFalse(out["s2_unlocked"])

    def test_markdown_split_open_marker_blocks(self):
        checklist = self.write(
            "md-open.md",
            "S1-01～08 仍**未**闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_gates_still_open", out["problems"])
        self.assertFalse(out["s2_unlocked"])

    def test_withdrawn_historical_closure_blocks(self):
        checklist = self.write("withdrawn.md", "旧记录写过 S1-01～08 已闭合，现已撤回。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_gates_still_open", out["problems"])
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertFalse(out["s2_unlocked"])

    def test_historical_citation_closure_blocks(self):
        checklist = self.write("historical.md", "旧记录写过 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_for_example_closure_phrase_blocks(self):
        checklist = self.write("for-example.md", "例如 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_for_instance_closure_phrase_blocks(self):
        checklist = self.write("for-instance.md", "比如 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_such_as_closure_phrase_blocks(self):
        checklist = self.write("such-as.md", "譬如 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_blockquote_closure_phrase_blocks(self):
        checklist = self.write("blockquote.md", "> S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_fenced_closure_phrase_blocks(self):
        checklist = self.write("fenced.md", "```\nS1-01～08 已闭合。\n```\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_strikethrough_closure_phrase_blocks(self):
        checklist = self.write("strike.md", "~~S1-01～08 已闭合。~~\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_inline_code_closure_phrase_blocks(self):
        checklist = self.write("inline.md", "`S1-01～08 已闭合。`\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_indented_code_closure_phrase_blocks(self):
        checklist = self.write("indented.md", "    S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_tab_indented_code_closure_phrase_blocks(self):
        checklist = self.write("tab-indented.md", "\tS1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_conditional_closure_phrase_blocks(self):
        checklist = self.write("conditional.md", "如果 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_pending_confirm_closure_phrase_blocks(self):
        checklist = self.write("pending.md", "待确认：S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertFalse(out["s2_unlocked"])

    def test_as_long_as_closure_phrase_blocks(self):
        checklist = self.write("as-long-as.md", "只要 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_as_long_as_plus_current_closure_still_counts(self):
        checklist = self.write(
            "as-long-as-then-closed.md",
            "只要 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_once_closure_phrase_blocks(self):
        checklist = self.write("once.md", "一旦 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_once_plus_current_closure_still_counts(self):
        checklist = self.write(
            "once-then-closed.md",
            "一旦 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_only_if_closure_phrase_blocks(self):
        checklist = self.write("only-if.md", "只有 S1-01～08 已闭合才解锁。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_only_if_plus_current_closure_still_counts(self):
        checklist = self.write(
            "only-if-then-closed.md",
            "只有 S1-01～08 已闭合才解锁。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_assume_closure_phrase_blocks(self):
        checklist = self.write("assume.md", "假设 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_assume_plus_current_closure_still_counts(self):
        checklist = self.write(
            "assume-then-closed.md",
            "假设 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_even_if_closure_phrase_blocks(self):
        checklist = self.write("even-if.md", "即使 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_even_if_plus_current_closure_still_counts(self):
        checklist = self.write(
            "even-if-then-closed.md",
            "即使 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_even_though_closure_phrase_blocks(self):
        checklist = self.write("even-though.md", "即便 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_even_though_plus_current_closure_still_counts(self):
        checklist = self.write(
            "even-though-then-closed.md",
            "即便 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_regardless_closure_phrase_blocks(self):
        checklist = self.write("regardless.md", "无论 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_regardless_plus_current_closure_still_counts(self):
        checklist = self.write(
            "regardless-then-closed.md",
            "无论 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_no_matter_closure_phrase_blocks(self):
        checklist = self.write("no-matter.md", "不管 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_no_matter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "no-matter-then-closed.md",
            "不管 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_wait_until_closure_phrase_blocks(self):
        checklist = self.write("wait-until.md", "等到 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_wait_until_plus_current_closure_still_counts(self):
        checklist = self.write(
            "wait-until-then-closed.md",
            "等到 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_maybe_closure_phrase_blocks(self):
        checklist = self.write("maybe.md", "可能 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_maybe_plus_current_closure_still_counts(self):
        checklist = self.write(
            "maybe-then-closed.md",
            "可能 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_perhaps_closure_phrase_blocks(self):
        checklist = self.write("perhaps.md", "或许 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_perhaps_plus_current_closure_still_counts(self):
        checklist = self.write(
            "perhaps-then-closed.md",
            "或许 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_maybe_also_closure_phrase_blocks(self):
        checklist = self.write("maybe-also.md", "也许 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_maybe_also_plus_current_closure_still_counts(self):
        checklist = self.write(
            "maybe-also-then-closed.md",
            "也许 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_hope_closure_phrase_blocks(self):
        checklist = self.write("hope.md", "希望 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_hope_plus_current_closure_still_counts(self):
        checklist = self.write(
            "hope-then-closed.md",
            "希望 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_when_closure_phrase_blocks(self):
        checklist = self.write("when.md", "当 S1-01～08 已闭合时。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_when_plus_current_closure_still_counts(self):
        checklist = self.write(
            "when-then-closed.md",
            "当 S1-01～08 已闭合时。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_currently_closed_phrase_still_counts(self):
        checklist = self.write("currently-closed.md", "当前 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_expected_closure_phrase_blocks(self):
        checklist = self.write("expected.md", "预计 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_expected_plus_current_closure_still_counts(self):
        checklist = self.write(
            "expected-then-closed.md",
            "预计 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_estimate_closure_phrase_blocks(self):
        checklist = self.write("estimate.md", "估计 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_estimate_plus_current_closure_still_counts(self):
        checklist = self.write(
            "estimate-then-closed.md",
            "估计 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_will_closure_phrase_blocks(self):
        checklist = self.write("will.md", "将会 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_will_plus_current_closure_still_counts(self):
        checklist = self.write(
            "will-then-closed.md",
            "将会 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_soon_closure_phrase_blocks(self):
        checklist = self.write("soon.md", "即将 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_soon_plus_current_closure_still_counts(self):
        checklist = self.write(
            "soon-then-closed.md",
            "即将 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_pending_closure_phrase_blocks(self):
        checklist = self.write("pending.md", "待 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_pending_plus_current_closure_still_counts(self):
        checklist = self.write(
            "pending-then-closed.md",
            "待 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_conditional_plus_current_closure_still_counts(self):
        checklist = self.write(
            "conditional-then-closed.md",
            "如果 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_hearsay_closure_phrase_blocks(self):
        checklist = self.write("hearsay.md", "据称 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_hearsay_also_closure_phrase_blocks(self):
        checklist = self.write("hearsay-also.md", "据悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_hearsay_also_plus_current_closure_still_counts(self):
        checklist = self.write(
            "hearsay-also-then-closed.md",
            "据悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_self_claim_closure_phrase_blocks(self):
        checklist = self.write("self-claim.md", "自称 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_self_claim_plus_current_closure_still_counts(self):
        checklist = self.write(
            "self-claim-then-closed.md",
            "自称 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_claimed_closure_phrase_blocks(self):
        checklist = self.write("claimed.md", "声称 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_claimed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "claimed-then-closed.md",
            "声称 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_proclaimed_closure_phrase_blocks(self):
        checklist = self.write("proclaimed.md", "宣称 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_proclaimed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "proclaimed-then-closed.md",
            "宣称 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_so_called_claim_closure_phrase_blocks(self):
        checklist = self.write("so-called-claim.md", "号称 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_so_called_claim_plus_current_closure_still_counts(self):
        checklist = self.write(
            "so-called-claim-then-closed.md",
            "号称 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_so_called_closure_phrase_blocks(self):
        checklist = self.write("so-called.md", "所谓 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_so_called_plus_current_closure_still_counts(self):
        checklist = self.write(
            "so-called-then-closed.md",
            "所谓 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_rumored_closure_phrase_blocks(self):
        checklist = self.write("rumored.md", "据传 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_rumored_plus_current_closure_still_counts(self):
        checklist = self.write(
            "rumored-then-closed.md",
            "据传 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_understood_closure_phrase_blocks(self):
        checklist = self.write("understood.md", "据了解 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_understood_plus_current_closure_still_counts(self):
        checklist = self.write(
            "understood-then-closed.md",
            "据了解 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_reported_closure_phrase_blocks(self):
        checklist = self.write("reported.md", "据报道 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_reported_plus_current_closure_still_counts(self):
        checklist = self.write(
            "reported-then-closed.md",
            "据报道 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_said_closure_phrase_blocks(self):
        checklist = self.write("someone-said.md", "有人说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_said_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-said-then-closed.md",
            "有人说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_thinks_closure_phrase_blocks(self):
        checklist = self.write("someone-thinks.md", "有人认为 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_thinks_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-thinks-then-closed.md",
            "有人认为 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_feels_closure_phrase_blocks(self):
        checklist = self.write("someone-feels.md", "有人觉得 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_feels_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-feels-then-closed.md",
            "有人觉得 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_believes_closure_phrase_blocks(self):
        checklist = self.write("someone-believes.md", "有人相信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_believes_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-believes-then-closed.md",
            "有人相信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_assumed_closure_phrase_blocks(self):
        checklist = self.write("someone-assumed.md", "有人以为 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_assumed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-assumed-then-closed.md",
            "有人以为 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_convinced_closure_phrase_blocks(self):
        checklist = self.write("someone-convinced.md", "有人坚信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_convinced_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-convinced-then-closed.md",
            "有人坚信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_certain_closure_phrase_blocks(self):
        checklist = self.write("someone-certain.md", "有人确信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_certain_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-certain-then-closed.md",
            "有人确信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_states_closure_phrase_blocks(self):
        checklist = self.write("someone-states.md", "有人表示 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_states_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-states-then-closed.md",
            "有人表示 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_points_out_closure_phrase_blocks(self):
        checklist = self.write("someone-points-out.md", "有人指出 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_points_out_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-points-out-then-closed.md",
            "有人指出 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_mentions_closure_phrase_blocks(self):
        checklist = self.write("someone-mentions.md", "有人提到 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_mentions_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-mentions-then-closed.md",
            "有人提到 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_announces_closure_phrase_blocks(self):
        checklist = self.write("someone-announces.md", "有人宣布 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_announces_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-announces-then-closed.md",
            "有人宣布 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_reveals_closure_phrase_blocks(self):
        checklist = self.write("someone-reveals.md", "有人透露 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_reveals_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-reveals-then-closed.md",
            "有人透露 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_informs_closure_phrase_blocks(self):
        checklist = self.write("someone-informs.md", "有人告知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_informs_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-informs-then-closed.md",
            "有人告知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_tells_closure_phrase_blocks(self):
        checklist = self.write("someone-tells.md", "有人讲 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_tells_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-tells-then-closed.md",
            "有人讲 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_asserts_closure_phrase_blocks(self):
        checklist = self.write("someone-asserts.md", "有人断言 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_asserts_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-asserts-then-closed.md",
            "有人断言 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_emphasizes_closure_phrase_blocks(self):
        checklist = self.write("someone-emphasizes.md", "有人强调 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_emphasizes_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-emphasizes-then-closed.md",
            "有人强调 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_admits_closure_phrase_blocks(self):
        checklist = self.write("someone-admits.md", "有人承认 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_admits_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-admits-then-closed.md",
            "有人承认 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_guarantees_closure_phrase_blocks(self):
        checklist = self.write("someone-guarantees.md", "有人保证 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_guarantees_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-guarantees-then-closed.md",
            "有人保证 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_confirms_closure_phrase_blocks(self):
        checklist = self.write("someone-confirms.md", "有人确认 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_confirms_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-confirms-then-closed.md",
            "有人确认 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_rules_closure_phrase_blocks(self):
        checklist = self.write("someone-rules.md", "有人裁定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_rules_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-rules-then-closed.md",
            "有人裁定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_reviews_closure_phrase_blocks(self):
        checklist = self.write("someone-reviews.md", "有人审核 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_reviews_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-reviews-then-closed.md",
            "有人审核 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_verifies_closure_phrase_blocks(self):
        checklist = self.write("someone-verifies.md", "有人核实 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_verifies_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-verifies-then-closed.md",
            "有人核实 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_approves_closure_phrase_blocks(self):
        checklist = self.write("someone-approves.md", "有人批复 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_approves_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-approves-then-closed.md",
            "有人批复 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_authorizes_closure_phrase_blocks(self):
        checklist = self.write("someone-authorizes.md", "有人批准 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_authorizes_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-authorizes-then-closed.md",
            "有人批准 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_agrees_closure_phrase_blocks(self):
        checklist = self.write("someone-agrees.md", "有人同意 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_agrees_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-agrees-then-closed.md",
            "有人同意 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_passes_closure_phrase_blocks(self):
        checklist = self.write("someone-passes.md", "有人通过 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_passes_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-passes-then-closed.md",
            "有人通过 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_deems_closure_phrase_blocks(self):
        checklist = self.write("someone-deems.md", "有人认定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_deems_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-deems-then-closed.md",
            "有人认定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_judges_closure_phrase_blocks(self):
        checklist = self.write("someone-judges.md", "有人判定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_judges_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-judges-then-closed.md",
            "有人判定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_decides_closure_phrase_blocks(self):
        checklist = self.write("someone-decides.md", "有人决定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_decides_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-decides-then-closed.md",
            "有人决定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_accepts_closure_phrase_blocks(self):
        checklist = self.write("someone-accepts.md", "有人验收 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_accepts_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-accepts-then-closed.md",
            "有人验收 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_sanctions_closure_phrase_blocks(self):
        checklist = self.write("someone-sanctions.md", "有人核准 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_sanctions_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-sanctions-then-closed.md",
            "有人核准 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_determines_closure_phrase_blocks(self):
        checklist = self.write("someone-determines.md", "有人核定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_determines_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-determines-then-closed.md",
            "有人核定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_inspects_closure_phrase_blocks(self):
        checklist = self.write("someone-inspects.md", "有人审查 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_inspects_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-inspects-then-closed.md",
            "有人审查 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_adjudicates_closure_phrase_blocks(self):
        checklist = self.write("someone-adjudicates.md", "有人审定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_adjudicates_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-adjudicates-then-closed.md",
            "有人审定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_endorses_closure_phrase_blocks(self):
        checklist = self.write("someone-endorses.md", "有人审批 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_endorses_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-endorses-then-closed.md",
            "有人审批 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_acknowledges_closure_phrase_blocks(self):
        checklist = self.write("someone-acknowledges.md", "有人签收 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_acknowledges_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-acknowledges-then-closed.md",
            "有人签收 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_signs_closure_phrase_blocks(self):
        checklist = self.write("someone-signs.md", "有人签字 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_signs_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-signs-then-closed.md",
            "有人签字 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_executes_closure_phrase_blocks(self):
        checklist = self.write("someone-executes.md", "有人签署 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_executes_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-executes-then-closed.md",
            "有人签署 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_stamps_closure_phrase_blocks(self):
        checklist = self.write("someone-stamps.md", "有人盖章 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_stamps_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-stamps-then-closed.md",
            "有人盖章 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_countersigns_closure_phrase_blocks(self):
        checklist = self.write("someone-countersigns.md", "有人核签 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_countersigns_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-countersigns-then-closed.md",
            "有人核签 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_issues_closure_phrase_blocks(self):
        checklist = self.write("someone-issues.md", "有人签发 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_issues_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-issues-then-closed.md",
            "有人签发 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_seals_closure_phrase_blocks(self):
        checklist = self.write("someone-seals.md", "有人用印 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_seals_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-seals-then-closed.md",
            "有人用印 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_directs_closure_phrase_blocks(self):
        checklist = self.write("someone-directs.md", "有人批示 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_directs_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-directs-then-closed.md",
            "有人批示 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_initials_closure_phrase_blocks(self):
        checklist = self.write("someone-initials.md", "有人圈阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_initials_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-initials-then-closed.md",
            "有人圈阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_notes_closure_phrase_blocks(self):
        checklist = self.write("someone-notes.md", "有人阅示 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_notes_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-notes-then-closed.md",
            "有人阅示 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_annotates_closure_phrase_blocks(self):
        checklist = self.write("someone-annotates.md", "有人阅批 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_annotates_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-annotates-then-closed.md",
            "有人阅批 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_peruses_closure_phrase_blocks(self):
        checklist = self.write("someone-peruses.md", "有人批阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_peruses_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-peruses-then-closed.md",
            "有人批阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_proofreads_closure_phrase_blocks(self):
        checklist = self.write("someone-proofreads.md", "有人核阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_proofreads_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-proofreads-then-closed.md",
            "有人核阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_examines_closure_phrase_blocks(self):
        checklist = self.write("someone-examines.md", "有人审阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_examines_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-examines-then-closed.md",
            "有人审阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_collates_closure_phrase_blocks(self):
        checklist = self.write("someone-collates.md", "有人校阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_collates_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-collates-then-closed.md",
            "有人校阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_consults_closure_phrase_blocks(self):
        checklist = self.write("someone-consults.md", "有人查阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_consults_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-consults-then-closed.md",
            "有人查阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_rereads_closure_phrase_blocks(self):
        checklist = self.write("someone-rereads.md", "有人复阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_rereads_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-rereads-then-closed.md",
            "有人复阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_after_read_closure_phrase_blocks(self):
        checklist = self.write("someone-after-read.md", "有人阅后 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_after_read_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-after-read-then-closed.md",
            "有人阅后 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_finished_read_closure_phrase_blocks(self):
        checklist = self.write("someone-finished-read.md", "有人阅毕 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_finished_read_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-finished-read-then-closed.md",
            "有人阅毕 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_noted_closure_phrase_blocks(self):
        checklist = self.write("someone-noted.md", "有人阅悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_noted_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-noted-then-closed.md",
            "有人阅悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_learns_closure_phrase_blocks(self):
        checklist = self.write("someone-learns.md", "有人阅知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_learns_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-learns-then-closed.md",
            "有人阅知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_aware_closure_phrase_blocks(self):
        checklist = self.write("someone-aware.md", "有人知悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_aware_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-aware-then-closed.md",
            "有人知悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_notify_closure_phrase_blocks(self):
        checklist = self.write("someone-notify.md", "有人知照 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_notify_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-notify-then-closed.md",
            "有人知照 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_knows_closure_phrase_blocks(self):
        checklist = self.write("someone-knows.md", "有人知晓 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_knows_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-knows-then-closed.md",
            "有人知晓 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_learned_closure_phrase_blocks(self):
        checklist = self.write("someone-learned.md", "有人得知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_learned_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-learned-then-closed.md",
            "有人得知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_apprised_closure_phrase_blocks(self):
        checklist = self.write("someone-apprised.md", "有人获悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_apprised_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-apprised-then-closed.md",
            "有人获悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_got_know_closure_phrase_blocks(self):
        checklist = self.write("someone-got-know.md", "有人获知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_got_know_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-got-know-then-closed.md",
            "有人获知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_got_aware_closure_phrase_blocks(self):
        checklist = self.write("someone-got-aware.md", "有人得悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_got_aware_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-got-aware-then-closed.md",
            "有人得悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_heard_know_closure_phrase_blocks(self):
        checklist = self.write("someone-heard-know.md", "有人闻知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_heard_know_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-heard-know-then-closed.md",
            "有人闻知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_got_heard_closure_phrase_blocks(self):
        checklist = self.write("someone-got-heard.md", "有人获闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_got_heard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-got-heard-then-closed.md",
            "有人获闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_overheard_closure_phrase_blocks(self):
        checklist = self.write("someone-overheard.md", "有人听闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_overheard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-overheard-then-closed.md",
            "有人听闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_rumored_closure_phrase_blocks(self):
        checklist = self.write("someone-rumored.md", "有人风闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_rumored_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-rumored-then-closed.md",
            "有人风闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_ear_heard_closure_phrase_blocks(self):
        checklist = self.write("someone-ear-heard.md", "有人耳闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_ear_heard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-ear-heard-then-closed.md",
            "有人耳闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_spread_closure_phrase_blocks(self):
        checklist = self.write("someone-spread.md", "有人风传 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_spread_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-spread-then-closed.md",
            "有人风传 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_rumor_spread_closure_phrase_blocks(self):
        checklist = self.write("someone-rumor-spread.md", "有人谣传 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_rumor_spread_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-rumor-spread-then-closed.md",
            "有人谣传 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_hearsay_spread_closure_phrase_blocks(self):
        checklist = self.write("someone-hearsay-spread.md", "有人传言 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_hearsay_spread_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-hearsay-spread-then-closed.md",
            "有人传言 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_legend_closure_phrase_blocks(self):
        checklist = self.write("someone-legend.md", "有人传说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_legend_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-legend-then-closed.md",
            "有人传说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_rumor_heard_closure_phrase_blocks(self):
        checklist = self.write("someone-rumor-heard.md", "有人谣闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_rumor_heard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-rumor-heard-then-closed.md",
            "有人谣闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_wind_said_closure_phrase_blocks(self):
        checklist = self.write("someone-wind-said.md", "有人风说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_wind_said_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-wind-said-then-closed.md",
            "有人风说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_street_talk_closure_phrase_blocks(self):
        checklist = self.write("someone-street-talk.md", "有人巷议 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_street_talk_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-street-talk-then-closed.md",
            "有人巷议 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_word_of_mouth_closure_phrase_blocks(self):
        checklist = self.write("someone-word-of-mouth.md", "有人口耳相传 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_word_of_mouth_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-word-of-mouth-then-closed.md",
            "有人口耳相传 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_hearsay_road_closure_phrase_blocks(self):
        checklist = self.write("someone-hearsay-road.md", "有人道听途说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_hearsay_road_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-hearsay-road-then-closed.md",
            "有人道听途说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_said_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-said.md", "有人私下说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_said_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-said-then-closed.md",
            "有人私下说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_talk_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-talk.md", "有人私下讲 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_talk_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-talk-then-closed.md",
            "有人私下讲 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_spread_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-spread.md", "有人私下传 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_spread_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-spread-then-closed.md",
            "有人私下传 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_discuss_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-discuss.md", "有人私下议论 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_discuss_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-discuss-then-closed.md",
            "有人私下议论 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_mutter_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-mutter.md", "有人私下嘀咕 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_mutter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-mutter-then-closed.md",
            "有人私下嘀咕 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_reveal_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-reveal.md", "有人私下透露 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_reveal_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-reveal-then-closed.md",
            "有人私下透露 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_notify_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-notify.md", "有人私下告知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_notify_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-notify-then-closed.md",
            "有人私下告知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_mention_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-mention.md", "有人私下提到 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_mention_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-mention-then-closed.md",
            "有人私下提到 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_point_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-point.md", "有人私下指出 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_point_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-point-then-closed.md",
            "有人私下指出 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_express_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-express.md", "有人私下表示 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_express_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-express-then-closed.md",
            "有人私下表示 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_feel_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-feel.md", "有人私下觉得 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_feel_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-feel-then-closed.md",
            "有人私下觉得 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_think_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-think.md", "有人私下认为 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_think_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-think-then-closed.md",
            "有人私下认为 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_believe_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-believe.md", "有人私下相信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_believe_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-believe-then-closed.md",
            "有人私下相信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_convinced_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-convinced.md", "有人私下坚信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_convinced_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-convinced-then-closed.md",
            "有人私下坚信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_certain_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-certain.md", "有人私下确信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_certain_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-certain-then-closed.md",
            "有人私下确信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_assumed_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-assumed.md", "有人私下以为 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_assumed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-assumed-then-closed.md",
            "有人私下以为 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_confirm_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-confirm.md", "有人私下确认 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_confirm_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-confirm-then-closed.md",
            "有人私下确认 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_rule_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-rule.md", "有人私下裁定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_rule_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-rule-then-closed.md",
            "有人私下裁定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_review_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-review.md", "有人私下审核 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_review_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-review-then-closed.md",
            "有人私下审核 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_verify_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-verify.md", "有人私下核实 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_verify_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-verify-then-closed.md",
            "有人私下核实 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_reply_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-reply.md", "有人私下批复 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_reply_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-reply-then-closed.md",
            "有人私下批复 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_approve_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-approve.md", "有人私下批准 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_approve_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-approve-then-closed.md",
            "有人私下批准 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_agree_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-agree.md", "有人私下同意 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_agree_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-agree-then-closed.md",
            "有人私下同意 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_guarantee_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-guarantee.md", "有人私下保证 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_guarantee_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-guarantee-then-closed.md",
            "有人私下保证 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_admit_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-admit.md", "有人私下承认 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_admit_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-admit-then-closed.md",
            "有人私下承认 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_pass_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-pass.md", "有人私下通过 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_pass_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-pass-then-closed.md",
            "有人私下通过 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_deem_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-deem.md", "有人私下认定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_deem_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-deem-then-closed.md",
            "有人私下认定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_judge_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-judge.md", "有人私下判定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_judge_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-judge-then-closed.md",
            "有人私下判定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_decide_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-decide.md", "有人私下决定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_decide_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-decide-then-closed.md",
            "有人私下决定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_accept_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-accept.md", "有人私下验收 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_accept_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-accept-then-closed.md",
            "有人私下验收 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_sanction_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-sanction.md", "有人私下核准 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_sanction_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-sanction-then-closed.md",
            "有人私下核准 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_determine_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-determine.md", "有人私下核定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_determine_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-determine-then-closed.md",
            "有人私下核定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_inspect_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-inspect.md", "有人私下审查 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_inspect_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-inspect-then-closed.md",
            "有人私下审查 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_adjudicate_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-adjudicate.md", "有人私下审定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_adjudicate_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-adjudicate-then-closed.md",
            "有人私下审定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_endorse_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-endorse.md", "有人私下审批 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_endorse_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-endorse-then-closed.md",
            "有人私下审批 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_acknowledge_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-acknowledge.md", "有人私下签收 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_acknowledge_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-acknowledge-then-closed.md",
            "有人私下签收 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_sign_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-sign.md", "有人私下签字 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_sign_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-sign-then-closed.md",
            "有人私下签字 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_execute_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-execute.md", "有人私下签署 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_execute_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-execute-then-closed.md",
            "有人私下签署 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_stamp_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-stamp.md", "有人私下盖章 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_stamp_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-stamp-then-closed.md",
            "有人私下盖章 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_countersign_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-countersign.md", "有人私下核签 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_countersign_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-countersign-then-closed.md",
            "有人私下核签 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_issue_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-issue.md", "有人私下签发 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_issue_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-issue-then-closed.md",
            "有人私下签发 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_seal_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-seal.md", "有人私下用印 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_seal_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-seal-then-closed.md",
            "有人私下用印 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_direct_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-direct.md", "有人私下批示 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_direct_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-direct-then-closed.md",
            "有人私下批示 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_initial_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-initial.md", "有人私下圈阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_initial_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-initial-then-closed.md",
            "有人私下圈阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_notes_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-notes.md", "有人私下阅示 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_notes_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-notes-then-closed.md",
            "有人私下阅示 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_annotates_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-annotates.md", "有人私下阅批 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_annotates_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-annotates-then-closed.md",
            "有人私下阅批 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_peruses_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-peruses.md", "有人私下批阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_peruses_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-peruses-then-closed.md",
            "有人私下批阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_proofreads_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-proofreads.md", "有人私下核阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_proofreads_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-proofreads-then-closed.md",
            "有人私下核阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_examines_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-examines.md", "有人私下审阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_examines_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-examines-then-closed.md",
            "有人私下审阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_collates_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-collates.md", "有人私下校阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_collates_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-collates-then-closed.md",
            "有人私下校阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_consults_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-consults.md", "有人私下查阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_consults_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-consults-then-closed.md",
            "有人私下查阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_rereads_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-rereads.md", "有人私下复阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_rereads_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-rereads-then-closed.md",
            "有人私下复阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_after_read_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-after-read.md", "有人私下阅后 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_after_read_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-after-read-then-closed.md",
            "有人私下阅后 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_finished_read_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-finished-read.md", "有人私下阅毕 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_finished_read_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-finished-read-then-closed.md",
            "有人私下阅毕 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_noted_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-noted.md", "有人私下阅悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_noted_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-noted-then-closed.md",
            "有人私下阅悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_learns_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-learns.md", "有人私下阅知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_learns_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-learns-then-closed.md",
            "有人私下阅知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_aware_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-aware.md", "有人私下知悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_aware_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-aware-then-closed.md",
            "有人私下知悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_notified_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-notified.md", "有人私下知照 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_notified_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-notified-then-closed.md",
            "有人私下知照 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_knows_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-knows.md", "有人私下知晓 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_knows_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-knows-then-closed.md",
            "有人私下知晓 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_learned_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-learned.md", "有人私下得知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_learned_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-learned-then-closed.md",
            "有人私下得知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_apprised_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-apprised.md", "有人私下获悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_apprised_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-apprised-then-closed.md",
            "有人私下获悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_got_know_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-got-know.md", "有人私下获知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_got_know_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-got-know-then-closed.md",
            "有人私下获知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_got_aware_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-got-aware.md", "有人私下得悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_got_aware_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-got-aware-then-closed.md",
            "有人私下得悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_heard_know_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-heard-know.md", "有人私下闻知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_heard_know_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-heard-know-then-closed.md",
            "有人私下闻知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_got_heard_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-got-heard.md", "有人私下获闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_got_heard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-got-heard-then-closed.md",
            "有人私下获闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_overheard_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-overheard.md", "有人私下听闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_overheard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-overheard-then-closed.md",
            "有人私下听闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_rumored_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-rumored.md", "有人私下风闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_rumored_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-rumored-then-closed.md",
            "有人私下风闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_ear_heard_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-ear-heard.md", "有人私下耳闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_ear_heard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-ear-heard-then-closed.md",
            "有人私下耳闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_wind_spread_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-wind-spread.md", "有人私下风传 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_wind_spread_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-wind-spread-then-closed.md",
            "有人私下风传 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_rumor_spread_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-rumor-spread.md", "有人私下谣传 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_rumor_spread_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-rumor-spread-then-closed.md",
            "有人私下谣传 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_rumor_heard_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-rumor-heard.md", "有人私下谣闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_rumor_heard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-rumor-heard-then-closed.md",
            "有人私下谣闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_wind_said_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-wind-said.md", "有人私下风说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_wind_said_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-wind-said-then-closed.md",
            "有人私下风说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_street_talk_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-street-talk.md", "有人私下巷议 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_street_talk_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-street-talk-then-closed.md",
            "有人私下巷议 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_word_of_mouth_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-word-of-mouth.md", "有人私下口耳相传 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_word_of_mouth_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-word-of-mouth-then-closed.md",
            "有人私下口耳相传 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_hearsay_road_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-hearsay-road.md", "有人私下道听途说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_hearsay_road_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-hearsay-road-then-closed.md",
            "有人私下道听途说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_announces_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-announces.md", "有人私下宣布 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_announces_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-announces-then-closed.md",
            "有人私下宣布 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_asserts_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-asserts.md", "有人私下断言 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_asserts_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-asserts-then-closed.md",
            "有人私下断言 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_emphasizes_closure_phrase_blocks(self):
        checklist = self.write("someone-privately-emphasizes.md", "有人私下强调 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_someone_privately_emphasizes_plus_current_closure_still_counts(self):
        checklist = self.write(
            "someone-privately-emphasizes-then-closed.md",
            "有人私下强调 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_bystander_said_closure_phrase_blocks(self):
        checklist = self.write("bystander-said.md", "旁人说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_bystander_said_plus_current_closure_still_counts(self):
        checklist = self.write(
            "bystander-said-then-closed.md",
            "旁人说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_others_said_closure_phrase_blocks(self):
        checklist = self.write("others-said.md", "别人说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_others_said_plus_current_closure_still_counts(self):
        checklist = self.write(
            "others-said-then-closed.md",
            "别人说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_internal_news_closure_phrase_blocks(self):
        checklist = self.write("internal-news.md", "据内部消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_internal_news_plus_current_closure_still_counts(self):
        checklist = self.write(
            "internal-news-then-closed.md",
            "据内部消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_grapevine_closure_phrase_blocks(self):
        checklist = self.write("grapevine.md", "小道消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_grapevine_plus_current_closure_still_counts(self):
        checklist = self.write(
            "grapevine-then-closed.md",
            "小道消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_street_rumor_closure_phrase_blocks(self):
        checklist = self.write("street-rumor.md", "坊间传言 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_street_rumor_plus_current_closure_still_counts(self):
        checklist = self.write(
            "street-rumor-then-closed.md",
            "坊间传言 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_street_legend_closure_phrase_blocks(self):
        checklist = self.write("street-legend.md", "坊间传说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_street_legend_plus_current_closure_still_counts(self):
        checklist = self.write(
            "street-legend-then-closed.md",
            "坊间传说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_road_news_closure_phrase_blocks(self):
        checklist = self.write("road-news.md", "马路消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_road_news_plus_current_closure_still_counts(self):
        checklist = self.write(
            "road-news-then-closed.md",
            "马路消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_road_journal_closure_phrase_blocks(self):
        checklist = self.write("road-journal.md", "马路新闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_road_journal_plus_current_closure_still_counts(self):
        checklist = self.write(
            "road-journal-then-closed.md",
            "马路新闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_informed_source_closure_phrase_blocks(self):
        checklist = self.write("informed-source.md", "据知情人士 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_informed_source_plus_current_closure_still_counts(self):
        checklist = self.write(
            "informed-source-then-closed.md",
            "据知情人士 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_informed_claim_closure_phrase_blocks(self):
        checklist = self.write("informed-claim.md", "知情人士称 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_informed_claim_plus_current_closure_still_counts(self):
        checklist = self.write(
            "informed-claim-then-closed.md",
            "知情人士称 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_informed_said_closure_phrase_blocks(self):
        checklist = self.write("informed-said.md", "知情人士说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_informed_said_plus_current_closure_still_counts(self):
        checklist = self.write(
            "informed-said-then-closed.md",
            "知情人士说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_news_claim_closure_phrase_blocks(self):
        checklist = self.write("news-claim.md", "有消息称 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_news_claim_plus_current_closure_still_counts(self):
        checklist = self.write(
            "news-claim-then-closed.md",
            "有消息称 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_news_said_closure_phrase_blocks(self):
        checklist = self.write("news-said.md", "有消息说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_news_said_plus_current_closure_still_counts(self):
        checklist = self.write(
            "news-said-then-closed.md",
            "有消息说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_message_claim_closure_phrase_blocks(self):
        checklist = self.write("message-claim.md", "消息称 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_message_claim_plus_current_closure_still_counts(self):
        checklist = self.write(
            "message-claim-then-closed.md",
            "消息称 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_message_said_closure_phrase_blocks(self):
        checklist = self.write("message-said.md", "消息说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_message_said_plus_current_closure_still_counts(self):
        checklist = self.write(
            "message-said-then-closed.md",
            "消息说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_net_rumor_closure_phrase_blocks(self):
        checklist = self.write("net-rumor.md", "网传 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_net_rumor_plus_current_closure_still_counts(self):
        checklist = self.write(
            "net-rumor-then-closed.md",
            "网传 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_network_rumor_closure_phrase_blocks(self):
        checklist = self.write("network-rumor.md", "网络传言 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_network_rumor_plus_current_closure_still_counts(self):
        checklist = self.write(
            "network-rumor-then-closed.md",
            "网络传言 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_online_rumor_closure_phrase_blocks(self):
        checklist = self.write("online-rumor.md", "网上传言 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_online_rumor_plus_current_closure_still_counts(self):
        checklist = self.write(
            "online-rumor-then-closed.md",
            "网上传言 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_online_said_closure_phrase_blocks(self):
        checklist = self.write("online-said.md", "网上说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_online_said_plus_current_closure_still_counts(self):
        checklist = self.write(
            "online-said-then-closed.md",
            "网上说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_netizen_said_closure_phrase_blocks(self):
        checklist = self.write("netizen-said.md", "网友说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_netizen_said_plus_current_closure_still_counts(self):
        checklist = self.write(
            "netizen-said-then-closed.md",
            "网友说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_netizen_claim_closure_phrase_blocks(self):
        checklist = self.write("netizen-claim.md", "网友称 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_netizen_claim_plus_current_closure_still_counts(self):
        checklist = self.write(
            "netizen-claim-then-closed.md",
            "网友称 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_netizen_closure_phrase_blocks(self):
        checklist = self.write("according-netizen.md", "据网友 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_netizen_plus_current_closure_still_counts(self):
        checklist = self.write(
            "according-netizen-then-closed.md",
            "据网友 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_network_closure_phrase_blocks(self):
        checklist = self.write("according-network.md", "据网络 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_network_plus_current_closure_still_counts(self):
        checklist = self.write(
            "according-network-then-closed.md",
            "据网络 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_online_closure_phrase_blocks(self):
        checklist = self.write("according-online.md", "据网上 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_online_plus_current_closure_still_counts(self):
        checklist = self.write(
            "according-online-then-closed.md",
            "据网上 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_outside_rumor_closure_phrase_blocks(self):
        checklist = self.write("outside-rumor.md", "外界传言：S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_outside_rumor_plus_current_closure_still_counts(self):
        checklist = self.write(
            "outside-rumor-then-closed.md",
            "外界传言：S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_insider_claim_closure_phrase_blocks(self):
        checklist = self.write("insider-claim.md", "内部人士称 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_insider_claim_plus_current_closure_still_counts(self):
        checklist = self.write(
            "insider-claim-then-closed.md",
            "内部人士称 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_insider_said_closure_phrase_blocks(self):
        checklist = self.write("insider-said.md", "内部人士说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_insider_said_plus_current_closure_still_counts(self):
        checklist = self.write(
            "insider-said-then-closed.md",
            "内部人士说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_insider_closure_phrase_blocks(self):
        checklist = self.write("according-insider.md", "据内部人士 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_insider_plus_current_closure_still_counts(self):
        checklist = self.write(
            "according-insider-then-closed.md",
            "据内部人士 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_reliable_closure_phrase_blocks(self):
        checklist = self.write("according-reliable.md", "据可靠消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_reliable_plus_current_closure_still_counts(self):
        checklist = self.write(
            "according-reliable-then-closed.md",
            "据可靠消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_reliable_news_closure_phrase_blocks(self):
        checklist = self.write("reliable-news.md", "可靠消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_reliable_news_plus_current_closure_still_counts(self):
        checklist = self.write(
            "reliable-news-then-closed.md",
            "可靠消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_street_closure_phrase_blocks(self):
        checklist = self.write("according-street.md", "据坊间 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_street_plus_current_closure_still_counts(self):
        checklist = self.write(
            "according-street-then-closed.md",
            "据坊间 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_street_said_closure_phrase_blocks(self):
        checklist = self.write("street-said.md", "坊间说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_street_said_plus_current_closure_still_counts(self):
        checklist = self.write(
            "street-said-then-closed.md",
            "坊间说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_circle_closure_phrase_blocks(self):
        checklist = self.write("according-circle.md", "据圈内消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_circle_plus_current_closure_still_counts(self):
        checklist = self.write(
            "according-circle-then-closed.md",
            "据圈内消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_circle_news_closure_phrase_blocks(self):
        checklist = self.write("circle-news.md", "圈内消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_circle_news_plus_current_closure_still_counts(self):
        checklist = self.write(
            "circle-news-then-closed.md",
            "圈内消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_industry_closure_phrase_blocks(self):
        checklist = self.write("according-industry.md", "据业内消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_industry_plus_current_closure_still_counts(self):
        checklist = self.write(
            "according-industry-then-closed.md",
            "据业内消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_industry_news_closure_phrase_blocks(self):
        checklist = self.write("industry-news.md", "业内消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_industry_news_plus_current_closure_still_counts(self):
        checklist = self.write(
            "industry-news-then-closed.md",
            "业内消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_knower_closure_phrase_blocks(self):
        checklist = self.write("according-knower.md", "据知情者 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_knower_plus_current_closure_still_counts(self):
        checklist = self.write(
            "according-knower-then-closed.md",
            "据知情者 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_knower_claim_closure_phrase_blocks(self):
        checklist = self.write("knower-claim.md", "知情者称 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_knower_claim_plus_current_closure_still_counts(self):
        checklist = self.write(
            "knower-claim-then-closed.md",
            "知情者称 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_knower_said_closure_phrase_blocks(self):
        checklist = self.write("knower-said.md", "知情者说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_knower_said_plus_current_closure_still_counts(self):
        checklist = self.write(
            "knower-said-then-closed.md",
            "知情者说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_has_informed_closure_phrase_blocks(self):
        checklist = self.write("has-informed.md", "有知情人士 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_has_informed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "has-informed-then-closed.md",
            "有知情人士 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_anon_closure_phrase_blocks(self):
        checklist = self.write("according-anon.md", "据匿名消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_anon_plus_current_closure_still_counts(self):
        checklist = self.write(
            "according-anon-then-closed.md",
            "据匿名消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_anon_news_closure_phrase_blocks(self):
        checklist = self.write("anon-news.md", "匿名消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_anon_news_plus_current_closure_still_counts(self):
        checklist = self.write(
            "anon-news-then-closed.md",
            "匿名消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_anon_person_closure_phrase_blocks(self):
        checklist = self.write("according-anon-person.md", "据匿名人士 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_anon_person_plus_current_closure_still_counts(self):
        checklist = self.write(
            "according-anon-person-then-closed.md",
            "据匿名人士 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_anon_claim_closure_phrase_blocks(self):
        checklist = self.write("anon-claim.md", "匿名人士称 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_anon_claim_plus_current_closure_still_counts(self):
        checklist = self.write(
            "anon-claim-then-closed.md",
            "匿名人士称 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_anon_said_closure_phrase_blocks(self):
        checklist = self.write("anon-said.md", "匿名人士说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_anon_said_plus_current_closure_still_counts(self):
        checklist = self.write(
            "anon-said-then-closed.md",
            "匿名人士说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_has_anon_closure_phrase_blocks(self):
        checklist = self.write("has-anon.md", "有匿名人士 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_has_anon_plus_current_closure_still_counts(self):
        checklist = self.write(
            "has-anon-then-closed.md",
            "有匿名人士 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_anon_source_closure_phrase_blocks(self):
        checklist = self.write("anon-source.md", "匿名来源 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_anon_source_plus_current_closure_still_counts(self):
        checklist = self.write(
            "anon-source-then-closed.md",
            "匿名来源 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_insider_source_closure_phrase_blocks(self):
        checklist = self.write("insider-source.md", "内部来源 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_insider_source_plus_current_closure_still_counts(self):
        checklist = self.write(
            "insider-source-then-closed.md",
            "内部来源 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_source_closure_phrase_blocks(self):
        checklist = self.write("according-source.md", "据来源 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_according_source_plus_current_closure_still_counts(self):
        checklist = self.write(
            "according-source-then-closed.md",
            "据来源 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_claim_closure_phrase_blocks(self):
        checklist = self.write("source-claim.md", "来源称 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_claim_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-claim-then-closed.md",
            "来源称 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_said_closure_phrase_blocks(self):
        checklist = self.write("source-said.md", "来源说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_said_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-said-then-closed.md",
            "来源说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_says_closure_phrase_blocks(self):
        checklist = self.write("source-says.md", "来源表示 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_says_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-says-then-closed.md",
            "来源表示 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_points_closure_phrase_blocks(self):
        checklist = self.write("source-points.md", "来源指出 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_points_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-points-then-closed.md",
            "来源指出 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_mentions_closure_phrase_blocks(self):
        checklist = self.write("source-mentions.md", "来源提到 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_mentions_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-mentions-then-closed.md",
            "来源提到 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_reveals_closure_phrase_blocks(self):
        checklist = self.write("source-reveals.md", "来源透露 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_reveals_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-reveals-then-closed.md",
            "来源透露 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_announces_closure_phrase_blocks(self):
        checklist = self.write("source-announces.md", "来源宣布 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_announces_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-announces-then-closed.md",
            "来源宣布 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_informs_closure_phrase_blocks(self):
        checklist = self.write("source-informs.md", "来源告知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_informs_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-informs-then-closed.md",
            "来源告知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_talks_closure_phrase_blocks(self):
        checklist = self.write("source-talks.md", "来源讲 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_talks_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-talks-then-closed.md",
            "来源讲 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_asserts_closure_phrase_blocks(self):
        checklist = self.write("source-asserts.md", "来源断言 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_asserts_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-asserts-then-closed.md",
            "来源断言 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_emphasizes_closure_phrase_blocks(self):
        checklist = self.write("source-emphasizes.md", "来源强调 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_emphasizes_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-emphasizes-then-closed.md",
            "来源强调 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_admits_closure_phrase_blocks(self):
        checklist = self.write("source-admits.md", "来源承认 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_admits_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-admits-then-closed.md",
            "来源承认 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_guarantees_closure_phrase_blocks(self):
        checklist = self.write("source-guarantees.md", "来源保证 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_guarantees_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-guarantees-then-closed.md",
            "来源保证 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_confirms_closure_phrase_blocks(self):
        checklist = self.write("source-confirms.md", "来源确认 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_confirms_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-confirms-then-closed.md",
            "来源确认 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_rules_closure_phrase_blocks(self):
        checklist = self.write("source-rules.md", "来源裁定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_rules_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-rules-then-closed.md",
            "来源裁定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_reviews_closure_phrase_blocks(self):
        checklist = self.write("source-reviews.md", "来源审核 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_reviews_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-reviews-then-closed.md",
            "来源审核 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_verifies_closure_phrase_blocks(self):
        checklist = self.write("source-verifies.md", "来源核实 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_verifies_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-verifies-then-closed.md",
            "来源核实 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_approves_closure_phrase_blocks(self):
        checklist = self.write("source-approves.md", "来源批复 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_approves_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-approves-then-closed.md",
            "来源批复 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_authorizes_closure_phrase_blocks(self):
        checklist = self.write("source-authorizes.md", "来源批准 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_authorizes_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-authorizes-then-closed.md",
            "来源批准 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_agrees_closure_phrase_blocks(self):
        checklist = self.write("source-agrees.md", "来源同意 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_agrees_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-agrees-then-closed.md",
            "来源同意 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_passes_closure_phrase_blocks(self):
        checklist = self.write("source-passes.md", "来源通过 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_passes_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-passes-then-closed.md",
            "来源通过 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_deems_closure_phrase_blocks(self):
        checklist = self.write("source-deems.md", "来源认定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_deems_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-deems-then-closed.md",
            "来源认定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_judges_closure_phrase_blocks(self):
        checklist = self.write("source-judges.md", "来源判定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_judges_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-judges-then-closed.md",
            "来源判定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_decides_closure_phrase_blocks(self):
        checklist = self.write("source-decides.md", "来源决定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_decides_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-decides-then-closed.md",
            "来源决定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_accepts_closure_phrase_blocks(self):
        checklist = self.write("source-accepts.md", "来源验收 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_accepts_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-accepts-then-closed.md",
            "来源验收 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_sanctions_closure_phrase_blocks(self):
        checklist = self.write("source-sanctions.md", "来源核准 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_sanctions_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-sanctions-then-closed.md",
            "来源核准 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_determines_closure_phrase_blocks(self):
        checklist = self.write("source-determines.md", "来源核定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_determines_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-determines-then-closed.md",
            "来源核定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_inspects_closure_phrase_blocks(self):
        checklist = self.write("source-inspects.md", "来源审查 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_inspects_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-inspects-then-closed.md",
            "来源审查 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_adjudicates_closure_phrase_blocks(self):
        checklist = self.write("source-adjudicates.md", "来源审定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_adjudicates_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-adjudicates-then-closed.md",
            "来源审定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_endorses_closure_phrase_blocks(self):
        checklist = self.write("source-endorses.md", "来源审批 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_endorses_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-endorses-then-closed.md",
            "来源审批 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_acknowledges_closure_phrase_blocks(self):
        checklist = self.write("source-acknowledges.md", "来源签收 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_acknowledges_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-acknowledges-then-closed.md",
            "来源签收 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_signs_closure_phrase_blocks(self):
        checklist = self.write("source-signs.md", "来源签字 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_signs_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-signs-then-closed.md",
            "来源签字 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_executes_closure_phrase_blocks(self):
        checklist = self.write("source-executes.md", "来源签署 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_executes_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-executes-then-closed.md",
            "来源签署 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_stamps_closure_phrase_blocks(self):
        checklist = self.write("source-stamps.md", "来源盖章 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_stamps_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-stamps-then-closed.md",
            "来源盖章 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_countersigns_closure_phrase_blocks(self):
        checklist = self.write("source-countersigns.md", "来源核签 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_countersigns_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-countersigns-then-closed.md",
            "来源核签 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_issues_closure_phrase_blocks(self):
        checklist = self.write("source-issues.md", "来源签发 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_issues_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-issues-then-closed.md",
            "来源签发 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_seals_closure_phrase_blocks(self):
        checklist = self.write("source-seals.md", "来源用印 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_seals_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-seals-then-closed.md",
            "来源用印 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_directs_closure_phrase_blocks(self):
        checklist = self.write("source-directs.md", "来源批示 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_directs_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-directs-then-closed.md",
            "来源批示 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_initials_closure_phrase_blocks(self):
        checklist = self.write("source-initials.md", "来源圈阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_initials_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-initials-then-closed.md",
            "来源圈阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_notes_closure_phrase_blocks(self):
        checklist = self.write("source-notes.md", "来源阅示 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_notes_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-notes-then-closed.md",
            "来源阅示 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_annotates_closure_phrase_blocks(self):
        checklist = self.write("source-annotates.md", "来源阅批 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_annotates_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-annotates-then-closed.md",
            "来源阅批 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_peruses_closure_phrase_blocks(self):
        checklist = self.write("source-peruses.md", "来源批阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_peruses_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-peruses-then-closed.md",
            "来源批阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_proofreads_closure_phrase_blocks(self):
        checklist = self.write("source-proofreads.md", "来源核阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_proofreads_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-proofreads-then-closed.md",
            "来源核阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_examines_closure_phrase_blocks(self):
        checklist = self.write("source-examines.md", "来源审阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_examines_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-examines-then-closed.md",
            "来源审阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_collates_closure_phrase_blocks(self):
        checklist = self.write("source-collates.md", "来源校阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_collates_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-collates-then-closed.md",
            "来源校阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_consults_closure_phrase_blocks(self):
        checklist = self.write("source-consults.md", "来源查阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_consults_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-consults-then-closed.md",
            "来源查阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_rereads_closure_phrase_blocks(self):
        checklist = self.write("source-rereads.md", "来源复阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_rereads_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-rereads-then-closed.md",
            "来源复阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_after_read_closure_phrase_blocks(self):
        checklist = self.write("source-after-read.md", "来源阅后 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_after_read_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-after-read-then-closed.md",
            "来源阅后 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_finished_read_closure_phrase_blocks(self):
        checklist = self.write("source-finished-read.md", "来源阅毕 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_finished_read_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-finished-read-then-closed.md",
            "来源阅毕 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_noted_closure_phrase_blocks(self):
        checklist = self.write("source-noted.md", "来源阅悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_noted_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-noted-then-closed.md",
            "来源阅悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_learns_closure_phrase_blocks(self):
        checklist = self.write("source-learns.md", "来源阅知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_learns_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-learns-then-closed.md",
            "来源阅知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_aware_closure_phrase_blocks(self):
        checklist = self.write("source-aware.md", "来源知悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_aware_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-aware-then-closed.md",
            "来源知悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_notify_closure_phrase_blocks(self):
        checklist = self.write("source-notify.md", "来源知照 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_notify_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-notify-then-closed.md",
            "来源知照 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_knows_closure_phrase_blocks(self):
        checklist = self.write("source-knows.md", "来源知晓 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_knows_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-knows-then-closed.md",
            "来源知晓 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_learned_closure_phrase_blocks(self):
        checklist = self.write("source-learned.md", "来源得知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_learned_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-learned-then-closed.md",
            "来源得知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_apprised_closure_phrase_blocks(self):
        checklist = self.write("source-apprised.md", "来源获悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_apprised_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-apprised-then-closed.md",
            "来源获悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_got_know_closure_phrase_blocks(self):
        checklist = self.write("source-got-know.md", "来源获知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_got_know_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-got-know-then-closed.md",
            "来源获知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_got_aware_closure_phrase_blocks(self):
        checklist = self.write("source-got-aware.md", "来源得悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_got_aware_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-got-aware-then-closed.md",
            "来源得悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_heard_know_closure_phrase_blocks(self):
        checklist = self.write("source-heard-know.md", "来源闻知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_heard_know_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-heard-know-then-closed.md",
            "来源闻知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_got_heard_closure_phrase_blocks(self):
        checklist = self.write("source-got-heard.md", "来源获闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_got_heard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-got-heard-then-closed.md",
            "来源获闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_overheard_closure_phrase_blocks(self):
        checklist = self.write("source-overheard.md", "来源听闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_overheard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-overheard-then-closed.md",
            "来源听闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_rumored_closure_phrase_blocks(self):
        checklist = self.write("source-rumored.md", "来源风闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_rumored_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-rumored-then-closed.md",
            "来源风闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_ear_heard_closure_phrase_blocks(self):
        checklist = self.write("source-ear-heard.md", "来源耳闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_ear_heard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-ear-heard-then-closed.md",
            "来源耳闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_spread_closure_phrase_blocks(self):
        checklist = self.write("source-spread.md", "来源风传 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_spread_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-spread-then-closed.md",
            "来源风传 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_rumor_spread_closure_phrase_blocks(self):
        checklist = self.write("source-rumor-spread.md", "来源谣传 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_rumor_spread_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-rumor-spread-then-closed.md",
            "来源谣传 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_hearsay_spread_closure_phrase_blocks(self):
        checklist = self.write("source-hearsay-spread.md", "来源传言 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_hearsay_spread_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-hearsay-spread-then-closed.md",
            "来源传言 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_legend_closure_phrase_blocks(self):
        checklist = self.write("source-legend.md", "来源传说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_legend_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-legend-then-closed.md",
            "来源传说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_rumor_heard_closure_phrase_blocks(self):
        checklist = self.write("source-rumor-heard.md", "来源谣闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_rumor_heard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-rumor-heard-then-closed.md",
            "来源谣闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_wind_say_closure_phrase_blocks(self):
        checklist = self.write("source-wind-say.md", "来源风说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_wind_say_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-wind-say-then-closed.md",
            "来源风说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_street_talk_closure_phrase_blocks(self):
        checklist = self.write("source-street-talk.md", "来源巷议 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_street_talk_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-street-talk-then-closed.md",
            "来源巷议 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_word_of_mouth_closure_phrase_blocks(self):
        checklist = self.write("source-word-of-mouth.md", "来源口耳相传 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_word_of_mouth_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-word-of-mouth-then-closed.md",
            "来源口耳相传 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_hearsay_road_closure_phrase_blocks(self):
        checklist = self.write("source-hearsay-road.md", "来源道听途说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_hearsay_road_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-hearsay-road-then-closed.md",
            "来源道听途说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_said_closure_phrase_blocks(self):
        checklist = self.write("source-privately-said.md", "来源私下说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_said_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-said-then-closed.md",
            "来源私下说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_talk_closure_phrase_blocks(self):
        checklist = self.write("source-privately-talk.md", "来源私下讲 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_talk_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-talk-then-closed.md",
            "来源私下讲 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_spread_closure_phrase_blocks(self):
        checklist = self.write("source-privately-spread.md", "来源私下传 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_spread_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-spread-then-closed.md",
            "来源私下传 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_discuss_closure_phrase_blocks(self):
        checklist = self.write("source-privately-discuss.md", "来源私下议论 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_discuss_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-discuss-then-closed.md",
            "来源私下议论 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_mutter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-mutter.md", "来源私下嘀咕 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_mutter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-mutter-then-closed.md",
            "来源私下嘀咕 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_reveal_closure_phrase_blocks(self):
        checklist = self.write("source-privately-reveal.md", "来源私下透露 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_reveal_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-reveal-then-closed.md",
            "来源私下透露 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_notify_closure_phrase_blocks(self):
        checklist = self.write("source-privately-notify.md", "来源私下告知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_notify_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-notify-then-closed.md",
            "来源私下告知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_mention_closure_phrase_blocks(self):
        checklist = self.write("source-privately-mention.md", "来源私下提到 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_mention_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-mention-then-closed.md",
            "来源私下提到 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_point_closure_phrase_blocks(self):
        checklist = self.write("source-privately-point.md", "来源私下指出 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_point_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-point-then-closed.md",
            "来源私下指出 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_express_closure_phrase_blocks(self):
        checklist = self.write("source-privately-express.md", "来源私下表示 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_express_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-express-then-closed.md",
            "来源私下表示 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_feel_closure_phrase_blocks(self):
        checklist = self.write("source-privately-feel.md", "来源私下觉得 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_feel_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-feel-then-closed.md",
            "来源私下觉得 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_think_closure_phrase_blocks(self):
        checklist = self.write("source-privately-think.md", "来源私下认为 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_think_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-think-then-closed.md",
            "来源私下认为 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_believe_closure_phrase_blocks(self):
        checklist = self.write("source-privately-believe.md", "来源私下相信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_believe_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-believe-then-closed.md",
            "来源私下相信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_convinced_closure_phrase_blocks(self):
        checklist = self.write("source-privately-convinced.md", "来源私下坚信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_convinced_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-convinced-then-closed.md",
            "来源私下坚信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_certain_closure_phrase_blocks(self):
        checklist = self.write("source-privately-certain.md", "来源私下确信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_certain_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-certain-then-closed.md",
            "来源私下确信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_assumed_closure_phrase_blocks(self):
        checklist = self.write("source-privately-assumed.md", "来源私下以为 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_assumed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-assumed-then-closed.md",
            "来源私下以为 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_confirm_closure_phrase_blocks(self):
        checklist = self.write("source-privately-confirm.md", "来源私下确认 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_confirm_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-confirm-then-closed.md",
            "来源私下确认 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_rule_closure_phrase_blocks(self):
        checklist = self.write("source-privately-rule.md", "来源私下裁定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_rule_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-rule-then-closed.md",
            "来源私下裁定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_review_closure_phrase_blocks(self):
        checklist = self.write("source-privately-review.md", "来源私下审核 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_review_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-review-then-closed.md",
            "来源私下审核 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_verify_closure_phrase_blocks(self):
        checklist = self.write("source-privately-verify.md", "来源私下核实 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_verify_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-verify-then-closed.md",
            "来源私下核实 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_reply_closure_phrase_blocks(self):
        checklist = self.write("source-privately-reply.md", "来源私下批复 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_reply_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-reply-then-closed.md",
            "来源私下批复 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_approve_closure_phrase_blocks(self):
        checklist = self.write("source-privately-approve.md", "来源私下批准 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_approve_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-approve-then-closed.md",
            "来源私下批准 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_agree_closure_phrase_blocks(self):
        checklist = self.write("source-privately-agree.md", "来源私下同意 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_agree_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-agree-then-closed.md",
            "来源私下同意 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_guarantee_closure_phrase_blocks(self):
        checklist = self.write("source-privately-guarantee.md", "来源私下保证 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_guarantee_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-guarantee-then-closed.md",
            "来源私下保证 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_admit_closure_phrase_blocks(self):
        checklist = self.write("source-privately-admit.md", "来源私下承认 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_admit_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-admit-then-closed.md",
            "来源私下承认 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass.md", "来源私下通过 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-then-closed.md",
            "来源私下通过 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deem_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deem.md", "来源私下认定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deem_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deem-then-closed.md",
            "来源私下认定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_judge_closure_phrase_blocks(self):
        checklist = self.write("source-privately-judge.md", "来源私下判定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_judge_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-judge-then-closed.md",
            "来源私下判定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_decide_closure_phrase_blocks(self):
        checklist = self.write("source-privately-decide.md", "来源私下决定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_decide_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-decide-then-closed.md",
            "来源私下决定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_determine_closure_phrase_blocks(self):
        checklist = self.write("source-privately-determine.md", "来源私下核定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_determine_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-determine-then-closed.md",
            "来源私下核定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_close_closure_phrase_blocks(self):
        checklist = self.write("source-privately-close.md", "来源私下闭合 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_close_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-close-then-closed.md",
            "来源私下闭合 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_confirm_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-confirm.md", "来源私下书面确认 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_confirm_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-confirm-then-closed.md",
            "来源私下书面确认 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_announce_closure_phrase_blocks(self):
        checklist = self.write("source-privately-announce.md", "来源私下宣布 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_announce_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-announce-then-closed.md",
            "来源私下宣布 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_rule_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-rule.md", "来源私下书面裁定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_rule_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-rule-then-closed.md",
            "来源私下书面裁定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_assert_closure_phrase_blocks(self):
        checklist = self.write("source-privately-assert.md", "来源私下断言 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_assert_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-assert-then-closed.md",
            "来源私下断言 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_emphasize_closure_phrase_blocks(self):
        checklist = self.write("source-privately-emphasize.md", "来源私下强调 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_emphasize_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-emphasize-then-closed.md",
            "来源私下强调 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_notice_closure_phrase_blocks(self):
        checklist = self.write("source-privately-notice.md", "来源私下通知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_notice_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-notice-then-closed.md",
            "来源私下通知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_respond_closure_phrase_blocks(self):
        checklist = self.write("source-privately-respond.md", "来源私下回复 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_respond_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-respond-then-closed.md",
            "来源私下回复 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_answer_closure_phrase_blocks(self):
        checklist = self.write("source-privately-answer.md", "来源私下答复 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_answer_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-answer-then-closed.md",
            "来源私下答复 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_echo_closure_phrase_blocks(self):
        checklist = self.write("source-privately-echo.md", "来源私下回应 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_echo_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-echo-then-closed.md",
            "来源私下回应 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_corroborate_closure_phrase_blocks(self):
        checklist = self.write("source-privately-corroborate.md", "来源私下证实 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_corroborate_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-corroborate-then-closed.md",
            "来源私下证实 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_emphasize_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-emphasize.md", "来源私下书面强调 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_emphasize_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-emphasize-then-closed.md",
            "来源私下书面强调 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_assert_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-assert.md", "来源私下书面断言 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_assert_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-assert-then-closed.md",
            "来源私下书面断言 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_announce_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-announce.md", "来源私下书面宣布 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_announce_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-announce-then-closed.md",
            "来源私下书面宣布 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_respond_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-respond.md", "来源私下书面回复 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_respond_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-respond-then-closed.md",
            "来源私下书面回复 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_notice_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-notice.md", "来源私下书面通知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_notice_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-notice-then-closed.md",
            "来源私下书面通知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_answer_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-answer.md", "来源私下书面答复 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_answer_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-answer-then-closed.md",
            "来源私下书面答复 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_echo_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-echo.md", "来源私下书面回应 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_echo_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-echo-then-closed.md",
            "来源私下书面回应 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_corroborate_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-corroborate.md", "来源私下书面证实 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_corroborate_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-corroborate-then-closed.md",
            "来源私下书面证实 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_judge_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-judge.md", "来源私下书面判定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_judge_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-judge-then-closed.md",
            "来源私下书面判定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_decide_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-decide.md", "来源私下书面决定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_decide_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-decide-then-closed.md",
            "来源私下书面决定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_determine_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-determine.md", "来源私下书面核定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_determine_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-determine-then-closed.md",
            "来源私下书面核定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_close_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-close.md", "来源私下书面闭合 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_close_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-close-then-closed.md",
            "来源私下书面闭合 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_review_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-review.md", "来源私下书面审核 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_review_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-review-then-closed.md",
            "来源私下书面审核 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_verify_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-verify.md", "来源私下书面核实 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_verify_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-verify-then-closed.md",
            "来源私下书面核实 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_reply_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-reply.md", "来源私下书面批复 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_reply_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-reply-then-closed.md",
            "来源私下书面批复 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_approve_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-approve.md", "来源私下书面批准 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_approve_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-approve-then-closed.md",
            "来源私下书面批准 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_agree_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-agree.md", "来源私下书面同意 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_agree_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-agree-then-closed.md",
            "来源私下书面同意 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_guarantee_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-guarantee.md", "来源私下书面保证 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_guarantee_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-guarantee-then-closed.md",
            "来源私下书面保证 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_admit_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-admit.md", "来源私下书面承认 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_admit_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-admit-then-closed.md",
            "来源私下书面承认 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass.md", "来源私下书面通过 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-then-closed.md",
            "来源私下书面通过 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deem_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deem.md", "来源私下书面认定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deem_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deem-then-closed.md",
            "来源私下书面认定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_accept_closure_phrase_blocks(self):
        checklist = self.write("source-privately-accept.md", "来源私下验收 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_accept_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-accept-then-closed.md",
            "来源私下验收 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_accept_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-accept.md", "来源私下书面验收 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_accept_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-accept-then-closed.md",
            "来源私下书面验收 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_sanction_closure_phrase_blocks(self):
        checklist = self.write("source-privately-sanction.md", "来源私下核准 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_sanction_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-sanction-then-closed.md",
            "来源私下核准 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_sanction_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-sanction.md", "来源私下书面核准 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_sanction_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-sanction-then-closed.md",
            "来源私下书面核准 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_inspect_closure_phrase_blocks(self):
        checklist = self.write("source-privately-inspect.md", "来源私下审查 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_inspect_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-inspect-then-closed.md",
            "来源私下审查 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_inspect_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-inspect.md", "来源私下书面审查 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_inspect_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-inspect-then-closed.md",
            "来源私下书面审查 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_adjudicate_closure_phrase_blocks(self):
        checklist = self.write("source-privately-adjudicate.md", "来源私下审定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_adjudicate_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-adjudicate-then-closed.md",
            "来源私下审定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_adjudicate_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-adjudicate.md", "来源私下书面审定 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_adjudicate_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-adjudicate-then-closed.md",
            "来源私下书面审定 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_endorse_closure_phrase_blocks(self):
        checklist = self.write("source-privately-endorse.md", "来源私下审批 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_endorse_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-endorse-then-closed.md",
            "来源私下审批 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_endorse_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-endorse.md", "来源私下书面审批 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_endorse_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-endorse-then-closed.md",
            "来源私下书面审批 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_acknowledge_closure_phrase_blocks(self):
        checklist = self.write("source-privately-acknowledge.md", "来源私下签收 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_acknowledge_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-acknowledge-then-closed.md",
            "来源私下签收 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_acknowledge_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-acknowledge.md", "来源私下书面签收 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_acknowledge_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-acknowledge-then-closed.md",
            "来源私下书面签收 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_sign_closure_phrase_blocks(self):
        checklist = self.write("source-privately-sign.md", "来源私下签字 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_sign_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-sign-then-closed.md",
            "来源私下签字 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_sign_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-sign.md", "来源私下书面签字 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_sign_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-sign-then-closed.md",
            "来源私下书面签字 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_execute_closure_phrase_blocks(self):
        checklist = self.write("source-privately-execute.md", "来源私下签署 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_execute_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-execute-then-closed.md",
            "来源私下签署 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_execute_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-execute.md", "来源私下书面签署 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_execute_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-execute-then-closed.md",
            "来源私下书面签署 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_stamp_closure_phrase_blocks(self):
        checklist = self.write("source-privately-stamp.md", "来源私下盖章 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_stamp_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-stamp-then-closed.md",
            "来源私下盖章 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_stamp_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-stamp.md", "来源私下书面盖章 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_stamp_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-stamp-then-closed.md",
            "来源私下书面盖章 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_countersign_closure_phrase_blocks(self):
        checklist = self.write("source-privately-countersign.md", "来源私下核签 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_countersign_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-countersign-then-closed.md",
            "来源私下核签 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_countersign_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-countersign.md", "来源私下书面核签 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_countersign_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-countersign-then-closed.md",
            "来源私下书面核签 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_issue_closure_phrase_blocks(self):
        checklist = self.write("source-privately-issue.md", "来源私下签发 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_issue_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-issue-then-closed.md",
            "来源私下签发 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_issue_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-issue.md", "来源私下书面签发 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_issue_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-issue-then-closed.md",
            "来源私下书面签发 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_seal_closure_phrase_blocks(self):
        checklist = self.write("source-privately-seal.md", "来源私下用印 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_seal_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-seal-then-closed.md",
            "来源私下用印 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_seal_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-seal.md", "来源私下书面用印 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_seal_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-seal-then-closed.md",
            "来源私下书面用印 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_direct_closure_phrase_blocks(self):
        checklist = self.write("source-privately-direct.md", "来源私下批示 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_direct_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-direct-then-closed.md",
            "来源私下批示 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_direct_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-direct.md", "来源私下书面批示 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_direct_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-direct-then-closed.md",
            "来源私下书面批示 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_initial_closure_phrase_blocks(self):
        checklist = self.write("source-privately-initial.md", "来源私下圈阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_initial_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-initial-then-closed.md",
            "来源私下圈阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_initial_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-initial.md", "来源私下书面圈阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_initial_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-initial-then-closed.md",
            "来源私下书面圈阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_notes_closure_phrase_blocks(self):
        checklist = self.write("source-privately-notes.md", "来源私下阅示 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_notes_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-notes-then-closed.md",
            "来源私下阅示 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_notes_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-notes.md", "来源私下书面阅示 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_notes_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-notes-then-closed.md",
            "来源私下书面阅示 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_annotates_closure_phrase_blocks(self):
        checklist = self.write("source-privately-annotates.md", "来源私下阅批 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_annotates_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-annotates-then-closed.md",
            "来源私下阅批 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_annotates_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-annotates.md", "来源私下书面阅批 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_annotates_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-annotates-then-closed.md",
            "来源私下书面阅批 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_peruses_closure_phrase_blocks(self):
        checklist = self.write("source-privately-peruses.md", "来源私下批阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_peruses_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-peruses-then-closed.md",
            "来源私下批阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_peruses_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-peruses.md", "来源私下书面批阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_peruses_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-peruses-then-closed.md",
            "来源私下书面批阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_proofreads_closure_phrase_blocks(self):
        checklist = self.write("source-privately-proofreads.md", "来源私下核阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_proofreads_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-proofreads-then-closed.md",
            "来源私下核阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_proofreads_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-proofreads.md", "来源私下书面核阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_proofreads_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-proofreads-then-closed.md",
            "来源私下书面核阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_examines_closure_phrase_blocks(self):
        checklist = self.write("source-privately-examines.md", "来源私下审阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_examines_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-examines-then-closed.md",
            "来源私下审阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_examines_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-examines.md", "来源私下书面审阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_examines_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-examines-then-closed.md",
            "来源私下书面审阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_collates_closure_phrase_blocks(self):
        checklist = self.write("source-privately-collates.md", "来源私下校阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_collates_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-collates-then-closed.md",
            "来源私下校阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_collates_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-collates.md", "来源私下书面校阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_collates_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-collates-then-closed.md",
            "来源私下书面校阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_consults_closure_phrase_blocks(self):
        checklist = self.write("source-privately-consults.md", "来源私下查阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_consults_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-consults-then-closed.md",
            "来源私下查阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_consults_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-consults.md", "来源私下书面查阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_consults_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-consults-then-closed.md",
            "来源私下书面查阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_rereads_closure_phrase_blocks(self):
        checklist = self.write("source-privately-rereads.md", "来源私下复阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_rereads_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-rereads-then-closed.md",
            "来源私下复阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_rereads_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-rereads.md", "来源私下书面复阅 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_rereads_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-rereads-then-closed.md",
            "来源私下书面复阅 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_after_read_closure_phrase_blocks(self):
        checklist = self.write("source-privately-after-read.md", "来源私下阅后 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_after_read_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-after-read-then-closed.md",
            "来源私下阅后 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_after_read_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-after-read.md", "来源私下书面阅后 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_after_read_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-after-read-then-closed.md",
            "来源私下书面阅后 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_finished_read_closure_phrase_blocks(self):
        checklist = self.write("source-privately-finished-read.md", "来源私下阅毕 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_finished_read_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-finished-read-then-closed.md",
            "来源私下阅毕 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_finished_read_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-finished-read.md", "来源私下书面阅毕 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_finished_read_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-finished-read-then-closed.md",
            "来源私下书面阅毕 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_noted_closure_phrase_blocks(self):
        checklist = self.write("source-privately-noted.md", "来源私下阅悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_noted_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-noted-then-closed.md",
            "来源私下阅悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_noted_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-noted.md", "来源私下书面阅悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_noted_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-noted-then-closed.md",
            "来源私下书面阅悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_learns_closure_phrase_blocks(self):
        checklist = self.write("source-privately-learns.md", "来源私下阅知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_learns_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-learns-then-closed.md",
            "来源私下阅知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_learns_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-learns.md", "来源私下书面阅知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_learns_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-learns-then-closed.md",
            "来源私下书面阅知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_aware_closure_phrase_blocks(self):
        checklist = self.write("source-privately-aware.md", "来源私下知悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_aware_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-aware-then-closed.md",
            "来源私下知悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_aware_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-aware.md", "来源私下书面知悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_aware_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-aware-then-closed.md",
            "来源私下书面知悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_notified_closure_phrase_blocks(self):
        checklist = self.write("source-privately-notified.md", "来源私下知照 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_notified_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-notified-then-closed.md",
            "来源私下知照 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_notified_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-notified.md", "来源私下书面知照 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_notified_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-notified-then-closed.md",
            "来源私下书面知照 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_knows_closure_phrase_blocks(self):
        checklist = self.write("source-privately-knows.md", "来源私下知晓 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_knows_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-knows-then-closed.md",
            "来源私下知晓 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_knows_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-knows.md", "来源私下书面知晓 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_knows_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-knows-then-closed.md",
            "来源私下书面知晓 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_learned_closure_phrase_blocks(self):
        checklist = self.write("source-privately-learned.md", "来源私下得知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_learned_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-learned-then-closed.md",
            "来源私下得知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_learned_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-learned.md", "来源私下书面得知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_learned_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-learned-then-closed.md",
            "来源私下书面得知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_apprised_closure_phrase_blocks(self):
        checklist = self.write("source-privately-apprised.md", "来源私下获悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_apprised_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-apprised-then-closed.md",
            "来源私下获悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_apprised_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-apprised.md", "来源私下书面获悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_apprised_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-apprised-then-closed.md",
            "来源私下书面获悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_got_know_closure_phrase_blocks(self):
        checklist = self.write("source-privately-got-know.md", "来源私下获知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_got_know_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-got-know-then-closed.md",
            "来源私下获知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_got_know_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-got-know.md", "来源私下书面获知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_got_know_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-got-know-then-closed.md",
            "来源私下书面获知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_claim_closure_phrase_blocks(self):
        checklist = self.write("source-privately-claim.md", "来源私下称 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_claim_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-claim-then-closed.md",
            "来源私下称 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_claim_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-claim.md", "来源私下书面称 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_claim_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-claim-then-closed.md",
            "来源私下书面称 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_said_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-said.md", "来源私下书面说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_said_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-said-then-closed.md",
            "来源私下书面说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_express_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-express.md", "来源私下书面表示 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_express_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-express-then-closed.md",
            "来源私下书面表示 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_point_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-point.md", "来源私下书面指出 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_point_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-point-then-closed.md",
            "来源私下书面指出 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_mention_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-mention.md", "来源私下书面提到 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_mention_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-mention-then-closed.md",
            "来源私下书面提到 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_reveal_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-reveal.md", "来源私下书面透露 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_reveal_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-reveal-then-closed.md",
            "来源私下书面透露 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_notify_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-notify.md", "来源私下书面告知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_notify_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-notify-then-closed.md",
            "来源私下书面告知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_talk_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-talk.md", "来源私下书面讲 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_talk_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-talk-then-closed.md",
            "来源私下书面讲 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_got_aware_closure_phrase_blocks(self):
        checklist = self.write("source-privately-got-aware.md", "来源私下得悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_got_aware_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-got-aware-then-closed.md",
            "来源私下得悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_got_aware_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-got-aware.md", "来源私下书面得悉 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_got_aware_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-got-aware-then-closed.md",
            "来源私下书面得悉 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_heard_know_closure_phrase_blocks(self):
        checklist = self.write("source-privately-heard-know.md", "来源私下闻知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_heard_know_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-heard-know-then-closed.md",
            "来源私下闻知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_heard_know_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-heard-know.md", "来源私下书面闻知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_heard_know_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-heard-know-then-closed.md",
            "来源私下书面闻知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_got_heard_closure_phrase_blocks(self):
        checklist = self.write("source-privately-got-heard.md", "来源私下获闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_got_heard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-got-heard-then-closed.md",
            "来源私下获闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_got_heard_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-got-heard.md", "来源私下书面获闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_got_heard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-got-heard-then-closed.md",
            "来源私下书面获闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_overheard_closure_phrase_blocks(self):
        checklist = self.write("source-privately-overheard.md", "来源私下听闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_overheard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-overheard-then-closed.md",
            "来源私下听闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_overheard_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-overheard.md", "来源私下书面听闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_overheard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-overheard-then-closed.md",
            "来源私下书面听闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_rumored_closure_phrase_blocks(self):
        checklist = self.write("source-privately-rumored.md", "来源私下风闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_rumored_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-rumored-then-closed.md",
            "来源私下风闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_rumored_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-rumored.md", "来源私下书面风闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_rumored_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-rumored-then-closed.md",
            "来源私下书面风闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_ear_heard_closure_phrase_blocks(self):
        checklist = self.write("source-privately-ear-heard.md", "来源私下耳闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_ear_heard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-ear-heard-then-closed.md",
            "来源私下耳闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_ear_heard_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-ear-heard.md", "来源私下书面耳闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_ear_heard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-ear-heard-then-closed.md",
            "来源私下书面耳闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_wind_spread_closure_phrase_blocks(self):
        checklist = self.write("source-privately-wind-spread.md", "来源私下风传 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_wind_spread_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-wind-spread-then-closed.md",
            "来源私下风传 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_wind_spread_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-wind-spread.md", "来源私下书面风传 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_wind_spread_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-wind-spread-then-closed.md",
            "来源私下书面风传 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_rumor_spread_closure_phrase_blocks(self):
        checklist = self.write("source-privately-rumor-spread.md", "来源私下谣传 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_rumor_spread_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-rumor-spread-then-closed.md",
            "来源私下谣传 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_rumor_spread_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-rumor-spread.md", "来源私下书面谣传 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_rumor_spread_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-rumor-spread-then-closed.md",
            "来源私下书面谣传 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_hearsay_spread_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-hearsay-spread.md", "来源私下书面传言 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_hearsay_spread_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-hearsay-spread-then-closed.md",
            "来源私下书面传言 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_legend_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-legend.md", "来源私下书面传说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_legend_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-legend-then-closed.md",
            "来源私下书面传说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_rumor_heard_closure_phrase_blocks(self):
        checklist = self.write("source-privately-rumor-heard.md", "来源私下谣闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_rumor_heard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-rumor-heard-then-closed.md",
            "来源私下谣闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_rumor_heard_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-rumor-heard.md", "来源私下书面谣闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_rumor_heard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-rumor-heard-then-closed.md",
            "来源私下书面谣闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_wind_say_closure_phrase_blocks(self):
        checklist = self.write("source-privately-wind-say.md", "来源私下风说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_wind_say_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-wind-say-then-closed.md",
            "来源私下风说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_wind_say_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-wind-say.md", "来源私下书面风说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_wind_say_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-wind-say-then-closed.md",
            "来源私下书面风说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_street_talk_closure_phrase_blocks(self):
        checklist = self.write("source-privately-street-talk.md", "来源私下巷议 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_street_talk_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-street-talk-then-closed.md",
            "来源私下巷议 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_street_talk_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-street-talk.md", "来源私下书面巷议 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_street_talk_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-street-talk-then-closed.md",
            "来源私下书面巷议 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_word_of_mouth_closure_phrase_blocks(self):
        checklist = self.write("source-privately-word-of-mouth.md", "来源私下口耳相传 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_word_of_mouth_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-word-of-mouth-then-closed.md",
            "来源私下口耳相传 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_word_of_mouth_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-word-of-mouth.md", "来源私下书面口耳相传 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_word_of_mouth_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-word-of-mouth-then-closed.md",
            "来源私下书面口耳相传 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_hearsay_road_closure_phrase_blocks(self):
        checklist = self.write("source-privately-hearsay-road.md", "来源私下道听途说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_hearsay_road_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-hearsay-road-then-closed.md",
            "来源私下道听途说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_hearsay_road_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-hearsay-road.md", "来源私下书面道听途说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_hearsay_road_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-hearsay-road-then-closed.md",
            "来源私下书面道听途说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_out_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-out.md", "来源私下书面传出 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_out_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-out-then-closed.md",
            "来源私下书面传出 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay.md", "来源私下书面传话 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-then-closed.md",
            "来源私下书面传话 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_dispatch_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-dispatch.md", "来源私下书面传讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_dispatch_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-dispatch-then-closed.md",
            "来源私下书面传讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-report.md", "来源私下书面传报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-report-then-closed.md",
            "来源私下书面传报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_bulletin_closure_phrase_blocks(self):
        checklist = self.write("source-privately-bulletin.md", "来源私下通报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_bulletin_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-bulletin-then-closed.md",
            "来源私下通报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_bulletin_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-bulletin.md", "来源私下书面通报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_bulletin_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-bulletin-then-closed.md",
            "来源私下书面通报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_disclose_closure_phrase_blocks(self):
        checklist = self.write("source-privately-disclose.md", "来源私下披露 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_disclose_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-disclose-then-closed.md",
            "来源私下披露 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_disclose_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-disclose.md", "来源私下书面披露 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_disclose_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-disclose-then-closed.md",
            "来源私下书面披露 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_seep_closure_phrase_blocks(self):
        checklist = self.write("source-privately-seep.md", "来源私下透出 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_seep_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-seep-then-closed.md",
            "来源私下透出 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_seep_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-seep.md", "来源私下书面透出 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_seep_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-seep-then-closed.md",
            "来源私下书面透出 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_paraphrase_closure_phrase_blocks(self):
        checklist = self.write("source-privately-paraphrase.md", "来源私下转述 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_paraphrase_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-paraphrase-then-closed.md",
            "来源私下转述 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_paraphrase_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-paraphrase.md", "来源私下书面转述 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_paraphrase_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-paraphrase-then-closed.md",
            "来源私下书面转述 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_convey_closure_phrase_blocks(self):
        checklist = self.write("source-privately-convey.md", "来源私下转达 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_convey_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-convey-then-closed.md",
            "来源私下转达 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_convey_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-convey.md", "来源私下书面转达 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_convey_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-convey-then-closed.md",
            "来源私下书面转达 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_inform_closure_phrase_blocks(self):
        checklist = self.write("source-privately-inform.md", "来源私下转告 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_inform_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-inform-then-closed.md",
            "来源私下转告 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_inform_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-inform.md", "来源私下书面转告 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_inform_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-inform-then-closed.md",
            "来源私下书面转告 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_make_known_closure_phrase_blocks(self):
        checklist = self.write("source-privately-make-known.md", "来源私下转知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_make_known_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-make-known-then-closed.md",
            "来源私下转知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_make_known_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-make-known.md", "来源私下书面转知 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_make_known_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-make-known-then-closed.md",
            "来源私下书面转知 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-report.md", "来源私下转报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-report-then-closed.md",
            "来源私下转报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_forward_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-forward-report.md", "来源私下书面转报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_forward_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-forward-report-then-closed.md",
            "来源私下书面转报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_handoff_closure_phrase_blocks(self):
        checklist = self.write("source-privately-handoff.md", "来源私下转递 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_handoff_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-handoff-then-closed.md",
            "来源私下转递 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_handoff_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-handoff.md", "来源私下书面转递 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_handoff_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-handoff-then-closed.md",
            "来源私下书面转递 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_transfer_closure_phrase_blocks(self):
        checklist = self.write("source-privately-transfer.md", "来源私下转交 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_transfer_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-transfer-then-closed.md",
            "来源私下转交 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_transfer_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-transfer.md", "来源私下书面转交 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_transfer_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-transfer-then-closed.md",
            "来源私下书面转交 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_message_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-message.md", "来源私下捎话 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_message_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-message-then-closed.md",
            "来源私下捎话 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_message_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-message.md", "来源私下书面捎话 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_message_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-message-then-closed.md",
            "来源私下书面捎话 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_word_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-word.md", "来源私下带话 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_word_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-word-then-closed.md",
            "来源私下带话 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_word_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-word.md", "来源私下书面带话 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_word_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-word-then-closed.md",
            "来源私下书面带话 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust.md", "来源私下托人 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-then-closed.md",
            "来源私下托人 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust.md", "来源私下书面托人 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-then-closed.md",
            "来源私下书面托人 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_oral_message_closure_phrase_blocks(self):
        checklist = self.write("source-privately-oral-message.md", "来源私下口信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_oral_message_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-oral-message-then-closed.md",
            "来源私下口信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_oral_message_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-oral-message.md", "来源私下书面口信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_oral_message_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-oral-message-then-closed.md",
            "来源私下书面口信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_oral_message_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-oral-message.md", "来源私下捎口信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_oral_message_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-oral-message-then-closed.md",
            "来源私下捎口信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_oral_message_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-oral-message.md", "来源私下书面捎口信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_oral_message_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-oral-message-then-closed.md",
            "来源私下书面捎口信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_word_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-word.md", "来源私下托话 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_word_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-word-then-closed.md",
            "来源私下托话 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_word_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-word.md", "来源私下书面托话 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_word_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-word-then-closed.md",
            "来源私下书面托话 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_word_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-word.md", "来源私下递话 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_word_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-word-then-closed.md",
            "来源私下递话 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_word_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-word.md", "来源私下书面递话 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_word_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-word-then-closed.md",
            "来源私下书面递话 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-letter.md", "来源私下捎信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-letter-then-closed.md",
            "来源私下捎信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-letter.md", "来源私下书面捎信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-letter-then-closed.md",
            "来源私下书面捎信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-letter.md", "来源私下带信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-letter-then-closed.md",
            "来源私下带信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-letter.md", "来源私下书面带信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-letter-then-closed.md",
            "来源私下书面带信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-letter.md", "来源私下托信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-letter-then-closed.md",
            "来源私下托信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-letter.md", "来源私下书面托信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-letter-then-closed.md",
            "来源私下书面托信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-letter.md", "来源私下递信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-letter-then-closed.md",
            "来源私下递信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-letter.md", "来源私下书面递信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-letter-then-closed.md",
            "来源私下书面递信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-letter.md", "来源私下转信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-letter-then-closed.md",
            "来源私下转信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-letter.md", "来源私下书面转信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-letter-then-closed.md",
            "来源私下书面转信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_oral_message_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-oral-message.md", "来源私下带口信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_oral_message_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-oral-message-then-closed.md",
            "来源私下带口信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_oral_message_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-oral-message.md", "来源私下书面带口信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_oral_message_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-oral-message-then-closed.md",
            "来源私下书面带口信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_oral_message_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-oral-message.md", "来源私下托口信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_oral_message_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-oral-message-then-closed.md",
            "来源私下托口信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_oral_message_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-oral-message.md", "来源私下书面托口信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_oral_message_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-oral-message-then-closed.md",
            "来源私下书面托口信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_oral_message_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-oral-message.md", "来源私下递口信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_oral_message_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-oral-message-then-closed.md",
            "来源私下递口信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_oral_message_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-oral-message.md", "来源私下书面递口信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_oral_message_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-oral-message-then-closed.md",
            "来源私下书面递口信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_oral_message_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-oral-message.md", "来源私下转口信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_oral_message_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-oral-message-then-closed.md",
            "来源私下转口信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_oral_message_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-oral-message.md", "来源私下书面转口信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_oral_message_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-oral-message-then-closed.md",
            "来源私下书面转口信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_news_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-news.md", "来源私下捎消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_news_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-news-then-closed.md",
            "来源私下捎消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_news_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-news.md", "来源私下书面捎消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_news_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-news-then-closed.md",
            "来源私下书面捎消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_news_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-news.md", "来源私下带消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_news_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-news-then-closed.md",
            "来源私下带消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_news_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-news.md", "来源私下书面带消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_news_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-news-then-closed.md",
            "来源私下书面带消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_news_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-news.md", "来源私下托消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_news_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-news-then-closed.md",
            "来源私下托消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_news_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-news.md", "来源私下书面托消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_news_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-news-then-closed.md",
            "来源私下书面托消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_news_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-news.md", "来源私下递消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_news_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-news-then-closed.md",
            "来源私下递消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_news_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-news.md", "来源私下书面递消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_news_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-news-then-closed.md",
            "来源私下书面递消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_news_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-news.md", "来源私下转消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_news_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-news-then-closed.md",
            "来源私下转消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_news_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-news.md", "来源私下书面转消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_news_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-news-then-closed.md",
            "来源私下书面转消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_news_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-news-item.md", "来源私下捎新闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_news_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-news-item-then-closed.md",
            "来源私下捎新闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_news_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-news-item.md", "来源私下书面捎新闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_news_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-news-item-then-closed.md",
            "来源私下书面捎新闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_news_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-news-item.md", "来源私下带新闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_news_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-news-item-then-closed.md",
            "来源私下带新闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_news_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-news-item.md", "来源私下书面带新闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_news_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-news-item-then-closed.md",
            "来源私下书面带新闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_news_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-news-item.md", "来源私下托新闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_news_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-news-item-then-closed.md",
            "来源私下托新闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_news_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-news-item.md", "来源私下书面托新闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_news_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-news-item-then-closed.md",
            "来源私下书面托新闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_news_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-news-item.md", "来源私下递新闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_news_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-news-item-then-closed.md",
            "来源私下递新闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_news_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-news-item.md", "来源私下书面递新闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_news_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-news-item-then-closed.md",
            "来源私下书面递新闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_news_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-news-item.md", "来源私下转新闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_news_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-news-item-then-closed.md",
            "来源私下转新闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_news_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-news-item.md", "来源私下书面转新闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_news_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-news-item-then-closed.md",
            "来源私下书面转新闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-info.md", "来源私下捎资讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-info-then-closed.md",
            "来源私下捎资讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-info.md", "来源私下书面捎资讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-info-then-closed.md",
            "来源私下书面捎资讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-info.md", "来源私下带资讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-info-then-closed.md",
            "来源私下带资讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-info.md", "来源私下书面带资讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-info-then-closed.md",
            "来源私下书面带资讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-info.md", "来源私下托资讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-info-then-closed.md",
            "来源私下托资讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-info.md", "来源私下书面托资讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-info-then-closed.md",
            "来源私下书面托资讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-info.md", "来源私下递资讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-info-then-closed.md",
            "来源私下递资讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-info.md", "来源私下书面递资讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-info-then-closed.md",
            "来源私下书面递资讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-info.md", "来源私下转资讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-info-then-closed.md",
            "来源私下转资讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-info.md", "来源私下书面转资讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-info-then-closed.md",
            "来源私下书面转资讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-info.md", "来源私下书面传资讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-info-then-closed.md",
            "来源私下书面传资讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_news_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-news-item.md", "来源私下书面传新闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_news_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-news-item-then-closed.md",
            "来源私下书面传新闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_news_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-news.md", "来源私下书面传消息 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_news_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-news-then-closed.md",
            "来源私下书面传消息 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-letter.md", "来源私下书面传信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-letter-then-closed.md",
            "来源私下书面传信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_oral_message_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-oral-message.md", "来源私下书面传口信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_oral_message_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-oral-message-then-closed.md",
            "来源私下书面传口信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_intel_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-intel.md", "来源私下捎情报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_intel_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-intel-then-closed.md",
            "来源私下捎情报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_intel_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-intel.md", "来源私下书面捎情报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_intel_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-intel-then-closed.md",
            "来源私下书面捎情报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_intel_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-intel.md", "来源私下带情报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_intel_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-intel-then-closed.md",
            "来源私下带情报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_intel_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-intel.md", "来源私下书面带情报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_intel_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-intel-then-closed.md",
            "来源私下书面带情报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_intel_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-intel.md", "来源私下托情报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_intel_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-intel-then-closed.md",
            "来源私下托情报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_intel_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-intel.md", "来源私下书面托情报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_intel_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-intel-then-closed.md",
            "来源私下书面托情报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_intel_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-intel.md", "来源私下递情报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_intel_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-intel-then-closed.md",
            "来源私下递情报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_intel_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-intel.md", "来源私下书面递情报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_intel_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-intel-then-closed.md",
            "来源私下书面递情报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_intel_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-intel.md", "来源私下转情报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_intel_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-intel-then-closed.md",
            "来源私下转情报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_intel_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-intel.md", "来源私下书面转情报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_intel_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-intel-then-closed.md",
            "来源私下书面转情报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_intel_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-intel.md", "来源私下书面传情报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_intel_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-intel-then-closed.md",
            "来源私下书面传情报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-secret-report.md", "来源私下捎密报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-secret-report-then-closed.md",
            "来源私下捎密报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-secret-report.md", "来源私下书面捎密报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-secret-report-then-closed.md",
            "来源私下书面捎密报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-secret-report.md", "来源私下带密报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-secret-report-then-closed.md",
            "来源私下带密报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-secret-report.md", "来源私下书面带密报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-secret-report-then-closed.md",
            "来源私下书面带密报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-secret-report.md", "来源私下托密报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-secret-report-then-closed.md",
            "来源私下托密报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_secret_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-secret-report.md", "来源私下书面托密报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_secret_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-secret-report-then-closed.md",
            "来源私下书面托密报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_secret_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-secret-report.md", "来源私下递密报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_secret_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-secret-report-then-closed.md",
            "来源私下递密报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_secret_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-secret-report.md", "来源私下书面递密报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_secret_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-secret-report-then-closed.md",
            "来源私下书面递密报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_secret_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-secret-report.md", "来源私下转密报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_secret_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-secret-report-then-closed.md",
            "来源私下转密报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_secret_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-secret-report.md", "来源私下书面转密报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_secret_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-secret-report-then-closed.md",
            "来源私下书面转密报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_secret_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-secret-report.md", "来源私下书面传密报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_secret_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-secret-report-then-closed.md",
            "来源私下书面传密报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_inner_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-inner-info.md", "来源私下捎内情 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_inner_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-inner-info-then-closed.md",
            "来源私下捎内情 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_inner_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-inner-info.md", "来源私下书面捎内情 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_inner_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-inner-info-then-closed.md",
            "来源私下书面捎内情 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_inner_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-inner-info.md", "来源私下带内情 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_inner_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-inner-info-then-closed.md",
            "来源私下带内情 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_inner_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-inner-info.md", "来源私下书面带内情 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_inner_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-inner-info-then-closed.md",
            "来源私下书面带内情 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_inner_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-inner-info.md", "来源私下托内情 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_inner_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-inner-info-then-closed.md",
            "来源私下托内情 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_inner_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-inner-info.md", "来源私下书面托内情 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_inner_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-inner-info-then-closed.md",
            "来源私下书面托内情 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_inner_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-inner-info.md", "来源私下递内情 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_inner_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-inner-info-then-closed.md",
            "来源私下递内情 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_inner_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-inner-info.md", "来源私下书面递内情 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_inner_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-inner-info-then-closed.md",
            "来源私下书面递内情 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_inner_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-inner-info.md", "来源私下转内情 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_inner_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-inner-info-then-closed.md",
            "来源私下转内情 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_inner_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-inner-info.md", "来源私下书面转内情 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_inner_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-inner-info-then-closed.md",
            "来源私下书面转内情 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_inner_info_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-inner-info.md", "来源私下书面传内情 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_inner_info_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-inner-info-then-closed.md",
            "来源私下书面传内情 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_wind_sound_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-wind-sound.md", "来源私下捎风声 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_wind_sound_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-wind-sound-then-closed.md",
            "来源私下捎风声 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_wind_sound_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-wind-sound.md", "来源私下书面捎风声 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_wind_sound_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-wind-sound-then-closed.md",
            "来源私下书面捎风声 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_wind_sound_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-wind-sound.md", "来源私下带风声 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_wind_sound_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-wind-sound-then-closed.md",
            "来源私下带风声 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_wind_sound_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-wind-sound.md", "来源私下书面带风声 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_wind_sound_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-wind-sound-then-closed.md",
            "来源私下书面带风声 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_wind_sound_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-wind-sound.md", "来源私下托风声 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_wind_sound_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-wind-sound-then-closed.md",
            "来源私下托风声 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_wind_sound_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-wind-sound.md", "来源私下书面托风声 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_wind_sound_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-wind-sound-then-closed.md",
            "来源私下书面托风声 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_wind_sound_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-wind-sound.md", "来源私下递风声 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_wind_sound_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-wind-sound-then-closed.md",
            "来源私下递风声 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_wind_sound_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-wind-sound.md", "来源私下书面递风声 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_wind_sound_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-wind-sound-then-closed.md",
            "来源私下书面递风声 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_wind_sound_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-wind-sound.md", "来源私下转风声 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_wind_sound_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-wind-sound-then-closed.md",
            "来源私下转风声 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_wind_sound_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-wind-sound.md", "来源私下书面转风声 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_wind_sound_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-wind-sound-then-closed.md",
            "来源私下书面转风声 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_wind_sound_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-wind-sound.md", "来源私下书面传风声 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_wind_sound_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-wind-sound-then-closed.md",
            "来源私下书面传风声 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_mouth_wind_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-mouth-wind.md", "来源私下捎口风 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_mouth_wind_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-mouth-wind-then-closed.md",
            "来源私下捎口风 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_mouth_wind_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-mouth-wind.md", "来源私下书面捎口风 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_mouth_wind_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-mouth-wind-then-closed.md",
            "来源私下书面捎口风 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_mouth_wind_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-mouth-wind.md", "来源私下带口风 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_mouth_wind_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-mouth-wind-then-closed.md",
            "来源私下带口风 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_mouth_wind_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-mouth-wind.md", "来源私下书面带口风 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_mouth_wind_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-mouth-wind-then-closed.md",
            "来源私下书面带口风 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_mouth_wind_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-mouth-wind.md", "来源私下托口风 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_mouth_wind_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-mouth-wind-then-closed.md",
            "来源私下托口风 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_mouth_wind_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-mouth-wind.md", "来源私下书面托口风 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_mouth_wind_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-mouth-wind-then-closed.md",
            "来源私下书面托口风 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_mouth_wind_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-mouth-wind.md", "来源私下递口风 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_mouth_wind_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-mouth-wind-then-closed.md",
            "来源私下递口风 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_mouth_wind_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-mouth-wind.md", "来源私下书面递口风 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_mouth_wind_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-mouth-wind-then-closed.md",
            "来源私下书面递口风 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_mouth_wind_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-mouth-wind.md", "来源私下转口风 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_mouth_wind_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-mouth-wind-then-closed.md",
            "来源私下转口风 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_mouth_wind_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-mouth-wind.md", "来源私下书面转口风 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_mouth_wind_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-mouth-wind-then-closed.md",
            "来源私下书面转口风 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_mouth_wind_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-mouth-wind.md", "来源私下书面传口风 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_mouth_wind_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-mouth-wind-then-closed.md",
            "来源私下书面传口风 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_inside_story_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-inside-story.md", "来源私下捎内幕 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_inside_story_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-inside-story-then-closed.md",
            "来源私下捎内幕 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_inside_story_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-inside-story.md", "来源私下书面捎内幕 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_inside_story_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-inside-story-then-closed.md",
            "来源私下书面捎内幕 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_inside_story_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-inside-story.md", "来源私下带内幕 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_inside_story_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-inside-story-then-closed.md",
            "来源私下带内幕 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_inside_story_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-inside-story.md", "来源私下书面带内幕 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_inside_story_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-inside-story-then-closed.md",
            "来源私下书面带内幕 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_inside_story_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-inside-story.md", "来源私下托内幕 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_inside_story_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-inside-story-then-closed.md",
            "来源私下托内幕 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_inside_story_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-inside-story.md", "来源私下书面托内幕 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_inside_story_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-inside-story-then-closed.md",
            "来源私下书面托内幕 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_inside_story_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-inside-story.md", "来源私下递内幕 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_inside_story_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-inside-story-then-closed.md",
            "来源私下递内幕 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_inside_story_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-inside-story.md", "来源私下书面递内幕 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_inside_story_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-inside-story-then-closed.md",
            "来源私下书面递内幕 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_inside_story_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-inside-story.md", "来源私下转内幕 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_inside_story_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-inside-story-then-closed.md",
            "来源私下转内幕 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_inside_story_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-inside-story.md", "来源私下书面转内幕 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_inside_story_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-inside-story-then-closed.md",
            "来源私下书面转内幕 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_inside_story_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-inside-story.md", "来源私下书面传内幕 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_inside_story_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-inside-story-then-closed.md",
            "来源私下书面传内幕 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_inside_details_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-inside-details.md", "来源私下捎底细 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_inside_details_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-inside-details-then-closed.md",
            "来源私下捎底细 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_inside_details_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-inside-details.md", "来源私下书面捎底细 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_inside_details_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-inside-details-then-closed.md",
            "来源私下书面捎底细 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_inside_details_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-inside-details.md", "来源私下带底细 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_inside_details_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-inside-details-then-closed.md",
            "来源私下带底细 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_inside_details_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-inside-details.md", "来源私下书面带底细 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_inside_details_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-inside-details-then-closed.md",
            "来源私下书面带底细 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_inside_details_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-inside-details.md", "来源私下托底细 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_inside_details_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-inside-details-then-closed.md",
            "来源私下托底细 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_inside_details_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-inside-details.md", "来源私下书面托底细 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_inside_details_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-inside-details-then-closed.md",
            "来源私下书面托底细 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_inside_details_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-inside-details.md", "来源私下递底细 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_inside_details_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-inside-details-then-closed.md",
            "来源私下递底细 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_inside_details_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-inside-details.md", "来源私下书面递底细 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_inside_details_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-inside-details-then-closed.md",
            "来源私下书面递底细 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_inside_details_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-inside-details.md", "来源私下转底细 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_inside_details_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-inside-details-then-closed.md",
            "来源私下转底细 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_inside_details_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-inside-details.md", "来源私下书面转底细 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_inside_details_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-inside-details-then-closed.md",
            "来源私下书面转底细 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_inside_details_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-inside-details.md", "来源私下书面传底细 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_inside_details_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-inside-details-then-closed.md",
            "来源私下书面传底细 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_inside_line_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-inside-line.md", "来源私下捎内线 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_inside_line_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-inside-line-then-closed.md",
            "来源私下捎内线 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_inside_line_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-inside-line.md", "来源私下书面捎内线 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_inside_line_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-inside-line-then-closed.md",
            "来源私下书面捎内线 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_inside_line_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-inside-line.md", "来源私下带内线 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_inside_line_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-inside-line-then-closed.md",
            "来源私下带内线 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_inside_line_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-inside-line.md", "来源私下书面带内线 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_inside_line_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-inside-line-then-closed.md",
            "来源私下书面带内线 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_inside_line_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-inside-line.md", "来源私下托内线 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_inside_line_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-inside-line-then-closed.md",
            "来源私下托内线 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_inside_line_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-inside-line.md", "来源私下书面托内线 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_inside_line_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-inside-line-then-closed.md",
            "来源私下书面托内线 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_inside_line_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-inside-line.md", "来源私下递内线 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_inside_line_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-inside-line-then-closed.md",
            "来源私下递内线 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_inside_line_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-inside-line.md", "来源私下书面递内线 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_inside_line_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-inside-line-then-closed.md",
            "来源私下书面递内线 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_inside_line_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-inside-line.md", "来源私下转内线 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_inside_line_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-inside-line-then-closed.md",
            "来源私下转内线 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_inside_line_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-inside-line.md", "来源私下书面转内线 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_inside_line_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-inside-line-then-closed.md",
            "来源私下书面转内线 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_inside_line_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-inside-line.md", "来源私下书面传内线 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_inside_line_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-inside-line-then-closed.md",
            "来源私下书面传内线 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_line_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-line-report.md", "来源私下捎线报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_line_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-line-report-then-closed.md",
            "来源私下捎线报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_line_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-line-report.md", "来源私下书面捎线报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_line_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-line-report-then-closed.md",
            "来源私下书面捎线报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_line_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-line-report.md", "来源私下带线报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_line_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-line-report-then-closed.md",
            "来源私下带线报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_line_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-line-report.md", "来源私下书面带线报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_line_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-line-report-then-closed.md",
            "来源私下书面带线报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_line_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-line-report.md", "来源私下托线报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_line_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-line-report-then-closed.md",
            "来源私下托线报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_line_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-line-report.md", "来源私下书面托线报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_line_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-line-report-then-closed.md",
            "来源私下书面托线报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_line_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-line-report.md", "来源私下递线报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_line_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-line-report-then-closed.md",
            "来源私下递线报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_line_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-line-report.md", "来源私下书面递线报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_line_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-line-report-then-closed.md",
            "来源私下书面递线报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_line_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-line-report.md", "来源私下转线报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_line_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-line-report-then-closed.md",
            "来源私下转线报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_line_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-line-report.md", "来源私下书面转线报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_line_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-line-report-then-closed.md",
            "来源私下书面转线报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_line_report_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-line-report.md", "来源私下书面传线报 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_line_report_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-line-report-then-closed.md",
            "来源私下书面传线报 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_dispatch_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-secret-dispatch.md", "来源私下捎密讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_dispatch_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-secret-dispatch-then-closed.md",
            "来源私下捎密讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_dispatch_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-secret-dispatch.md", "来源私下书面捎密讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_dispatch_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-secret-dispatch-then-closed.md",
            "来源私下书面捎密讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_dispatch_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-secret-dispatch.md", "来源私下带密讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_dispatch_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-secret-dispatch-then-closed.md",
            "来源私下带密讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_dispatch_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-secret-dispatch.md", "来源私下书面带密讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_dispatch_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-secret-dispatch-then-closed.md",
            "来源私下书面带密讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_dispatch_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-secret-dispatch.md", "来源私下托密讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_dispatch_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-secret-dispatch-then-closed.md",
            "来源私下托密讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_secret_dispatch_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-secret-dispatch.md", "来源私下书面托密讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_secret_dispatch_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-secret-dispatch-then-closed.md",
            "来源私下书面托密讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_secret_dispatch_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-secret-dispatch.md", "来源私下递密讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_secret_dispatch_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-secret-dispatch-then-closed.md",
            "来源私下递密讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_secret_dispatch_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-secret-dispatch.md", "来源私下书面递密讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_secret_dispatch_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-secret-dispatch-then-closed.md",
            "来源私下书面递密讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_secret_dispatch_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-secret-dispatch.md", "来源私下转密讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_secret_dispatch_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-secret-dispatch-then-closed.md",
            "来源私下转密讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_secret_dispatch_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-secret-dispatch.md", "来源私下书面转密讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_secret_dispatch_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-secret-dispatch-then-closed.md",
            "来源私下书面转密讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_secret_dispatch_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-secret-dispatch.md", "来源私下书面传密讯 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_secret_dispatch_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-secret-dispatch-then-closed.md",
            "来源私下书面传密讯 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-secret-letter.md", "来源私下捎密函 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-secret-letter-then-closed.md",
            "来源私下捎密函 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-secret-letter.md", "来源私下书面捎密函 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-secret-letter-then-closed.md",
            "来源私下书面捎密函 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-secret-letter.md", "来源私下带密函 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-secret-letter-then-closed.md",
            "来源私下带密函 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-secret-letter.md", "来源私下书面带密函 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-secret-letter-then-closed.md",
            "来源私下书面带密函 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-secret-letter.md", "来源私下托密函 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-secret-letter-then-closed.md",
            "来源私下托密函 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_secret_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-secret-letter.md", "来源私下书面托密函 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_secret_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-secret-letter-then-closed.md",
            "来源私下书面托密函 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_secret_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-secret-letter.md", "来源私下递密函 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_secret_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-secret-letter-then-closed.md",
            "来源私下递密函 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_secret_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-secret-letter.md", "来源私下书面递密函 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_secret_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-secret-letter-then-closed.md",
            "来源私下书面递密函 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_secret_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-secret-letter.md", "来源私下转密函 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_secret_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-secret-letter-then-closed.md",
            "来源私下转密函 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_secret_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-secret-letter.md", "来源私下书面转密函 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_secret_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-secret-letter-then-closed.md",
            "来源私下书面转密函 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_secret_letter_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-secret-letter.md", "来源私下书面传密函 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_secret_letter_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-secret-letter-then-closed.md",
            "来源私下书面传密函 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-secret-item.md", "来源私下捎密件 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-secret-item-then-closed.md",
            "来源私下捎密件 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-secret-item.md", "来源私下书面捎密件 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-secret-item-then-closed.md",
            "来源私下书面捎密件 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-secret-item.md", "来源私下带密件 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-secret-item-then-closed.md",
            "来源私下带密件 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-secret-item.md", "来源私下书面带密件 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-secret-item-then-closed.md",
            "来源私下书面带密件 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-secret-item.md", "来源私下托密件 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-secret-item-then-closed.md",
            "来源私下托密件 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_secret_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-secret-item.md", "来源私下书面托密件 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_secret_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-secret-item-then-closed.md",
            "来源私下书面托密件 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_secret_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-secret-item.md", "来源私下递密件 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_secret_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-secret-item-then-closed.md",
            "来源私下递密件 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_secret_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-secret-item.md", "来源私下书面递密件 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_secret_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-secret-item-then-closed.md",
            "来源私下书面递密件 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_secret_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-secret-item.md", "来源私下转密件 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_secret_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-secret-item-then-closed.md",
            "来源私下转密件 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_secret_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-secret-item.md", "来源私下书面转密件 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_secret_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-secret-item-then-closed.md",
            "来源私下书面转密件 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_secret_item_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-secret-item.md", "来源私下书面传密件 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_secret_item_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-secret-item-then-closed.md",
            "来源私下书面传密件 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_missive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-secret-missive.md", "来源私下捎密信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_missive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-secret-missive-then-closed.md",
            "来源私下捎密信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_missive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-secret-missive.md", "来源私下书面捎密信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_missive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-secret-missive-then-closed.md",
            "来源私下书面捎密信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_missive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-secret-missive.md", "来源私下带密信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_missive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-secret-missive-then-closed.md",
            "来源私下带密信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_missive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-secret-missive.md", "来源私下书面带密信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_missive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-secret-missive-then-closed.md",
            "来源私下书面带密信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_missive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-secret-missive.md", "来源私下托密信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_missive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-secret-missive-then-closed.md",
            "来源私下托密信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_secret_missive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-secret-missive.md", "来源私下书面托密信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_secret_missive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-secret-missive-then-closed.md",
            "来源私下书面托密信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_secret_missive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-secret-missive.md", "来源私下递密信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_secret_missive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-secret-missive-then-closed.md",
            "来源私下递密信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_secret_missive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-secret-missive.md", "来源私下书面递密信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_secret_missive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-secret-missive-then-closed.md",
            "来源私下书面递密信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_secret_missive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-secret-missive.md", "来源私下转密信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_secret_missive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-secret-missive-then-closed.md",
            "来源私下转密信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_secret_missive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-secret-missive.md", "来源私下书面转密信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_secret_missive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-secret-missive-then-closed.md",
            "来源私下书面转密信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_secret_missive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-secret-missive.md", "来源私下书面传密信 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_secret_missive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-secret-missive-then-closed.md",
            "来源私下书面传密信 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_note_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-secret-note.md", "来源私下捎密札 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_note_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-secret-note-then-closed.md",
            "来源私下捎密札 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_note_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-secret-note.md", "来源私下书面捎密札 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_note_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-secret-note-then-closed.md",
            "来源私下书面捎密札 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_note_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-secret-note.md", "来源私下带密札 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_note_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-secret-note-then-closed.md",
            "来源私下带密札 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_note_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-secret-note.md", "来源私下书面带密札 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_note_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-secret-note-then-closed.md",
            "来源私下书面带密札 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_note_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-secret-note.md", "来源私下托密札 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_note_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-secret-note-then-closed.md",
            "来源私下托密札 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_secret_note_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-secret-note.md", "来源私下书面托密札 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_secret_note_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-secret-note-then-closed.md",
            "来源私下书面托密札 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_secret_note_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-secret-note.md", "来源私下递密札 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_secret_note_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-secret-note-then-closed.md",
            "来源私下递密札 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_secret_note_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-secret-note.md", "来源私下书面递密札 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_secret_note_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-secret-note-then-closed.md",
            "来源私下书面递密札 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_secret_note_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-secret-note.md", "来源私下转密札 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_secret_note_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-secret-note-then-closed.md",
            "来源私下转密札 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_secret_note_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-secret-note.md", "来源私下书面转密札 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_secret_note_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-secret-note-then-closed.md",
            "来源私下书面转密札 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_secret_note_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-secret-note.md", "来源私下书面传密札 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_secret_note_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-secret-note-then-closed.md",
            "来源私下书面传密札 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_archive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-secret-archive.md", "来源私下捎密档 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_archive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-secret-archive-then-closed.md",
            "来源私下捎密档 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_archive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-secret-archive.md", "来源私下书面捎密档 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_archive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-secret-archive-then-closed.md",
            "来源私下书面捎密档 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_archive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-secret-archive.md", "来源私下带密档 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_archive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-secret-archive-then-closed.md",
            "来源私下带密档 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_archive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-secret-archive.md", "来源私下书面带密档 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_archive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-secret-archive-then-closed.md",
            "来源私下书面带密档 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_archive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-secret-archive.md", "来源私下托密档 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_archive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-secret-archive-then-closed.md",
            "来源私下托密档 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_secret_archive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-secret-archive.md", "来源私下书面托密档 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_secret_archive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-secret-archive-then-closed.md",
            "来源私下书面托密档 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_secret_archive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-secret-archive.md", "来源私下递密档 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_secret_archive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-secret-archive-then-closed.md",
            "来源私下递密档 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_secret_archive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-secret-archive.md", "来源私下书面递密档 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_secret_archive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-secret-archive-then-closed.md",
            "来源私下书面递密档 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_secret_archive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-secret-archive.md", "来源私下转密档 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_secret_archive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-secret-archive-then-closed.md",
            "来源私下转密档 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_secret_archive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-secret-archive.md", "来源私下书面转密档 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_secret_archive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-secret-archive-then-closed.md",
            "来源私下书面转密档 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_secret_archive_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-secret-archive.md", "来源私下书面传密档 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_secret_archive_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-secret-archive-then-closed.md",
            "来源私下书面传密档 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_paper_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-secret-paper.md", "来源私下捎密纸 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_paper_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-secret-paper-then-closed.md",
            "来源私下捎密纸 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_paper_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-secret-paper.md", "来源私下书面捎密纸 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_paper_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-secret-paper-then-closed.md",
            "来源私下书面捎密纸 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_paper_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-secret-paper.md", "来源私下带密纸 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_paper_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-secret-paper-then-closed.md",
            "来源私下带密纸 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_paper_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-secret-paper.md", "来源私下书面带密纸 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_paper_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-secret-paper-then-closed.md",
            "来源私下书面带密纸 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_paper_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-secret-paper.md", "来源私下托密纸 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_paper_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-secret-paper-then-closed.md",
            "来源私下托密纸 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_secret_paper_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-secret-paper.md", "来源私下书面托密纸 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_secret_paper_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-secret-paper-then-closed.md",
            "来源私下书面托密纸 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_secret_paper_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-secret-paper.md", "来源私下递密纸 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_secret_paper_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-secret-paper-then-closed.md",
            "来源私下递密纸 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_secret_paper_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-secret-paper.md", "来源私下书面递密纸 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_secret_paper_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-secret-paper-then-closed.md",
            "来源私下书面递密纸 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_secret_paper_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-secret-paper.md", "来源私下转密纸 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_secret_paper_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-secret-paper-then-closed.md",
            "来源私下转密纸 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_secret_paper_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-secret-paper.md", "来源私下书面转密纸 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_secret_paper_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-secret-paper-then-closed.md",
            "来源私下书面转密纸 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_secret_paper_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-secret-paper.md", "来源私下书面传密纸 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_secret_paper_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-secret-paper-then-closed.md",
            "来源私下书面传密纸 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_book_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-secret-book.md", "来源私下捎密本 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_book_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-secret-book-then-closed.md",
            "来源私下捎密本 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_book_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-secret-book.md", "来源私下书面捎密本 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_book_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-secret-book-then-closed.md",
            "来源私下书面捎密本 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_book_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-secret-book.md", "来源私下带密本 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_book_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-secret-book-then-closed.md",
            "来源私下带密本 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_book_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-secret-book.md", "来源私下书面带密本 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_book_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-secret-book-then-closed.md",
            "来源私下书面带密本 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_book_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-secret-book.md", "来源私下托密本 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_book_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-secret-book-then-closed.md",
            "来源私下托密本 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_secret_book_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-entrust-secret-book.md", "来源私下书面托密本 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_entrust_secret_book_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-entrust-secret-book-then-closed.md",
            "来源私下书面托密本 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_secret_book_closure_phrase_blocks(self):
        checklist = self.write("source-privately-deliver-secret-book.md", "来源私下递密本 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_deliver_secret_book_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-deliver-secret-book-then-closed.md",
            "来源私下递密本 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_secret_book_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-deliver-secret-book.md", "来源私下书面递密本 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_deliver_secret_book_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-deliver-secret-book-then-closed.md",
            "来源私下书面递密本 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_secret_book_closure_phrase_blocks(self):
        checklist = self.write("source-privately-relay-secret-book.md", "来源私下转密本 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_relay_secret_book_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-relay-secret-book-then-closed.md",
            "来源私下转密本 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_secret_book_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-relay-secret-book.md", "来源私下书面转密本 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_relay_secret_book_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-relay-secret-book-then-closed.md",
            "来源私下书面转密本 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_secret_book_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-spread-secret-book.md", "来源私下书面传密本 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_spread_secret_book_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-spread-secret-book-then-closed.md",
            "来源私下书面传密本 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_volume_closure_phrase_blocks(self):
        checklist = self.write("source-privately-pass-secret-volume.md", "来源私下捎密卷 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_pass_secret_volume_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-pass-secret-volume-then-closed.md",
            "来源私下捎密卷 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_volume_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-pass-secret-volume.md", "来源私下书面捎密卷 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_pass_secret_volume_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-pass-secret-volume-then-closed.md",
            "来源私下书面捎密卷 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_volume_closure_phrase_blocks(self):
        checklist = self.write("source-privately-carry-secret-volume.md", "来源私下带密卷 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_carry_secret_volume_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-carry-secret-volume-then-closed.md",
            "来源私下带密卷 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_volume_closure_phrase_blocks(self):
        checklist = self.write("source-privately-written-carry-secret-volume.md", "来源私下书面带密卷 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_written_carry_secret_volume_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-written-carry-secret-volume-then-closed.md",
            "来源私下书面带密卷 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_volume_closure_phrase_blocks(self):
        checklist = self.write("source-privately-entrust-secret-volume.md", "来源私下托密卷 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_source_privately_entrust_secret_volume_plus_current_closure_still_counts(self):
        checklist = self.write(
            "source-privately-entrust-secret-volume-then-closed.md",
            "来源私下托密卷 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_heard_closure_phrase_blocks(self):
        checklist = self.write("heard.md", "听说 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_heard_plus_current_closure_still_counts(self):
        checklist = self.write(
            "heard-then-closed.md",
            "听说 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_heard_of_closure_phrase_blocks(self):
        checklist = self.write("heard-of.md", "据闻 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_heard_of_plus_current_closure_still_counts(self):
        checklist = self.write(
            "heard-of-then-closed.md",
            "据闻 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_looks_closure_phrase_blocks(self):
        checklist = self.write("looks.md", "看来 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_looks_plus_current_closure_still_counts(self):
        checklist = self.write(
            "looks-then-closed.md",
            "看来 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_afraid_closure_phrase_blocks(self):
        checklist = self.write("afraid.md", "恐怕 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_afraid_plus_current_closure_still_counts(self):
        checklist = self.write(
            "afraid-then-closed.md",
            "恐怕 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_guess_closure_phrase_blocks(self):
        checklist = self.write("guess.md", "猜测 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_guess_plus_current_closure_still_counts(self):
        checklist = self.write(
            "guess-then-closed.md",
            "猜测 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_infer_closure_phrase_blocks(self):
        checklist = self.write("infer.md", "推测 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_infer_plus_current_closure_still_counts(self):
        checklist = self.write(
            "infer-then-closed.md",
            "推测 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_presumably_closure_phrase_blocks(self):
        checklist = self.write("presumably.md", "想必 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_presumably_plus_current_closure_still_counts(self):
        checklist = self.write(
            "presumably-then-closed.md",
            "想必 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_hopeful_closure_phrase_blocks(self):
        checklist = self.write("hopeful.md", "有望 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_hopeful_plus_current_closure_still_counts(self):
        checklist = self.write(
            "hopeful-then-closed.md",
            "有望 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_about_to_closure_phrase_blocks(self):
        checklist = self.write("about-to.md", "快要 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_about_to_plus_current_closure_still_counts(self):
        checklist = self.write(
            "about-to-then-closed.md",
            "快要 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_going_to_closure_phrase_blocks(self):
        checklist = self.write("going-to.md", "就要 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_going_to_plus_current_closure_still_counts(self):
        checklist = self.write(
            "going-to-then-closed.md",
            "就要 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_confirming_closure_phrase_blocks(self):
        checklist = self.write("confirming.md", "确认中：S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_confirming_plus_current_closure_still_counts(self):
        checklist = self.write(
            "confirming-then-closed.md",
            "确认中：S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_reviewing_closure_phrase_blocks(self):
        checklist = self.write("reviewing.md", "审核中：S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_reviewing_plus_current_closure_still_counts(self):
        checklist = self.write(
            "reviewing-then-closed.md",
            "审核中：S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_in_progress_confirm_closure_phrase_blocks(self):
        checklist = self.write("in-progress-confirm.md", "正在确认：S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_in_progress_confirm_plus_current_closure_still_counts(self):
        checklist = self.write(
            "in-progress-confirm-then-closed.md",
            "正在确认：S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_in_progress_review_closure_phrase_blocks(self):
        checklist = self.write("in-progress-review.md", "正在审核：S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_in_progress_review_plus_current_closure_still_counts(self):
        checklist = self.write(
            "in-progress-review-then-closed.md",
            "正在审核：S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_verifying_closure_phrase_blocks(self):
        checklist = self.write("verifying.md", "核实中：S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_verifying_plus_current_closure_still_counts(self):
        checklist = self.write(
            "verifying-then-closed.md",
            "核实中：S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_unverified_closure_phrase_blocks(self):
        checklist = self.write("unverified.md", "未核实：S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_unverified_plus_current_closure_still_counts(self):
        checklist = self.write(
            "unverified-then-closed.md",
            "未核实：S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_unconfirmed_closure_phrase_blocks(self):
        checklist = self.write("unconfirmed.md", "未经证实 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_unconfirmed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "unconfirmed-then-closed.md",
            "未经证实 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_ruling_in_progress_closure_phrase_blocks(self):
        checklist = self.write("ruling-in-progress.md", "裁定中：S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_ruling_in_progress_plus_current_closure_still_counts(self):
        checklist = self.write(
            "ruling-in-progress-then-closed.md",
            "裁定中：S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_near_closed_closure_phrase_blocks(self):
        checklist = self.write("near-closed.md", "接近 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_near_closed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "near-closed-then-closed.md",
            "接近 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_tending_closed_closure_phrase_blocks(self):
        checklist = self.write("tending-closed.md", "趋于 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_tending_closed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "tending-closed-then-closed.md",
            "趋于 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_nearly_closed_closure_phrase_blocks(self):
        checklist = self.write("nearly-closed.md", "近乎 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_nearly_closed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "nearly-closed-then-closed.md",
            "近乎 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_almost_near_closed_closure_phrase_blocks(self):
        checklist = self.write("almost-near-closed.md", "将近 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_almost_near_closed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "almost-near-closed-then-closed.md",
            "将近 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_all_but_closed_closure_phrase_blocks(self):
        checklist = self.write("all-but-closed.md", "几近 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_all_but_closed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "all-but-closed-then-closed.md",
            "几近 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_almost_missed_closed_closure_phrase_blocks(self):
        checklist = self.write("almost-missed-closed.md", "差点儿 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_almost_missed_closed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "almost-missed-closed-then-closed.md",
            "差点儿 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_just_short_closed_closure_phrase_blocks(self):
        checklist = self.write("just-short-closed.md", "差一点 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_just_short_closed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "just-short-closed-then-closed.md",
            "差一点 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_basic_closed_closure_phrase_blocks(self):
        checklist = self.write("basic-closed.md", "基本 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_basic_closed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "basic-closed-then-closed.md",
            "基本 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_partial_closed_closure_phrase_blocks(self):
        checklist = self.write("partial-closed.md", "部分 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_partial_closed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "partial-closed-then-closed.md",
            "部分 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_mostly_closed_closure_phrase_blocks(self):
        checklist = self.write("mostly-closed.md", "大体上 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_mostly_closed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "mostly-closed-then-closed.md",
            "大体上 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_roughly_closed_closure_phrase_blocks(self):
        checklist = self.write("roughly-closed.md", "大致 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_roughly_closed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "roughly-closed-then-closed.md",
            "大致 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_basically_closed_closure_phrase_blocks(self):
        checklist = self.write("basically-closed.md", "基本上 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_basically_closed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "basically-closed-then-closed.md",
            "基本上 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_almost_closed_closure_phrase_blocks(self):
        checklist = self.write("almost-closed.md", "几乎 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_almost_closed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "almost-closed-then-closed.md",
            "几乎 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_about_closed_closure_phrase_blocks(self):
        checklist = self.write("about-closed.md", "差不多 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_about_closed_plus_current_closure_still_counts(self):
        checklist = self.write(
            "about-closed-then-closed.md",
            "差不多 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_imminent_closure_phrase_blocks(self):
        checklist = self.write("imminent.md", "行将 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_imminent_plus_current_closure_still_counts(self):
        checklist = self.write(
            "imminent-then-closed.md",
            "行将 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_looks_like_closure_phrase_blocks(self):
        checklist = self.write("looks-like.md", "看起来 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_looks_like_plus_current_closure_still_counts(self):
        checklist = self.write(
            "looks-like-then-closed.md",
            "看起来 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_seems_closure_phrase_blocks(self):
        checklist = self.write("seems.md", "似乎 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_seems_plus_current_closure_still_counts(self):
        checklist = self.write(
            "seems-then-closed.md",
            "似乎 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_should_closure_phrase_blocks(self):
        checklist = self.write("should.md", "应该 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_should_plus_current_closure_still_counts(self):
        checklist = self.write(
            "should-then-closed.md",
            "应该 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_ought_closure_phrase_blocks(self):
        checklist = self.write("ought.md", "应当 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_ought_plus_current_closure_still_counts(self):
        checklist = self.write(
            "ought-then-closed.md",
            "应当 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_or_will_closure_phrase_blocks(self):
        checklist = self.write("or-will.md", "或将 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_or_will_plus_current_closure_still_counts(self):
        checklist = self.write(
            "or-will-then-closed.md",
            "或将 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_can_write_closure_phrase_blocks(self):
        checklist = self.write("can-write.md", "可以写成 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_can_write_plus_current_closure_still_counts(self):
        checklist = self.write(
            "can-write-then-closed.md",
            "可以写成 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_please_write_closure_phrase_blocks(self):
        checklist = self.write("please-write.md", "请写成 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_please_write_plus_current_closure_still_counts(self):
        checklist = self.write(
            "please-write-then-closed.md",
            "请写成 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_write_as_closure_phrase_blocks(self):
        checklist = self.write("write-as.md", "写成 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_write_as_plus_current_closure_still_counts(self):
        checklist = self.write(
            "write-as-then-closed.md",
            "写成 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_suggest_closure_phrase_blocks(self):
        checklist = self.write("suggest.md", "建议写成 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_suggest_plus_current_closure_still_counts(self):
        checklist = self.write(
            "suggest-then-closed.md",
            "建议写成 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])

    def test_plan_write_closure_phrase_blocks(self):
        checklist = self.write("plan-write.md", "计划写成 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_plan_write_plus_current_closure_still_counts(self):
        checklist = self.write(
            "plan-write-then-closed.md",
            "计划写成 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_plan_closure_phrase_blocks(self):
        checklist = self.write("plan.md", "计划 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_plan_plus_current_closure_still_counts(self):
        checklist = self.write(
            "plan-then-closed.md",
            "计划 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_intend_closure_phrase_blocks(self):
        checklist = self.write("intend.md", "打算 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_intend_plus_current_closure_still_counts(self):
        checklist = self.write(
            "intend-then-closed.md",
            "打算 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_prepare_closure_phrase_blocks(self):
        checklist = self.write("prepare.md", "准备 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_prepare_plus_current_closure_still_counts(self):
        checklist = self.write(
            "prepare-then-closed.md",
            "准备 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_draft_write_closure_phrase_blocks(self):
        checklist = self.write("draft-write.md", "拟写成 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_draft_write_plus_current_closure_still_counts(self):
        checklist = self.write(
            "draft-write-then-closed.md",
            "拟写成 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_draft_closure_phrase_blocks(self):
        checklist = self.write("draft.md", "拟 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_draft_plus_current_closure_still_counts(self):
        checklist = self.write(
            "draft-then-closed.md",
            "拟 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_unless_closure_phrase_blocks(self):
        checklist = self.write("unless.md", "除非 S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_unless_plus_current_closure_still_counts(self):
        checklist = self.write(
            "unless-then-closed.md",
            "除非 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_hearsay_plus_current_closure_still_counts(self):
        checklist = self.write(
            "hearsay-then-closed.md",
            "据称 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])

    def test_historical_citation_plus_current_closure_still_counts(self):
        checklist = self.write(
            "historical-then-closed.md",
            "旧记录写过 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])

    def test_for_example_plus_current_closure_still_counts(self):
        checklist = self.write(
            "for-example-then-closed.md",
            "例如 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_for_instance_plus_current_closure_still_counts(self):
        checklist = self.write(
            "for-instance-then-closed.md",
            "比如 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_such_as_plus_current_closure_still_counts(self):
        checklist = self.write(
            "such-as-then-closed.md",
            "譬如 S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_blockquote_plus_current_closure_still_counts(self):
        checklist = self.write(
            "blockquote-then-closed.md",
            "> S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_fenced_plus_current_closure_still_counts(self):
        checklist = self.write(
            "fenced-then-closed.md",
            "```\nS1-01～08 已闭合。\n```\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_strikethrough_plus_current_closure_still_counts(self):
        checklist = self.write(
            "strike-then-closed.md",
            "~~S1-01～08 已闭合。~~\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_inline_code_plus_current_closure_still_counts(self):
        checklist = self.write(
            "inline-then-closed.md",
            "`S1-01～08 已闭合。`\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_indented_code_plus_current_closure_still_counts(self):
        checklist = self.write(
            "indented-then-closed.md",
            "    S1-01～08 已闭合。\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])


class TestStructuralOnly(BaselineCase):
    def test_closed_checklist_and_lock_still_not_s2(self):
        checklist = self.write("closed.md", "S1 八项均已由主人书面闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])
        self.assertFalse(out["identity_authenticated"])

    def test_declarative_closure_after_question_still_counts(self):
        checklist = self.write(
            "question-then-closed.md",
            "S1 八项均已由主人书面闭合？\nS1 八项均已由主人书面闭合。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_fullwidth_tilde_closure_phrase_still_counts(self):
        checklist = self.write("closed-range.md", "S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])


class TestContract(BaselineCase):
    def test_untrusted_checklist_sha(self):
        code, out = self.run_cli(closed_lock(), REAL_CHECKLIST, checklist_sha="0" * 64)
        self.assertEqual(code, 2)
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])

    def test_wrong_schema(self):
        checklist = self.write("closed.md", "S1 八项均已由主人书面闭合。\n")
        code, out = self.run_cli(closed_lock(schema_version="s2-01-lock/v0"), checklist)
        self.assertEqual(code, 2)

    def test_duplicate_json_key(self):
        checklist = self.write("closed.md", "S1 八项均已由主人书面闭合。\n")
        # Both values are otherwise valid schema ids; only the duplicate-key
        # check distinguishes this from a normal schema failure.
        lock_path = self.write(
            "lock.json",
            '{"schema_version":"s2-01-lock/v1","schema_version":"s2-01-lock/v1",'
            '"capability":"status-summary","capability_version":"apo-worker@0.2.1",'
            '"standard_version":"TRUST-REVIEW-1.0","s1_report":{"capability":"status-summary",'
            '"capability_version":"apo-worker@0.2.1","ruler":"synthetic-ruler","gates":{'
            '"S1-01":"CLOSED","S1-02":"CLOSED","S1-03":"CLOSED","S1-04":"CLOSED",'
            '"S1-05":"CLOSED","S1-06":"CLOSED","S1-07":"CLOSED","S1-08":"CLOSED"}},'
            '"imported_from_capability":null,"evidence_stage":null}',
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = check.main([
                "--lock", str(lock_path),
                "--s1-checklist", str(checklist),
                "--s1-checklist-sha256", sha(checklist.read_bytes()),
            ])
        out = json.loads(buf.getvalue())
        self.assertEqual(code, 2)
        self.assertIn("duplicate key", out["contract_error"])
        self.assertEqual(out["s2_01"], "NOT_TESTED")

    def test_fifo_checklist_is_contract_error(self):
        fifo = self.dir / "checklist.fifo"
        os.mkfifo(fifo)
        lock_path = self.write("lock.json", json.dumps(closed_lock()))
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = check.main([
                "--lock", str(lock_path),
                "--s1-checklist", str(fifo),
                "--s1-checklist-sha256", "a" * 64,
            ])
        out = json.loads(buf.getvalue())
        self.assertEqual(code, 2)
        self.assertIn("not a regular file", out["contract_error"])
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])


if __name__ == "__main__":
    unittest.main()
