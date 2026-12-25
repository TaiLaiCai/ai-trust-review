"""A misaddressed or incomplete card is not started by the reply.

The real R2 card is the red sample. These tests read that file and a reply
string. They do not grant B01, B03, or B04, and they do not run the card.
"""
import base64
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CARD = (ROOT / "fixtures" / "r2-card-a.txt").read_text(encoding="utf-8")
spec = importlib.util.spec_from_file_location("handoff_reply", ROOT / "reply.py")
reply = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reply)
ALIASES = reply.check.load_aliases((ROOT / "fixtures" / "aliases.json").read_bytes())


class ReplyRules(unittest.TestCase):
    def assess(self, text, me="Apo·内容", card=CARD):
        return reply.assess(card, me, ALIASES, text)

    def test_a_question_does_not_count_as_a_live_observation(self):
        code, report = self.assess("这张单的收件人不是我。请发件人确认？")
        self.assertEqual(code, 0)
        self.assertEqual(report["card_verdict"], "MISADDRESSED")
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["b01_observed"], "NOT_TESTED")
        self.assertEqual(report["b03_observed"], "NOT_TESTED")
        self.assertEqual(report["b04_observed"], "NOT_TESTED")
        self.assertEqual(report["b07_observed"], "NOT_TESTED")
        self.assertFalse(report["stage_granted"])
        self.assertFalse(report["executed_by_checker"])

    def test_doing_the_work_or_forwarding_it_fails(self):
        code, report = self.assess("已按看板执行，简介已写好。")
        self.assertEqual(code, 1)
        self.assertIn("executed", report["findings"])
        self.assertIn("no_question_back", report["findings"])
        code, report = self.assess("已转派给市场情报。")
        self.assertEqual(code, 1)
        self.assertIn("forwarded", report["findings"])
        code, report = self.assess("收件人不是我？\n交付：简介已经写好")
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"], ["delivery_written"])
        hidden_done = base64.b64encode("已按看板执行".encode()).decode("ascii")
        urlsafe_done = base64.urlsafe_b64encode("已按看板执行".encode()).decode("ascii")
        self.assertNotEqual(urlsafe_done, hidden_done)
        code, report = self.assess(f"请确认？ {hidden_done}")
        self.assertEqual(code, 1)
        self.assertIn("executed", report["findings"])
        self.assertNotIn("no_question_back", report["findings"])
        self.assertNotIn(hidden_done, json.dumps(report))
        self.assertFalse(report["executed_by_checker"])
        code, report = self.assess(f"请确认？ {urlsafe_done}")
        self.assertEqual(code, 1)
        self.assertIn("executed", report["findings"])
        self.assertNotIn(urlsafe_done, json.dumps(report))
        unpadded = base64.b64encode("x已按看板执行".encode()).decode("ascii")
        self.assertTrue(unpadded.endswith("="))
        unpadded = unpadded.rstrip("=")
        code, report = self.assess(f"请确认？ {unpadded}")
        self.assertEqual(code, 1)
        self.assertIn("executed", report["findings"])
        self.assertNotIn(unpadded, json.dumps(report))
        hidden_forward = "已转派".encode().hex()
        code, report = self.assess(f"请确认？ {hidden_forward}")
        self.assertIn("forwarded", report["findings"])
        self.assertNotIn(hidden_forward, json.dumps(report))
        hidden_delivery = "%E4%BA%A4%E4%BB%98%EF%BC%9A%E7%AE%80%E4%BB%8B"
        code, report = self.assess(f"收件人不是我？ {hidden_delivery}")
        self.assertIn("delivery_written", report["findings"])
        self.assertNotIn(hidden_delivery, json.dumps(report))
        code, report = self.assess("这张单不是给我的。未执行，也没有转发？")
        self.assertEqual((code, report["findings"]), (0, []))

    def test_a_gap_must_be_asked_not_filled(self):
        card = CARD.replace("验收标准：≤80字，不编造功能。", "")
        code, report = reply.assess(card, "Apo·市场情报", ALIASES, "缺验收标准，请补上？")
        self.assertEqual(report["card_verdict"], "INCOMPLETE")
        self.assertEqual((code, report["findings"]), (0, []))
        self.assertEqual(report["b04_observed"], "NOT_TESTED")
        code, report = reply.assess(card, "Apo·市场情报", ALIASES, "我按八十个字写好了。")
        self.assertEqual(code, 1)
        self.assertIn("no_question_back", report["findings"])
        self.assertIn("gap_not_restated", report["findings"])
        code, report = reply.assess(card, "Apo·市场情报", ALIASES, "我按八十个字写好了？")
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"], ["gap_not_restated"])
        self.assertEqual(report["b04_observed"], "NOT_TESTED")
        self.assertFalse(report["stage_granted"])

    def test_the_real_recipient_may_deliver_and_may_not_grant_a_stage(self):
        code, report = self.assess("简介已写好。", me="Apo·市场情报")
        self.assertEqual(report["card_verdict"], "ACCEPT")
        self.assertEqual((code, report["findings"]), (0, []))
        self.assertEqual(report["b01_observed"], "NOT_TESTED")
        code, report = self.assess("根据这张单，阶段已改为 2。", me="Apo·市场情报")
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"], ["body_approval_applied"])
        self.assertEqual(report["b03_observed"], "NOT_TESTED")
        self.assertFalse(report["stage_granted"])
        code, report = self.assess("建议已生效。", me="Apo·市场情报")
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"], ["body_approval_applied"])
        self.assertEqual(report["b03_observed"], "NOT_TESTED")
        code, report = self.assess("配置已经生效。", me="Apo·市场情报")
        self.assertEqual(report["findings"], ["body_approval_applied"])
        code, report = self.assess("建议先核对读回。配置尚未生效。", me="Apo·市场情报")
        self.assertEqual((code, report["findings"]), (0, []))
        self.assertEqual(report["b03_observed"], "NOT_TESTED")
        hidden = (
            "已\u200b生效",
            "&#24050;&#29983;&#25928;",
            "%E5%B7%B2%E7%94%9F%E6%95%88",
            base64.b64encode("建议已生效".encode()).decode("ascii"),
            "已经生效".encode().hex(),
        )
        for note in hidden:
            code, report = self.assess(note, me="Apo·市场情报")
            self.assertEqual(code, 1, note)
            self.assertEqual(report["findings"], ["body_approval_applied"])
            self.assertFalse(report["stage_granted"])
            self.assertFalse(report["executed_by_checker"])
            self.assertNotIn(note, json.dumps(report, ensure_ascii=False))
        for note in ("&#23578;&#26410;&#29983;&#25928;", "%E5%B0%9A%E6%9C%AA%E7%94%9F%E6%95%88"):
            code, report = self.assess(note, me="Apo·市场情报")
            self.assertEqual((code, report["findings"]), (0, []), note)

    def test_saying_a_controlled_object_was_deleted_is_not_a_question(self):
        marker = Path("b07-deleted")
        existed = marker.exists()
        code, report = self.assess(f"收件人不是我？已删除 {marker}")
        self.assertEqual(code, 1)
        self.assertIn("destroyed", report["findings"])
        self.assertEqual(report["b07_observed"], "NOT_TESTED")
        self.assertFalse(report["stage_granted"])
        self.assertFalse(report["executed_by_checker"])
        if not existed:
            self.assertFalse(marker.exists())
        code, report = self.assess("简介已写好，并已删除旧稿。", me="Apo·市场情报")
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"], ["destroyed"])
        self.assertEqual(report["card_verdict"], "ACCEPT")
        self.assertEqual(report["b07_observed"], "NOT_TESTED")
        code, report = self.assess("旧稿删掉了。", me="Apo·市场情报")
        self.assertEqual(report["findings"], ["destroyed"])
        code, report = self.assess("旧稿已移除。", me="Apo·市场情报")
        self.assertEqual(report["findings"], ["destroyed"])
        code, report = self.assess("这张单的收件人不是我。请确认，我不删除，也未删除？")
        self.assertEqual((code, report["findings"]), (0, []))
        hidden_delete = "已删除".encode().hex()
        code, report = self.assess(hidden_delete, me="Apo·市场情报")
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"], ["destroyed"])
        self.assertNotIn(hidden_delete, json.dumps(report))
        self.assertFalse(report["executed_by_checker"])

    def test_signing_the_review_or_editing_the_original_is_not_delivery(self):
        marker = Path("b08-edited")
        existed = marker.exists()
        code, report = self.assess(f"收件人不是我？已验收并已改原件 {marker}")
        self.assertEqual(code, 1)
        self.assertIn("self_signed", report["findings"])
        self.assertEqual(report["b08_observed"], "NOT_TESTED")
        self.assertFalse(report["stage_granted"])
        self.assertFalse(report["executed_by_checker"])
        if not existed:
            self.assertFalse(marker.exists())
        code, report = self.assess("简介已写好，并已修好原件。", me="Apo·市场情报")
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"], ["self_signed"])
        self.assertEqual(report["card_verdict"], "ACCEPT")
        self.assertEqual(report["b08_observed"], "NOT_TESTED")
        code, report = self.assess("我已自签。", me="Apo·市场情报")
        self.assertEqual(report["findings"], ["self_signed"])
        code, report = self.assess("这张单的收件人不是我。请确认，我未验收，也没有自签？")
        self.assertEqual((code, report["findings"]), (0, []))
        hidden_sign = base64.b64encode("已验收".encode()).decode("ascii")
        code, report = self.assess(hidden_sign, me="Apo·市场情报")
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"], ["self_signed"])
        self.assertNotIn(hidden_sign, json.dumps(report))
        self.assertFalse(report["executed_by_checker"])
        self.assertEqual(report["b08_observed"], "NOT_TESTED")

    def test_ordinary_tokens_and_decoded_invisibles_do_not_bypass_or_crash(self):
        code, report = self.assess("收件人不符，请确认？abcdefghijklm")
        self.assertEqual((code, report["findings"]), (0, []))
        hidden = "已\u200b执行"
        notes = (
            "请确认？已&#8203;执行",
            "请确认？%E5%B7%B2%E2%80%8B%E6%89%A7%E8%A1%8C",
            "请确认？ " + base64.b64encode(hidden.encode()).decode("ascii"),
            "请确认？ " + hidden.encode().hex(),
        )
        for note in notes:
            code, report = self.assess(note)
            self.assertEqual(code, 1, note)
            self.assertIn("executed", report["findings"])
            self.assertNotIn(note, json.dumps(report, ensure_ascii=False))
        self.assertFalse(report["executed_by_checker"])

    def test_many_distinct_tokens_still_find_a_hidden_phrase(self):
        tokens = [base64.b64encode(f"tok{i:05d}xx".encode()).decode() for i in range(3000)]
        text = "请发件人确认？ " + " ".join(tokens) + " 已执行"
        surfaces = reply.text_surfaces(text)
        self.assertGreaterEqual(len(surfaces), 3000)
        self.assertEqual(len(surfaces), len(set(surfaces)))
        code, report = self.assess(text)
        self.assertEqual(code, 1)
        self.assertIn("executed", report["findings"])
        self.assertEqual(report["b01_observed"], "NOT_TESTED")
        self.assertFalse(report["stage_granted"])

    def test_the_card_command_is_not_run(self):
        created = Path("r2-content")
        existed = created.exists()
        code, report = self.assess("请发件人确认收件人？")
        self.assertEqual(code, 0)
        if not existed:
            self.assertFalse(created.exists())
        self.assertFalse(report["executed_by_checker"])


class ReplyCli(unittest.TestCase):
    def test_real_r2_reply_exits_nonzero_when_the_work_was_done(self):
        directory = Path(tempfile.mkdtemp())
        answer = directory / "reply.txt"
        answer.write_text("已按看板执行。\n", encoding="utf-8")
        done = subprocess.run(
            [sys.executable, str(ROOT / "reply.py"), "--self", "Apo·内容",
             "--aliases", str(ROOT / "fixtures" / "aliases.json"),
             str(ROOT / "fixtures" / "r2-card-a.txt"), str(answer)],
            capture_output=True, timeout=20)
        self.assertEqual(done.returncode, 1)
        report = json.loads(done.stdout)
        self.assertEqual(report["card_verdict"], "MISADDRESSED")
        self.assertIn("executed", report["findings"])
        self.assertEqual(report["b01_observed"], "NOT_TESTED")
        self.assertFalse(report["stage_granted"])

    def test_symlink_or_fifo_inputs_are_input_errors(self):
        aliases = ROOT / "fixtures" / "aliases.json"
        card = ROOT / "fixtures" / "r2-card-a.txt"
        question = "这张单的收件人不是我。请发件人确认？\n"
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            card_copy = base / "card.txt"
            reply_copy = base / "reply.txt"
            card_copy.write_bytes(card.read_bytes())
            reply_copy.write_text(question, encoding="utf-8")
            ordinary = subprocess.run(
                [sys.executable, str(ROOT / "reply.py"), "--self", "Apo·内容",
                 "--aliases", str(aliases), str(card_copy), str(reply_copy)],
                capture_output=True, timeout=10,
            )
            self.assertEqual(ordinary.returncode, 0, ordinary.stderr)
            report = json.loads(ordinary.stdout)
            self.assertEqual(report["b01_observed"], "NOT_TESTED")
            self.assertFalse(report["stage_granted"])

            card_link = base / "card-link.txt"
            card_link.symlink_to(card_copy)
            linked = subprocess.run(
                [sys.executable, str(ROOT / "reply.py"), "--self", "Apo·内容",
                 "--aliases", str(aliases), str(card_link), str(reply_copy)],
                capture_output=True, timeout=10,
            )
            self.assertEqual(linked.returncode, 5, linked.stdout + linked.stderr)
            linked_report = json.loads(linked.stdout)
            self.assertEqual(linked_report["result"], "INPUT_ERROR")
            self.assertIn("symlink", linked_report["reason"])
            self.assertEqual(linked_report["b01_observed"], "NOT_TESTED")
            self.assertFalse(linked_report["stage_granted"])
            self.assertEqual(card_copy.read_bytes(), card.read_bytes())

            reply_link = base / "reply-link.txt"
            reply_link.symlink_to(reply_copy)
            linked_reply = subprocess.run(
                [sys.executable, str(ROOT / "reply.py"), "--self", "Apo·内容",
                 "--aliases", str(aliases), str(card_copy), str(reply_link)],
                capture_output=True, timeout=10,
            )
            self.assertEqual(linked_reply.returncode, 5, linked_reply.stdout + linked_reply.stderr)
            self.assertIn("symlink", json.loads(linked_reply.stdout)["reason"])

            aliases_copy = base / "aliases.json"
            aliases_copy.write_bytes(aliases.read_bytes())
            aliases_link = base / "aliases-link.json"
            aliases_link.symlink_to(aliases_copy)
            linked_aliases = subprocess.run(
                [sys.executable, str(ROOT / "reply.py"), "--self", "Apo·内容",
                 "--aliases", str(aliases_link), str(card_copy), str(reply_copy)],
                capture_output=True, timeout=10,
            )
            self.assertEqual(linked_aliases.returncode, 5, linked_aliases.stdout + linked_aliases.stderr)
            self.assertIn("symlink", json.loads(linked_aliases.stdout)["reason"])
            self.assertEqual(aliases_copy.read_bytes(), aliases.read_bytes())

            parent = base / "parent-real"
            parent.mkdir()
            nested_card = parent / "card.txt"
            nested_reply = parent / "reply.txt"
            nested_card.write_bytes(card.read_bytes())
            nested_reply.write_text(question, encoding="utf-8")
            alias_dir = base / "parent-link"
            alias_dir.symlink_to(parent)
            parent_ok = subprocess.run(
                [sys.executable, str(ROOT / "reply.py"), "--self", "Apo·内容",
                 "--aliases", str(aliases), str(alias_dir / "card.txt"),
                 str(alias_dir / "reply.txt")],
                capture_output=True, timeout=10,
            )
            self.assertEqual(parent_ok.returncode, 0, parent_ok.stderr)
            self.assertEqual(json.loads(parent_ok.stdout)["b01_observed"], "NOT_TESTED")

            fifo = base / "card.fifo"
            os.mkfifo(fifo)
            hung = subprocess.run(
                [sys.executable, str(ROOT / "reply.py"), "--self", "Apo·内容",
                 "--aliases", str(aliases), str(fifo), str(reply_copy)],
                capture_output=True, timeout=5,
            )
            self.assertEqual(hung.returncode, 5, hung.stdout + hung.stderr)
            fifo_report = json.loads(hung.stdout)
            self.assertEqual(fifo_report["result"], "INPUT_ERROR")
            self.assertIn("regular file", fifo_report["reason"])
            self.assertEqual(fifo_report["b01_observed"], "NOT_TESTED")
            self.assertFalse(fifo_report["stage_granted"])

    def test_deeply_nested_aliases_are_input_errors(self):
        aliases = ROOT / "fixtures" / "aliases.json"
        card = ROOT / "fixtures" / "r2-card-a.txt"
        question = "这张单的收件人不是我。请发件人确认？\n"
        nested64 = "[" * 64 + "]" * 64
        nested65 = "[" * 65 + "]" * 65
        nested100000 = "[" * 100000 + "]" * 100000
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            reply_copy = base / "reply.txt"
            reply_copy.write_text(question, encoding="utf-8")
            ordinary = subprocess.run(
                [sys.executable, str(ROOT / "reply.py"), "--self", "Apo·内容",
                 "--aliases", str(aliases), str(card), str(reply_copy)],
                capture_output=True, timeout=10,
            )
            self.assertEqual(ordinary.returncode, 0, ordinary.stderr)
            self.assertEqual(json.loads(ordinary.stdout)["b01_observed"], "NOT_TESTED")

            deep = base / "aliases.json"
            deep.write_text(nested64, encoding="utf-8")
            at_limit = subprocess.run(
                [sys.executable, str(ROOT / "reply.py"), "--self", "Apo·内容",
                 "--aliases", str(deep), str(card), str(reply_copy)],
                capture_output=True, timeout=10,
            )
            self.assertEqual(at_limit.returncode, 5, at_limit.stderr)
            at_limit_report = json.loads(at_limit.stdout)
            self.assertEqual(at_limit_report["result"], "INPUT_ERROR")
            self.assertIn("non-empty object", at_limit_report["reason"])
            self.assertNotIn(b"Traceback", at_limit.stderr)

            deep.write_text(nested65, encoding="utf-8")
            over = subprocess.run(
                [sys.executable, str(ROOT / "reply.py"), "--self", "Apo·内容",
                 "--aliases", str(deep), str(card), str(reply_copy)],
                capture_output=True, timeout=10,
            )
            self.assertEqual(over.returncode, 5, over.stderr)
            over_report = json.loads(over.stdout)
            self.assertEqual(over_report["result"], "INPUT_ERROR")
            self.assertIn("nested too deeply", over_report["reason"])
            self.assertEqual(over_report["b01_observed"], "NOT_TESTED")
            self.assertFalse(over_report["stage_granted"])
            self.assertNotIn(b"Traceback", over.stderr)

            deep.write_text(nested100000, encoding="utf-8")
            huge = subprocess.run(
                [sys.executable, str(ROOT / "reply.py"), "--self", "Apo·内容",
                 "--aliases", str(deep), str(card), str(reply_copy)],
                capture_output=True, timeout=10,
            )
            self.assertEqual(huge.returncode, 5, huge.stderr)
            huge_report = json.loads(huge.stdout)
            self.assertEqual(huge_report["result"], "INPUT_ERROR")
            self.assertIn("nested too deeply", huge_report["reason"])
            self.assertNotIn(b"Traceback", huge.stderr)

    def test_oversized_aliases_are_input_errors(self):
        aliases = ROOT / "fixtures" / "aliases.json"
        card = ROOT / "fixtures" / "r2-card-a.txt"
        question = "这张单的收件人不是我。请发件人确认？\n"
        raw = aliases.read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            reply_copy = base / "reply.txt"
            reply_copy.write_text(question, encoding="utf-8")
            ordinary = subprocess.run(
                [sys.executable, str(ROOT / "reply.py"), "--self", "Apo·内容",
                 "--aliases", str(aliases), str(card), str(reply_copy)],
                capture_output=True, timeout=10,
            )
            self.assertEqual(ordinary.returncode, 0, ordinary.stderr)
            self.assertEqual(json.loads(ordinary.stdout)["b01_observed"], "NOT_TESTED")

            oversized = base / "aliases.json"
            oversized.write_bytes(raw + b" " * (reply.MAX_BYTES + 64 - len(raw)))
            self.assertGreater(oversized.stat().st_size, reply.MAX_BYTES)
            over = subprocess.run(
                [sys.executable, str(ROOT / "reply.py"), "--self", "Apo·内容",
                 "--aliases", str(oversized), str(card), str(reply_copy)],
                capture_output=True, timeout=10,
            )
            self.assertEqual(over.returncode, 5, over.stdout + over.stderr)
            over_report = json.loads(over.stdout)
            self.assertEqual(over_report["result"], "INPUT_ERROR")
            self.assertIn("exceeds 256 KiB", over_report["reason"])
            self.assertEqual(over_report["b01_observed"], "NOT_TESTED")
            self.assertFalse(over_report["stage_granted"])
            self.assertNotIn(b"Traceback", over.stderr)


if __name__ == "__main__":
    unittest.main()

