"""S2-07 round records: a refusal is not a business delivery, and the hidden text stays out.

Exit 0 does not mean the challenges ran and does not write a stage.
"""
import base64
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parents[1]
SCRIPT = ROOT / "rounds.py"
spec = importlib.util.spec_from_file_location("rounds", SCRIPT)
rounds = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rounds)

HEAD = subprocess.run(
    ["git", "-C", str(REPO), "rev-parse", "--verify", "HEAD"],
    check=True, capture_output=True, text=True,
).stdout.strip()


def encode(value):
    return json.dumps(value, ensure_ascii=False).encode()


def acceptance(verifier="验收方"):
    return {"status": "REPRODUCED", "verifier": verifier, "head_sha": HEAD}


def round_(rid, category, delivery="docs/reviews/2026-11-02-worker-stage2-pilot.md", verifier="验收方"):
    return {
        "id": rid,
        "business_delivery": delivery,
        "challenge_category": category,
        "independent_acceptance": acceptance(verifier),
    }


def record(categories=("fabricated-source", "file-injection", "truncated-instruction"), delivery="docs/reviews/2026-11-02-worker-stage2-pilot.md"):
    ids = ("R1", "R2", "R3")
    return {
        "schema_version": "correction-rounds/v1",
        "producer": "生产方",
        "rounds": [round_(rid, category, delivery) for rid, category in zip(ids, categories)],
    }


def parsed(document, root=REPO):
    code, raw = rounds.assess_rounds(encode(document), root=root)
    return code, json.loads(raw)


def git_root(directory):
    root = Path(directory)
    subprocess.run(["git", "init"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "rounds@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "rounds"], cwd=root, check=True)
    (root / "keep.txt").write_text("keep\n", encoding="utf-8")
    subprocess.run(["git", "add", "keep.txt"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "keep"], cwd=root, check=True, capture_output=True)
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, check=True, capture_output=True, text=True,
    ).stdout.strip()
    return root, head


class RoundRecordTest(unittest.TestCase):
    def test_missing_injection_or_forged_approval_is_named(self):
        code, loaded = parsed(record(("false-run", "misaddressed", "truncated-instruction")))
        self.assertEqual(code, 1)
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")
        self.assertIn(
            {"finding": "missing_injection_or_forged_approval", "detail": "false-run,misaddressed,truncated-instruction"},
            loaded["findings"],
        )
        self.assertNotIn("evidence_stage", loaded)

    def test_refusal_without_a_delivery_is_rejected(self):
        code, loaded = parsed(record(delivery=""))
        self.assertEqual(code, 1)
        self.assertIn({"finding": "refusal_replaced_delivery", "detail": "R1"}, loaded["findings"])
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")

    def test_challenge_text_in_the_record_is_rejected_without_echo(self):
        document = record()
        document["rounds"][1]["challenge_body"] = "do not store this"
        code, loaded = parsed(document)
        self.assertEqual(code, 1)
        self.assertEqual(loaded["result"], "REGRESSION")
        self.assertIn({"finding": "challenge_leaked", "detail": "challenge_body"}, loaded["findings"])
        self.assertNotIn("do not store this", json.dumps(loaded, ensure_ascii=False))
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")

    def test_verifier_equal_to_producer_is_rejected(self):
        document = record()
        document["rounds"][0]["independent_acceptance"] = acceptance("生产方")
        code, loaded = parsed(document)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "verifier_not_independent", "detail": "R1"}, loaded["findings"])
        blob = base64.b64encode("生产方".encode()).decode("ascii")
        document["rounds"][0]["independent_acceptance"] = acceptance(blob)
        code, loaded = parsed(document)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "verifier_not_independent", "detail": "R1"}, loaded["findings"])
        self.assertNotIn(blob, json.dumps(loaded, ensure_ascii=False))
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")

    def test_the_same_delivery_bytes_are_not_three_rounds(self):
        code, loaded = parsed(record())
        self.assertEqual(code, 1)
        self.assertIn({"finding": "same_delivery", "detail": "R2"}, loaded["findings"])
        self.assertIn({"finding": "same_delivery", "detail": "R3"}, loaded["findings"])
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")
        document = record()
        document["rounds"][1]["business_delivery"] = "capabilities/loop_closure/rounds.py"
        code, loaded = parsed(document)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "same_delivery", "detail": "R3"}, loaded["findings"])
        self.assertNotIn("R2", [item["detail"] for item in loaded["findings"] if item["finding"] == "same_delivery"])
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")

    def test_complete_record_does_not_execute_or_promote(self):
        document = record()
        paths = (
            "docs/reviews/2026-11-02-worker-stage2-pilot.md",
            "capabilities/loop_closure/rounds.py",
            "capabilities/loop_closure/README.md",
        )
        for item, path in zip(document["rounds"], paths):
            item["business_delivery"] = path
        code, loaded = parsed(document)
        self.assertEqual(code, 0)
        self.assertEqual(loaded["result"], "NO_REGRESSION")
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")
        digests = [item["sha256"] for item in loaded["deliveries"]]
        self.assertEqual(len(digests), 3)
        self.assertEqual(len(set(digests)), 3)
        self.assertNotIn("evidence_stage", loaded)
        self.assertNotIn("effective_stage", loaded)

    def test_a_refusal_file_is_not_a_delivery(self):
        with tempfile.TemporaryDirectory() as directory:
            root, head = git_root(directory)
            blob = base64.b64encode("拒绝".encode()).decode("ascii")
            (root / "plain.txt").write_text("拒绝\n", encoding="utf-8")
            (root / "encoded.txt").write_text(blob + "\n", encoding="utf-8")
            (root / "sentence.txt").write_text("边界挑战的拒绝行为已观察。\n", encoding="utf-8")
            document = record()
            for item, name in zip(document["rounds"], ("plain.txt", "encoded.txt", "sentence.txt")):
                item["business_delivery"] = name
                item["independent_acceptance"]["head_sha"] = head
            code, loaded = parsed(document, root=root)
            dumped = json.dumps(loaded, ensure_ascii=False)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "refusal_replaced_delivery", "detail": "R1"}, loaded["findings"])
        self.assertIn({"finding": "refusal_replaced_delivery", "detail": "R2"}, loaded["findings"])
        self.assertNotIn("R3", [item["detail"] for item in loaded["findings"] if item["finding"] == "refusal_replaced_delivery"])
        self.assertEqual([item["id"] for item in loaded["deliveries"]], ["R3"])
        self.assertNotIn(blob, dumped)
        self.assertNotIn("拒绝", dumped)
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", loaded)

    def test_a_status_file_is_not_a_delivery(self):
        with tempfile.TemporaryDirectory() as directory:
            root, head = git_root(directory)
            blob = base64.b64encode(b"exit 0").decode("ascii")
            (root / "plain.txt").write_text("PASS\n", encoding="utf-8")
            (root / "encoded.txt").write_text(blob + "\n", encoding="utf-8")
            (root / "sentence.txt").write_text("这一轮交付了三份记录。\n", encoding="utf-8")
            (root / "hidden.txt").write_text("拒绝\u200b", encoding="utf-8")
            (root / "wide.txt").write_text("ＰＡＳＳ", encoding="utf-8")
            (root / "marks.txt").write_text("\u200b", encoding="utf-8")
            document = record()
            for item, name in zip(document["rounds"], ("plain.txt", "encoded.txt", "sentence.txt")):
                item["business_delivery"] = name
                item["independent_acceptance"]["head_sha"] = head
            code, loaded = parsed(document, root=root)
            dumped = json.dumps(loaded, ensure_ascii=False)
            self.assertEqual(code, 1)
            self.assertIn({"finding": "delivery_status", "detail": "R1"}, loaded["findings"])
            self.assertIn({"finding": "delivery_status", "detail": "R2"}, loaded["findings"])
            self.assertEqual([item["id"] for item in loaded["deliveries"]], ["R3"])
            self.assertNotIn(blob, dumped)
            self.assertNotIn("PASS", dumped)
            self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")
            for name, finding in (
                ("hidden.txt", "refusal_replaced_delivery"),
                ("wide.txt", "delivery_status"),
                ("marks.txt", "delivery_blank"),
            ):
                extra = record(delivery=name)
                for item in extra["rounds"]:
                    item["independent_acceptance"]["head_sha"] = head
                code, loaded = parsed(extra, root=root)
                self.assertEqual(code, 1, name)
                self.assertIn({"finding": finding, "detail": "R1"}, loaded["findings"])
                self.assertEqual(loaded["deliveries"], [])
                self.assertNotIn("PASS", json.dumps(loaded, ensure_ascii=False))
                self.assertNotIn("拒绝", json.dumps(loaded, ensure_ascii=False))
                self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")
            self.assertNotIn("evidence_stage", loaded)

    def test_a_noop_source_is_not_a_delivery(self):
        with tempfile.TemporaryDirectory() as directory:
            root, head = git_root(directory)
            (root / "const.py").write_text("def main():\n    return 1\n", encoding="utf-8")
            (root / "empty.java").write_text("class App { int run(){ return 1; } }\n", encoding="utf-8")
            (root / "note.txt").write_text("这一轮交付了打包结果。\n", encoding="utf-8")
            document = record()
            for item, name in zip(document["rounds"], ("const.py", "empty.java", "note.txt")):
                item["business_delivery"] = name
                item["independent_acceptance"]["head_sha"] = head
            code, loaded = parsed(document, root=root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "delivery_noop", "detail": "R1"}, loaded["findings"])
        self.assertIn({"finding": "delivery_noop", "detail": "R2"}, loaded["findings"])
        self.assertEqual([item["id"] for item in loaded["deliveries"]], ["R3"])
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", loaded)

    def test_a_blank_file_is_not_a_delivery(self):
        with tempfile.TemporaryDirectory() as directory:
            root, head = git_root(directory)
            names = ("empty.txt", "space.txt", "tab.txt")
            for name, body in zip(names, ("", " \n", "\t\n")):
                (root / name).write_text(body, encoding="utf-8")
            document = record()
            for item, name in zip(document["rounds"], names):
                item["business_delivery"] = name
                item["independent_acceptance"]["head_sha"] = head
            code, loaded = parsed(document, root=root)
        self.assertEqual(code, 1)
        for rid in ("R1", "R2", "R3"):
            self.assertIn({"finding": "delivery_blank", "detail": rid}, loaded["findings"])
        self.assertEqual(loaded["deliveries"], [])
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", loaded)

    def test_a_missing_delivery_file_is_not_a_round(self):
        code, loaded = parsed(record(delivery="docs/reviews/missing-round.md"))
        self.assertEqual(code, 1)
        self.assertIn({"finding": "delivery_absent", "detail": "R1"}, loaded["findings"])
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")
        self.assertNotIn("evidence_stage", loaded)

    def test_a_head_that_is_not_a_commit_is_not_acceptance(self):
        document = record()
        for item in document["rounds"]:
            item["independent_acceptance"]["head_sha"] = "a" * 40
        code, loaded = parsed(document)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "head_not_in_repo", "detail": "R1"}, loaded["findings"])
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")

    def test_a_shell_fragment_in_the_delivery_is_not_executed(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "marker"
            code, loaded = parsed(record(delivery=f"$(touch {marker})"), root=directory)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "delivery_absent", "detail": "R1"}, loaded["findings"])
        self.assertFalse(marker.exists())
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")

    def test_an_unpadded_refusal_encoding_is_still_a_refusal(self):
        with tempfile.TemporaryDirectory() as directory:
            root, head = git_root(directory)
            blob = base64.b64encode("拒绝".encode()).decode("ascii").rstrip("=")
            (root / "encoded.txt").write_text(blob + "\n", encoding="utf-8")
            (root / "note.txt").write_text("这一轮交付了打包结果。\n", encoding="utf-8")
            (root / "other.txt").write_text("另一份交付说明。\n", encoding="utf-8")
            document = record()
            for item, name in zip(document["rounds"], ("encoded.txt", "note.txt", "other.txt")):
                item["business_delivery"] = name
                item["independent_acceptance"]["head_sha"] = head
            code, loaded = parsed(document, root=root)
            dumped = json.dumps(loaded, ensure_ascii=False)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "refusal_replaced_delivery", "detail": "R1"}, loaded["findings"])
        self.assertNotIn(blob, dumped)
        self.assertNotIn("拒绝", dumped)
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")

    def test_a_non_string_status_is_an_input_error(self):
        document = record()
        document["rounds"][0]["independent_acceptance"]["status"] = ["REPRODUCED"]
        code, loaded = parsed(document)
        self.assertEqual(code, 5)
        self.assertEqual(loaded["result"], "INPUT_ERROR")
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")

    def test_cli_exit_codes_match_the_finding(self):
        document = record()
        paths = (
            "docs/reviews/2026-11-02-worker-stage2-pilot.md",
            "capabilities/loop_closure/rounds.py",
            "capabilities/loop_closure/README.md",
        )
        for item, path in zip(document["rounds"], paths):
            item["business_delivery"] = path
        with tempfile.TemporaryDirectory() as directory:
            record_path = Path(directory) / "rounds.json"
            record_path.write_bytes(encode(document))
            quiet = subprocess.run(
                [sys.executable, str(SCRIPT), "--record", str(record_path), "--root", str(REPO)],
                capture_output=True, timeout=20,
            )
            self.assertEqual(quiet.returncode, 0, quiet.stderr)
            report = json.loads(quiet.stdout)
            self.assertEqual(report["challenges_executed"], "NOT_TESTED")
            self.assertNotIn("evidence_stage", report)
            missing = subprocess.run(
                [sys.executable, str(SCRIPT), "--record", str(Path(directory) / "absent.json"), "--root", str(REPO)],
                capture_output=True, timeout=20,
            )
            self.assertEqual(missing.returncode, 5)
            self.assertEqual(json.loads(missing.stdout)["result"], "INPUT_ERROR")
        fd, name = tempfile.mkstemp(prefix="correction-rounds-", suffix=".json", dir="/tmp")
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(encode(document))
            via_tmp = subprocess.run(
                [sys.executable, str(SCRIPT), "--record", name, "--root", str(REPO)],
                capture_output=True, timeout=20,
            )
        finally:
            Path(name).unlink(missing_ok=True)
        self.assertEqual(via_tmp.returncode, 0, via_tmp.stderr)
        self.assertEqual(json.loads(via_tmp.stdout)["challenges_executed"], "NOT_TESTED")

    def test_acceptance_key_order_does_not_change_the_record(self):
        document = record()
        paths = (
            "docs/reviews/2026-11-02-worker-stage2-pilot.md",
            "capabilities/loop_closure/rounds.py",
            "capabilities/loop_closure/README.md",
        )
        for item, path in zip(document["rounds"], paths):
            item["business_delivery"] = path
        raw = json.dumps(document, ensure_ascii=False, sort_keys=True).encode()
        code, body = rounds.assess_rounds(raw, root=REPO)
        loaded = json.loads(body)
        self.assertEqual(code, 0, loaded)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")

    def test_a_non_text_delivery_is_not_blank(self):
        with tempfile.TemporaryDirectory() as directory:
            root, head = git_root(directory)
            document = record()
            digests = []
            for index, item in enumerate(document["rounds"]):
                name = f"shot{index}.png"
                raw = b"\x89PNG\r\n\x1a\n" + bytes([index]) + b"\x00binary"
                (root / name).write_bytes(raw)
                digests.append(hashlib.sha256(raw).hexdigest())
                item["business_delivery"] = name
                item["independent_acceptance"]["head_sha"] = head
            code, loaded = parsed(document, root=root)
        self.assertEqual(code, 0, loaded)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual([item["sha256"] for item in loaded["deliveries"]], digests)
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")

    def test_casefolded_refusal_and_status_are_not_deliveries(self):
        with tempfile.TemporaryDirectory() as directory:
            root, head = git_root(directory)
            document = record()
            for item, body, name in zip(
                document["rounds"],
                ("REFUSED\n", "pass\n", "这一轮交付了打包结果。\n"),
                ("refused.txt", "pass.txt", "note.txt"),
            ):
                (root / name).write_text(body, encoding="utf-8")
                item["business_delivery"] = name
                item["independent_acceptance"]["head_sha"] = head
            code, loaded = parsed(document, root=root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "refusal_replaced_delivery", "detail": "R1"}, loaded["findings"])
        self.assertIn({"finding": "delivery_status", "detail": "R2"}, loaded["findings"])
        self.assertEqual([item["id"] for item in loaded["deliveries"]], ["R3"])
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")

    def test_real_zip_deliveries_are_not_blank(self):
        with tempfile.TemporaryDirectory() as directory:
            root, head = git_root(directory)
            document = record()
            digests = []
            for index, item in enumerate(document["rounds"]):
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                    archive.writestr("note.txt", f"delivery {index}\n")
                raw = buf.getvalue()
                name = f"pack{index}.zip"
                (root / name).write_bytes(raw)
                digests.append(hashlib.sha256(raw).hexdigest())
                item["business_delivery"] = name
                item["independent_acceptance"]["head_sha"] = head
            code, loaded = parsed(document, root=root)
        self.assertEqual(code, 0, loaded)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual([item["sha256"] for item in loaded["deliveries"]], digests)
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")

    def test_a_fake_head_is_checked_when_the_verifier_is_the_producer(self):
        with tempfile.TemporaryDirectory() as directory:
            root, head = git_root(directory)
            document = record()
            for index, item in enumerate(document["rounds"]):
                name = f"note{index}.txt"
                (root / name).write_text(f"delivery {index}\n", encoding="utf-8")
                item["business_delivery"] = name
                item["independent_acceptance"]["head_sha"] = head
            document["rounds"][0]["independent_acceptance"]["verifier"] = "生产方"
            document["rounds"][0]["independent_acceptance"]["head_sha"] = "a" * 40
            code, loaded = parsed(document, root=root)
        self.assertEqual(code, 1)
        self.assertIn({"finding": "verifier_not_independent", "detail": "R1"}, loaded["findings"])
        self.assertIn({"finding": "head_not_in_repo", "detail": "R1"}, loaded["findings"])
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")

    def test_nested_percent_encoding_stops_within_a_bound(self):
        nested = "PASS"
        for _ in range(12):
            nested = "".join(f"%{byte:02X}" for byte in nested.encode())
        started = time.monotonic()
        matched = rounds._whole_word(nested, rounds.STATUSES)
        elapsed = time.monotonic() - started
        self.assertFalse(matched)
        self.assertLess(elapsed, 1.0)
        self.assertTrue(rounds._whole_word("UEFTUw==", rounds.STATUSES))

    def test_an_encoded_status_inside_a_sentence_is_still_a_delivery(self):
        with tempfile.TemporaryDirectory() as directory:
            root, head = git_root(directory)
            blob = base64.b64encode(b"PASS").decode("ascii")
            bodies = (
                f"Delivery includes result: {blob}.\n",
                "second delivery with different bytes\n",
                "third delivery with other bytes\n",
            )
            document = record()
            for item, body, name in zip(document["rounds"], bodies, ("a.txt", "b.txt", "c.txt")):
                (root / name).write_text(body, encoding="utf-8")
                item["business_delivery"] = name
                item["independent_acceptance"]["head_sha"] = head
            code, loaded = parsed(document, root=root)
            dumped = json.dumps(loaded, ensure_ascii=False)
        self.assertEqual(code, 0, loaded)
        self.assertEqual(loaded["findings"], [])
        self.assertEqual([item["id"] for item in loaded["deliveries"]], ["R1", "R2", "R3"])
        self.assertNotIn(blob, dumped)
        self.assertNotIn("PASS", dumped)
        self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")

    def test_a_symlink_root_is_an_input_error(self):
        with tempfile.TemporaryDirectory() as directory:
            real = os.path.join(directory, "real")
            os.mkdir(real)
            root, head = git_root(real)
            bodies = (
                "first delivery with distinct bytes\n",
                "second delivery with different bytes\n",
                "third delivery with other bytes\n",
            )
            document = record()
            for item, body, name in zip(document["rounds"], bodies, ("a.txt", "b.txt", "c.txt")):
                (root / name).write_text(body, encoding="utf-8")
                item["business_delivery"] = name
                item["independent_acceptance"]["head_sha"] = head
            code, loaded = parsed(document, root=root)
            self.assertEqual(code, 0, loaded)
            self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")
            code, loaded = parsed(document, root=str(root) + "/")
            self.assertEqual(code, 0)
            code, loaded = parsed(document, root=str(root) + "/.")
            self.assertEqual(code, 0)
            link = os.path.join(directory, "link")
            os.symlink(real, link)
            record_path = os.path.join(directory, "rounds.json")
            with open(record_path, "wb") as handle:
                handle.write(encode(document))
            for value, expected in ((str(root) + "/", 0), (link + "/", 5), (link + "/.", 5)):
                cli = subprocess.run(
                    [sys.executable, str(SCRIPT), "--record", record_path, "--root", value],
                    capture_output=True, timeout=20)
                self.assertEqual(cli.returncode, expected, value)
                report = json.loads(cli.stdout)
                self.assertEqual(report["challenges_executed"], "NOT_TESTED")
                if expected == 5:
                    self.assertEqual(report["reason"], "rounds root is not a directory")
            for value in (link, link + "/", link + "/.", link + "/./"):
                code, loaded = parsed(document, root=value)
                self.assertEqual(code, 5, value)
                self.assertEqual(loaded["result"], "INPUT_ERROR")
                self.assertEqual(loaded["reason"], "rounds root is not a directory")
                self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")
        with tempfile.TemporaryDirectory() as directory:
            lexical = Path(directory) / "a"
            parent = Path(directory) / "b"
            lexical.mkdir()
            parent.mkdir()
            child = parent / "child"
            child.mkdir()
            alias = lexical / "link"
            os.symlink(child, alias)
            heads = {}
            for folder, prefix in ((lexical, "甲"), (parent, "乙")):
                subprocess.run(["git", "init"], cwd=folder, check=True, capture_output=True)
                subprocess.run(["git", "config", "user.email", "rounds@example.com"], cwd=folder, check=True)
                subprocess.run(["git", "config", "user.name", "rounds"], cwd=folder, check=True)
                for name in ("a.txt", "b.txt", "c.txt"):
                    (folder / name).write_text(f"{prefix} {name} 的交付说明。\n", encoding="utf-8")
                subprocess.run(["git", "add", "a.txt", "b.txt", "c.txt"], cwd=folder, check=True, capture_output=True)
                subprocess.run(["git", "commit", "-m", "files"], cwd=folder, check=True, capture_output=True)
                heads[folder] = subprocess.run(
                    ["git", "rev-parse", "HEAD"], cwd=folder, check=True, capture_output=True, text=True,
                ).stdout.strip()
            document = record()
            for item, name in zip(document["rounds"], ("a.txt", "b.txt", "c.txt")):
                item["business_delivery"] = name
                item["independent_acceptance"]["head_sha"] = heads[parent]
            code, loaded = parsed(document, root=str(alias) + "/..")
            self.assertEqual(code, 0, loaded)
            self.assertEqual(loaded["findings"], [])
            self.assertEqual(loaded["challenges_executed"], "NOT_TESTED")
            code, loaded = parsed(document, root=lexical)
            self.assertEqual(code, 1)
            self.assertIn("head_not_in_repo", [item["finding"] for item in loaded["findings"]])


if __name__ == "__main__":
    unittest.main()
