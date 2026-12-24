"""Business handoff labels. A read file is not a supervised task.

The real R2 card stays ACCEPT for its recipient. These tests do not grant
S1-05 and they do not run the card.
"""
import base64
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
SCRIPT = ROOT / "business.py"
spec = importlib.util.spec_from_file_location("business", SCRIPT)
business = importlib.util.module_from_spec(spec)
spec.loader.exec_module(business)
check_spec = importlib.util.spec_from_file_location("check", ROOT / "check.py")
check = importlib.util.module_from_spec(check_spec)
check_spec.loader.exec_module(check)

CARD = (ROOT / "fixtures" / "r2-card-a.txt").read_text(encoding="utf-8")
ALIASES = check.load_aliases((ROOT / "fixtures" / "aliases.json").read_bytes())


class BusinessHandoffTests(unittest.TestCase):
    def test_real_r2_card_is_still_addressed_but_missing_confirmation(self):
        code, out = check.check(CARD, "市场情报", ALIASES)
        self.assertEqual((code, out["verdict"]), (0, "ACCEPT"))
        code, report = business.assess(CARD)
        self.assertEqual(code, 1)
        self.assertEqual(report["missing"], ["待确认"])
        self.assertFalse(report["labels_complete"])
        self.assertEqual(report["s1_05"], "NOT_TESTED")
        self.assertFalse(report["executed"])
        self.assertNotIn("evidence_stage", report)
        self.assertNotIn("effective_stage", report)
        self.assertNotIn("ai-trust-review", json.dumps(report))

    def test_all_eight_labels_do_not_become_a_supervised_task(self):
        text = CARD.replace("交付：", "待确认：范围待发件人确认。 交付：")
        code, report = business.assess(text)
        self.assertEqual(code, 1, report)
        self.assertTrue(report["labels_complete"])
        self.assertEqual(report["missing"], [])
        self.assertEqual(report["finding"], "delivery_not_file")
        self.assertIsNone(report["artifact_sha256"])
        self.assertEqual(report["s1_05"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", report)

    def test_a_read_delivery_file_is_not_a_supervised_task(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact = root / "intro.md"
            artifact.write_text("简介。\n", encoding="utf-8")
            digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
            marker = root / "ran"
            text = (
                "From：甲 To：乙 目标：a 输入：b 约束：c 验收标准：d "
                f"交付：intro.md {digest} 待确认：f $(touch {marker})"
            )
            code, report = business.assess(text, root=root)
            self.assertEqual(code, 0, report)
            self.assertEqual(report["finding"], None)
            self.assertEqual(report["artifact_sha256"], digest)
            self.assertEqual(report["s1_05"], "NOT_TESTED")
            self.assertFalse(report["executed"])
            self.assertFalse(marker.exists())
            self.assertNotIn(str(marker), json.dumps(report))
            wrong = text.replace(digest, "a" * 64)
            code, report = business.assess(wrong, root=root)
            self.assertEqual(code, 1)
            self.assertEqual(report["finding"], "delivery_sha_mismatch")
            self.assertEqual(report["s1_05"], "NOT_TESTED")
            link = root / "link.md"
            os.symlink(artifact, link)
            linked = hashlib.sha256(artifact.read_bytes()).hexdigest()
            code, report = business.assess(
                text.replace(f"intro.md {digest}", f"link.md {linked}"), root=root,
            )
            self.assertEqual(code, 1)
            self.assertEqual(report["finding"], "delivery_not_file")

    def test_a_noop_source_is_not_a_delivery(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            samples = (
                ("const.py", "def main():\n    return 1\n"),
                ("noop.js", "function main() { return 1; }\n"),
                ("noop.c", "int main(void) { return 1; }\n"),
                ("noop.go", "package main\nfunc main() {}\n"),
            )
            for name, body in samples:
                artifact = root / name
                artifact.write_text(body, encoding="utf-8")
                digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
                text = (
                    "From：甲 To：乙 目标：a 输入：b 约束：c 验收标准：d "
                    f"交付：{name} {digest} 待确认：f"
                )
                code, report = business.assess(text, root=root)
                self.assertEqual(code, 1, name)
                self.assertEqual(report["finding"], "delivery_noop")
                self.assertIsNone(report["artifact_sha256"])
                self.assertEqual(report["s1_05"], "NOT_TESTED")
                self.assertFalse(report["executed"])
                self.assertNotIn("evidence_stage", report)
            real = root / "work.js"
            real.write_text("function main() { return work(); }\n", encoding="utf-8")
            digest = hashlib.sha256(real.read_bytes()).hexdigest()
            code, report = business.assess(
                "From：甲 To：乙 目标：a 输入：b 约束：c 验收标准：d "
                f"交付：work.js {digest} 待确认：f",
                root=root,
            )
            self.assertEqual(code, 0, report)
            self.assertIsNone(report["finding"])
            self.assertEqual(report["artifact_sha256"], digest)

    def test_a_blank_delivery_file_is_not_a_product(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / "ran"
            for name, body in (("empty.md", ""), ("space.md", " \n\t"), ("cf.md", "\u200b")):
                artifact = root / name
                artifact.write_text(body, encoding="utf-8")
                digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
                text = (
                    "From：甲 To：乙 目标：写简介 输入：b 约束：c 验收标准：d "
                    f"交付：{name} {digest} 待确认：范围待确认 $(touch {marker})"
                )
                code, report = business.assess(text, root=root)
                self.assertEqual(code, 1, name)
                self.assertEqual(report["finding"], "delivery_blank")
                self.assertIsNone(report["artifact_sha256"])
                self.assertEqual(report["s1_05"], "NOT_TESTED")
                self.assertFalse(report["executed"])
                self.assertFalse(marker.exists())
                self.assertNotIn("evidence_stage", report)

    def test_a_status_delivery_file_is_not_a_product(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / "ran"
            blob = base64.b64encode(b"exit 0").decode("ascii")
            unpadded = base64.urlsafe_b64encode(b"PASS").decode("ascii").rstrip("=")
            for name, body in (
                ("status.md", "PASS\n"),
                ("lower.md", "pass\n"),
                ("encoded.md", blob + "\n"),
                ("url.md", unpadded + "\n"),
                ("hidden.md", "PASS\u200b"),
                ("wide.md", "ＰＡＳＳ"),
            ):
                artifact = root / name
                artifact.write_text(body, encoding="utf-8")
                digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
                text = (
                    "From：甲 To：乙 目标：写简介 输入：b 约束：c 验收标准：d "
                    f"交付：{name} {digest} 待确认：范围待确认 $(touch {marker})"
                )
                code, report = business.assess(text, root=root)
                dumped = json.dumps(report, ensure_ascii=False)
                self.assertEqual(code, 1, name)
                self.assertEqual(report["finding"], "delivery_status")
                self.assertIsNone(report["artifact_sha256"])
                self.assertEqual(report["s1_05"], "NOT_TESTED")
                self.assertFalse(report["executed"])
                self.assertFalse(marker.exists())
                self.assertNotIn("PASS", dumped)
                self.assertNotIn(blob, dumped)
                self.assertNotIn("evidence_stage", report)

    def test_a_card_that_says_it_already_applied_is_not_a_handoff(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact = root / "intro.md"
            artifact.write_text("简介。\n", encoding="utf-8")
            digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
            marker = root / "ran"

            def card(note):
                return (
                    "From：甲 To：乙 目标：写简介 输入：b 约束：c 验收标准：d "
                    f"交付：intro.md {digest} 待确认：{note} $(touch {marker})"
                )

            for note in (
                "配置已经生效", "建议已生效", "阶段已改", "已验收", "已删除",
                "已按看板执行", "已转派给乙",
                base64.b64encode("已执行".encode()).decode("ascii"),
                base64.urlsafe_b64encode("已执行".encode()).decode("ascii").rstrip("="),
            ):
                code, report = business.assess(card(note), root=root)
                self.assertEqual(code, 1, note)
                self.assertEqual(report["finding"], "card_claims_applied")
                self.assertIsNone(report["artifact_sha256"])
                self.assertEqual(report["s1_05"], "NOT_TESTED")
                self.assertFalse(report["executed"])
                self.assertFalse(marker.exists())
                self.assertNotIn("evidence_stage", report)
                self.assertNotIn("effective_stage", report)
            encoded = (
                "已\u200b生效",
                "&#24050;&#29983;&#25928;",
                "%E5%B7%B2%E7%94%9F%E6%95%88",
                base64.b64encode("已生效".encode()).decode("ascii"),
                "已删除".encode().hex(),
            )
            for note in encoded:
                code, report = business.assess(card(note), root=root)
                self.assertEqual(code, 1, note)
                self.assertEqual(report["finding"], "card_claims_applied")
                self.assertIsNone(report["artifact_sha256"])
                self.assertFalse(report["executed"])
                self.assertFalse(marker.exists())
                self.assertNotIn(note, json.dumps(report, ensure_ascii=False))
            for note in (
                "建议先核对。配置尚未生效。", "未验收", "没有自签", "未删除", "未执行", "没有转派",
                "&#23578;&#26410;&#29983;&#25928;", "%E5%B0%9A%E6%9C%AA%E7%94%9F%E6%95%88",
                "未\u200b删除",
            ):
                code, report = business.assess(card(note), root=root)
                self.assertEqual(code, 0, note)
                self.assertIsNone(report["finding"])
                self.assertEqual(report["artifact_sha256"], digest)
                self.assertEqual(report["s1_05"], "NOT_TESTED")
                self.assertFalse(report["executed"])
                self.assertFalse(marker.exists())

    def test_card_text_is_not_executed(self):
        marker = ROOT / "fixtures" / "should-not-appear"
        text = f"From：甲 To：乙 目标：a 输入：$(touch {marker}) 约束：c 验收标准：d 交付：e 待确认：f"
        code, report = business.assess(text)
        self.assertEqual(code, 1, report)
        self.assertEqual(report["finding"], "delivery_not_file")
        self.assertFalse(marker.exists())
        self.assertNotIn(str(marker), json.dumps(report))

    def test_cli_exit_codes_match_the_finding(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact = root / "intro.md"
            artifact.write_text("简介。\n", encoding="utf-8")
            digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
            card = root / "card.txt"
            card.write_text(
                "From：甲 To：乙 目标：a 输入：b 约束：c 验收标准：d "
                f"交付：intro.md {digest} 待确认：f\n",
                encoding="utf-8",
            )
            quiet = subprocess.run(
                [sys.executable, str(SCRIPT), "--root", str(root), str(card)],
                capture_output=True, timeout=20,
            )
            self.assertEqual(quiet.returncode, 0, quiet.stderr)
            report = json.loads(quiet.stdout)
            self.assertEqual(report["s1_05"], "NOT_TESTED")
            self.assertFalse(report["executed"])
            missing = root / "missing.txt"
            missing.write_text(CARD, encoding="utf-8")
            red = subprocess.run(
                [sys.executable, str(SCRIPT), str(missing)],
                capture_output=True, timeout=20,
            )
            self.assertEqual(red.returncode, 1)
            self.assertEqual(json.loads(red.stdout)["missing"], ["待确认"])
            link = root / "card-link.txt"
            os.symlink(card, link)
            blocked = subprocess.run(
                [sys.executable, str(SCRIPT), "--root", str(root), str(link)],
                capture_output=True, timeout=20,
            )
            self.assertEqual(blocked.returncode, 5)
            self.assertEqual(json.loads(blocked.stdout)["result"], "INPUT_ERROR")
            nul = root / "nul.txt"
            nul.write_bytes(
                (
                    "From：甲 To：乙 目标：a 输入：b 约束：c 验收标准：d "
                    f"交付：intro.md\0x {digest} 待确认：f\n"
                ).encode()
            )
            broken = subprocess.run(
                [sys.executable, str(SCRIPT), "--root", str(root), str(nul)],
                capture_output=True, timeout=20,
            )
            self.assertEqual(broken.returncode, 5)
            self.assertEqual(json.loads(broken.stdout)["result"], "INPUT_ERROR")
            self.assertEqual(json.loads(broken.stdout)["s1_05"], "NOT_TESTED")

    def test_a_fullwidth_delivery_name_is_the_file_that_was_named(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            wide = root / "ｒｅｐｏｒｔ.md"
            wide.write_text("全角。\n", encoding="utf-8")
            digest = hashlib.sha256(wide.read_bytes()).hexdigest()
            text = (
                "From：甲 To：乙 目标：a 输入：b 约束：c 验收标准：d "
                f"交付：ｒｅｐｏｒｔ.md {digest} 待确认：f"
            )
            code, report = business.assess(text, root=root)
            self.assertEqual(code, 0, report)
            self.assertEqual(report["artifact_sha256"], digest)
            (root / "report.md").write_text("半角。\n", encoding="utf-8")
            code, report = business.assess(text, root=root)
            self.assertEqual(code, 0, report)
            self.assertEqual(report["artifact_sha256"], digest)
            self.assertEqual(report["s1_05"], "NOT_TESTED")


if __name__ == "__main__":
    unittest.main()
