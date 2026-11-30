"""Synthetic end-to-end harness for the request-level gateway candidate.

Covers: over-quota refusal, connection cancellation (absolute deadline),
approved fixed targets, auth fields, encoding, and streaming replies.
Uses only synthetic credentials and the local fake upstream.
Run:  python3 run_synth_e2e.py
Exit 0 = all cases pass. Any failure exits non-zero.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake_upstream import FakeUpstream
from gateway import Gateway, provision, reserve
from frozen_quota import provision as fq_provision, reserve as fq_reserve  # baseline parity

SYNTH_CREDENTIALS = {"X-Api-Key": "SYNTHETIC-KEY-001", "X-Run-Id": "apo267-synth"}
CASES: list = []


def case(fn):
    CASES.append(fn)
    return fn


class Harness(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="apo267-"))
        self.upstream = FakeUpstream(chunk_delay=0.35, chunk_count=40).start()
        self.targets = {
            "echo-instant": {"url": self.upstream.base_url + "/instant"},
            "stream-sse": {"url": self.upstream.base_url + "/slow-sse"},
        }

    def tearDown(self):
        self.upstream.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fresh_gateway(self, limit: int, deadline: float = 5.0) -> Gateway:
        budget = self.tmp / ("budget-%d.sqlite3" % limit)
        provision(budget, limit)
        return Gateway(str(budget), self.targets, deadline, SYNTH_CREDENTIALS)

    # 1. Over-quota refusal ----------------------------------------------

    @case
    def test_01_over_quota_refused_without_upstream(self):
        gw = self.fresh_gateway(limit=2)
        for _ in range(2):
            out = gw.send("echo-instant", body="{}", auth_fields=SYNTH_CREDENTIALS)
            self.assertEqual(out["status"], 200)
        before = len(self.upstream.requests_seen)
        out = gw.send("echo-instant", body="{}", auth_fields=SYNTH_CREDENTIALS)
        self.assertEqual(out["status"], 429)
        self.assertEqual(out["result"], "rejected_over_quota")
        self.assertEqual(len(self.upstream.requests_seen), before, "no upstream call on over quota")

    # 2. Absolute deadline / connection cancel ----------------------------

    @case
    def test_02_deadline_cancels_streaming_connection(self):
        gw = self.fresh_gateway(limit=10, deadline=1.2)  # stream lasts ~14s; deadline 1.2s
        t0 = time.monotonic()
        out = gw.send("stream-sse", body='{"q":1}', auth_fields=SYNTH_CREDENTIALS)
        elapsed = time.monotonic() - t0
        self.assertEqual(out["status"], 504)
        self.assertEqual(out["result"], "cancelled_timeout")
        self.assertLess(elapsed, 3.0, "cancel must be prompt, not stream-length")
        seen = [r for r in self.upstream.requests_seen if r["path"] == "/slow-sse"]
        self.assertEqual(len(seen), 1, "exactly one upstream attempt")

    # 3. Approved fixed targets -------------------------------------------

    @case
    def test_03_unapproved_target_refused_without_budget(self):
        gw = self.fresh_gateway(limit=5)
        uri = str(gw.budget_path)
        with self.assertRaises(PermissionError):
            gw.send("http://127.0.0.1:9/evil", body="{}", auth_fields=SYNTH_CREDENTIALS)
        with self.assertRaises(PermissionError):
            gw.send("echo-instant-extra", body="{}", auth_fields=SYNTH_CREDENTIALS)
        # budget untouched
        conn = sqlite3.connect(uri)
        remaining = conn.execute("SELECT remaining FROM budget").fetchone()[0]
        conn.close()
        self.assertEqual(remaining, 5)

    # 4. Auth fields --------------------------------------------------------

    @case
    def test_04_missing_or_wrong_auth_refused_without_budget_or_upstream(self):
        gw = self.fresh_gateway(limit=5)
        before = len(self.upstream.requests_seen)
        with self.assertRaises(PermissionError):
            gw.send("echo-instant", body="{}", auth_fields={"X-Api-Key": "SYNTHETIC-KEY-001"})
        with self.assertRaises(PermissionError):
            gw.send("echo-instant", body="{}", auth_fields={"X-Api-Key": "WRONG", "X-Run-Id": "apo267-synth"})
        self.assertEqual(len(self.upstream.requests_seen), before, "no upstream on bad auth")
        conn = sqlite3.connect(str(gw.budget_path))
        remaining = conn.execute("SELECT remaining FROM budget").fetchone()[0]
        conn.close()
        self.assertEqual(remaining, 5, "no budget consumed on bad auth")

    # 5. Encoding ------------------------------------------------------------

    @case
    def test_05_utf8_roundtrip_and_charset_header(self):
        gw = self.fresh_gateway(limit=5)
        out = gw.send("echo-instant", body='{"name":"蓝珀咖啡","ok":true}', auth_fields=SYNTH_CREDENTIALS)
        self.assertEqual(out["status"], 200)
        sent = self.upstream.requests_seen[-1]
        headers = {k.lower(): v for k, v in sent["auth"].items()}
        self.assertEqual(headers["content-type"], "application/json; charset=utf-8")
        body_bytes = '{"name":"蓝珀咖啡","ok":true}'.encode("utf-8")
        self.assertEqual(int(headers["content-length"]), len(body_bytes))
        with self.assertRaises(ValueError):
            gw.send("echo-instant", body="x", encoding="latin-1", auth_fields=SYNTH_CREDENTIALS)

    # 6. Streaming reply accounting ------------------------------------------

    @case
    def test_06_streaming_chunks_counted_against_one_reserve(self):
        gw = self.fresh_gateway(limit=3, deadline=4.0)
        out = gw.send("stream-sse", body="{}", auth_fields=SYNTH_CREDENTIALS)
        # stream (40 chunks × 0.35s ≈ 14s) exceeds the 4s deadline; expect 504
        self.assertEqual(out["status"], 504)
        # with a generous deadline the full stream should count as ONE reserve
        gw2 = self.fresh_gateway(limit=1, deadline=30.0)
        out2 = gw2.send("stream-sse", body="{}", auth_fields=SYNTH_CREDENTIALS)
        self.assertEqual(out2["status"], 200)
        self.assertGreater(len(out2["chunks"]), 0)
        conn = sqlite3.connect(str(gw2.budget_path))
        remaining = conn.execute("SELECT remaining FROM budget").fetchone()[0]
        conn.close()
        self.assertEqual(remaining, 0, "one reserve for one full streamed request")

    # Baseline parity ----------------------------------------------------------

    @case
    def test_07_baseline_frozen_quota_parity(self):
        p = self.tmp / "baseline.sqlite3"
        fq_provision(p, 1)
        self.assertTrue(fq_reserve(p))
        self.assertFalse(fq_reserve(p))
        with self.assertRaises(ValueError):
            fq_provision(self.tmp / "bad.sqlite3", "3")


def main() -> int:
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for fn in CASES:
        suite.addTest(Harness(fn.__name__))
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
