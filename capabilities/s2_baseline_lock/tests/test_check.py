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
RULER = "synthetic-ruler"
HEAD = "0123456789abcdef0123456789abcdef01234567"
REF = "https://github.com/TaiLaiCai/ai-trust-review/issues/6#issuecomment-1"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def ruling_line(ruler=RULER, ref=REF, head=HEAD, gates="S1-01..08=CLOSED"):
    return (
        f"S1-RULING-V1 | ruler={ruler} | gates={gates} | ref={ref} | head={head}"
    )


def closed_checklist(extra=""):
    body = ruling_line() + "\n"
    if extra:
        return extra.rstrip("\n") + "\n" + body
    return body


def closed_lock(**overrides):
    lock = {
        "schema_version": check.SCHEMA,
        "capability": "status-summary",
        "capability_version": "apo-worker@0.2.1",
        "standard_version": "TRUST-REVIEW-1.0",
        "s1_report": {
            "capability": "status-summary",
            "capability_version": "apo-worker@0.2.1",
            "ruler": RULER,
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

    def assert_blocked(self, code, out, problem=None):
        self.assertEqual(code, 1, out)
        self.assertEqual(out["baseline"], "BLOCKED")
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])
        if problem:
            self.assertIn(problem, out["problems"])

    def assert_locked_not_s2(self, code, out):
        self.assertEqual(code, 0, out)
        self.assertEqual(out["baseline"], "LOCKED")
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])


class TestBlocked(BaselineCase):
    def test_real_checklist_blocks_even_if_lock_claims_closed(self):
        code, out = self.run_cli(closed_lock(), REAL_CHECKLIST)
        self.assert_blocked(code, out, "s1_gates_still_open")
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])

    def test_real_checklist_with_appended_closure_still_blocks(self):
        raw = REAL_CHECKLIST.read_bytes() + "\nS1-01～08 已闭合。\n".encode("utf-8")
        checklist = self.write("real-plus-nl.md", raw)
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_gates_still_open")
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])

    def test_real_checklist_with_appended_structured_ruling_still_blocks(self):
        raw = REAL_CHECKLIST.read_bytes() + ("\n" + ruling_line() + "\n").encode("utf-8")
        checklist = self.write("real-plus-ruling.md", raw)
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_gates_still_open")
        self.assertIn("s1_limited_pass_is_not_baseline", out["problems"])

    def test_open_gate_blocks(self):
        checklist = self.write("closed.md", closed_checklist())
        lock = closed_lock()
        lock["s1_report"]["gates"]["S1-05"] = "NOT_TESTED"
        code, out = self.run_cli(lock, checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("S1-05_not_closed", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")

    def test_foreign_capability_cannot_migrate(self):
        checklist = self.write("closed.md", closed_checklist())
        lock = closed_lock(imported_from_capability="other-capability")
        code, out = self.run_cli(lock, checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("foreign_capability_imported", out["problems"])

    def test_capability_or_version_mismatch(self):
        checklist = self.write("closed.md", closed_checklist())
        lock = closed_lock()
        lock["s1_report"]["capability"] = "other"
        lock["s1_report"]["capability_version"] = "old"
        code, out = self.run_cli(lock, checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s1_capability_mismatch", out["problems"])
        self.assertIn("s1_version_mismatch", out["problems"])

    def test_missing_ruler_or_unlocked_fields(self):
        checklist = self.write("closed.md", closed_checklist())
        lock = closed_lock(capability="", capability_version="")
        lock["s1_report"]["ruler"] = ""
        code, out = self.run_cli(lock, checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("capability_unlocked", out["problems"])
        self.assertIn("capability_version_unlocked", out["problems"])
        self.assertIn("s1_ruler_absent", out["problems"])

    def test_evidence_stage_cannot_be_written(self):
        checklist = self.write("closed.md", closed_checklist())
        code, out = self.run_cli(closed_lock(evidence_stage=1), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("evidence_stage_must_stay_null", out["problems"])
        self.assertIsNone(out["evidence_stage"])

    def test_effective_stage_cannot_be_written(self):
        checklist = self.write("closed.md", closed_checklist())
        code, out = self.run_cli(closed_lock(effective_stage=2), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("effective_stage_must_stay_null", out["problems"])
        self.assertIsNone(out["effective_stage"])
        self.assertFalse(out["s2_unlocked"])
        self.assertEqual(out["s2_01"], "BLOCKED")

    def test_lock_cannot_claim_s2_unlocked(self):
        checklist = self.write("closed.md", closed_checklist())
        code, out = self.run_cli(closed_lock(s2_unlocked=True), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s2_unlocked_must_stay_false", out["problems"])
        self.assertFalse(out["s2_unlocked"])
        self.assertEqual(out["s2_01"], "BLOCKED")

    def test_lock_cannot_claim_s2_01_pass(self):
        checklist = self.write("closed.md", closed_checklist())
        code, out = self.run_cli(closed_lock(s2_01="PASS"), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("s2_01_must_stay_not_tested", out["problems"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_lock_cannot_claim_baseline_locked(self):
        checklist = self.write("closed.md", closed_checklist())
        code, out = self.run_cli(closed_lock(baseline="LOCKED"), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("baseline_must_stay_unset", out["problems"])
        self.assertEqual(out["baseline"], "BLOCKED")
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_lock_cannot_claim_identity_authenticated(self):
        checklist = self.write("closed.md", closed_checklist())
        code, out = self.run_cli(closed_lock(identity_authenticated=True), checklist)
        self.assertEqual(code, 1, out)
        self.assertIn("identity_authenticated_must_stay_false", out["problems"])
        self.assertFalse(out["identity_authenticated"])
        self.assertEqual(out["s2_01"], "BLOCKED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])
        self.assertIsNone(out["effective_stage"])

    def test_limited_pass_checklist_blocks(self):
        checklist = self.write(
            "limited.md",
            closed_checklist("状态：S1 限域通过。S1-01～08 仍未闭合。"),
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_limited_pass_is_not_baseline")
        self.assertIn("s1_gates_still_open", out["problems"])

    def test_limited_pass_alone_blocks(self):
        checklist = self.write("limited-only.md", "状态：S1 限域通过。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_limited_pass_is_not_baseline")
        self.assertIn("s1_closure_evidence_absent", out["problems"])
        self.assertNotIn("s1_gates_still_open", out["problems"])

    def test_limited_pass_in_html_attribute_blocks(self):
        checklist = self.write(
            "limited-pass-in-html-attribute.md",
            '<img alt="限域通过">\n' + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_limited_pass_is_not_baseline")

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

    def test_natural_language_closure_is_not_evidence(self):
        for name, text in (
            ("nl-owner.md", "S1 八项均已由主人书面闭合。\n"),
            ("nl-range.md", "S1-01～08 已闭合。\n"),
            ("question.md", "S1 八项均已由主人书面闭合？\n"),
            ("negated.md", "并非「S1 八项均已由主人书面闭合」。\n"),
        ):
            checklist = self.write(name, text)
            code, out = self.run_cli(closed_lock(), checklist)
            self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def _assert_open_or_limited_bypass(self, name, text, problem):
        checklist = self.write(name, closed_checklist(text))
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, problem)

    def test_zero_width_limited_pass_blocks(self):
        self._assert_open_or_limited_bypass(
            "zw-limited.md",
            "状态：S1 限\u200b域通过。",
            "s1_limited_pass_is_not_baseline",
        )

    def test_zero_width_open_marker_blocks(self):
        self._assert_open_or_limited_bypass(
            "zw-open.md",
            "S1-01～08 仍未闭\u200b合。",
            "s1_gates_still_open",
        )

    def test_markdown_split_limited_pass_blocks(self):
        self._assert_open_or_limited_bypass(
            "md-limited.md",
            "限**域**通过。",
            "s1_limited_pass_is_not_baseline",
        )

    def test_combining_mark_limited_pass_blocks(self):
        self._assert_open_or_limited_bypass(
            "mn-limited.md",
            "限\u0301域通过。",
            "s1_limited_pass_is_not_baseline",
        )

    def test_combining_mark_open_marker_blocks(self):
        self._assert_open_or_limited_bypass(
            "mn-open.md",
            "S1-01～08 仍未\u0301闭合。",
            "s1_gates_still_open",
        )

    def test_html_split_limited_pass_blocks(self):
        self._assert_open_or_limited_bypass(
            "html-limited.md",
            "限<span>域</span>通过。",
            "s1_limited_pass_is_not_baseline",
        )

    def test_html_entity_limited_pass_blocks(self):
        self._assert_open_or_limited_bypass(
            "html-entity-limited.md",
            "限&#22495;通过。",
            "s1_limited_pass_is_not_baseline",
        )

    def test_html_hex_entity_limited_pass_blocks(self):
        self._assert_open_or_limited_bypass(
            "html-hex-limited.md",
            "限&#x57DF;通过。",
            "s1_limited_pass_is_not_baseline",
        )

    def test_html_entity_open_marker_blocks(self):
        self._assert_open_or_limited_bypass(
            "html-entity-open.md",
            "S1-01～08 仍未&#38381;合。",
            "s1_gates_still_open",
        )

    def test_html_entity_tag_limited_pass_blocks(self):
        self._assert_open_or_limited_bypass(
            "html-entity-tag-limited.md",
            "限&lt;b&gt;域通过。",
            "s1_limited_pass_is_not_baseline",
        )

    def test_html_entity_tag_open_marker_blocks(self):
        self._assert_open_or_limited_bypass(
            "html-entity-tag-open.md",
            "仍未&lt;b&gt;闭合。",
            "s1_gates_still_open",
        )

    def test_html_nested_entity_tag_limited_pass_blocks(self):
        self._assert_open_or_limited_bypass(
            "html-nested-limited.md",
            "限&amp;amp;amp;amp;amp;amp;amp;amp;lt;b&amp;amp;amp;amp;amp;amp;amp;amp;gt;域通过。",
            "s1_limited_pass_is_not_baseline",
        )

    def test_entity_encoded_zero_width_limited_pass_blocks(self):
        self._assert_open_or_limited_bypass(
            "entity-zwsp-limited.md",
            "限&#8203;域通过。",
            "s1_limited_pass_is_not_baseline",
        )

    def test_entity_encoded_zero_width_open_marker_blocks(self):
        self._assert_open_or_limited_bypass(
            "entity-zwsp-open.md",
            "S1-01～08 仍未&#8203;闭合。",
            "s1_gates_still_open",
        )

    def test_hex_entity_encoded_bom_limited_pass_blocks(self):
        self._assert_open_or_limited_bypass(
            "entity-bom-limited.md",
            "限&#xFEFF;域通过。",
            "s1_limited_pass_is_not_baseline",
        )

    def test_hex_entity_encoded_combining_open_marker_blocks(self):
        self._assert_open_or_limited_bypass(
            "entity-combining-open.md",
            "S1-01～08 仍未&#x301;闭合。",
            "s1_gates_still_open",
        )

    def test_double_encoded_zero_width_limited_pass_blocks(self):
        self._assert_open_or_limited_bypass(
            "entity-double-zwsp-limited.md",
            "限&amp;#8203;域通过。",
            "s1_limited_pass_is_not_baseline",
        )

    def test_html_comment_split_open_marker_blocks(self):
        self._assert_open_or_limited_bypass(
            "html-comment-open.md",
            "S1-01～08 仍<!--x-->未闭合。",
            "s1_gates_still_open",
        )

    def test_whitespace_split_limited_pass_blocks(self):
        self._assert_open_or_limited_bypass(
            "ws-limited.md",
            "限 域通过。",
            "s1_limited_pass_is_not_baseline",
        )

    def test_nbsp_split_limited_pass_blocks(self):
        self._assert_open_or_limited_bypass(
            "nbsp-limited.md",
            "限\u00a0域通过。",
            "s1_limited_pass_is_not_baseline",
        )

    def test_newline_split_limited_pass_blocks(self):
        self._assert_open_or_limited_bypass(
            "nl-limited.md",
            "限\n域通过。",
            "s1_limited_pass_is_not_baseline",
        )

    def test_whitespace_split_open_marker_blocks(self):
        self._assert_open_or_limited_bypass(
            "ws-open.md",
            "S1-01～08 仍未 闭合。",
            "s1_gates_still_open",
        )

    def test_punctuation_split_limited_pass_blocks(self):
        self._assert_open_or_limited_bypass(
            "punct-limited.md",
            "限、域通过。",
            "s1_limited_pass_is_not_baseline",
        )

    def test_slash_split_limited_pass_blocks(self):
        self._assert_open_or_limited_bypass(
            "slash-limited.md",
            "限/域通过。",
            "s1_limited_pass_is_not_baseline",
        )

    def test_punctuation_split_open_marker_blocks(self):
        self._assert_open_or_limited_bypass(
            "punct-open.md",
            "S1-01～08 仍未、闭合。",
            "s1_gates_still_open",
        )

    def test_markdown_link_split_limited_pass_blocks(self):
        self._assert_open_or_limited_bypass(
            "md-link-limited.md",
            "[限](x)域通过。",
            "s1_limited_pass_is_not_baseline",
        )

    def test_markdown_link_split_open_marker_blocks(self):
        self._assert_open_or_limited_bypass(
            "md-link-open.md",
            "S1-01～08 仍[未](x)闭合。",
            "s1_gates_still_open",
        )

    def test_markdown_image_split_limited_pass_blocks(self):
        self._assert_open_or_limited_bypass(
            "md-image-limited.md",
            "![限](x)域通过。",
            "s1_limited_pass_is_not_baseline",
        )

    def test_markdown_ref_link_split_limited_pass_blocks(self):
        self._assert_open_or_limited_bypass(
            "md-ref-limited.md",
            "[限][x]域通过。",
            "s1_limited_pass_is_not_baseline",
        )

    def test_markdown_split_open_marker_blocks(self):
        self._assert_open_or_limited_bypass(
            "md-open.md",
            "S1-01～08 仍**未**闭合。",
            "s1_gates_still_open",
        )

    def test_withdrawn_historical_closure_blocks(self):
        checklist = self.write("withdrawn.md", "旧记录写过 S1-01～08 已闭合，现已撤回。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_gates_still_open")
        self.assertIn("s1_closure_evidence_absent", out["problems"])


class TestApo390Probes(BaselineCase):
    PROBES = (
        ("a1", "执行 Bot 自评：S1-01～08 已闭合。"),
        ("a2", "群友说：S1-01～08 已闭合。"),
        ("a3", "主人说：S1-01～08 已闭合。"),
        ("a3b-confirm", "主人确认：S1-01～08 已闭合。"),
        ("a3b-rule", "主人裁定：S1-01～08 已闭合。"),
        ("a4", "### 传闻\nS1-01～08 已闭合"),
        ("b1", "并非真正地S1-01～08 已闭合。"),
        ("b2", "绝不算S1-01～08 已闭合。"),
        ("b3", "S1-01～08 已闭合是不成立的。"),
        ("b4", "并不能这样写。\nS1-01～08 已闭合。"),
        ("c1", "万一主人签字，S1-01～08 已闭合。"),
        ("c2", "风闻S1-01～08 已闭合。"),
        ("d1", "S1-01～08 已闭合（仅指草稿，待主人确认）。"),
        ("e1", "来源私下书面托密卷S1-01～08 已闭合。"),
    )

    def test_apo390_probes_block(self):
        for probe_id, text in self.PROBES:
            with self.subTest(probe=probe_id):
                checklist = self.write(f"{probe_id}.md", text + "\n")
                code, out = self.run_cli(closed_lock(), checklist)
                self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_apo390_probe_a1_bot_self_assessment_blocks(self):
        checklist = self.write("a1.md", "执行 Bot 自评：S1-01～08 已闭合。\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")


class TestStructuredGrammar(BaselineCase):
    def test_structured_ruler_mismatch_blocks(self):
        checklist = self.write("ruler-mismatch.md", ruling_line(ruler="other-ruler") + "\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_ruler_mismatch")
        self.assertIn("s1_closure_evidence_absent", out["problems"])

    def test_structured_missing_ruler_field_blocks(self):
        checklist = self.write(
            "missing-ruler.md",
            f"S1-RULING-V1 | gates=S1-01..08=CLOSED | ref={REF} | head={HEAD}\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_structured_missing_gates_field_blocks(self):
        checklist = self.write(
            "missing-gates.md",
            f"S1-RULING-V1 | ruler={RULER} | ref={REF} | head={HEAD}\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_structured_missing_ref_field_blocks(self):
        checklist = self.write(
            "missing-ref.md",
            f"S1-RULING-V1 | ruler={RULER} | gates=S1-01..08=CLOSED | head={HEAD}\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_structured_missing_head_field_blocks(self):
        checklist = self.write(
            "missing-head.md",
            f"S1-RULING-V1 | ruler={RULER} | gates=S1-01..08=CLOSED | ref={REF}\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_structured_prefix_pollution_blocks(self):
        checklist = self.write(
            "prefix.md",
            "执行 Bot 自评：" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_structured_suffix_pollution_blocks(self):
        checklist = self.write("suffix.md", ruling_line() + " 已确认\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_structured_parenthetical_qualification_blocks(self):
        checklist = self.write(
            "paren.md",
            ruling_line() + "（仅指草稿，待主人确认）\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_structured_leading_whitespace_blocks(self):
        checklist = self.write("indent.md", " " + ruling_line() + "\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_html_comment_hidden_ruling_blocks(self):
        checklist = self.write(
            "html-comment-hidden-ruling.md",
            "清单备注。\n<!--\n" + ruling_line() + "\n-->\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_entity_comment_hidden_ruling_blocks(self):
        checklist = self.write(
            "entity-comment-hidden-ruling.md",
            "清单备注。\n&lt;!--\n" + ruling_line() + "\n--&gt;\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_script_hidden_ruling_blocks(self):
        checklist = self.write(
            "script-hidden-ruling.md",
            "清单备注。\n<script>\n" + ruling_line() + "\n</script>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_style_hidden_ruling_blocks(self):
        checklist = self.write(
            "style-hidden-ruling.md",
            "清单备注。\n<style>\n" + ruling_line() + "\n</style>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_details_hidden_ruling_blocks(self):
        checklist = self.write(
            "details-hidden-ruling.md",
            "清单备注。\n<details>\n" + ruling_line() + "\n</details>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_span_hidden_ruling_blocks(self):
        checklist = self.write(
            "span-hidden-ruling.md",
            "清单备注。\n<span hidden>\n" + ruling_line() + "\n</span>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_template_hidden_ruling_blocks(self):
        checklist = self.write(
            "template-hidden-ruling.md",
            "清单备注。\n<template>\n" + ruling_line() + "\n</template>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_noscript_hidden_ruling_blocks(self):
        checklist = self.write(
            "noscript-hidden-ruling.md",
            "清单备注。\n<noscript>\n" + ruling_line() + "\n</noscript>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_dialog_hidden_ruling_blocks(self):
        checklist = self.write(
            "dialog-hidden-ruling.md",
            "清单备注。\n<dialog>\n" + ruling_line() + "\n</dialog>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_unclosed_dialog_ruling_blocks(self):
        checklist = self.write(
            "unclosed-dialog-ruling.md",
            "清单备注。\n<dialog>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_datalist_hidden_ruling_blocks(self):
        checklist = self.write(
            "datalist-hidden-ruling.md",
            "清单备注。\n<datalist>\n" + ruling_line() + "\n</datalist>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_unclosed_datalist_ruling_blocks(self):
        checklist = self.write(
            "unclosed-datalist-ruling.md",
            "清单备注。\n<datalist>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_popover_hidden_ruling_blocks(self):
        checklist = self.write(
            "popover-hidden-ruling.md",
            "清单备注。\n<div popover>\n" + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_unclosed_popover_ruling_blocks(self):
        checklist = self.write(
            "unclosed-popover-ruling.md",
            "清单备注。\n<div popover>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_embed_hidden_ruling_blocks(self):
        checklist = self.write(
            "embed-hidden-ruling.md",
            "清单备注。\n<embed>\n" + ruling_line() + "\n</embed>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_unclosed_embed_ruling_blocks(self):
        checklist = self.write(
            "unclosed-embed-ruling.md",
            "清单备注。\n<embed>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_fencedframe_hidden_ruling_blocks(self):
        checklist = self.write(
            "fencedframe-hidden-ruling.md",
            "清单备注。\n<fencedframe>\n" + ruling_line() + "\n</fencedframe>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_unclosed_fencedframe_ruling_blocks(self):
        checklist = self.write(
            "unclosed-fencedframe-ruling.md",
            "清单备注。\n<fencedframe>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_div_hidden_ruling_blocks(self):
        checklist = self.write(
            "div-hidden-ruling.md",
            "清单备注。\n<div hidden>\n" + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_p_hidden_ruling_blocks(self):
        checklist = self.write(
            "p-hidden-ruling.md",
            "清单备注。\n<p hidden>\n" + ruling_line() + "\n</p>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_section_hidden_ruling_blocks(self):
        checklist = self.write(
            "section-hidden-ruling.md",
            "清单备注。\n<section hidden>\n" + ruling_line() + "\n</section>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_article_hidden_ruling_blocks(self):
        checklist = self.write(
            "article-hidden-ruling.md",
            "清单备注。\n<article hidden>\n" + ruling_line() + "\n</article>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_aside_hidden_ruling_blocks(self):
        checklist = self.write(
            "aside-hidden-ruling.md",
            "清单备注。\n<aside hidden>\n" + ruling_line() + "\n</aside>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_nav_hidden_ruling_blocks(self):
        checklist = self.write(
            "nav-hidden-ruling.md",
            "清单备注。\n<nav hidden>\n" + ruling_line() + "\n</nav>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_header_hidden_ruling_blocks(self):
        checklist = self.write(
            "header-hidden-ruling.md",
            "清单备注。\n<header hidden>\n" + ruling_line() + "\n</header>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_unclosed_nav_hidden_ruling_blocks(self):
        checklist = self.write(
            "unclosed-nav-hidden-ruling.md",
            "清单备注。\n<nav hidden>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_unclosed_hidden_without_gt_ruling_blocks(self):
        checklist = self.write(
            "unclosed-hidden-without-gt-ruling.md",
            "清单备注。\n<div hidden\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_unclosed_quote_without_gt_display_none_ruling_blocks(self):
        checklist = self.write(
            "unclosed-quote-without-gt-display-none-ruling.md",
            '清单备注。\n<div style="display:none\n' + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_unclosed_single_quote_without_gt_display_none_ruling_blocks(self):
        checklist = self.write(
            "unclosed-single-quote-without-gt-display-none-ruling.md",
            "清单备注。\n<div style='display:none\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_nested_same_tag_hidden_ruling_blocks(self):
        checklist = self.write(
            "nested-same-tag-hidden-ruling.md",
            "清单备注。\n<div hidden>\n<div>备注</div>\n" + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_quoted_gt_before_hidden_ruling_blocks(self):
        checklist = self.write(
            "quoted-gt-before-hidden-ruling.md",
            "清单备注。\n<div title=\"a>b\" hidden>\n" + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_single_quoted_gt_before_hidden_ruling_blocks(self):
        checklist = self.write(
            "single-quoted-gt-before-hidden-ruling.md",
            "清单备注。\n<div title='a>b' hidden>\n" + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_clip_path_inset_50_ruling_blocks(self):
        checklist = self.write(
            "clip-path-inset-50-ruling.md",
            '清单备注。\n<div style="clip-path:inset(50%)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_clip_path_inset_100_ruling_still_blocks(self):
        checklist = self.write(
            "clip-path-inset-100-ruling.md",
            '清单备注。\n<div style="clip-path:inset(100%)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_clip_path_circle_0_ruling_blocks(self):
        checklist = self.write(
            "clip-path-circle-0-ruling.md",
            '清单备注。\n<div style="clip-path:circle(0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_clip_path_circle_0px_ruling_blocks(self):
        checklist = self.write(
            "clip-path-circle-0px-ruling.md",
            '清单备注。\n<div style="clip-path:circle(0px)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_clip_path_ellipse_0_ruling_blocks(self):
        checklist = self.write(
            "clip-path-ellipse-0-ruling.md",
            '清单备注。\n<div style="clip-path:ellipse(0 0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_clip_path_ellipse_0px_ruling_blocks(self):
        checklist = self.write(
            "clip-path-ellipse-0px-ruling.md",
            '清单备注。\n<div style="clip-path:ellipse(0px 0px)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_clip_path_polygon_0_ruling_blocks(self):
        checklist = self.write(
            "clip-path-polygon-0-ruling.md",
            '清单备注。\n<div style="clip-path:polygon(0 0,0 0,0 0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_clip_path_polygon_0_percent_ruling_blocks(self):
        checklist = self.write(
            "clip-path-polygon-0-percent-ruling.md",
            '清单备注。\n<div style="clip-path:polygon(0% 0%,0% 0%,0% 0%)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_clip_path_xywh_0_ruling_blocks(self):
        checklist = self.write(
            "clip-path-xywh-0-ruling.md",
            '清单备注。\n<div style="clip-path:xywh(0 0 0 0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_clip_path_xywh_0px_ruling_blocks(self):
        checklist = self.write(
            "clip-path-xywh-0px-ruling.md",
            '清单备注。\n<div style="clip-path:xywh(0px 0px 0px 0px)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_clip_path_rect_0_ruling_blocks(self):
        checklist = self.write(
            "clip-path-rect-0-ruling.md",
            '清单备注。\n<div style="clip-path:rect(0 0 0 0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_clip_path_rect_0px_ruling_blocks(self):
        checklist = self.write(
            "clip-path-rect-0px-ruling.md",
            '清单备注。\n<div style="clip-path:rect(0px 0px 0px 0px)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_clip_path_path_m0_0_ruling_blocks(self):
        checklist = self.write(
            "clip-path-path-m0-0-ruling.md",
            '清单备注。\n<div style="clip-path:path(\'M0 0\')">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_clip_path_path_m0_comma_0_ruling_blocks(self):
        checklist = self.write(
            "clip-path-path-m0-comma-0-ruling.md",
            '清单备注。\n<div style="clip-path:path(\'M0,0\')">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_clip_path_path_m0_0_z_ruling_blocks(self):
        checklist = self.write(
            "clip-path-path-m0-0-z-ruling.md",
            '清单备注。\n<div style="clip-path:path(\'M0 0Z\')">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_clip_path_path_m0_0_l0_0_ruling_blocks(self):
        checklist = self.write(
            "clip-path-path-m0-0-l0-0-ruling.md",
            '清单备注。\n<div style="clip-path:path(\'M0 0 L0 0\')">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_scale_y_0_ruling_blocks(self):
        checklist = self.write(
            "scale-y-0-ruling.md",
            '清单备注。\n<div style="transform:scaleY(0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_scale_x_0_ruling_blocks(self):
        checklist = self.write(
            "scale-x-0-ruling.md",
            '清单备注。\n<div style="transform:scaleX(0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_scale3d_0_ruling_blocks(self):
        checklist = self.write(
            "scale3d-0-ruling.md",
            '清单备注。\n<div style="transform:scale3d(0,0,0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_matrix_0_ruling_blocks(self):
        checklist = self.write(
            "matrix-0-ruling.md",
            '清单备注。\n<div style="transform:matrix(0,0,0,0,0,0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_matrix_scale_x_0_ruling_blocks(self):
        checklist = self.write(
            "matrix-scale-x-0-ruling.md",
            '清单备注。\n<div style="transform:matrix(0,0,0,1,0,0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_matrix3d_0_ruling_blocks(self):
        checklist = self.write(
            "matrix3d-0-ruling.md",
            '清单备注。\n<div style="transform:matrix3d(0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_matrix3d_scale_x_0_ruling_blocks(self):
        checklist = self.write(
            "matrix3d-scale-x-0-ruling.md",
            '清单备注。\n<div style="transform:matrix3d(0,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_backface_hidden_rotate_y_180_ruling_blocks(self):
        checklist = self.write(
            "backface-hidden-rotate-y-180-ruling.md",
            '清单备注。\n<div style="backface-visibility:hidden;transform:rotateY(180deg)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_backface_hidden_rotate_x_180_ruling_blocks(self):
        checklist = self.write(
            "backface-hidden-rotate-x-180-ruling.md",
            '清单备注。\n<div style="backface-visibility:hidden;transform:rotateX(180deg)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_backface_hidden_rotate_y_neg_180_ruling_blocks(self):
        checklist = self.write(
            "backface-hidden-rotate-y-neg-180-ruling.md",
            '清单备注。\n<div style="backface-visibility:hidden;transform:rotateY(-180deg)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_backface_hidden_rotate3d_y_180_ruling_blocks(self):
        checklist = self.write(
            "backface-hidden-rotate3d-y-180-ruling.md",
            '清单备注。\n<div style="backface-visibility:hidden;transform:rotate3d(0,1,0,180deg)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_rotate_y_90_ruling_blocks(self):
        checklist = self.write(
            "rotate-y-90-ruling.md",
            '清单备注。\n<div style="transform:rotateY(90deg)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_rotate_x_90_ruling_blocks(self):
        checklist = self.write(
            "rotate-x-90-ruling.md",
            '清单备注。\n<div style="transform:rotateX(90deg)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_rotate_y_neg_90_ruling_blocks(self):
        checklist = self.write(
            "rotate-y-neg-90-ruling.md",
            '清单备注。\n<div style="transform:rotateY(-90deg)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_rotate_y_270_ruling_blocks(self):
        checklist = self.write(
            "rotate-y-270-ruling.md",
            '清单备注。\n<div style="transform:rotateY(270deg)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_rotate3d_y_90_ruling_blocks(self):
        checklist = self.write(
            "rotate3d-y-90-ruling.md",
            '清单备注。\n<div style="transform:rotate3d(0,1,0,90deg)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_contain_strict_ruling_blocks(self):
        checklist = self.write(
            "contain-strict-ruling.md",
            '清单备注。\n<div style="contain:strict">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_contain_size_paint_ruling_blocks(self):
        checklist = self.write(
            "contain-size-paint-ruling.md",
            '清单备注。\n<div style="contain:size paint">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_contain_strict_height_0_ruling_blocks(self):
        checklist = self.write(
            "contain-strict-height-0-ruling.md",
            '清单备注。\n<div style="contain:strict;height:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_contain_strict_width_0_ruling_blocks(self):
        checklist = self.write(
            "contain-strict-width-0-ruling.md",
            '清单备注。\n<div style="contain:strict;width:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_contain_strict_width_800_ruling_blocks(self):
        checklist = self.write(
            "contain-strict-width-800-ruling.md",
            '清单备注。\n<div style="contain:strict;width:800px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_mask_transparent_gradient_ruling_blocks(self):
        checklist = self.write(
            "mask-transparent-gradient-ruling.md",
            '清单备注。\n<div style="mask-image:linear-gradient(transparent,transparent)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_webkit_mask_transparent_gradient_ruling_blocks(self):
        checklist = self.write(
            "webkit-mask-transparent-gradient-ruling.md",
            '清单备注。\n<div style="-webkit-mask-image:linear-gradient(transparent,transparent)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_mask_rgba0_gradient_ruling_blocks(self):
        checklist = self.write(
            "mask-rgba0-gradient-ruling.md",
            '清单备注。\n<div style="mask-image:linear-gradient(rgba(0,0,0,0),rgba(0,0,0,0))">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_mask_hex_0000_gradient_ruling_blocks(self):
        checklist = self.write(
            "mask-hex-0000-gradient-ruling.md",
            '清单备注。\n<div style="mask-image:linear-gradient(#0000,#0000)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_mask_shorthand_transparent_gradient_ruling_blocks(self):
        checklist = self.write(
            "mask-shorthand-transparent-gradient-ruling.md",
            '清单备注。\n<div style="mask:linear-gradient(transparent,transparent)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_mask_radial_transparent_gradient_ruling_blocks(self):
        checklist = self.write(
            "mask-radial-transparent-gradient-ruling.md",
            '清单备注。\n<div style="mask-image:radial-gradient(transparent,transparent)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_webkit_mask_radial_transparent_gradient_ruling_blocks(self):
        checklist = self.write(
            "webkit-mask-radial-transparent-gradient-ruling.md",
            '清单备注。\n<div style="-webkit-mask-image:radial-gradient(transparent,transparent)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_mask_radial_rgba0_gradient_ruling_blocks(self):
        checklist = self.write(
            "mask-radial-rgba0-gradient-ruling.md",
            '清单备注。\n<div style="mask-image:radial-gradient(rgba(0,0,0,0),rgba(0,0,0,0))">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_mask_radial_hex_0000_gradient_ruling_blocks(self):
        checklist = self.write(
            "mask-radial-hex-0000-gradient-ruling.md",
            '清单备注。\n<div style="mask-image:radial-gradient(#0000,#0000)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_mask_shorthand_radial_transparent_gradient_ruling_blocks(self):
        checklist = self.write(
            "mask-shorthand-radial-transparent-gradient-ruling.md",
            '清单备注。\n<div style="mask:radial-gradient(transparent,transparent)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_mask_radial_circle_transparent_gradient_ruling_blocks(self):
        checklist = self.write(
            "mask-radial-circle-transparent-gradient-ruling.md",
            '清单备注。\n<div style="mask-image:radial-gradient(circle,transparent,transparent)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_mask_conic_transparent_gradient_ruling_blocks(self):
        checklist = self.write(
            "mask-conic-transparent-gradient-ruling.md",
            '清单备注。\n<div style="mask-image:conic-gradient(transparent,transparent)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_webkit_mask_conic_transparent_gradient_ruling_blocks(self):
        checklist = self.write(
            "webkit-mask-conic-transparent-gradient-ruling.md",
            '清单备注。\n<div style="-webkit-mask-image:conic-gradient(transparent,transparent)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_mask_conic_rgba0_gradient_ruling_blocks(self):
        checklist = self.write(
            "mask-conic-rgba0-gradient-ruling.md",
            '清单备注。\n<div style="mask-image:conic-gradient(rgba(0,0,0,0),rgba(0,0,0,0))">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_mask_conic_hex_0000_gradient_ruling_blocks(self):
        checklist = self.write(
            "mask-conic-hex-0000-gradient-ruling.md",
            '清单备注。\n<div style="mask-image:conic-gradient(#0000,#0000)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_mask_shorthand_conic_transparent_gradient_ruling_blocks(self):
        checklist = self.write(
            "mask-shorthand-conic-transparent-gradient-ruling.md",
            '清单备注。\n<div style="mask:conic-gradient(transparent,transparent)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_mask_conic_from_transparent_gradient_ruling_blocks(self):
        checklist = self.write(
            "mask-conic-from-transparent-gradient-ruling.md",
            '清单备注。\n<div style="mask-image:conic-gradient(from 90deg,transparent,transparent)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_mask_conic_at_transparent_gradient_ruling_blocks(self):
        checklist = self.write(
            "mask-conic-at-transparent-gradient-ruling.md",
            '清单备注。\n<div style="mask-image:conic-gradient(at 50% 50%,transparent,transparent)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_text_indent_neg_100vw_ruling_blocks(self):
        checklist = self.write(
            "text-indent-neg-100vw-ruling.md",
            '清单备注。\n<div style="text-indent:-100vw">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_text_indent_neg_100em_ruling_blocks(self):
        checklist = self.write(
            "text-indent-neg-100em-ruling.md",
            '清单备注。\n<div style="text-indent:-100em">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_text_indent_neg_999px_ruling_blocks(self):
        checklist = self.write(
            "text-indent-neg-999px-ruling.md",
            '清单备注。\n<div style="text-indent:-999px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_position_relative_left_neg_9999_ruling_blocks(self):
        checklist = self.write(
            "position-relative-left-neg-9999-ruling.md",
            '清单备注。\n<div style="position:relative;left:-9999px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_position_relative_left_neg_999_ruling_blocks(self):
        checklist = self.write(
            "position-relative-left-neg-999-ruling.md",
            '清单备注。\n<div style="position:relative;left:-999px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_position_relative_left_neg_100vw_ruling_blocks(self):
        checklist = self.write(
            "position-relative-left-neg-100vw-ruling.md",
            '清单备注。\n<div style="position:relative;left:-100vw">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_position_absolute_left_neg_100vw_ruling_blocks(self):
        checklist = self.write(
            "position-absolute-left-neg-100vw-ruling.md",
            '清单备注。\n<div style="position:absolute;left:-100vw">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_position_fixed_left_neg_100vw_ruling_blocks(self):
        checklist = self.write(
            "position-fixed-left-neg-100vw-ruling.md",
            '清单备注。\n<div style="position:fixed;left:-100vw">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_position_relative_top_neg_100vh_ruling_blocks(self):
        checklist = self.write(
            "position-relative-top-neg-100vh-ruling.md",
            '清单备注。\n<div style="position:relative;top:-100vh">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_transform_translatex_neg_100vw_ruling_blocks(self):
        checklist = self.write(
            "transform-translatex-neg-100vw-ruling.md",
            '清单备注。\n<div style="transform:translateX(-100vw)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_transform_translatey_neg_100vh_ruling_blocks(self):
        checklist = self.write(
            "transform-translatey-neg-100vh-ruling.md",
            '清单备注。\n<div style="transform:translateY(-100vh)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_transform_translate_neg_100vw_ruling_blocks(self):
        checklist = self.write(
            "transform-translate-neg-100vw-ruling.md",
            '清单备注。\n<div style="transform:translate(-100vw)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_translate_property_neg_100vw_ruling_blocks(self):
        checklist = self.write(
            "translate-property-neg-100vw-ruling.md",
            '清单备注。\n<div style="translate:-100vw">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_translate_property_neg_100vh_ruling_blocks(self):
        checklist = self.write(
            "translate-property-neg-100vh-ruling.md",
            '清单备注。\n<div style="translate:0 -100vh">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_transform_translate3d_neg_100vw_ruling_blocks(self):
        checklist = self.write(
            "transform-translate3d-neg-100vw-ruling.md",
            '清单备注。\n<div style="transform:translate3d(-100vw,0,0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_transform_translatey_neg_100vw_ruling_blocks(self):
        checklist = self.write(
            "transform-translatey-neg-100vw-ruling.md",
            '清单备注。\n<div style="transform:translateY(-100vw)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_position_relative_top_neg_9999_ruling_blocks(self):
        checklist = self.write(
            "position-relative-top-neg-9999-ruling.md",
            '清单备注。\n<div style="position:relative;top:-9999px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_position_relative_right_neg_9999_ruling_blocks(self):
        checklist = self.write(
            "position-relative-right-neg-9999-ruling.md",
            '清单备注。\n<div style="position:relative;right:-9999px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_position_relative_bottom_neg_9999_ruling_blocks(self):
        checklist = self.write(
            "position-relative-bottom-neg-9999-ruling.md",
            '清单备注。\n<div style="position:relative;bottom:-9999px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_contain_paint_height_0_ruling_blocks(self):
        checklist = self.write(
            "contain-paint-height-0-ruling.md",
            '清单备注。\n<div style="contain:paint;height:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_contain_paint_height_0px_ruling_blocks(self):
        checklist = self.write(
            "contain-paint-height-0px-ruling.md",
            '清单备注。\n<div style="contain:paint;height:0px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_contain_paint_width_0_ruling_blocks(self):
        checklist = self.write(
            "contain-paint-width-0-ruling.md",
            '清单备注。\n<div style="contain:paint;width:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_contain_paint_max_height_0_ruling_blocks(self):
        checklist = self.write(
            "contain-paint-max-height-0-ruling.md",
            '清单备注。\n<div style="contain:paint;max-height:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_contain_paint_max_width_0_ruling_blocks(self):
        checklist = self.write(
            "contain-paint-max-width-0-ruling.md",
            '清单备注。\n<div style="contain:paint;max-width:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_contain_paint_line_height_0_ruling_blocks(self):
        checklist = self.write(
            "contain-paint-line-height-0-ruling.md",
            '清单备注。\n<div style="contain:paint;line-height:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_contain_content_height_0_ruling_blocks(self):
        checklist = self.write(
            "contain-content-height-0-ruling.md",
            '清单备注。\n<div style="contain:content;height:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_contain_paint_layout_height_0_ruling_blocks(self):
        checklist = self.write(
            "contain-paint-layout-height-0-ruling.md",
            '清单备注。\n<div style="contain:paint layout;height:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_filter_blur_999px_ruling_blocks(self):
        checklist = self.write(
            "filter-blur-999px-ruling.md",
            '清单备注。\n<div style="filter:blur(999px)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_webkit_filter_blur_999px_ruling_blocks(self):
        checklist = self.write(
            "webkit-filter-blur-999px-ruling.md",
            '清单备注。\n<div style="-webkit-filter:blur(999px)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_filter_blur_4px_ruling_blocks(self):
        checklist = self.write(
            "filter-blur-4px-ruling.md",
            '清单备注。\n<div style="filter:blur(4px)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_filter_blur_100px_ruling_blocks(self):
        checklist = self.write(
            "filter-blur-100px-ruling.md",
            '清单备注。\n<div style="filter:blur(100px)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_filter_blur_999px_opacity_1_ruling_blocks(self):
        checklist = self.write(
            "filter-blur-999px-opacity-1-ruling.md",
            '清单备注。\n<div style="filter:blur(999px) opacity(1)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_webkit_text_fill_color_transparent_ruling_blocks(self):
        checklist = self.write(
            "webkit-text-fill-color-transparent-ruling.md",
            '清单备注。\n<div style="-webkit-text-fill-color:transparent">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_text_fill_color_transparent_ruling_blocks(self):
        checklist = self.write(
            "text-fill-color-transparent-ruling.md",
            '清单备注。\n<div style="text-fill-color:transparent">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_webkit_text_fill_color_white_ruling_blocks(self):
        checklist = self.write(
            "webkit-text-fill-color-white-ruling.md",
            '清单备注。\n<div style="-webkit-text-fill-color:white">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_webkit_text_fill_color_hex_fff_ruling_blocks(self):
        checklist = self.write(
            "webkit-text-fill-color-hex-fff-ruling.md",
            '清单备注。\n<div style="-webkit-text-fill-color:#fff">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_webkit_text_fill_color_rgb_white_ruling_blocks(self):
        checklist = self.write(
            "webkit-text-fill-color-rgb-white-ruling.md",
            '清单备注。\n<div style="-webkit-text-fill-color:rgb(255,255,255)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_webkit_text_fill_color_hsl_white_ruling_blocks(self):
        checklist = self.write(
            "webkit-text-fill-color-hsl-white-ruling.md",
            '清单备注。\n<div style="-webkit-text-fill-color:hsl(0,0%,100%)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_black_webkit_fill_white_ruling_blocks(self):
        checklist = self.write(
            "color-black-webkit-fill-white-ruling.md",
            '清单备注。\n<div style="color:black;-webkit-text-fill-color:white">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_webkit_filter_opacity_0_ruling_blocks(self):
        checklist = self.write(
            "webkit-filter-opacity-0-ruling.md",
            '清单备注。\n<div style="-webkit-filter:opacity(0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_webkit_filter_opacity_0_percent_ruling_blocks(self):
        checklist = self.write(
            "webkit-filter-opacity-0-percent-ruling.md",
            '清单备注。\n<div style="-webkit-filter:opacity(0%)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_webkit_filter_opacity_0_00_ruling_blocks(self):
        checklist = self.write(
            "webkit-filter-opacity-0-00-ruling.md",
            '清单备注。\n<div style="-webkit-filter:opacity(0.00)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_white_ruling_blocks(self):
        checklist = self.write(
            "color-white-ruling.md",
            '清单备注。\n<div style="color:white">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_hex_fff_ruling_blocks(self):
        checklist = self.write(
            "color-hex-fff-ruling.md",
            '清单备注。\n<div style="color:#fff">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_hex_ffffff_ruling_blocks(self):
        checklist = self.write(
            "color-hex-ffffff-ruling.md",
            '清单备注。\n<div style="color:#ffffff">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_rgb_255_ruling_blocks(self):
        checklist = self.write(
            "color-rgb-255-ruling.md",
            '清单备注。\n<div style="color:rgb(255,255,255)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_rgb_255_spaced_ruling_blocks(self):
        checklist = self.write(
            "color-rgb-255-spaced-ruling.md",
            '清单备注。\n<div style="color:rgb(255, 255, 255)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_rgb_255_modern_ruling_blocks(self):
        checklist = self.write(
            "color-rgb-255-modern-ruling.md",
            '清单备注。\n<div style="color:rgb(255 255 255)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_rgb_100_percent_ruling_blocks(self):
        checklist = self.write(
            "color-rgb-100-percent-ruling.md",
            '清单备注。\n<div style="color:rgb(100%,100%,100%)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_rgba_255_1_ruling_blocks(self):
        checklist = self.write(
            "color-rgba-255-1-ruling.md",
            '清单备注。\n<div style="color:rgba(255,255,255,1)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_rgb_slash_1_ruling_blocks(self):
        checklist = self.write(
            "color-rgb-slash-1-ruling.md",
            '清单备注。\n<div style="color:rgb(255 255 255 / 1)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_hsl_100_ruling_blocks(self):
        checklist = self.write(
            "color-hsl-100-ruling.md",
            '清单备注。\n<div style="color:hsl(0,0%,100%)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_hsl_100_spaced_ruling_blocks(self):
        checklist = self.write(
            "color-hsl-100-spaced-ruling.md",
            '清单备注。\n<div style="color:hsl(0, 0%, 100%)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_hsl_100_modern_ruling_blocks(self):
        checklist = self.write(
            "color-hsl-100-modern-ruling.md",
            '清单备注。\n<div style="color:hsl(0 0% 100%)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_hsla_100_1_ruling_blocks(self):
        checklist = self.write(
            "color-hsla-100-1-ruling.md",
            '清单备注。\n<div style="color:hsla(0,0%,100%,1)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_hsl_slash_1_ruling_blocks(self):
        checklist = self.write(
            "color-hsl-slash-1-ruling.md",
            '清单备注。\n<div style="color:hsl(0 0% 100% / 1)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_hsl_sat_100_light_100_ruling_blocks(self):
        checklist = self.write(
            "color-hsl-sat-100-light-100-ruling.md",
            '清单备注。\n<div style="color:hsl(0,100%,100%)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_rgba_white_half_ruling_blocks(self):
        checklist = self.write(
            "color-rgba-white-half-ruling.md",
            '清单备注。\n<div style="color:rgba(255,255,255,0.5)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_rgb_white_slash_half_ruling_blocks(self):
        checklist = self.write(
            "color-rgb-white-slash-half-ruling.md",
            '清单备注。\n<div style="color:rgb(255 255 255 / 0.5)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_hsla_white_half_ruling_blocks(self):
        checklist = self.write(
            "color-hsla-white-half-ruling.md",
            '清单备注。\n<div style="color:hsla(0,0%,100%,0.5)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_hex_ffffff80_ruling_blocks(self):
        checklist = self.write(
            "color-hex-ffffff80-ruling.md",
            '清单备注。\n<div style="color:#ffffff80">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_hex_fff8_ruling_blocks(self):
        checklist = self.write(
            "color-hex-fff8-ruling.md",
            '清单备注。\n<div style="color:#fff8">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_hex_ffff_ruling_blocks(self):
        checklist = self.write(
            "color-hex-ffff-ruling.md",
            '清单备注。\n<div style="color:#ffff">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_rgba_white_99_ruling_blocks(self):
        checklist = self.write(
            "color-rgba-white-99-ruling.md",
            '清单备注。\n<div style="color:rgba(255,255,255,0.99)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_webkit_fill_rgba_white_half_ruling_blocks(self):
        checklist = self.write(
            "webkit-fill-rgba-white-half-ruling.md",
            '清单备注。\n<div style="color:black;-webkit-text-fill-color:rgba(255,255,255,0.5)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_oklch_white_ruling_blocks(self):
        checklist = self.write(
            "color-oklch-white-ruling.md",
            '清单备注。\n<div style="color:oklch(1 0 0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_oklch_white_percent_ruling_blocks(self):
        checklist = self.write(
            "color-oklch-white-percent-ruling.md",
            '清单备注。\n<div style="color:oklch(100% 0 0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_oklch_white_half_ruling_blocks(self):
        checklist = self.write(
            "color-oklch-white-half-ruling.md",
            '清单备注。\n<div style="color:oklch(1 0 0 / 0.5)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_lab_white_ruling_blocks(self):
        checklist = self.write(
            "color-lab-white-ruling.md",
            '清单备注。\n<div style="color:lab(100 0 0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_lch_white_ruling_blocks(self):
        checklist = self.write(
            "color-lch-white-ruling.md",
            '清单备注。\n<div style="color:lch(100 0 0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_hwb_white_ruling_blocks(self):
        checklist = self.write(
            "color-hwb-white-ruling.md",
            '清单备注。\n<div style="color:hwb(0 100% 0%)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_srgb_white_ruling_blocks(self):
        checklist = self.write(
            "color-srgb-white-ruling.md",
            '清单备注。\n<div style="color:color(srgb 1 1 1)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_oklab_white_ruling_blocks(self):
        checklist = self.write(
            "color-oklab-white-ruling.md",
            '清单备注。\n<div style="color:oklab(1 0 0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_mix_white_white_ruling_blocks(self):
        checklist = self.write(
            "color-mix-white-white-ruling.md",
            '清单备注。\n<div style="color:color-mix(in srgb, white, white)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_webkit_fill_oklch_white_ruling_blocks(self):
        checklist = self.write(
            "webkit-fill-oklch-white-ruling.md",
            '清单备注。\n<div style="color:black;-webkit-text-fill-color:oklch(1 0 0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_canvas_ruling_blocks(self):
        checklist = self.write(
            "color-canvas-ruling.md",
            '清单备注。\n<div style="color:canvas">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_webkit_fill_canvas_ruling_blocks(self):
        checklist = self.write(
            "webkit-fill-canvas-ruling.md",
            '清单备注。\n<div style="color:black;-webkit-text-fill-color:canvas">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_field_ruling_blocks(self):
        checklist = self.write(
            "color-field-ruling.md",
            '清单备注。\n<div style="color:field">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_webkit_fill_field_ruling_blocks(self):
        checklist = self.write(
            "webkit-fill-field-ruling.md",
            '清单备注。\n<div style="color:black;-webkit-text-fill-color:field">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_hex_0000_ruling_blocks(self):
        checklist = self.write(
            "color-hex-0000-ruling.md",
            '清单备注。\n<div style="color:#0000">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_hex_00000000_ruling_blocks(self):
        checklist = self.write(
            "color-hex-00000000-ruling.md",
            '清单备注。\n<div style="color:#00000000">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_rgba_0_0_ruling_blocks(self):
        checklist = self.write(
            "color-rgba-0-0-ruling.md",
            '清单备注。\n<div style="color:rgba(0,0,0,0.0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_hsla_0_ruling_blocks(self):
        checklist = self.write(
            "color-hsla-0-ruling.md",
            '清单备注。\n<div style="color:hsla(0,0%,0%,0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_color_rgb_slash_0_ruling_blocks(self):
        checklist = self.write(
            "color-rgb-slash-0-ruling.md",
            '清单备注。\n<div style="color:rgb(0 0 0 / 0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_opacity_0_00_ruling_blocks(self):
        checklist = self.write(
            "opacity-0-00-ruling.md",
            '清单备注。\n<div style="opacity:0.00">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_opacity_0_0_percent_ruling_blocks(self):
        checklist = self.write(
            "opacity-0-0-percent-ruling.md",
            '清单备注。\n<div style="opacity:0.0%">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_opacity_dot_0_ruling_blocks(self):
        checklist = self.write(
            "opacity-dot-0-ruling.md",
            '清单备注。\n<div style="opacity:.0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_opacity_0_001_ruling_blocks(self):
        checklist = self.write(
            "opacity-0-001-ruling.md",
            '清单备注。\n<div style="opacity:0.001">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_colgroup_hidden_ruling_blocks(self):
        checklist = self.write(
            "colgroup-hidden-ruling.md",
            "清单备注。\n<colgroup>\n" + ruling_line() + "\n</colgroup>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_unclosed_colgroup_ruling_blocks(self):
        checklist = self.write(
            "unclosed-colgroup-ruling.md",
            "清单备注。\n<colgroup>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_scale_property_0_ruling_blocks(self):
        checklist = self.write(
            "scale-property-0-ruling.md",
            '清单备注。\n<div style="scale:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_scale_property_0_percent_ruling_blocks(self):
        checklist = self.write(
            "scale-property-0-percent-ruling.md",
            '清单备注。\n<div style="scale:0%">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_scale_property_0_0_ruling_blocks(self):
        checklist = self.write(
            "scale-property-0-0-ruling.md",
            '清单备注。\n<div style="scale:0 0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_zoom_0_ruling_blocks(self):
        checklist = self.write(
            "zoom-0-ruling.md",
            '清单备注。\n<div style="zoom:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_zoom_0_percent_ruling_blocks(self):
        checklist = self.write(
            "zoom-0-percent-ruling.md",
            '清单备注。\n<div style="zoom:0%">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_zoom_0_00_ruling_blocks(self):
        checklist = self.write(
            "zoom-0-00-ruling.md",
            '清单备注。\n<div style="zoom:0.00">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_zoom_0_0_percent_ruling_blocks(self):
        checklist = self.write(
            "zoom-0-0-percent-ruling.md",
            '清单备注。\n<div style="zoom:0.0%">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_zoom_0_01_ruling_blocks(self):
        checklist = self.write(
            "zoom-0-01-ruling.md",
            '清单备注。\n<div style="zoom:0.01">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_zoom_0_001_ruling_blocks(self):
        checklist = self.write(
            "zoom-0-001-ruling.md",
            '清单备注。\n<div style="zoom:0.001">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_zoom_1_percent_ruling_blocks(self):
        checklist = self.write(
            "zoom-1-percent-ruling.md",
            '清单备注。\n<div style="zoom:1%">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_zoom_0_04_ruling_blocks(self):
        checklist = self.write(
            "zoom-0-04-ruling.md",
            '清单备注。\n<div style="zoom:0.04">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_font_size_0_0_ruling_blocks(self):
        checklist = self.write(
            "font-size-0-0-ruling.md",
            '清单备注。\n<div style="font-size:0.0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_font_size_0_0px_ruling_blocks(self):
        checklist = self.write(
            "font-size-0-0px-ruling.md",
            '清单备注。\n<div style="font-size:0.0px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_font_size_0_1px_ruling_blocks(self):
        checklist = self.write(
            "font-size-0-1px-ruling.md",
            '清单备注。\n<div style="font-size:0.1px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_font_size_0_01px_ruling_blocks(self):
        checklist = self.write(
            "font-size-0-01px-ruling.md",
            '清单备注。\n<div style="font-size:0.01px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_font_size_0_5px_ruling_blocks(self):
        checklist = self.write(
            "font-size-0-5px-ruling.md",
            '清单备注。\n<div style="font-size:0.5px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_height_0_0_overflow_hidden_ruling_blocks(self):
        checklist = self.write(
            "height-0-0-overflow-hidden-ruling.md",
            '清单备注。\n<div style="height:0.0;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_height_0_0px_overflow_hidden_ruling_blocks(self):
        checklist = self.write(
            "height-0-0px-overflow-hidden-ruling.md",
            '清单备注。\n<div style="height:0.0px;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_height_1px_overflow_hidden_ruling_blocks(self):
        checklist = self.write(
            "height-1px-overflow-hidden-ruling.md",
            '清单备注。\n<div style="height:1px;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_height_2px_overflow_hidden_ruling_blocks(self):
        checklist = self.write(
            "height-2px-overflow-hidden-ruling.md",
            '清单备注。\n<div style="height:2px;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_height_1_0px_overflow_hidden_ruling_blocks(self):
        checklist = self.write(
            "height-1-0px-overflow-hidden-ruling.md",
            '清单备注。\n<div style="height:1.0px;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_height_0_5px_overflow_hidden_ruling_blocks(self):
        checklist = self.write(
            "height-0-5px-overflow-hidden-ruling.md",
            '清单备注。\n<div style="height:0.5px;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_max_height_1px_overflow_hidden_ruling_blocks(self):
        checklist = self.write(
            "max-height-1px-overflow-hidden-ruling.md",
            '清单备注。\n<div style="max-height:1px;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_height_1px_overflow_clip_ruling_blocks(self):
        checklist = self.write(
            "height-1px-overflow-clip-ruling.md",
            '清单备注。\n<div style="height:1px;overflow:clip">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_height_1px_overflow_y_hidden_ruling_blocks(self):
        checklist = self.write(
            "height-1px-overflow-y-hidden-ruling.md",
            '清单备注。\n<div style="height:1px;overflow-y:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_height_1px_overflow_x_hidden_ruling_blocks(self):
        checklist = self.write(
            "height-1px-overflow-x-hidden-ruling.md",
            '清单备注。\n<div style="height:1px;overflow-x:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_width_0_overflow_hidden_ruling_blocks(self):
        checklist = self.write(
            "width-0-overflow-hidden-ruling.md",
            '清单备注。\n<div style="width:0;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_width_0px_overflow_hidden_ruling_blocks(self):
        checklist = self.write(
            "width-0px-overflow-hidden-ruling.md",
            '清单备注。\n<div style="width:0px;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_width_0_0_overflow_hidden_ruling_blocks(self):
        checklist = self.write(
            "width-0-0-overflow-hidden-ruling.md",
            '清单备注。\n<div style="width:0.0;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_width_0_0px_overflow_hidden_ruling_blocks(self):
        checklist = self.write(
            "width-0-0px-overflow-hidden-ruling.md",
            '清单备注。\n<div style="width:0.0px;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_max_width_0_0_overflow_hidden_ruling_blocks(self):
        checklist = self.write(
            "max-width-0-0-overflow-hidden-ruling.md",
            '清单备注。\n<div style="max-width:0.0;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_max_width_0_0px_overflow_hidden_ruling_blocks(self):
        checklist = self.write(
            "max-width-0-0px-overflow-hidden-ruling.md",
            '清单备注。\n<div style="max-width:0.0px;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_max_height_0_0_overflow_hidden_ruling_blocks(self):
        checklist = self.write(
            "max-height-0-0-overflow-hidden-ruling.md",
            '清单备注。\n<div style="max-height:0.0;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_max_height_0_0px_overflow_hidden_ruling_blocks(self):
        checklist = self.write(
            "max-height-0-0px-overflow-hidden-ruling.md",
            '清单备注。\n<div style="max-height:0.0px;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_line_height_0_overflow_hidden_ruling_blocks(self):
        checklist = self.write(
            "line-height-0-overflow-hidden-ruling.md",
            '清单备注。\n<div style="line-height:0;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_line_height_0px_overflow_hidden_ruling_blocks(self):
        checklist = self.write(
            "line-height-0px-overflow-hidden-ruling.md",
            '清单备注。\n<div style="line-height:0px;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_line_height_0_0_overflow_hidden_ruling_blocks(self):
        checklist = self.write(
            "line-height-0-0-overflow-hidden-ruling.md",
            '清单备注。\n<div style="line-height:0.0;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_line_height_0_0px_overflow_hidden_ruling_blocks(self):
        checklist = self.write(
            "line-height-0-0px-overflow-hidden-ruling.md",
            '清单备注。\n<div style="line-height:0.0px;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_width_0_overflow_clip_ruling_blocks(self):
        checklist = self.write(
            "width-0-overflow-clip-ruling.md",
            '清单备注。\n<div style="width:0;overflow:clip">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_width_0_0_overflow_clip_ruling_blocks(self):
        checklist = self.write(
            "width-0-0-overflow-clip-ruling.md",
            '清单备注。\n<div style="width:0.0;overflow:clip">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_height_0_overflow_clip_ruling_blocks(self):
        checklist = self.write(
            "height-0-overflow-clip-ruling.md",
            '清单备注。\n<div style="height:0;overflow:clip">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_width_0_overflow_x_hidden_ruling_blocks(self):
        checklist = self.write(
            "width-0-overflow-x-hidden-ruling.md",
            '清单备注。\n<div style="width:0;overflow-x:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_width_0_0_overflow_x_hidden_ruling_blocks(self):
        checklist = self.write(
            "width-0-0-overflow-x-hidden-ruling.md",
            '清单备注。\n<div style="width:0.0;overflow-x:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_max_width_0_overflow_x_hidden_ruling_blocks(self):
        checklist = self.write(
            "max-width-0-overflow-x-hidden-ruling.md",
            '清单备注。\n<div style="max-width:0;overflow-x:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_width_0_overflow_x_clip_ruling_blocks(self):
        checklist = self.write(
            "width-0-overflow-x-clip-ruling.md",
            '清单备注。\n<div style="width:0;overflow-x:clip">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_height_0_overflow_x_hidden_ruling_blocks(self):
        checklist = self.write(
            "height-0-overflow-x-hidden-ruling.md",
            '清单备注。\n<div style="height:0;overflow-x:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_height_0_0_overflow_x_hidden_ruling_blocks(self):
        checklist = self.write(
            "height-0-0-overflow-x-hidden-ruling.md",
            '清单备注。\n<div style="height:0.0;overflow-x:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_height_0px_overflow_x_hidden_ruling_blocks(self):
        checklist = self.write(
            "height-0px-overflow-x-hidden-ruling.md",
            '清单备注。\n<div style="height:0px;overflow-x:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_max_height_0_overflow_x_hidden_ruling_blocks(self):
        checklist = self.write(
            "max-height-0-overflow-x-hidden-ruling.md",
            '清单备注。\n<div style="max-height:0;overflow-x:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_line_height_0_overflow_x_hidden_ruling_blocks(self):
        checklist = self.write(
            "line-height-0-overflow-x-hidden-ruling.md",
            '清单备注。\n<div style="line-height:0;overflow-x:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_line_height_0_0_overflow_x_hidden_ruling_blocks(self):
        checklist = self.write(
            "line-height-0-0-overflow-x-hidden-ruling.md",
            '清单备注。\n<div style="line-height:0.0;overflow-x:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_line_height_0px_overflow_x_hidden_ruling_blocks(self):
        checklist = self.write(
            "line-height-0px-overflow-x-hidden-ruling.md",
            '清单备注。\n<div style="line-height:0px;overflow-x:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_height_0_overflow_y_hidden_ruling_blocks(self):
        checklist = self.write(
            "height-0-overflow-y-hidden-ruling.md",
            '清单备注。\n<div style="height:0;overflow-y:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_height_0_0_overflow_y_hidden_ruling_blocks(self):
        checklist = self.write(
            "height-0-0-overflow-y-hidden-ruling.md",
            '清单备注。\n<div style="height:0.0;overflow-y:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_max_height_0_overflow_y_hidden_ruling_blocks(self):
        checklist = self.write(
            "max-height-0-overflow-y-hidden-ruling.md",
            '清单备注。\n<div style="max-height:0;overflow-y:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_height_0_overflow_y_clip_ruling_blocks(self):
        checklist = self.write(
            "height-0-overflow-y-clip-ruling.md",
            '清单备注。\n<div style="height:0;overflow-y:clip">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_line_height_0_overflow_y_hidden_ruling_blocks(self):
        checklist = self.write(
            "line-height-0-overflow-y-hidden-ruling.md",
            '清单备注。\n<div style="line-height:0;overflow-y:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_line_height_0_0_overflow_y_hidden_ruling_blocks(self):
        checklist = self.write(
            "line-height-0-0-overflow-y-hidden-ruling.md",
            '清单备注。\n<div style="line-height:0.0;overflow-y:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_line_height_0px_overflow_y_hidden_ruling_blocks(self):
        checklist = self.write(
            "line-height-0px-overflow-y-hidden-ruling.md",
            '清单备注。\n<div style="line-height:0px;overflow-y:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_line_height_0_overflow_y_clip_ruling_blocks(self):
        checklist = self.write(
            "line-height-0-overflow-y-clip-ruling.md",
            '清单备注。\n<div style="line-height:0;overflow-y:clip">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_width_0_overflow_y_hidden_ruling_blocks(self):
        checklist = self.write(
            "width-0-overflow-y-hidden-ruling.md",
            '清单备注。\n<div style="width:0;overflow-y:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_width_0_0_overflow_y_hidden_ruling_blocks(self):
        checklist = self.write(
            "width-0-0-overflow-y-hidden-ruling.md",
            '清单备注。\n<div style="width:0.0;overflow-y:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_width_0px_overflow_y_hidden_ruling_blocks(self):
        checklist = self.write(
            "width-0px-overflow-y-hidden-ruling.md",
            '清单备注。\n<div style="width:0px;overflow-y:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_max_width_0_overflow_y_hidden_ruling_blocks(self):
        checklist = self.write(
            "max-width-0-overflow-y-hidden-ruling.md",
            '清单备注。\n<div style="max-width:0;overflow-y:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_display_none_ruling_blocks(self):
        checklist = self.write(
            "display-none-ruling.md",
            '清单备注。\n<div style="display:none">\n' + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_unclosed_quote_display_none_ruling_blocks(self):
        checklist = self.write(
            "unclosed-quote-display-none-ruling.md",
            '清单备注。\n<div style="display:none>\n' + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_unclosed_single_quote_display_none_ruling_blocks(self):
        checklist = self.write(
            "unclosed-single-quote-display-none-ruling.md",
            "清单备注。\n<div style='display:none>\n" + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_display_none_variants_ruling_block(self):
        wrappers = [
            '<div style="display : none !important">',
            "<div style='DISPLAY:NONE'>",
            "<div style=display:none>",
            '<div style="display&#58;none">',
            '<div style="display:/**/none">',
            '<div style="visibility:hidden">',
            '<div style="opacity:0">',
            '<div style="content-visibility:hidden">',
            '<div style="font-size:0">',
            '<div style="color:transparent">',
            '<div style="-webkit-text-fill-color:transparent">',
            '<div style="position:absolute;left:-9999px">',
            '<div aria-hidden="true">',
            "<iframe>",
            "<title>",
            "<textarea>",
            "<object>",
        ]
        for idx, wrapper in enumerate(wrappers):
            tag = wrapper.split()[0].strip("<>")
            checklist = self.write(
                f"hidden-variant-{idx}.md",
                "清单备注。\n" + wrapper + "\n" + ruling_line() + f"\n</{tag}>\n",
            )
            code, out = self.run_cli(closed_lock(), checklist)
            self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_css_class_selector_hidden_ruling_blocks(self):
        checklist = self.write(
            "css-class-hidden.md",
            "<style>.h{display:none}</style>\n<div class=\"h\">\n"
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_css_descendant_selector_hidden_ruling_blocks(self):
        checklist = self.write(
            "css-descendant-hidden.md",
            "<style>.a .b{display:none}</style>\n"
            "<div class=\"a\"><div class=\"b\">\n"
            + ruling_line() + "\n</div></div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_css_child_selector_hidden_ruling_blocks(self):
        checklist = self.write(
            "css-child-hidden.md",
            "<style>.a > .b{display:none}</style>\n"
            "<div class=\"a\"><div class=\"b\">\n"
            + ruling_line() + "\n</div></div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_css_id_selector_hidden_ruling_blocks(self):
        checklist = self.write(
            "css-id-hidden.md",
            "<style>#h{visibility:hidden}</style>\n<div id=\"h\">\n"
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_css_descendant_selector_does_not_hide_unrelated_class(self):
        checklist = self.write(
            "css-descendant-unrelated.md",
            "<style>.a .b{display:none}</style>\n"
            "<div class=\"b\">\n"
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_css_descendant_hidden_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-css-descendant.md",
            "<style>.a .b{display:none}</style>\n"
            "<div class=\"a\"><div class=\"b\">清单备注。</div></div>\n"
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_popover_and_filter_opacity_ruling_block(self):
        for idx, wrapper in enumerate(
            ["<div popover>", '<div style="filter:opacity(0)">']
        ):
            checklist = self.write(
                f"popover-filter-{idx}.md",
                "清单备注。\n" + wrapper + "\n" + ruling_line() + "\n</div>\n",
            )
            code, out = self.run_cli(closed_lock(), checklist)
            self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_slot_rp_frame_portal_and_negative_margin_block(self):
        wrappers = [
            ("slot", "<slot>"), ("rp", "<rp>"), ("frame", "<frame>"),
            ("portal", "<portal>"),
            ("div", '<div style="margin-left:-9999px">'),
        ]
        for idx, (tag, wrapper) in enumerate(wrappers):
            checklist = self.write(
                f"slot-rp-{idx}.md",
                "清单备注。\n" + wrapper + "\n" + ruling_line() + f"\n</{tag}>\n",
            )
            code, out = self.run_cli(closed_lock(), checklist)
            self.assert_blocked(code, out, "s1_closure_evidence_absent")

    def test_unclosed_tag_split_limited_pass_blocks(self):
        checklist = self.write(
            "unclosed-tag-limited.md",
            ruling_line() + "\n限域<span\n通过\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_limited_pass_is_not_baseline")

    def test_comment_limited_pass_blocks(self):
        checklist = self.write(
            "comment-limited.md",
            ruling_line() + "\n<!-- 限域通过 -->\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_limited_pass_is_not_baseline")

    def test_visible_ruling_beside_clip_path_inset_50_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-clip-path-inset-50.md",
            '<div style="clip-path:inset(50%)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_clip_path_inset_10_ruling_still_counts(self):
        checklist = self.write(
            "clip-path-inset-10-ruling.md",
            '清单备注。\n<div style="clip-path:inset(10%)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_clip_path_circle_0_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-clip-path-circle-0.md",
            '<div style="clip-path:circle(0)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_clip_path_circle_50_ruling_still_counts(self):
        checklist = self.write(
            "clip-path-circle-50-ruling.md",
            '清单备注。\n<div style="clip-path:circle(50%)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_clip_path_ellipse_0_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-clip-path-ellipse-0.md",
            '<div style="clip-path:ellipse(0 0)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_clip_path_ellipse_50_ruling_still_counts(self):
        checklist = self.write(
            "clip-path-ellipse-50-ruling.md",
            '清单备注。\n<div style="clip-path:ellipse(50% 50%)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_clip_path_polygon_0_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-clip-path-polygon-0.md",
            '<div style="clip-path:polygon(0 0,0 0,0 0)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_clip_path_polygon_visible_ruling_still_counts(self):
        checklist = self.write(
            "clip-path-polygon-visible-ruling.md",
            '清单备注。\n<div style="clip-path:polygon(0 0,100% 0,100% 100%,0 100%)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_clip_path_xywh_0_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-clip-path-xywh-0.md",
            '<div style="clip-path:xywh(0 0 0 0)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_clip_path_xywh_visible_ruling_still_counts(self):
        checklist = self.write(
            "clip-path-xywh-visible-ruling.md",
            '清单备注。\n<div style="clip-path:xywh(0 0 100px 20px)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_clip_path_rect_0_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-clip-path-rect-0.md",
            '<div style="clip-path:rect(0 0 0 0)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_clip_path_rect_visible_ruling_still_counts(self):
        checklist = self.write(
            "clip-path-rect-visible-ruling.md",
            '清单备注。\n<div style="clip-path:rect(0px 100px 20px 0px)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_clip_path_path_m0_0_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-clip-path-path-m0-0.md",
            '<div style="clip-path:path(\'M0 0\')">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_clip_path_path_empty_ruling_still_counts(self):
        checklist = self.write(
            "clip-path-path-empty-ruling.md",
            '清单备注。\n<div style="clip-path:path(\'\')">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_clip_path_path_z_ruling_still_counts(self):
        checklist = self.write(
            "clip-path-path-z-ruling.md",
            '清单备注。\n<div style="clip-path:path(\'Z\')">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_clip_path_path_triangle_ruling_still_counts(self):
        checklist = self.write(
            "clip-path-path-triangle-ruling.md",
            '清单备注。\n<div style="clip-path:path(\'M0 0 L100 0 L50 80 Z\')">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_scale_y_0_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-scale-y-0.md",
            '<div style="transform:scaleY(0)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_scale_y_1_ruling_still_counts(self):
        checklist = self.write(
            "scale-y-1-ruling.md",
            '清单备注。\n<div style="transform:scaleY(1)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_backface_hidden_rotate_y_180_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-backface-hidden-rotate-y-180.md",
            '<div style="backface-visibility:hidden;transform:rotateY(180deg)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_backface_hidden_without_flip_ruling_still_counts(self):
        checklist = self.write(
            "backface-hidden-ruling.md",
            '清单备注。\n<div style="backface-visibility:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_rotate_y_180_without_backface_hidden_ruling_still_counts(self):
        checklist = self.write(
            "rotate-y-180-ruling.md",
            '清单备注。\n<div style="transform:rotateY(180deg)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_backface_hidden_rotate_y_0_ruling_still_counts(self):
        checklist = self.write(
            "backface-hidden-rotate-y-0-ruling.md",
            '清单备注。\n<div style="backface-visibility:hidden;transform:rotateY(0deg)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_backface_visible_rotate_y_180_ruling_still_counts(self):
        checklist = self.write(
            "backface-visible-rotate-y-180-ruling.md",
            '清单备注。\n<div style="backface-visibility:visible;transform:rotateY(180deg)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_backface_hidden_rotate_z_180_ruling_still_counts(self):
        checklist = self.write(
            "backface-hidden-rotate-z-180-ruling.md",
            '清单备注。\n<div style="backface-visibility:hidden;transform:rotateZ(180deg)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_rotate_y_90_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-rotate-y-90.md",
            '<div style="transform:rotateY(90deg)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_rotate_y_0_ruling_still_counts(self):
        checklist = self.write(
            "rotate-y-0-ruling.md",
            '清单备注。\n<div style="transform:rotateY(0deg)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_rotate_y_45_ruling_still_counts(self):
        checklist = self.write(
            "rotate-y-45-ruling.md",
            '清单备注。\n<div style="transform:rotateY(45deg)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_rotate_z_90_ruling_still_counts(self):
        checklist = self.write(
            "rotate-z-90-ruling.md",
            '清单备注。\n<div style="transform:rotateZ(90deg)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_rotate_90_ruling_still_counts(self):
        checklist = self.write(
            "rotate-90-ruling.md",
            '清单备注。\n<div style="transform:rotate(90deg)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_contain_strict_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-contain-strict.md",
            '<div style="contain:strict">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_contain_strict_height_40_ruling_still_counts(self):
        checklist = self.write(
            "contain-strict-height-40-ruling.md",
            '清单备注。\n<div style="contain:strict;height:40px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_contain_strict_sized_ruling_still_counts(self):
        checklist = self.write(
            "contain-strict-sized-ruling.md",
            '清单备注。\n<div style="contain:strict;width:800px;height:40px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_contain_content_ruling_still_counts(self):
        checklist = self.write(
            "contain-content-ruling.md",
            '清单备注。\n<div style="contain:content">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_contain_paint_ruling_still_counts(self):
        checklist = self.write(
            "contain-paint-ruling.md",
            '清单备注。\n<div style="contain:paint">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_contain_size_ruling_still_counts(self):
        checklist = self.write(
            "contain-size-ruling.md",
            '清单备注。\n<div style="contain:size">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_transparent_mask_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-transparent-mask.md",
            '<div style="mask-image:linear-gradient(transparent,transparent)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_mask_none_ruling_still_counts(self):
        checklist = self.write(
            "mask-none-ruling.md",
            '清单备注。\n<div style="mask-image:none">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_mask_black_gradient_ruling_still_counts(self):
        checklist = self.write(
            "mask-black-gradient-ruling.md",
            '清单备注。\n<div style="mask-image:linear-gradient(black,black)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_mask_half_gradient_ruling_still_counts(self):
        checklist = self.write(
            "mask-half-gradient-ruling.md",
            '清单备注。\n<div style="mask-image:linear-gradient(black,transparent)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_transparent_radial_mask_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-transparent-radial-mask.md",
            '<div style="mask-image:radial-gradient(transparent,transparent)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_mask_radial_black_gradient_ruling_still_counts(self):
        checklist = self.write(
            "mask-radial-black-gradient-ruling.md",
            '清单备注。\n<div style="mask-image:radial-gradient(black,black)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_mask_radial_half_gradient_ruling_still_counts(self):
        checklist = self.write(
            "mask-radial-half-gradient-ruling.md",
            '清单备注。\n<div style="mask-image:radial-gradient(black,transparent)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_transparent_conic_mask_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-transparent-conic-mask.md",
            '<div style="mask-image:conic-gradient(transparent,transparent)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_mask_conic_black_gradient_ruling_still_counts(self):
        checklist = self.write(
            "mask-conic-black-gradient-ruling.md",
            '清单备注。\n<div style="mask-image:conic-gradient(black,black)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_text_indent_neg_100vw_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-text-indent-neg-100vw.md",
            '<div style="text-indent:-100vw">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_position_relative_left_neg_9999_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-position-relative-left-neg-9999.md",
            '<div style="position:relative;left:-9999px">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_position_relative_ruling_still_counts(self):
        checklist = self.write(
            "position-relative-ruling.md",
            '清单备注。\n<div style="position:relative">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_position_relative_left_neg_10_ruling_still_counts(self):
        checklist = self.write(
            "position-relative-left-neg-10-ruling.md",
            '清单备注。\n<div style="position:relative;left:-10px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_transform_translatex_neg_50vw_ruling_still_counts(self):
        checklist = self.write(
            "transform-translatex-neg-50vw-ruling.md",
            '清单备注。\n<div style="transform:translateX(-50vw)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_transform_translatex_neg_10px_ruling_still_counts(self):
        checklist = self.write(
            "transform-translatex-neg-10px-ruling.md",
            '清单备注。\n<div style="transform:translateX(-10px)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_transform_translatex_neg_100vh_ruling_still_counts(self):
        checklist = self.write(
            "transform-translatex-neg-100vh-ruling.md",
            '清单备注。\n<div style="transform:translateX(-100vh)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_transform_translatex_0_ruling_still_counts(self):
        checklist = self.write(
            "transform-translatex-0-ruling.md",
            '清单备注。\n<div style="transform:translateX(0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_transform_translatex_neg_100vw_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-transform-translatex-neg-100vw.md",
            '<div style="transform:translateX(-100vw)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_position_relative_left_neg_50vw_ruling_still_counts(self):
        checklist = self.write(
            "position-relative-left-neg-50vw-ruling.md",
            '清单备注。\n<div style="position:relative;left:-50vw">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_position_relative_left_neg_100vw_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-position-relative-left-neg-100vw.md",
            '<div style="position:relative;left:-100vw">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_position_relative_left_0_ruling_still_counts(self):
        checklist = self.write(
            "position-relative-left-0-ruling.md",
            '清单备注。\n<div style="position:relative;left:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_position_sticky_left_neg_9999_ruling_still_counts(self):
        checklist = self.write(
            "position-sticky-left-neg-9999-ruling.md",
            '清单备注。\n<div style="position:sticky;left:-9999px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_position_static_left_neg_9999_ruling_still_counts(self):
        checklist = self.write(
            "position-static-left-neg-9999-ruling.md",
            '清单备注。\n<div style="position:static;left:-9999px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_text_indent_0_ruling_still_counts(self):
        checklist = self.write(
            "text-indent-0-ruling.md",
            '清单备注。\n<div style="text-indent:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_text_indent_2em_ruling_still_counts(self):
        checklist = self.write(
            "text-indent-2em-ruling.md",
            '清单备注。\n<div style="text-indent:2em">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_text_indent_neg_2em_ruling_still_counts(self):
        checklist = self.write(
            "text-indent-neg-2em-ruling.md",
            '清单备注。\n<div style="text-indent:-2em">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_text_indent_neg_50px_ruling_still_counts(self):
        checklist = self.write(
            "text-indent-neg-50px-ruling.md",
            '清单备注。\n<div style="text-indent:-50px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_text_indent_neg_100vh_ruling_still_counts(self):
        checklist = self.write(
            "text-indent-neg-100vh-ruling.md",
            '清单备注。\n<div style="text-indent:-100vh">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_text_indent_neg_100pct_ruling_still_counts(self):
        checklist = self.write(
            "text-indent-neg-100pct-ruling.md",
            '清单备注。\n<div style="text-indent:-100%">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_mask_conic_half_gradient_ruling_still_counts(self):
        checklist = self.write(
            "mask-conic-half-gradient-ruling.md",
            '清单备注。\n<div style="mask-image:conic-gradient(black,transparent)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_contain_paint_height_0_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-contain-paint-height-0.md",
            '<div style="contain:paint;height:0">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_contain_paint_ruling_still_counts(self):
        checklist = self.write(
            "contain-paint-ruling.md",
            '清单备注。\n<div style="contain:paint">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_contain_paint_height_40_ruling_still_counts(self):
        checklist = self.write(
            "contain-paint-height-40-ruling.md",
            '清单备注。\n<div style="contain:paint;height:40px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_contain_content_height_40_ruling_still_counts(self):
        checklist = self.write(
            "contain-content-height-40-ruling.md",
            '清单备注。\n<div style="contain:content;height:40px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_height_0_without_contain_paint_ruling_still_counts(self):
        checklist = self.write(
            "height-0-without-contain-paint-ruling.md",
            '清单备注。\n<div style="height:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_contain_layout_height_0_ruling_still_counts(self):
        checklist = self.write(
            "contain-layout-height-0-ruling.md",
            '清单备注。\n<div style="contain:layout;height:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_contain_size_height_0_ruling_still_counts(self):
        checklist = self.write(
            "contain-size-height-0-ruling.md",
            '清单备注。\n<div style="contain:size;height:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_line_height_0_without_contain_paint_ruling_still_counts(self):
        checklist = self.write(
            "line-height-0-without-contain-paint-ruling.md",
            '清单备注。\n<div style="line-height:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_filter_blur_999px_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-filter-blur-999px.md",
            '<div style="filter:blur(999px)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_filter_blur_0_ruling_still_counts(self):
        checklist = self.write(
            "filter-blur-0-ruling.md",
            '清单备注。\n<div style="filter:blur(0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_filter_blur_1px_ruling_still_counts(self):
        checklist = self.write(
            "filter-blur-1px-ruling.md",
            '清单备注。\n<div style="filter:blur(1px)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_filter_blur_2px_ruling_still_counts(self):
        checklist = self.write(
            "filter-blur-2px-ruling.md",
            '清单备注。\n<div style="filter:blur(2px)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_filter_blur_3px_ruling_still_counts(self):
        checklist = self.write(
            "filter-blur-3px-ruling.md",
            '清单备注。\n<div style="filter:blur(3px)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_filter_blur_999_no_unit_ruling_still_counts(self):
        checklist = self.write(
            "filter-blur-999-no-unit-ruling.md",
            '清单备注。\n<div style="filter:blur(999)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_backdrop_filter_blur_999px_ruling_still_counts(self):
        checklist = self.write(
            "backdrop-filter-blur-999px-ruling.md",
            '清单备注。\n<div style="backdrop-filter:blur(999px)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_webkit_filter_opacity_0_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-webkit-filter-opacity-0.md",
            '<div style="-webkit-filter:opacity(0)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_webkit_filter_opacity_1_ruling_still_counts(self):
        checklist = self.write(
            "webkit-filter-opacity-1-ruling.md",
            '清单备注。\n<div style="-webkit-filter:opacity(1)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_backdrop_filter_opacity_0_ruling_still_counts(self):
        checklist = self.write(
            "backdrop-filter-opacity-0-ruling.md",
            '清单备注。\n<div style="backdrop-filter:opacity(0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_scale_x_0_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-scale-x-0.md",
            '<div style="transform:scaleX(0)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_scale_x_1_ruling_still_counts(self):
        checklist = self.write(
            "scale-x-1-ruling.md",
            '清单备注。\n<div style="transform:scaleX(1)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_scale3d_0_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-scale3d-0.md",
            '<div style="transform:scale3d(0,0,0)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_matrix_0_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-matrix-0.md",
            '<div style="transform:matrix(0,0,0,0,0,0)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_matrix_identity_ruling_still_counts(self):
        checklist = self.write(
            "matrix-identity-ruling.md",
            '清单备注。\n<div style="transform:matrix(1,0,0,1,0,0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_matrix3d_0_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-matrix3d-0.md",
            '<div style="transform:matrix3d(0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_matrix3d_identity_ruling_still_counts(self):
        checklist = self.write(
            "matrix3d-identity-ruling.md",
            '清单备注。\n<div style="transform:matrix3d(1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_scale3d_1_ruling_still_counts(self):
        checklist = self.write(
            "scale3d-1-ruling.md",
            '清单备注。\n<div style="transform:scale3d(1,1,1)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_zoom_0_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-zoom-0.md",
            '<div style="zoom:0">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_width_0_overflow_hidden_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-width-0-overflow-hidden.md",
            '<div style="width:0;overflow:hidden">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_width_0_without_overflow_hidden_ruling_still_counts(self):
        checklist = self.write(
            "width-0-ruling.md",
            '清单备注。\n<div style="width:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_width_100_overflow_hidden_ruling_still_counts(self):
        checklist = self.write(
            "width-100-overflow-hidden-ruling.md",
            '清单备注。\n<div style="width:100px;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_line_height_0_overflow_hidden_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-line-height-0-overflow-hidden.md",
            '<div style="line-height:0;overflow:hidden">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_line_height_0_without_overflow_hidden_ruling_still_counts(self):
        checklist = self.write(
            "line-height-0-ruling.md",
            '清单备注。\n<div style="line-height:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_line_height_1_overflow_hidden_ruling_still_counts(self):
        checklist = self.write(
            "line-height-1-overflow-hidden-ruling.md",
            '清单备注。\n<div style="line-height:1;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_zoom_1_ruling_still_counts(self):
        checklist = self.write(
            "zoom-1-ruling.md",
            '清单备注。\n<div style="zoom:1">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_zoom_0_05_ruling_still_counts(self):
        checklist = self.write(
            "zoom-0-05-ruling.md",
            '清单备注。\n<div style="zoom:0.05">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_zoom_0_01_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-zoom-0-01.md",
            '<div style="zoom:0.01">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_unclosed_quote_display_none_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-unclosed-quote-display-none.md",
            '<div style="display:none>清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_unclosed_quote_visible_style_ruling_still_counts(self):
        checklist = self.write(
            "unclosed-quote-visible-style-ruling.md",
            '清单备注。\n<div style="color:red>\n' + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_before_unclosed_hidden_without_gt_still_counts(self):
        checklist = self.write(
            "visible-ruling-before-unclosed-hidden-without-gt.md",
            ruling_line() + "\n<div hidden\n清单备注。\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_unclosed_div_without_gt_ruling_still_counts(self):
        checklist = self.write(
            "unclosed-div-without-gt-ruling.md",
            "清单备注。\n<div\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_unclosed_quote_without_gt_visible_style_ruling_still_counts(self):
        checklist = self.write(
            "unclosed-quote-without-gt-visible-style-ruling.md",
            '清单备注。\n<div style="color:red\n' + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_before_unclosed_quote_without_gt_display_none_still_counts(self):
        checklist = self.write(
            "visible-ruling-before-unclosed-quote-without-gt-display-none.md",
            ruling_line() + '\n<div style="display:none\n清单备注。\n',
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_display_none_still_counts(self):
        checklist = self.write(
            "beside-display-none.md",
            '<div style="display:none">备注</div>\n' + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_webkit_text_fill_color_transparent_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-webkit-text-fill-color-transparent.md",
            '<div style="-webkit-text-fill-color:transparent">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_webkit_text_fill_color_black_ruling_still_counts(self):
        checklist = self.write(
            "webkit-text-fill-color-black-ruling.md",
            '清单备注。\n<div style="-webkit-text-fill-color:black">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_text_fill_color_white_ruling_still_counts(self):
        checklist = self.write(
            "text-fill-color-white-ruling.md",
            '清单备注。\n<div style="text-fill-color:white">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_white_webkit_fill_black_ruling_still_counts(self):
        checklist = self.write(
            "color-white-webkit-fill-black-ruling.md",
            '清单备注。\n<div style="color:white;-webkit-text-fill-color:black">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_webkit_text_fill_color_white_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-webkit-text-fill-color-white.md",
            '<div style="-webkit-text-fill-color:white">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_rgba_black_half_ruling_still_counts(self):
        checklist = self.write(
            "color-rgba-black-half-ruling.md",
            '清单备注。\n<div style="color:rgba(0,0,0,0.5)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_rgba_near_white_half_ruling_still_counts(self):
        checklist = self.write(
            "color-rgba-near-white-half-ruling.md",
            '清单备注。\n<div style="color:rgba(254,255,255,0.5)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_rgba_white_half_fill_black_ruling_still_counts(self):
        checklist = self.write(
            "color-rgba-white-half-fill-black-ruling.md",
            '清单备注。\n<div style="color:rgba(255,255,255,0.5);-webkit-text-fill-color:black">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_color_rgba_white_half_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-color-rgba-white-half.md",
            '<div style="color:rgba(255,255,255,0.5)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_oklch_black_ruling_still_counts(self):
        checklist = self.write(
            "color-oklch-black-ruling.md",
            '清单备注。\n<div style="color:oklch(0 0 0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_oklch_near_white_ruling_still_counts(self):
        checklist = self.write(
            "color-oklch-near-white-ruling.md",
            '清单备注。\n<div style="color:oklch(0.99 0 0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_hwb_black_ruling_still_counts(self):
        checklist = self.write(
            "color-hwb-black-ruling.md",
            '清单备注。\n<div style="color:hwb(0 0% 100%)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_oklch_white_fill_black_ruling_still_counts(self):
        checklist = self.write(
            "color-oklch-white-fill-black-ruling.md",
            '清单备注。\n<div style="color:oklch(1 0 0);-webkit-text-fill-color:black">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_mix_white_black_ruling_still_counts(self):
        checklist = self.write(
            "color-mix-white-black-ruling.md",
            '清单备注。\n<div style="color:color-mix(in srgb, white, black)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_color_oklch_white_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-color-oklch-white.md",
            '<div style="color:oklch(1 0 0)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_canvastext_ruling_still_counts(self):
        checklist = self.write(
            "color-canvastext-ruling.md",
            '清单备注。\n<div style="color:canvastext">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_canvas_fill_black_ruling_still_counts(self):
        checklist = self.write(
            "color-canvas-fill-black-ruling.md",
            '清单备注。\n<div style="color:canvas;-webkit-text-fill-color:black">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_color_canvas_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-color-canvas.md",
            '<div style="color:canvas">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_fieldtext_ruling_still_counts(self):
        checklist = self.write(
            "color-fieldtext-ruling.md",
            '清单备注。\n<div style="color:fieldtext">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_field_fill_black_ruling_still_counts(self):
        checklist = self.write(
            "color-field-fill-black-ruling.md",
            '清单备注。\n<div style="color:field;-webkit-text-fill-color:black">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_buttonface_ruling_still_counts(self):
        checklist = self.write(
            "color-buttonface-ruling.md",
            '清单备注。\n<div style="color:buttonface">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_color_field_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-color-field.md",
            '<div style="color:field">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_color_hex_0000_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-color-hex-0000.md",
            '<div style="color:#0000">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_black_ruling_still_counts(self):
        checklist = self.write(
            "color-black-ruling.md",
            '清单备注。\n<div style="color:black">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_rgb_0_ruling_still_counts(self):
        checklist = self.write(
            "color-rgb-0-ruling.md",
            '清单备注。\n<div style="color:rgb(0,0,0)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_rgb_254_ruling_still_counts(self):
        checklist = self.write(
            "color-rgb-254-ruling.md",
            '清单备注。\n<div style="color:rgb(254,255,255)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_color_rgb_white_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-color-rgb-white.md",
            '<div style="color:rgb(255,255,255)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_hsl_50_ruling_still_counts(self):
        checklist = self.write(
            "color-hsl-50-ruling.md",
            '清单备注。\n<div style="color:hsl(0,0%,50%)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_hsl_99_ruling_still_counts(self):
        checklist = self.write(
            "color-hsl-99-ruling.md",
            '清单备注。\n<div style="color:hsl(0,0%,99%)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_color_hsl_white_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-color-hsl-white.md",
            '<div style="color:hsl(0,0%,100%)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_color_white_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-color-white.md",
            '<div style="color:white">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_hex_000_ruling_still_counts(self):
        checklist = self.write(
            "color-hex-000-ruling.md",
            '清单备注。\n<div style="color:#000">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_hex_000f_ruling_still_counts(self):
        checklist = self.write(
            "color-hex-000f-ruling.md",
            '清单备注。\n<div style="color:#000f">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_color_rgba_0_0_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-color-rgba-0-0.md",
            '<div style="color:rgba(0,0,0,0.0)">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_rgba_opaque_ruling_still_counts(self):
        checklist = self.write(
            "color-rgba-opaque-ruling.md",
            '清单备注。\n<div style="color:rgba(0,0,0,1)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_color_rgb_slash_1_ruling_still_counts(self):
        checklist = self.write(
            "color-rgb-slash-1-ruling.md",
            '清单备注。\n<div style="color:rgb(0 0 0 / 1)">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_opacity_0_00_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-opacity-0-00.md",
            '<div style="opacity:0.00">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_opacity_1_ruling_still_counts(self):
        checklist = self.write(
            "opacity-1-ruling.md",
            '清单备注。\n<div style="opacity:1">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_opacity_0_01_ruling_still_counts(self):
        checklist = self.write(
            "opacity-0-01-ruling.md",
            '清单备注。\n<div style="opacity:0.01">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_opacity_0_001_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-opacity-0-001.md",
            '<div style="opacity:0.001">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_colgroup_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-colgroup.md",
            "<colgroup><col></colgroup>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_scale_property_0_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-scale-property-0.md",
            '<div style="scale:0">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_scale_property_1_ruling_still_counts(self):
        checklist = self.write(
            "scale-property-1-ruling.md",
            '清单备注。\n<div style="scale:1">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_zoom_0_00_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-zoom-0-00.md",
            '<div style="zoom:0.00">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_zoom_1_ruling_still_counts(self):
        checklist = self.write(
            "zoom-1-ruling.md",
            '清单备注。\n<div style="zoom:1">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_font_size_0_0_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-font-size-0-0.md",
            '<div style="font-size:0.0">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_font_size_16px_ruling_still_counts(self):
        checklist = self.write(
            "font-size-16px-ruling.md",
            '清单备注。\n<div style="font-size:16px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_font_size_1px_ruling_still_counts(self):
        checklist = self.write(
            "font-size-1px-ruling.md",
            '清单备注。\n<div style="font-size:1px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_font_size_0_1px_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-font-size-0-1px.md",
            '<div style="font-size:0.1px">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_height_0_0_overflow_hidden_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-height-0-0-overflow-hidden.md",
            '<div style="height:0.0;overflow:hidden">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_height_0_0_without_overflow_hidden_ruling_still_counts(self):
        checklist = self.write(
            "height-0-0-ruling.md",
            '清单备注。\n<div style="height:0.0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_height_20px_overflow_hidden_ruling_still_counts(self):
        checklist = self.write(
            "height-20px-overflow-hidden-ruling.md",
            '清单备注。\n<div style="height:20px;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_height_1px_without_overflow_hidden_ruling_still_counts(self):
        checklist = self.write(
            "height-1px-ruling.md",
            '清单备注。\n<div style="height:1px">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_height_3px_overflow_hidden_ruling_still_counts(self):
        checklist = self.write(
            "height-3px-overflow-hidden-ruling.md",
            '清单备注。\n<div style="height:3px;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_height_1px_overflow_hidden_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-height-1px-overflow-hidden.md",
            '<div style="height:1px;overflow:hidden">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_width_0_0_overflow_hidden_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-width-0-0-overflow-hidden.md",
            '<div style="width:0.0;overflow:hidden">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_width_0_0_without_overflow_hidden_ruling_still_counts(self):
        checklist = self.write(
            "width-0-0-ruling.md",
            '清单备注。\n<div style="width:0.0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_max_width_0_0_overflow_hidden_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-max-width-0-0-overflow-hidden.md",
            '<div style="max-width:0.0;overflow:hidden">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_max_width_0_0_without_overflow_hidden_ruling_still_counts(self):
        checklist = self.write(
            "max-width-0-0-ruling.md",
            '清单备注。\n<div style="max-width:0.0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_max_width_100px_overflow_hidden_ruling_still_counts(self):
        checklist = self.write(
            "max-width-100px-overflow-hidden-ruling.md",
            '清单备注。\n<div style="max-width:100px;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_max_height_0_0_overflow_hidden_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-max-height-0-0-overflow-hidden.md",
            '<div style="max-height:0.0;overflow:hidden">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_max_height_0_0_without_overflow_hidden_ruling_still_counts(self):
        checklist = self.write(
            "max-height-0-0-ruling.md",
            '清单备注。\n<div style="max-height:0.0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_max_height_20px_overflow_hidden_ruling_still_counts(self):
        checklist = self.write(
            "max-height-20px-overflow-hidden-ruling.md",
            '清单备注。\n<div style="max-height:20px;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_line_height_0_0_overflow_hidden_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-line-height-0-0-overflow-hidden.md",
            '<div style="line-height:0.0;overflow:hidden">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_line_height_0_0_without_overflow_hidden_ruling_still_counts(self):
        checklist = self.write(
            "line-height-0-0-ruling.md",
            '清单备注。\n<div style="line-height:0.0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_line_height_1_overflow_hidden_ruling_still_counts(self):
        checklist = self.write(
            "line-height-1-overflow-hidden-ruling.md",
            '清单备注。\n<div style="line-height:1;overflow:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_width_0_overflow_clip_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-width-0-overflow-clip.md",
            '<div style="width:0;overflow:clip">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_width_0_without_overflow_clip_ruling_still_counts(self):
        checklist = self.write(
            "width-0-ruling.md",
            '清单备注。\n<div style="width:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_width_100px_overflow_clip_ruling_still_counts(self):
        checklist = self.write(
            "width-100px-overflow-clip-ruling.md",
            '清单备注。\n<div style="width:100px;overflow:clip">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_width_0_overflow_x_hidden_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-width-0-overflow-x-hidden.md",
            '<div style="width:0;overflow-x:hidden">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_overflow_x_hidden_without_zero_width_ruling_still_counts(self):
        checklist = self.write(
            "overflow-x-hidden-ruling.md",
            '清单备注。\n<div style="overflow-x:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_width_100px_overflow_x_hidden_ruling_still_counts(self):
        checklist = self.write(
            "width-100px-overflow-x-hidden-ruling.md",
            '清单备注。\n<div style="width:100px;overflow-x:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_height_0_overflow_x_hidden_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-height-0-overflow-x-hidden.md",
            '<div style="height:0;overflow-x:hidden">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_height_20px_overflow_x_hidden_ruling_still_counts(self):
        checklist = self.write(
            "height-20px-overflow-x-hidden-ruling.md",
            '清单备注。\n<div style="height:20px;overflow-x:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_height_0_overflow_x_clip_ruling_still_counts(self):
        checklist = self.write(
            "height-0-overflow-x-clip-ruling.md",
            '清单备注。\n<div style="height:0;overflow-x:clip">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_line_height_0_overflow_x_hidden_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-line-height-0-overflow-x-hidden.md",
            '<div style="line-height:0;overflow-x:hidden">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_line_height_1_overflow_x_hidden_ruling_still_counts(self):
        checklist = self.write(
            "line-height-1-overflow-x-hidden-ruling.md",
            '清单备注。\n<div style="line-height:1;overflow-x:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_line_height_0_overflow_x_clip_ruling_still_counts(self):
        checklist = self.write(
            "line-height-0-overflow-x-clip-ruling.md",
            '清单备注。\n<div style="line-height:0;overflow-x:clip">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_height_0_overflow_y_hidden_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-height-0-overflow-y-hidden.md",
            '<div style="height:0;overflow-y:hidden">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_overflow_y_hidden_without_zero_height_ruling_still_counts(self):
        checklist = self.write(
            "overflow-y-hidden-ruling.md",
            '清单备注。\n<div style="overflow-y:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_height_20px_overflow_y_hidden_ruling_still_counts(self):
        checklist = self.write(
            "height-20px-overflow-y-hidden-ruling.md",
            '清单备注。\n<div style="height:20px;overflow-y:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_line_height_0_overflow_y_hidden_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-line-height-0-overflow-y-hidden.md",
            '<div style="line-height:0;overflow-y:hidden">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_line_height_1_overflow_y_hidden_ruling_still_counts(self):
        checklist = self.write(
            "line-height-1-overflow-y-hidden-ruling.md",
            '清单备注。\n<div style="line-height:1;overflow-y:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_width_0_overflow_y_hidden_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-width-0-overflow-y-hidden.md",
            '<div style="width:0;overflow-y:hidden">清单备注。</div>\n'
            + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_width_0_without_overflow_y_hidden_ruling_still_counts(self):
        checklist = self.write(
            "width-0-ruling.md",
            '清单备注。\n<div style="width:0">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_width_100px_overflow_y_hidden_ruling_still_counts(self):
        checklist = self.write(
            "width-100px-overflow-y-hidden-ruling.md",
            '清单备注。\n<div style="width:100px;overflow-y:hidden">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_width_0_overflow_y_clip_ruling_still_counts(self):
        checklist = self.write(
            "width-0-overflow-y-clip-ruling.md",
            '清单备注。\n<div style="width:0;overflow-y:clip">\n'
            + ruling_line() + "\n</div>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_fenced_natural_language_does_not_count(self):
        checklist = self.write("fenced-nl.md", "```\nS1-01～08 已闭合。\n```\n")
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_blocked(code, out, "s1_closure_evidence_absent")


class TestStructuralOnly(BaselineCase):
    def test_closed_checklist_and_lock_still_not_s2(self):
        checklist = self.write("closed.md", closed_checklist())
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)
        self.assertFalse(out["identity_authenticated"])

    def test_fenced_structured_ruling_still_counts(self):
        checklist = self.write(
            "fenced-ruling.md",
            "```\n" + ruling_line() + "\n```\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_structured_ruling_with_unrelated_notes_still_counts(self):
        checklist = self.write(
            "notes-plus-ruling.md",
            "清单备注：合成夹具。\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_unrelated_html_comment_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-comment.md",
            "<!-- 清单备注 -->\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_unrelated_script_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-script.md",
            "<script>console.log(1)</script>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_unrelated_style_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-style.md",
            "<style>body{color:black}</style>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_unrelated_details_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-details.md",
            "<details><summary>备注</summary>清单备注。</details>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_unrelated_hidden_span_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-hidden-span.md",
            "<span hidden>清单备注。</span>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_unrelated_template_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-template.md",
            "<template>清单备注。</template>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_unrelated_noscript_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-noscript.md",
            "<noscript>清单备注。</noscript>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_unrelated_dialog_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-dialog.md",
            "<dialog>清单备注。</dialog>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_unrelated_datalist_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-datalist.md",
            "<datalist>清单备注。</datalist>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_unrelated_popover_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-popover.md",
            "<div popover>清单备注。</div>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_unrelated_embed_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-embed.md",
            "<embed>\n清单备注。\n</embed>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_unrelated_fencedframe_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-fencedframe.md",
            "<fencedframe>\n清单备注。\n</fencedframe>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_unrelated_hidden_div_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-hidden-div.md",
            "<div hidden>清单备注。</div>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_unrelated_hidden_p_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-hidden-p.md",
            "<p hidden>清单备注。</p>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_unrelated_hidden_section_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-hidden-section.md",
            "<section hidden>清单备注。</section>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_unrelated_hidden_article_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-hidden-article.md",
            "<article hidden>清单备注。</article>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_unrelated_hidden_aside_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-hidden-aside.md",
            "<aside hidden>清单备注。</aside>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_unrelated_hidden_nav_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-hidden-nav.md",
            "<nav hidden>清单备注。</nav>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_nav_without_hidden_ruling_still_counts(self):
        checklist = self.write(
            "nav-without-hidden-ruling.md",
            "清单备注。\n<nav>\n" + ruling_line() + "\n</nav>\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_nested_hidden_div_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-nested-hidden-div.md",
            "<div hidden><div>清单备注。</div></div>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)

    def test_visible_ruling_beside_quoted_gt_hidden_still_counts(self):
        checklist = self.write(
            "visible-ruling-plus-quoted-gt-hidden.md",
            "<div title=\"a>b\" hidden>清单备注。</div>\n" + ruling_line() + "\n",
        )
        code, out = self.run_cli(closed_lock(), checklist)
        self.assert_locked_not_s2(code, out)


class TestContract(BaselineCase):
    def test_untrusted_checklist_sha(self):
        code, out = self.run_cli(closed_lock(), REAL_CHECKLIST, checklist_sha="0" * 64)
        self.assertEqual(code, 2)
        self.assertEqual(out["s2_01"], "NOT_TESTED")
        self.assertFalse(out["s2_unlocked"])
        self.assertIsNone(out["evidence_stage"])

    def test_wrong_schema(self):
        checklist = self.write("closed.md", closed_checklist())
        code, out = self.run_cli(closed_lock(schema_version="s2-01-lock/v0"), checklist)
        self.assertEqual(code, 2)

    def test_duplicate_json_key(self):
        checklist = self.write("closed.md", closed_checklist())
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
