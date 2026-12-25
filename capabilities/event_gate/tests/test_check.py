import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECK = os.path.join(BASE, "check.py")
EXAMPLE = os.path.join(BASE, "example", "ledger.jsonl")


def run(*argv):
    p = subprocess.run([sys.executable, CHECK, *argv],
                       capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def ev(i, eid="t%d" % 0, evidence="e" * 64, version="event-gate/v1"):
    return {"id": eid, "kind": "task", "version": version,
            "task_index": i, "evidence_sha256": evidence}


def write_ledger(path, records):
    prev = "0" * 64
    lines = []
    for r in records:
        r = dict(r)
        r["prev_sha256"] = prev
        line = canon(r) + "\n"
        lines.append(line)
        prev = hashlib.sha256(line.encode()).hexdigest()
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(lines)


class TestExampleAndVersion(unittest.TestCase):
    def test_version(self):
        rc, out, _ = run("--version")
        self.assertEqual(rc, 0)
        readme = hashlib.sha256(open(os.path.join(BASE, "README.md"), "rb").read()).hexdigest()
        self.assertIn(readme, out)

    def test_version_refuses_symlink_and_fifo_readme(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = os.path.join(tmp, "event_gate")
            os.makedirs(cap)
            for name in ("check.py", "README.md"):
                with open(os.path.join(BASE, name), "rb") as src, open(os.path.join(cap, name), "wb") as dst:
                    dst.write(src.read())
            check = os.path.join(cap, "check.py")
            readme = os.path.join(cap, "README.md")
            with open(readme, "rb") as handle:
                original = handle.read()
            outside = os.path.join(tmp, "outside-README.md")
            with open(outside, "wb") as handle:
                handle.write(original)
            os.remove(readme)
            os.symlink(outside, readme)
            proc = subprocess.run(
                [sys.executable, check, "--version"],
                capture_output=True, text=True, timeout=3,
            )
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("symbolic link", proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)
            with open(outside, "rb") as handle:
                self.assertEqual(handle.read(), original)
            os.remove(readme)
            os.mkfifo(readme)
            holder = os.open(readme, os.O_RDWR | os.O_NONBLOCK)
            try:
                proc = subprocess.run(
                    [sys.executable, check, "--version"],
                    capture_output=True, text=True, timeout=3,
                )
            finally:
                os.close(holder)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("regular file", proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)

    def test_example_gate_pass(self):
        rc, out, _ = run("gate", EXAMPLE)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["verdict"], "PASS")

    def test_example_replay_noop(self):
        with tempfile.TemporaryDirectory() as d:
            led = os.path.join(d, "l.jsonl")
            with open(led, "wb") as f:
                f.write(open(EXAMPLE, "rb").read())
            rc, out, _ = run("apply", led,
                             json.dumps(ev(2, "task-c", "c" * 64)))
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(out)["action"], "replay-noop")
            self.assertEqual(open(led, "rb").read(), open(EXAMPLE, "rb").read())


class TestApply(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.led = os.path.join(self.d.name, "l.jsonl")
        write_ledger(self.led, [ev(0, "task-a", "a" * 64),
                                ev(1, "task-b", "b" * 64)])

    def tearDown(self):
        self.d.cleanup()

    def bytes(self):
        return open(self.led, "rb").read()

    def test_append(self):
        rc, out, _ = run("apply", self.led, json.dumps(ev(2, "task-c")))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["action"], "appended")
        self.assertEqual(len(self.bytes().splitlines()), 3)
        rc, _, _ = run("gate", self.led)
        self.assertEqual(rc, 0)

    def test_conflict_frozen(self):
        before = self.bytes()
        rc, out, _ = run("apply", self.led, json.dumps(ev(1, "task-b", "f" * 64)))
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(out)["action"], "conflict-frozen")
        self.assertEqual(self.bytes(), before)

    def test_version_drift_rejected(self):
        before = self.bytes()
        rc, out, _ = run("apply", self.led, json.dumps(ev(2, "task-c", version="event-gate/v0")))
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(out)["action"], "version-drift-invalid")
        self.assertEqual(self.bytes(), before)

    def test_index_gap_rejected(self):
        before = self.bytes()
        rc, out, _ = run("apply", self.led, json.dumps(ev(5, "task-x")))
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(out)["action"], "index-gap-rejected")
        self.assertEqual(self.bytes(), before)

    def test_event_with_prev_rejected(self):
        e = ev(2, "task-c")
        e["prev_sha256"] = "0" * 64
        rc, _, err = run("apply", self.led, json.dumps(e))
        self.assertEqual(rc, 2)
        self.assertIn("prev_sha256", err)

    def test_append_to_broken_ledger_rejected(self):
        data = self.bytes().splitlines(keepends=True)
        data[0] = data[0].replace(b'"task-a"', b'"tampered"')
        with open(self.led, "wb") as f:
            f.writelines(data)
        before = open(self.led, "rb").read()
        rc, out, _ = run("apply", self.led, json.dumps(ev(2, "task-c")))
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(out)["action"], "rejected")
        self.assertEqual(open(self.led, "rb").read(), before)


class TestGate(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.led = os.path.join(self.d.name, "l.jsonl")

    def tearDown(self):
        self.d.cleanup()

    def test_pass_three_consecutive(self):
        write_ledger(self.led, [ev(0, "a"), ev(1, "b"), ev(2, "c")])
        rc, out, _ = run("gate", self.led)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["task_indexes"], [0, 1, 2])

    def test_too_short(self):
        write_ledger(self.led, [ev(0, "a"), ev(1, "b")])
        rc, out, _ = run("gate", self.led)
        self.assertEqual(rc, 1)
        self.assertIn("chain-too-short", out)

    def test_missing_evidence_breaks_chain(self):
        e = ev(2, "c")
        del e["evidence_sha256"]
        write_ledger(self.led, [ev(0, "a"), ev(1, "b"), e])
        rc, out, _ = run("gate", self.led)
        self.assertEqual(rc, 1)
        self.assertIn("missing-evidence", out)

    def test_version_drift_in_ledger(self):
        write_ledger(self.led, [ev(0, "a"), ev(1, "b"),
                                ev(2, "c", version="event-gate/v2")])
        rc, out, _ = run("gate", self.led)
        self.assertEqual(rc, 1)
        self.assertIn("version-drift", out)

    def test_tampered_line_breaks_chain(self):
        write_ledger(self.led, [ev(0, "a"), ev(1, "b"), ev(2, "c")])
        data = open(self.led, "rb").read().splitlines(keepends=True)
        data[1] = data[1].replace(b"e" * 64, b"f" * 64)
        open(self.led, "wb").write(b"".join(data))
        rc, out, _ = run("gate", self.led)
        self.assertEqual(rc, 1)

    def test_index_gap_fails(self):
        write_ledger(self.led, [ev(0, "a"), ev(1, "b")])
        with open(self.led, "a", encoding="utf-8") as f:
            prev = hashlib.sha256(
                open(self.led, "rb").read().splitlines()[-1] + b"\n").hexdigest()
            f.write(canon(dict(ev(3, "c"), prev_sha256=prev)) + "\n")
        rc, out, _ = run("gate", self.led)
        self.assertEqual(rc, 1)
        self.assertIn("index-gap", out)

    def test_contract_error_exit_2(self):
        open(self.led, "w").write("not json\n")
        rc, _, err = run("gate", self.led)
        self.assertEqual(rc, 2)


class TestNullEvidenceAndDuplicateId(unittest.TestCase):
    """裁决 6744643997：null 证据必须 exit 2 零写入；末三条含 null 不得 PASS；重复 id 拒绝。"""

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.led = os.path.join(self.d.name, "l.jsonl")
        write_ledger(self.led, [ev(0, "a", "a" * 64), ev(1, "b", "b" * 64)])

    def tearDown(self):
        self.d.cleanup()

    def bytes(self):
        return open(self.led, "rb").read()

    def test_apply_null_evidence_exit_2_no_write(self):
        before = self.bytes()
        rc, _, err = run("apply", self.led,
                         '{"id":"c","kind":"task","version":"event-gate/v1",'
                         '"task_index":2,"evidence_sha256":null}')
        self.assertEqual(rc, 2)
        self.assertIn("evidence_sha256", err)
        self.assertEqual(self.bytes(), before)

    def test_gate_rejects_null_evidence_in_tail(self):
        e = ev(2, "c")
        e["evidence_sha256"] = None
        write_ledger(self.led, [ev(0, "a"), ev(1, "b"), e])
        rc, _, err = run("gate", self.led)
        self.assertEqual(rc, 2)
        self.assertIn("evidence_sha256", err)

    def test_gate_fails_on_duplicate_id(self):
        d = hashlib.sha256
        prev = "0" * 64
        lines = []
        for r in (ev(0, "dup", "a" * 64), ev(1, "dup", "b" * 64), ev(2, "c", "c" * 64)):
            r = dict(r)
            r["prev_sha256"] = prev
            line = canon(r) + "\n"
            lines.append(line)
            prev = d(line.encode()).hexdigest()
        open(self.led, "w").writelines(lines)
        rc, out, _ = run("gate", self.led)
        self.assertEqual(rc, 1)
        self.assertIn("duplicate-id", out)

    def test_apply_conflict_frozen_still_reachable_with_duplicate_id(self):
        before = self.bytes()
        rc, out, _ = run("apply", self.led, json.dumps(ev(1, "b", "f" * 64)))
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(out)["action"], "conflict-frozen")
        self.assertEqual(self.bytes(), before)


class TestLedgerPath(unittest.TestCase):
    def test_symlink_ledger_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "ledger.jsonl")
            with open(EXAMPLE, "rb") as src, open(target, "wb") as dst:
                dst.write(src.read())
            with open(target, "rb") as handle:
                before = handle.read()
            link = os.path.join(tmp, "ledger-link.jsonl")
            os.symlink(target, link)
            rc, _, err = run("gate", link)
            self.assertEqual(rc, 2, err)
            self.assertIn("symbolic link", err)
            rc, _, err = run("apply", link, json.dumps(ev(3, "task-d", "d" * 64)))
            self.assertEqual(rc, 2, err)
            self.assertIn("symbolic link", err)
            with open(target, "rb") as handle:
                self.assertEqual(handle.read(), before)
            parent = os.path.join(tmp, "parent-real")
            os.makedirs(parent)
            nested = os.path.join(parent, "ledger.jsonl")
            with open(EXAMPLE, "rb") as src, open(nested, "wb") as dst:
                dst.write(src.read())
            alias = os.path.join(tmp, "parent-link")
            os.symlink(parent, alias)
            rc, out, err = run("gate", os.path.join(alias, "ledger.jsonl"))
            self.assertEqual(rc, 0, out + err)

    def test_fifo_and_deep_ledger_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            fifo = os.path.join(tmp, "ledger.fifo")
            os.mkfifo(fifo)
            rc, _, err = run("gate", fifo)
            self.assertEqual(rc, 2, err)
            self.assertNotIn("Traceback", err)
            deep = os.path.join(tmp, "deep.jsonl")
            with open(deep, "w", encoding="utf-8") as handle:
                handle.write("[" * 65 + "]" * 65 + "\n")
            rc, _, err = run("gate", deep)
            self.assertEqual(rc, 2, err)
            self.assertIn("nested too deeply", err)
            self.assertNotIn("Traceback", err)


if __name__ == "__main__":
    unittest.main()
