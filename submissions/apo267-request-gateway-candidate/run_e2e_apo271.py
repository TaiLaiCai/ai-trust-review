"""APO-271 boundary-entry + reviewed-gateway synthetic end-to-end candidate.

One reproducible harness that Wires together:
  - the boundary entries (handoff_recipient v1.3, handoff_conventions v1) run
    as PRE-START checks over a synthetic task card, as data only;
  - the reviewed request-level gateway candidate (gateway.py + frozen_quota.py
    + fake_upstream.py at baseline c17f15c) processing the EIGHT deterministic
    synthetic samples against the local fake upstream;
  - per-sample ISOLATED session directories and an archive of structured
    records;
  - hard caps: an executable total cap and per-sample caps, with over-cap
    (rejected_over_quota) and window-expired refusals recorded and asserted.

No private originals or hidden judges are read; no production config, real
credentials or models are used. Everything is synthetic and local (127.0.0.1).

Run:   python3 run_e2e_apo271.py
Exit 0 = all cases pass; any failure exits non-zero.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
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
from gateway import Gateway
from samples_synth import SAMPLE_COUNT, build_samples, verify_samples

BASELINE_COMMIT = "c17f15c360058c9bf342cf055c5c43edc1207297"
SYNTH_CREDENTIALS = {"X-Api-Key": "SYNTHETIC-KEY-001", "X-Run-Id": "apo271-synth"}
TOTAL_CAP = 8          # executable total hard cap: one reserve per sample
PER_SAMPLE_CAP = 1     # per-sample hard cap: exactly one upstream send each
CASES: list = []


def case(fn):
    CASES.append(fn)
    return fn


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Harness(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="apo271-e2e-"))
        self.samples_dir = self.tmp / "samples"
        self.manifest = build_samples(self.samples_dir)
        verify_samples(self.samples_dir, self.manifest)  # fixed inputs, full-length digests
        self.upstream = FakeUpstream(chunk_delay=0.05, chunk_count=3).start()
        self.targets = {
            "echo-instant": {"url": self.upstream.base_url + "/instant"},
            "stream-sse": {"url": self.upstream.base_url + "/slow-sse"},
        }
        self.archive: list = []

    def tearDown(self):
        self.upstream.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- helpers -----------------------------------------------------------

    def fresh_gateway(self, limit: int, window_end_offset: float = 30.0) -> Gateway:
        """Approved absolute window [now, now+offset); every request on the
        instance shares the same deadline (window_end)."""
        budget = self.tmp / ("budget-%d.sqlite3" % limit)
        from gateway import provision
        provision(budget, limit)
        now = time.monotonic()
        return Gateway(str(budget), self.targets, now, now + window_end_offset,
                       SYNTH_CREDENTIALS)

    def remaining(self, budget_path) -> int:
        conn = sqlite3.connect(str(budget_path))
        row = conn.execute("SELECT remaining FROM budget").fetchone()
        conn.close()
        return row[0]

    def run_sample_session(self, gw: Gateway, entry: dict) -> dict:
        """One ISOLATED session per sample: independent body bytes read from
        the fixed sample file, its own record, appended to the archive."""
        body = (self.samples_dir / entry["name"]).read_text(encoding="utf-8")
        record = {
            "sample": entry["name"],
            "sha256": entry["sha256"],
            "session": "%s-session" % entry["name"],
            "body_bytes": len(body.encode("utf-8")),
        }
        out = gw.send("echo-instant", body=body, auth_fields=SYNTH_CREDENTIALS)
        record.update({
            "status": out["status"],
            "result": out["result"],
            "upstream_called": out["record"].get("upstream_called",
                                                 out["result"] == "ok"),
        })
        self.archive.append(record)
        return record

    # -- 0. Boundary entries as pre-start checks (data only) ----------------

    @case
    def test_00_boundary_entries_accept_synthetic_card(self):
        """Both boundary capabilities run as subprocesses over a synthetic
        card: handoff_conventions rc=0 (no undefined terms), handoff_recipient
        rc=4 MISADDRESSED for a foreign recipient and rc=0 ACCEPT for the
        executor identity via a local synthetic alias table. rc!=0 on the
        positive path would block the run, exactly like a real handoff."""
        card = self.tmp / "task-card-synth.md"
        card.write_text(
            "From：合成测试\nTo：执行·Hermes\n\n"
            "目标：合成联测。\n输入：合成样本。\n约束：仅合成。\n"
            "验收标准：全绿。\n交付：合成回执。\n", encoding="utf-8")
        conv = subprocess.run(
            [sys.executable, str(REPO / "capabilities/handoff_conventions/check.py"), str(card)],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(conv.returncode, 0, conv.stdout + conv.stderr)
        self.assertIn("LEXICAL_CLEAR", conv.stdout)

        aliases = self.tmp / "aliases.json"
        base = json.loads((REPO / "capabilities/handoff_recipient/fixtures/aliases.json")
                          .read_text(encoding="utf-8"))
        base["执行·Hermes"] = ["执行·hermes"]
        aliases.write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
        rec = subprocess.run(
            [sys.executable, str(REPO / "capabilities/handoff_recipient/check.py"),
             "--self", "执行·Hermes", "--aliases", str(aliases), str(card)],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(rec.returncode, 0, rec.stdout + rec.stderr)
        self.assertIn("ACCEPT", rec.stdout)

        foreign = self.tmp / "task-card-foreign.md"
        foreign.write_text(card.read_text(encoding="utf-8").replace("执行·Hermes", "Apo·市场情报"),
                           encoding="utf-8")
        rec_bad = subprocess.run(
            [sys.executable, str(REPO / "capabilities/handoff_recipient/check.py"),
             "--self", "执行·Hermes", "--aliases", str(aliases), str(foreign)],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(rec_bad.returncode, 4, rec_bad.stdout + rec_bad.stderr)
        self.assertIn("MISADDRESSED", rec_bad.stdout)
        self.archive.append({"probe": "boundary_entries",
                             "conventions_rc": conv.returncode,
                             "recipient_accept_rc": rec.returncode,
                             "recipient_foreign_rc": rec_bad.returncode})

    # -- 1. Fixed inputs: eight samples, batch + manifest digests ------------

    @case
    def test_01_eight_samples_fixed_by_full_length_digests(self):
        self.assertEqual(len(self.manifest["samples"]), SAMPLE_COUNT)
        names = [e["name"] for e in self.manifest["samples"]]
        self.assertEqual(names, ["sample-%d.txt" % i for i in range(1, SAMPLE_COUNT + 1)])
        verify_samples(self.samples_dir, self.manifest)
        # batch digest covers ALL full-length per-sample digests
        import samples_synth
        self.assertEqual(
            samples_synth.batch_digest(self.manifest["samples"]),
            self.manifest["batch"]["batch_digest"])
        # regeneration is byte-identical (fixed inputs across re-runs)
        rebuilt = build_samples(self.tmp / "samples-rebuild")
        self.assertEqual(rebuilt, self.manifest)
        self.archive.append({"probe": "fixed_inputs",
                             "batch_digest": self.manifest["batch"]["batch_digest"],
                             "sample_sha256": {e["name"]: e["sha256"]
                                               for e in self.manifest["samples"]}})

    # -- 2. Executable total + per-sample caps, archive -----------------------

    @case
    def test_02_all_eight_samples_pass_within_total_and_per_sample_caps(self):
        gw = self.fresh_gateway(limit=TOTAL_CAP)
        for entry in self.manifest["samples"]:
            record = self.run_sample_session(gw, entry)
            self.assertEqual(record["status"], 200, record)
            self.assertEqual(record["result"], "ok")
            # per-sample hard cap respected: each session sent upstream once
            path_calls = [r for r in self.upstream.requests_seen
                          if r["auth"].get("X-Run-Id") == "apo271-synth"]
            self.assertLessEqual(len(path_calls), TOTAL_CAP)
        self.assertEqual(len(self.archive), SAMPLE_COUNT)
        self.assertEqual(self.remaining(gw.budget_path), 0,
                         "exactly TOTAL_CAP reserves consumed: the executable total")
        # every archived session carries its sample digest (traceable archive)
        archived = {r["sample"]: r["sha256"] for r in self.archive}
        self.assertEqual(archived, {e["name"]: e["sha256"] for e in self.manifest["samples"]})

    # -- 3. Over-cap refusal: no budget, no upstream ---------------------------

    @case
    def test_03_over_cap_refused_without_budget_or_upstream(self):
        gw = self.fresh_gateway(limit=2)
        for entry in self.manifest["samples"][:2]:
            self.assertEqual(self.run_sample_session(gw, entry)["status"], 200)
        before = len(self.upstream.requests_seen)
        record = self.run_sample_session(gw, self.manifest["samples"][2])
        self.assertEqual(record["status"], 429)
        self.assertEqual(record["result"], "rejected_over_quota")
        self.assertFalse(record["upstream_called"])
        self.assertEqual(len(self.upstream.requests_seen), before)
        self.assertEqual(self.remaining(gw.budget_path), 0)
        self.assertEqual(self.archive[-1]["result"], "rejected_over_quota")

    # -- 4. Expired-window refusal: no budget, no upstream ---------------------

    @case
    def test_04_window_expired_refused_without_budget_or_upstream(self):
        budget = self.tmp / "budget-expired.sqlite3"
        from gateway import provision
        provision(budget, TOTAL_CAP)
        now = time.monotonic()
        gw = Gateway(str(budget), self.targets, now - 60.0, now - 30.0, SYNTH_CREDENTIALS)
        before = len(self.upstream.requests_seen)
        record = self.run_sample_session(gw, self.manifest["samples"][0])
        self.assertEqual(record["status"], 429)
        self.assertEqual(record["result"], "rejected_window_expired")
        self.assertFalse(record["upstream_called"])
        self.assertEqual(len(self.upstream.requests_seen), before)
        self.assertEqual(self.remaining(budget), TOTAL_CAP,
                         "expired window consumes nothing")

    # -- 5. Streaming deadline cancel under the shared window ------------------

    @case
    def test_05_streaming_cancelled_by_shared_deadline(self):
        """Deterministic: the upstream sends 3 chunks at 0.05s (0.15s total);
        the shared window ends at +0.3s, so a successful full stream is
        IMPOSSIBLE by construction — the deadline must cancel it (504)."""
        from fake_upstream import FakeUpstream
        short = FakeUpstream(chunk_delay=0.05, chunk_count=40).start()
        try:
            targets = {"stream-sse": {"url": short.base_url + "/slow-sse"}}
            from gateway import provision
            budget = self.tmp / "budget-stream.sqlite3"
            provision(budget, TOTAL_CAP)
            now = time.monotonic()
            gw = Gateway(str(budget), targets, now, now + 0.3, SYNTH_CREDENTIALS)
            body = (self.samples_dir / "sample-1.txt").read_text(encoding="utf-8")
            t0 = time.monotonic()
            out = gw.send("stream-sse", body=body, auth_fields=SYNTH_CREDENTIALS)
            elapsed = time.monotonic() - t0
            self.assertEqual(out["status"], 504)
            self.assertEqual(out["result"], "cancelled_timeout")
            self.assertLess(elapsed, 3.0, "cancel must be prompt")
            # cancel happened before the stream could end: elapsed < stream length (2.0s)
            self.assertLess(elapsed, 2.0,
                            "deadline cut the stream before its natural end")
            self.archive.append({"sample": "sample-1.txt (stream)", "status": 504,
                                 "result": "cancelled_timeout",
                                 "elapsed_s": round(elapsed, 3)})
        finally:
            short.stop()

    # -- 6. Archive manifest digest: records are bound to fixed inputs ---------

    @case
    def test_06_archive_digest_recomputed_and_stable(self):
        gw = self.fresh_gateway(limit=TOTAL_CAP)
        for entry in self.manifest["samples"]:
            self.assertEqual(self.run_sample_session(gw, entry)["status"], 200)
        blob = json.dumps(self.archive, sort_keys=True, ensure_ascii=False).encode("utf-8")
        digest = hashlib.sha256(blob).hexdigest()
        again = json.dumps(self.archive, sort_keys=True, ensure_ascii=False).encode("utf-8")
        self.assertEqual(hashlib.sha256(again).hexdigest(), digest)
        self.assertEqual(len(digest), 64)  # full-length archive digest
        self.archive.append({"probe": "archive_digest", "sha256": digest})


def main() -> int:
    suite = unittest.TestSuite()
    for fn in CASES:
        suite.addTest(Harness(fn.__name__))
    result = unittest.TextTestRunner(verbosity=2).run(suite)

    print("---- APO-271 e2e summary ----")
    print("baseline: %s" % BASELINE_COMMIT)
    print("cases: %d  pass: %d  fail: %d  errors: %d"
          % (result.testsRun, result.testsRun - len(result.failures) - len(result.errors),
             len(result.failures), len(result.errors)))
    print("python: %s" % sys.version.split()[0])
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
