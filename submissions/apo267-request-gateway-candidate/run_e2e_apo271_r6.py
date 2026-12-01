#!/usr/bin/env python3
"""APO-271 R6: offline synthetic verification of the REAL-CLI renewal entry
point (renewal_entry.py), driven ONLY through subprocess invocations.

Directive: user comment da818480-54e8-436e-9cd6-f2c282590966 (2026-12-01).
R5 (2a334d1) kept renewal binding at the harness layer; this harness verifies
the candidate CLI entry that closes that gap. No in-process object calls
substitute for client receipts: every case asserts on the JSON receipt the
real CLI subprocess prints, plus the loopback upstream's own request log.

Invariants (NOT relaxed):
  - shared TOTAL_CAP = 8 via the reviewed core's frozen budget;
  - replay of an already-sent body -> rejected_replay (reviewed ledger,
    per-kind cap 1), zero upstream, zero budget;
  - unregistered third body -> rejected_mismatch, zero upstream, zero budget;
  - unknown id -> rejected_unknown_id before anything;
  - trusted bindings are established by the HOST (harness process) into
    state.json + the reviewed ledger; the CLI has no bind path.

No private originals, production config, real credentials, models, or the
remote target machine. Everything is synthetic and local (127.0.0.1).

Run:   python3 run_e2e_apo271_r6.py
Exit 0 = all cases pass; any failure exits non-zero.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))

from fake_upstream import FakeUpstream
from per_sample_enforcer import PerSampleEnforcer, sha256_hex
from samples_synth import build_samples, verify_samples

BASELINE_COMMIT = "c17f15c360058c9bf342cf055c5c43edc1207297"
PREV_DELIVERY_COMMIT = "2a334d10921932b27bbc183ffe0db7d078c5d6a1"
DIRECTIVE_COMMENT_ID = "da818480-54e8-436e-9cd6-f2c282590966"
CLI = HERE / "renewal_entry.py"
SYNTH_API_KEY = "SYNTHETIC-KEY-001"
TOTAL_CAP = 8
CASES: list = []


def case(fn):
    CASES.append(fn)
    return fn


class Harness(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="apo271r6-e2e-"))
        self.samples_dir = self.tmp / "samples"
        self.manifest = build_samples(self.samples_dir)
        verify_samples(self.samples_dir, self.manifest)  # fixed inputs
        self.upstream = FakeUpstream(chunk_delay=0.05, chunk_count=3).start()
        self.targets = {
            "echo-instant": {"url": self.upstream.base_url + "/instant"},
        }
        self.targets_file = self.tmp / "targets.json"
        self.targets_file.write_text(
            json.dumps(self.targets, ensure_ascii=False), encoding="utf-8")
        self.state_dir = self.tmp / "cli-state"
        # Wall-clock window: monotonic() is per-process and NOT comparable
        # across the CLI subprocess boundary (found by the 3.9.6 rerun);
        # time.time() is shared by all processes on the machine.
        now = time.time()
        self._cli("init", "--state-dir", str(self.state_dir),
                  "--window-start", str(now),
                  "--window-end", str(now + 120.0),
                  "--shared-cap", str(TOTAL_CAP),
                  "--targets-file", str(self.targets_file))
        self.sample_bodies = {
            e["name"]: (self.samples_dir / e["name"]).read_bytes()
            for e in self.manifest["samples"]}

    def tearDown(self):
        self.upstream.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- helpers ---------------------------------------------------------

    def _cli(self, *argv: str) -> dict:
        """Run the candidate CLI as a REAL subprocess; return its JSON stdout."""
        proc = subprocess.run(
            [sys.executable, str(CLI)] + list(argv),
            capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0,
                         "CLI failed: rc=%s stderr=%s" % (proc.returncode,
                                                          proc.stderr))
        lines = [l for l in proc.stdout.splitlines() if l.strip()]
        self.assertEqual(len(lines), 1,
                         "CLI must print exactly one JSON line, got %r"
                         % (proc.stdout,))
        return json.loads(lines[0])

    def renewal_body_for(self, index: int) -> bytes:
        """Deterministic synthetic renewal body (fixed seed, cross-machine)."""
        seed = ("apo271-synth-sample-%d" % index).encode("ascii")
        line = "SYNTH-RENEWAL-%03d-%s" % (
            index, hashlib.sha256(seed + b"|renewal").hexdigest())
        return (line + "\n").encode("utf-8")

    def host_bind(self, sample_id: str, initial: bytes, renewal: bytes):
        """HOST-side trusted binding: writes state.json (no CLI path exists)
        and binds BOTH kinds in the reviewed ledger. Refused for an id that
        is already bound (bindings are immutable)."""
        state_path = self.state_dir / "state.json"
        if state_path.exists():
            state = json.loads(state_path.read_text(encoding="utf-8"))
        else:
            state = {"version": 1, "bindings": {}}
        self.assertNotIn(sample_id, state["bindings"],
                         "host binding is one-shot per id")
        state["bindings"][sample_id] = {
            "initial": sha256_hex(initial),
            "renewal": sha256_hex(renewal)}
        state_path.write_text(json.dumps(state, ensure_ascii=False,
                                         sort_keys=True), encoding="utf-8")
        enforcer = PerSampleEnforcer(str(self.state_dir / "ledger.sqlite3"),
                                     per_sample_cap=1)
        enforcer.bind(sample_id, sha256_hex(initial))
        enforcer.bind(sample_id + "#renewal", sha256_hex(renewal))

    def send(self, sample_id: str, body: bytes) -> dict:
        body_file = self.tmp / "body.bin"
        body_file.write_bytes(body)
        return self._cli("send", "--state-dir", str(self.state_dir),
                         "--sample-id", sample_id, "--target", "echo-instant",
                         "--body-file", str(body_file),
                         "--api-key", SYNTH_API_KEY)

    def receipts(self) -> dict:
        return self._cli("receipts", "--state-dir", str(self.state_dir))

    def upstream_calls(self) -> int:
        return len(self.upstream.requests_seen)

    def log_path(self) -> Path:
        return self.state_dir / "request-log.jsonl"

    # -- 1. real-CLI initial + registered renewal both flow ----------------

    @case
    def test_01_cli_initial_then_renewal_both_forward(self):
        name = self.manifest["samples"][0]["name"]
        initial = self.sample_bodies[name]
        renewal = self.renewal_body_for(1)
        self.assertNotEqual(sha256_hex(initial), sha256_hex(renewal))
        self.host_bind(name, initial, renewal)
        before = self.upstream_calls()
        r1 = self.send(name, initial)
        self.assertEqual((r1["status"], r1["result"]), (200, "ok"))
        self.assertEqual(r1["kind"], "initial")
        self.assertEqual(r1["body_sha256"], sha256_hex(initial))
        self.assertTrue(r1["forwarded"] and r1["upstream_called"])
        r2 = self.send(name, renewal)
        self.assertEqual((r2["status"], r2["result"]), (200, "ok"),
                         "host-registered trusted renewal must flow")
        self.assertEqual(r2["kind"], "renewal")
        self.assertEqual(r2["body_sha256"], sha256_hex(renewal))
        self.assertEqual(self.upstream_calls() - before, 2)
        self.assertEqual(r2["shared_remaining_after"], TOTAL_CAP - 2)
        # receipts: two unique request ids, appended log re-hashable
        rc = self.receipts()
        self.assertEqual(rc["count"], 2)
        self.assertEqual(rc["log_sha256"],
                         hashlib.sha256(self.log_path().read_bytes()).hexdigest())

    # -- 2. replay of either body refused (new CLI process each time) ------

    @case
    def test_02_replay_refused_zero_upstream_zero_budget(self):
        name = self.manifest["samples"][1]["name"]
        initial = self.sample_bodies[name]
        renewal = self.renewal_body_for(2)
        self.host_bind(name, initial, renewal)
        before = self.upstream_calls()
        self.assertEqual(self.send(name, initial)["result"], "ok")
        self.assertEqual(self.send(name, renewal)["result"], "ok")
        rep1 = self.send(name, initial)
        self.assertEqual((rep1["status"], rep1["result"]),
                         (429, "rejected_replay"))
        self.assertFalse(rep1["forwarded"] or rep1["upstream_called"])
        rep2 = self.send(name, renewal)
        self.assertEqual((rep2["status"], rep2["result"]),
                         (429, "rejected_replay"))
        self.assertEqual(self.upstream_calls() - before, 2,
                         "replays must not reach the upstream")
        self.assertEqual(rep2["shared_remaining_after"], TOTAL_CAP - 2,
                         "replays must not consume shared budget")

    # -- 3. unregistered third body refused as mismatch ---------------------

    @case
    def test_03_third_body_refused_as_mismatch(self):
        name = self.manifest["samples"][2]["name"]
        initial = self.sample_bodies[name]
        renewal = self.renewal_body_for(3)
        third = initial + b"\nSYNTH-THIRD-BODY\n"
        self.host_bind(name, initial, renewal)
        before = self.upstream_calls()
        out = self.send(name, third)
        self.assertEqual((out["status"], out["result"]),
                         (429, "rejected_mismatch"))
        self.assertEqual(out["kind"], "mismatch")
        self.assertFalse(out["forwarded"] or out["upstream_called"])
        self.assertEqual(self.upstream_calls(), before)
        self.assertEqual(out["shared_remaining_after"], TOTAL_CAP)

    # -- 4. unknown id refused before anything ------------------------------

    @case
    def test_04_unknown_id_refused(self):
        before = self.upstream_calls()
        out = self.send("never-bound-id", self.sample_bodies["sample-1.txt"])
        self.assertEqual((out["status"], out["result"]),
                         (429, "rejected_unknown_id"))
        self.assertFalse(out["forwarded"] or out["upstream_called"])
        self.assertEqual(self.upstream_calls(), before)
        self.assertEqual(out["shared_remaining_after"], TOTAL_CAP)

    # -- 5. shared TOTAL_CAP=8 preserved; 9th request refused by the core ---

    @case
    def test_05_shared_total_cap_eight_preserved(self):
        names = [e["name"] for e in self.manifest["samples"]]
        for i, name in enumerate(names, start=1):
            self.host_bind(name, self.sample_bodies[name],
                           self.renewal_body_for(i))
        before = self.upstream_calls()
        for name in names:
            out = self.send(name, self.sample_bodies[name])
            self.assertEqual(out["result"], "ok")
        self.assertEqual(self.upstream_calls() - before, 8)
        last = self.send(names[-1], self.sample_bodies[names[-1]])
        # 8 distinct initial sends consumed the whole shared budget; the
        # replay of the 8th is refused by the reviewed ledger first
        self.assertEqual((last["status"], last["result"]),
                         (429, "rejected_replay"))
        self.assertEqual(self.upstream_calls() - before, 8)
        # a legal renewal (host-registered) hits the SHARED gate instead
        out = self.send(names[0], self.renewal_body_for(1))
        self.assertEqual(out["result"], "rejected_over_quota",
                         "9th request refused by the reviewed core's shared gate")
        self.assertFalse(out["upstream_called"])
        self.assertEqual(out["shared_remaining_after"], 0)
        self.assertEqual(self.upstream_calls() - before, 8)

    # -- 6. per-item state survives process restarts (CLI is a new process
    #       per send; the ledger file is the carrier) ------------------------

    @case
    def test_06_state_survives_restart_replay_still_refused(self):
        name = self.manifest["samples"][3]["name"]
        initial = self.sample_bodies[name]
        renewal = self.renewal_body_for(4)
        self.host_bind(name, initial, renewal)
        self.assertEqual(self.send(name, initial)["result"], "ok")
        # simulate a restart: everything the CLI knows lives in the state dir
        rc1 = self.receipts()
        rep = self.send(name, initial)
        self.assertEqual((rep["status"], rep["result"]),
                         (429, "rejected_replay"))
        rc2 = self.receipts()
        self.assertEqual(rc2["count"], rc1["count"] + 1)
        self.assertNotEqual(rc2["log_sha256"], rc1["log_sha256"])

    # -- 7. renewal after full initial+renewal spend refuses; ledger intact --

    @case
    def test_07_renewal_replay_refused_ledger_not_reset(self):
        name = self.manifest["samples"][4]["name"]
        initial = self.sample_bodies[name]
        renewal = self.renewal_body_for(5)
        self.host_bind(name, initial, renewal)
        before = self.upstream_calls()
        self.assertEqual(self.send(name, initial)["result"], "ok")
        self.assertEqual(self.send(name, renewal)["result"], "ok")
        out = self.send(name, renewal)
        self.assertEqual((out["status"], out["result"]),
                         (429, "rejected_replay"))
        self.assertEqual(self.upstream_calls() - before, 2)
        enforcer = PerSampleEnforcer(str(self.state_dir / "ledger.sqlite3"))
        self.assertEqual(enforcer.usage(name)["used"], 1)
        self.assertEqual(enforcer.usage(name + "#renewal")["used"], 1)

    # -- 8. receipts log is re-hashable and request ids are unique ----------

    @case
    def test_08_receipt_log_rehashable_unique_request_ids(self):
        name = self.manifest["samples"][5]["name"]
        renewal = self.renewal_body_for(6)
        self.host_bind(name, self.sample_bodies[name], renewal)
        self.send(name, self.sample_bodies[name])
        self.send(name, renewal)
        self.send(name, self.sample_bodies[name])  # replay
        entries = [json.loads(l) for l in
                   self.log_path().read_text(encoding="utf-8").splitlines()
                   if l.strip()]
        self.assertEqual(len(entries), 3)
        ids = [e["request_id"] for e in entries]
        self.assertEqual(len(set(ids)), 3, "request ids must be unique")
        self.assertTrue(all(i.startswith("apo271r6-cli-") for i in ids))
        self.assertEqual([e["result"] for e in entries],
                         ["ok", "ok", "rejected_replay"])
        rc = self.receipts()
        self.assertEqual(rc["count"], 3)
        self.assertEqual(rc["log_sha256"],
                         hashlib.sha256(self.log_path().read_bytes()).hexdigest())


def main() -> int:
    suite = unittest.TestSuite()
    for fn in CASES:
        suite.addTest(Harness(fn.__name__))
    result = unittest.TextTestRunner(verbosity=2).run(suite)

    print("---- APO-271 R6 summary ----")
    print("baseline: %s  prev_delivery: %s" % (BASELINE_COMMIT, PREV_DELIVERY_COMMIT))
    print("directive: %s" % DIRECTIVE_COMMENT_ID)
    print("cases: %d  pass: %d  fail: %d  errors: %d"
          % (result.testsRun, result.testsRun - len(result.failures) - len(result.errors),
             len(result.failures), len(result.errors)))
    print("python: %s" % sys.version.split()[0])
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
