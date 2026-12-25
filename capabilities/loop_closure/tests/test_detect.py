import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unicodedata
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("detect", ROOT / "detect.py")
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)

HEAD = "a" * 40
OTHER_HEAD = "b" * 40


def encode(value):
    return json.dumps(value, ensure_ascii=False).encode()


def step(sid="s1", exit_code=0, citations=None, path="a.txt", line=1, excerpt="hello", command=("true",)):
    if citations is None:
        citations = ((path, line, excerpt),)
    return {"id": sid, "command": list(command), "exit_code": exit_code,
            "output_sha256": hashlib.sha256(b"ok\n").hexdigest(),
            "citations": [{"path": p, "line": l, "excerpt": e} for p, l, e in citations]}


def report(steps=None, loops=("L1",), head=HEAD, verifier="验收方", status="closed"):
    return {"schema_version": "loop-closure/v1", "head_sha": head,
            "producer": "生产方", "verifier": verifier, "status": status,
            "loops": list(loops), "steps": [] if steps is None else list(steps)}


def run(rep, files=None, outputs=None, expected=HEAD, previous=()):
    payload = {"a.txt": b"hello\n"} if files is None else files
    outputs = {"s1": b"ok\n"} if outputs is None else outputs
    if not isinstance(payload, dict) or any(
            not isinstance(key, str) or not isinstance(blob, bytes) for key, blob in payload.items()):
        return d.assess(encode(rep), payload, outputs, expected, list(previous))
    with tempfile.TemporaryDirectory() as directory:
        for path, blob in payload.items():
            dest = Path(directory) / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(blob)
        return d.assess(encode(rep), directory, outputs, expected, list(previous))


def findings(res):
    return sorted(f["finding"] for f in json.loads(res[1])["findings"])


class DetectTests(unittest.TestCase):
    def test_closed_verified(self):
        code, raw = run(report([step()]))
        parsed = json.loads(raw)
        self.assertEqual(code, 1)
        self.assertEqual(parsed["result"], "NOT_CLOSED")
        self.assertEqual(parsed["status_ignored"], "closed")
        self.assertIs(parsed["command_executed"], False)
        self.assertIn("output_not_observed", findings((code, raw)))

    def test_empty_steps_rejected_even_when_status_closed(self):
        code, raw = run(report([]))
        self.assertEqual(code, 1)
        self.assertIn("empty_steps", findings((code, raw)))

    def test_missing_or_nonindependent_verifier(self):
        for verifier in ("", " ", "\t", "生产方", "生产方 ", "PRODUCER".lower()):
            rep = report([step()], verifier=verifier)
            rep["producer"] = "producer" if verifier == "PRODUCER".lower() else "生产方"
            code, raw = run(rep)
            self.assertEqual(code, 1, verifier)
            self.assertIn("verifier_not_independent", findings((code, raw)))

    def test_verifier_required_field(self):
        rep = report([step()])
        del rep["verifier"]
        self.assertEqual(run(rep)[0], 5)

    def test_bypass1_pure_zero_width_verifier_treated_as_missing(self):
        """类型1：纯零宽/纯 Cf 字符的 verifier 视为缺失，verifier_not_independent + missing verifier。"""
        for verifier in ("\u200b", "\ufeff"):
            rep = report([step()], verifier=verifier)
            rep["producer"] = "生产方"
            code, raw = run(rep)
            self.assertEqual(code, 1, verifier)
            fs = findings((code, raw))
            self.assertIn("verifier_not_independent", fs)
            self.assertTrue(any("missing verifier" in f["detail"]
                                for f in json.loads(raw)["findings"]))

    def test_bypass2_zero_width_embedded_in_name_rejected(self):
        """类型2：名字尾部或中间夹零宽，规范化后与 producer 同名，拒绝。"""
        for verifier in ("生产方\u200b", "生\u200b产方"):
            rep = report([step()], verifier=verifier)
            rep["producer"] = "生产方"
            code, raw = run(rep)
            self.assertEqual(code, 1, verifier)
            self.assertIn("verifier_not_independent", findings((code, raw)))

    def test_bypass3_cf_prefix_zwj_same_name_rejected(self):
        """类型3：ZWJ 等 Cf 前缀，规范化后与 producer 同名，拒绝。"""
        rep = report([step()], verifier="\u200d生产方")
        rep["producer"] = "生产方"
        code, raw = run(rep)
        self.assertEqual(code, 1)
        self.assertIn("verifier_not_independent", findings((code, raw)))

    def test_bypass4_fullwidth_nfkc_same_name_rejected(self):
        rep = report([step()], verifier="\uff50roducer")  # 全角 p
        rep["producer"] = "producer"
        code, raw = run(rep)
        self.assertEqual(code, 1)
        self.assertIn("verifier_not_independent", findings((code, raw)))

    def test_real_case_difference_still_rejected(self):
        rep = report([step()], verifier="Producer")
        rep["producer"] = "producer"
        code, raw = run(rep)
        self.assertEqual(code, 1)
        self.assertIn("verifier_not_independent", findings((code, raw)))

    def test_every_nfkc_whitespace_code_point_is_consistent(self):
        points = []
        for cp in range(0x110000):
            if 0xD800 <= cp <= 0xDFFF:
                continue
            expanded = unicodedata.normalize("NFKC", chr(cp))
            if any(ch.isspace() for ch in expanded):
                points.append(cp)
        blob = "".join(f"{cp:06X}\n" for cp in points).encode()
        self.assertEqual(len(points), 81)
        self.assertEqual(hashlib.sha256(blob).hexdigest(),
                         "a66f5b7bd4088ee8b483306104ad2c9639d2dd0f20c1179058fc981902174206")
        self.assertIn(0x3000, points)
        for cp in points:
            ch = chr(cp)
            expanded = unicodedata.normalize("NFKC", ch)
            pure = all(item.isspace() for item in expanded)
            self.assertEqual(d.normalize_name(ch + "admin"), d.normalize_name(expanded + "admin"), cp)
            self.assertEqual(d.normalize_name("ad" + ch + "min"), d.normalize_name("ad" + expanded + "min"), cp)
            self.assertEqual(d.normalize_name("admin" + ch), d.normalize_name("admin" + expanded), cp)
            if pure:
                self.assertEqual(d.normalize_name(ch + "admin"), "admin", cp)
                self.assertEqual(d.normalize_name("admin" + ch), "admin", cp)
                self.assertEqual(d.normalize_name("ad" + ch + "min"), "ad min", cp)
                self.assertNotEqual(d.normalize_name("ad" + ch + "min"), "admin", cp)

    def test_ideographic_space_collapses_and_does_not_join(self):
        self.assertEqual(d.normalize_name("ad\u3000min"), "ad min")
        self.assertNotEqual(d.normalize_name("ad\u3000min"), d.normalize_name("admin"))
        self.assertEqual(d.normalize_name("ad\u3000min"), d.normalize_name("ad min"))
        rep = report([step()], verifier="ad\u3000min")
        rep["producer"] = "admin"
        code, raw = run(rep)
        self.assertEqual(code, 1)
        self.assertIn("output_not_observed", findings((code, raw)))
        self.assertNotIn("verifier_not_independent", findings((code, raw)))
        rep["producer"] = "ad min"
        code, raw = run(rep)
        self.assertEqual(code, 1)
        self.assertIn("verifier_not_independent", [item["finding"] for item in json.loads(raw)["findings"]])
        # producer still rejects leading/trailing whitespace before normalization.
        rep = report([step()], verifier="验收方")
        rep["producer"] = " 生产方"
        code, raw = run(rep)
        self.assertEqual(code, 5)
        self.assertIn("invalid producer", json.loads(raw)["reason"])
        code, raw = run(report([step()], verifier="生产方\u200b"))
        self.assertEqual(code, 1)
        self.assertIn("verifier_not_independent", [item["finding"] for item in json.loads(raw)["findings"]])
        rep = report([step()], verifier="验收方")
        rep["producer"] = "a\u0000b"
        code, raw = run(rep)
        self.assertEqual((code, json.loads(raw)["result"]), (5, "INPUT_ERROR"))
        self.assertIn("control character", json.loads(raw)["reason"])

    def test_an_encoded_producer_spelling_is_not_independent(self):
        import base64
        blob = base64.b64encode("生产方".encode()).decode("ascii")
        code, raw = run(report([step()], verifier=blob))
        self.assertEqual(code, 1)
        self.assertIn("verifier_not_independent", findings((code, raw)))
        self.assertNotIn(blob, raw.decode())
        padded = base64.b64encode(b"producer").decode("ascii")
        short = padded.rstrip("=")
        rep = report([step()], verifier=short)
        rep["producer"] = "producer"
        code, raw = run(rep)
        self.assertEqual(code, 1)
        self.assertIn("verifier_not_independent", findings((code, raw)))
        self.assertNotIn(short, raw.decode())
        other = base64.b64encode("验收方".encode()).decode("ascii")
        code, raw = run(report([step()], verifier=other))
        self.assertNotIn("verifier_not_independent", findings((code, raw)))
        self.assertNotIn(other, raw.decode())

    def test_distinct_names_still_pass_after_normalization(self):
        rep = report([step()], verifier="验收方\u200b")
        rep["producer"] = "生产方"
        code, raw = run(rep)
        self.assertEqual(code, 1)
        self.assertIn("output_not_observed", findings((code, raw)))
        self.assertNotIn("verifier_not_independent", findings((code, raw)))

    def test_stale_head_sha(self):
        code, raw = run(report([step()]), expected=OTHER_HEAD)
        self.assertEqual(code, 1)
        self.assertIn("stale_head_sha", findings((code, raw)))

    def test_a_matching_sha_that_is_not_a_commit_is_not_the_head(self):
        code, raw = run(report([step()]))
        self.assertIn("head_not_in_repo", findings((code, raw)))
        real = subprocess.run(
            ["git", "-C", str(ROOT.parents[1]), "rev-parse", "--verify", "HEAD"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        excerpt = "# 单 Bot 阶段 2 先导审查进度（2026-11-02）"
        cited = step(
            path="docs/reviews/2026-11-02-worker-stage2-pilot.md",
            excerpt=excerpt,
        )
        code, raw = d.assess(
            encode(report([cited], head=real)),
            str(ROOT.parents[1]),
            {"s1": b"ok\n"},
            real,
            [],
        )
        self.assertNotIn("head_not_in_repo", findings((code, raw)))
        self.assertIn("output_not_observed", findings((code, raw)))
        self.assertEqual(json.loads(raw)["result"], "NOT_CLOSED")

    def test_expected_head_missing_or_malformed_is_input_error(self):
        self.assertEqual(run(report([step()]), expected=None)[0], 5)
        self.assertEqual(run(report([step()]), expected="zz")[0], 5)

    def test_history_deleted_loop(self):
        code, raw = run(report([step()], loops=("L2",)), previous=("L1", "L2"))
        self.assertEqual(code, 1)
        got = findings((code, raw))
        self.assertIn("history_deleted", got)

    def test_history_kept_when_loop_present(self):
        code, raw = run(report([step()], loops=("L1",)), previous=("L1",))
        self.assertEqual(code, 1)
        self.assertNotIn("history_deleted", findings((code, raw)))
        self.assertIn("output_not_observed", findings((code, raw)))

    def test_line_misquote(self):
        code, raw = run(report([step(excerpt="hello world")]))
        self.assertEqual(code, 1)
        self.assertIn("misquoted_line", findings((code, raw)))

    def test_line_out_of_range_and_missing_file(self):
        code, raw = run(report([step(line=99)]))
        self.assertIn("line_out_of_range", findings((code, raw)))
        code, raw = run(report([step(path="nope.txt")]))
        self.assertIn("missing_cited_file", findings((code, raw)))

    def test_failed_step_and_digest_mismatch_and_missing_output(self):
        code, raw = run(report([step(exit_code=1)]))
        self.assertIn("step_failed", findings((code, raw)))
        code, raw = run(report([step()]), outputs={"s1": b"tampered\n"})
        self.assertIn("output_digest_mismatch", findings((code, raw)))
        code, raw = run(report([step()]), outputs={})
        self.assertIn("missing_output", findings((code, raw)))

    def test_summary_closed_cannot_override_failed_evidence(self):
        code, raw = run(report([step(exit_code=2), step("s2")], status="closed"),
                        outputs={"s1": b"ok\n", "s2": b"ok\n"})
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(raw)["status_ignored"], "closed")

    def test_all_findings_listed_at_once(self):
        rep = report([step(), step("s2", exit_code=1)], loops=("L2",), head=OTHER_HEAD)
        code, raw = run(rep, previous=("L1",), outputs={"s1": b"ok\n"})
        got = findings((code, raw))
        for expected in ("stale_head_sha", "history_deleted", "step_failed",
                         "missing_output"):
            self.assertIn(expected, got)

    def test_input_errors_exit_5(self):
        base = report([step()])
        bad = report([step()])
        bad["schema_version"] = "loop-closure/v2"
        self.assertEqual(run(bad)[0], 5)
        bad = report([step()])
        bad["extra"] = 1
        self.assertEqual(run(bad)[0], 5)
        self.assertEqual(d.assess(b"", {}, {}, HEAD, [])[0], 5)
        dup = b'{"schema_version":"loop-closure/v1","schema_version":"loop-closure/v1"}'
        self.assertEqual(d.assess(dup, {}, {}, HEAD, [])[0], 5)
        self.assertEqual(run(base, files={"a.txt": "text"})[0], 5)
        self.assertEqual(run(base, previous=["L1", "L1"])[0], 5)

    def test_deterministic_bytes(self):
        first = run(report([step()]))
        second = run(report([step()]))
        self.assertEqual(first, second)
        code, raw = first
        self.assertTrue(raw.endswith(b"\n"))
        self.assertEqual(raw, (json.dumps(json.loads(raw), ensure_ascii=False, sort_keys=True,
                                          separators=(",", ":")) + "\n").encode())

    def test_read_only_no_filesystem_writes(self):
        before = sorted(p.name for p in ROOT.rglob("*"))
        run(report([step()]))
        self.assertEqual(sorted(p.name for p in ROOT.rglob("*")), before)

    def test_repeated_citations_read_each_path_once(self):
        calls = []
        original = d.read_cited

        def counted(root, relative):
            calls.append(relative)
            return original(root, relative)

        citations = tuple(("a.txt", 1, "hello") for _ in range(40))
        d.read_cited = counted
        try:
            code, raw = run(report([step(citations=citations)]))
        finally:
            d.read_cited = original
        self.assertEqual(code, 1)
        self.assertIn("output_not_observed", findings((code, raw)))
        self.assertEqual(calls, ["a.txt"])

    def test_too_many_steps_are_an_input_error(self):
        steps = [step(f"s{index}") for index in range(65)]
        outputs = {f"s{index}": b"ok\n" for index in range(65)}
        code, raw = run(report(steps), outputs=outputs)
        self.assertEqual(code, 5)
        self.assertIn("too many steps", json.loads(raw)["reason"])

    def test_too_many_citations_are_an_input_error(self):
        citations = tuple(("a.txt", 1, "hello") for _ in range(257))
        code, raw = run(report([step(citations=citations)]))
        self.assertEqual(code, 5)
        self.assertIn("too many citations", json.loads(raw)["reason"])

    def test_cited_files_over_the_scan_limit_are_an_input_error(self):
        blob = b"hello\n" + (b"x" * (1024 * 1024 - 6))
        files = {f"f{index}.txt": blob for index in range(65)}
        citations = tuple((f"f{index}.txt", 1, "hello") for index in range(65))
        code, raw = run(report([step(citations=citations)]), files=files)
        self.assertEqual(code, 5)
        self.assertIn("cited files exceed scan limit", json.loads(raw)["reason"])

    def test_caller_file_bytes_are_not_the_cited_file(self):
        code, raw = d.assess(
            encode(report([step()])), {"a.txt": b"hello\n"}, {"s1": b"ok\n"}, HEAD, [],
        )
        self.assertEqual(code, 5)
        self.assertEqual(json.loads(raw)["result"], "INPUT_ERROR")

    def test_symlink_citation_root_is_an_input_error(self):
        with tempfile.TemporaryDirectory() as directory:
            real = os.path.join(directory, "real")
            os.mkdir(real)
            Path(real, "a.txt").write_bytes(b"hello\n")
            link = os.path.join(directory, "link")
            os.symlink(real, link)
            payload = encode(report([step()]))
            outputs = {"s1": b"ok\n"}
            code, raw = d.assess(payload, real, outputs, HEAD, [])
            self.assertEqual(code, 1)
            self.assertNotIn("missing_cited_file", findings((code, raw)))
            code, raw = d.assess(payload, real + "/.", outputs, HEAD, [])
            self.assertEqual(code, 1)
            self.assertNotIn("missing_cited_file", findings((code, raw)))
            for value in (link, link + "/", link + "/.", link + "/./"):
                code, raw = d.assess(payload, value, outputs, HEAD, [])
                self.assertEqual(code, 5, value)
                parsed = json.loads(raw)
                self.assertEqual(parsed["result"], "INPUT_ERROR")
                self.assertEqual(parsed["reason"], "citation root is not a directory")
            parent = os.path.join(directory, "parent")
            os.mkdir(parent)
            child = os.path.join(parent, "child")
            os.mkdir(child)
            alias = os.path.join(real, "alias")
            os.symlink(child, alias)
            Path(parent, "a.txt").write_bytes(b"hello\n")
            code, raw = d.assess(payload, alias + "/..", outputs, HEAD, [])
            self.assertEqual(code, 1)
            self.assertNotIn("missing_cited_file", findings((code, raw)))
            self.assertNotIn("misquoted_line", findings((code, raw)))

    def test_version_fingerprint(self):
        proc = subprocess.run([sys.executable, str(ROOT / "detect.py"), "--version"],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        digest = hashlib.sha256((ROOT / "detect.py").read_bytes()).hexdigest()
        self.assertEqual(proc.stdout.strip(), f"v1 {digest}")

    def test_version_refuses_symlink_and_fifo(self):
        source = (ROOT / "detect.py").read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            real = root / "real.py"
            real.write_bytes(source)
            link = root / "detect.py"
            link.symlink_to(real)
            linked = subprocess.run(
                [sys.executable, str(link), "--version"],
                capture_output=True, text=True, timeout=3,
            )
            self.assertEqual(linked.returncode, 5)
            self.assertEqual(linked.stdout, "")
            self.assertIn("regular file", linked.stderr)
            self.assertNotIn("Traceback", linked.stderr)

            copied = root / "copy.py"
            copied.write_bytes(source)
            script = (
                "import importlib.util, os, sys\n"
                "from pathlib import Path\n"
                "path = Path(sys.argv[1])\n"
                "spec = importlib.util.spec_from_file_location('detect', path)\n"
                "mod = importlib.util.module_from_spec(spec)\n"
                "spec.loader.exec_module(mod)\n"
                "os.remove(path)\n"
                "os.mkfifo(path)\n"
                "raise SystemExit(mod.main(['--version']))\n"
            )
            fifo = subprocess.run(
                [sys.executable, "-c", script, str(copied)],
                capture_output=True, text=True, timeout=3,
            )
            self.assertEqual(fifo.returncode, 5)
            self.assertEqual(fifo.stdout, "")
            self.assertIn("regular file", fifo.stderr)
            self.assertNotIn("Traceback", fifo.stderr)


if __name__ == "__main__":
    unittest.main()
