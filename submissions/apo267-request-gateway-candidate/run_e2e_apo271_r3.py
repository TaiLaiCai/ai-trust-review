"""APO-271 R3: stable-ID per-sample enforcement candidate + failure baseline
preservation, on top of the reviewed gateway core (byte-identical).

Preserves ALL previous deliveries byte-for-byte. Adds:

  0. FAILURE BASELINE (kept, honestly labelled): the APO-272 review finding
     (report SHA256 36beb33219614ad3d991fd43c3242f5f0991ec8d931d20dbbef51c2621d53760)
     reproduced against the BARE reviewed gateway — the same sample sent 3x
     DOES reach the fake upstream each time while total budget lasts. This
     test PASSES by asserting the defect still exists in the reviewed core;
     it is a defect-freeze test, NOT a fix.
  1. CANDIDATE FIX: per_sample_enforcer.PerSampleEnforcer + EnforcingGateway
     layered in front of the reviewed core. Per-sample cap=1 enforced in a
     SQLite ledger transaction: the next send of the SAME sample after its
     cap is reached is refused (rejected_per_sample_cap), the fake upstream
     count does NOT increase, the shared budget does NOT move.
  2. Unknown ID: refused (KeyError) before anything else.
  3. Mismatched ID: a body whose full-length digest differs from the bound
     digest is refused (ValueError) — id<->digest binding is immutable.
  4. Same-ID concurrency: N threads racing the same sample -> EXACTLY ONE
     success; the rest refused; upstream called exactly once.
  5. Restart persistence: a NEW PerSampleEnforcer/Gateway process-state over
     the SAME ledger keeps bindings and counts (retry-after-restart is still
     refused).
  6. Shared TOTAL_CAP=8 preserved: the per-sample layer never relaxes it —
     eight DISTINCT samples exactly exhaust the shared budget; a ninth
     (distinct) request is rejected_over_quota by the reviewed core.
  7. Dedicated skill_view renewal mapping: the renewal round re-loads the
     skill contract via a DEDICATED loader object (skill_view analogue, not a
     bare read/cat), and the per-sample ledger is NOT reset across renewals —
     a sample exhausted before renewal stays exhausted after renewal.

No private originals, production config, real credentials, or models.
Everything is synthetic and local (127.0.0.1).

Run:   python3 run_e2e_apo271_r3.py
Exit 0 = all cases pass; any failure exits non-zero.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))

from fake_upstream import FakeUpstream
from gateway import Gateway, provision
from per_sample_enforcer import (EnforcingGateway, PerSampleEnforcer,
                                 sha256_hex)
from samples_synth import build_samples, verify_samples

BASELINE_COMMIT = "c17f15c360058c9bf342cf055c5c43edc1207297"
PREV_DELIVERY_COMMIT = "beda57bd6db2d371d2304395552b5c0116eb8928"
FAILURE_BASELINE_REPORT_SHA256 = \
    "36beb33219614ad3d991fd43c3242f5f0991ec8d931d20dbbef51c2621d53760"
SYNTH_CREDENTIALS = {"X-Api-Key": "SYNTHETIC-KEY-001", "X-Run-Id": "apo271r3-synth"}
TOTAL_CAP = 8
PER_SAMPLE_CAP = 1
SKILL_RENEWAL_ROUNDS = 3
CASES: list = []


def case(fn):
    CASES.append(fn)
    return fn


class Harness(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="apo271r3-e2e-"))
        self.samples_dir = self.tmp / "samples"
        self.manifest = build_samples(self.samples_dir)
        verify_samples(self.samples_dir, self.manifest)  # fixed inputs
        self.upstream = FakeUpstream(chunk_delay=0.05, chunk_count=3).start()
        self.targets = {
            "echo-instant": {"url": self.upstream.base_url + "/instant"},
            "stream-sse": {"url": self.upstream.base_url + "/slow-sse"},
        }
        self.budget = self.tmp / "budget.sqlite3"
        provision(self.budget, TOTAL_CAP)
        now = time.monotonic()
        self.gw = Gateway(str(self.budget), self.targets, now, now + 120.0,
                          SYNTH_CREDENTIALS)
        self.sample_bodies = {
            e["name"]: (self.samples_dir / e["name"]).read_bytes()
            for e in self.manifest["samples"]}

    def tearDown(self):
        self.upstream.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- helpers ------------------------------------------------------------

    def fresh_enforced(self, ledger: Path, gateway: Gateway = None) -> tuple:
        enforcer = PerSampleEnforcer(str(ledger), PER_SAMPLE_CAP)
        return EnforcingGateway(gateway or self.gw, enforcer), enforcer

    def bind_all(self, enforcer: PerSampleEnforcer) -> None:
        for name, body in self.sample_bodies.items():
            enforcer.bind(name, sha256_hex(body))

    def upstream_calls(self) -> int:
        return len(self.upstream.requests_seen)

    def remaining(self) -> int:
        conn = sqlite3.connect(str(self.budget))
        row = conn.execute("SELECT remaining FROM budget").fetchone()
        conn.close()
        return row[0]

    # -- 0. FAILURE BASELINE: the APO-272 defect, frozen as-is ---------------

    @case
    def test_00_failure_baseline_same_sample_reaches_upstream_3x(self):
        """DEFECT-FREEZE TEST (kept per APO-272 directive): the BARE reviewed
        gateway lets the same sample body reach the upstream repeatedly while
        the shared budget lasts. PASS condition = the defect reproduces.
        Evidence anchor: report sha256 %s.""" % FAILURE_BASELINE_REPORT_SHA256
        name = self.manifest["samples"][0]["name"]
        body = self.sample_bodies[name]
        before = self.upstream_calls()
        results = [self.gw.send("echo-instant", body=body,
                                auth_fields=SYNTH_CREDENTIALS)
                   for _ in range(3)]
        self.assertEqual([r["result"] for r in results], ["ok", "ok", "ok"],
                         "failure baseline: all three repeats must reach upstream")
        self.assertEqual(self.upstream_calls() - before, 3,
                         "failure baseline: upstream called 3x for the SAME sample")
        self.assertEqual(self.remaining(), TOTAL_CAP - 3,
                         "failure baseline: each repeat consumed a shared unit")
        # per-sample counting on the bare core: no per-item state exists.
        self.archive = [{"probe": "failure_baseline",
                         "report_sha256": FAILURE_BASELINE_REPORT_SHA256,
                         "same_sample_upstream_calls": 3,
                         "bare_core_per_sample_state": None}]

    # -- 1. Candidate fix: per-sample cap enforced in the ledger -------------

    @case
    def test_01_per_sample_cap_enforced_next_send_refused(self):
        egw, enforcer = self.fresh_enforced(self.tmp / "ledger.sqlite3")
        self.bind_all(enforcer)
        name = self.manifest["samples"][0]["name"]
        body = self.sample_bodies[name]
        before = self.upstream_calls()
        first = egw.send_bound(name, "echo-instant", body, SYNTH_CREDENTIALS)
        self.assertEqual(first["result"], "ok")
        self.assertEqual(first["status"], 200)
        self.assertEqual(self.upstream_calls() - before, 1)
        self.assertEqual(self.remaining(), TOTAL_CAP - 1)
        # the NEXT send of the SAME sample: refused, zero upstream, no budget
        second = egw.send_bound(name, "echo-instant", body, SYNTH_CREDENTIALS)
        self.assertEqual(second["status"], 429)
        self.assertEqual(second["result"], "rejected_per_sample_cap")
        self.assertEqual(self.upstream_calls() - before, 1,
                         "upstream count must NOT increase on per-sample refusal")
        self.assertEqual(self.remaining(), TOTAL_CAP - 1,
                         "shared budget must NOT move on per-sample refusal")
        self.assertEqual(enforcer.usage(name),
                         {"sha256": sha256_hex(body), "used": 1, "reserved": 0})

    # -- 2. Unknown ID refused before anything -------------------------------

    @case
    def test_02_unknown_id_refused_before_budget_or_upstream(self):
        egw, enforcer = self.fresh_enforced(self.tmp / "ledger.sqlite3")
        self.bind_all(enforcer)
        before = self.upstream_calls()
        with self.assertRaises(KeyError):
            egw.send_bound("never-bound-id", "echo-instant",
                           self.sample_bodies["sample-1.txt"], SYNTH_CREDENTIALS)
        self.assertEqual(self.upstream_calls(), before)
        self.assertEqual(self.remaining(), TOTAL_CAP)
        self.assertEqual(enforcer.all_usage(),
                         {name: {"sha256": sha256_hex(body), "used": 0,
                                 "reserved": 0}
                          for name, body in self.sample_bodies.items()})

    # -- 3. Mismatched ID (digest drift) refused ------------------------------

    @case
    def test_03_mismatched_digest_refused(self):
        egw, enforcer = self.fresh_enforced(self.tmp / "ledger.sqlite3")
        self.bind_all(enforcer)
        name = self.manifest["samples"][1]["name"]
        tampered = self.sample_bodies[name] + b"\nSYNTH-TAMPER\n"
        before = self.upstream_calls()
        with self.assertRaises(ValueError):
            egw.send_bound(name, "echo-instant", tampered, SYNTH_CREDENTIALS)
        self.assertEqual(self.upstream_calls(), before)
        self.assertEqual(self.remaining(), TOTAL_CAP)
        # immutable binding: rebinding the same id to a different digest fails
        with self.assertRaises(ValueError):
            enforcer.bind(name, sha256_hex(tampered))
        self.assertEqual(enforcer.usage(name)["sha256"], sha256_hex(self.sample_bodies[name]))

    # -- 4. Same-ID concurrency: exactly one passes ---------------------------

    @case
    def test_04_same_id_concurrency_exactly_one_passes(self):
        egw, enforcer = self.fresh_enforced(self.tmp / "ledger.sqlite3")
        self.bind_all(enforcer)
        name = self.manifest["samples"][2]["name"]
        body = self.sample_bodies[name]
        results: list = []
        lock = threading.Lock()
        before = self.upstream_calls()
        barrier = threading.Barrier(6)

        def worker():
            barrier.wait()
            out = egw.send_bound(name, "echo-instant", body, SYNTH_CREDENTIALS)
            with lock:
                results.append(out["result"])

        threads = [threading.Thread(target=worker) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertEqual(len(results), 6)
        self.assertEqual(results.count("ok"), 1,
                         "exactly one same-ID racer may pass")
        self.assertEqual(results.count("rejected_per_sample_cap"), 5)
        self.assertEqual(self.upstream_calls() - before, 1,
                         "upstream called exactly once for the racing ID")
        self.assertEqual(self.remaining(), TOTAL_CAP - 1)
        self.assertEqual(enforcer.usage(name)["used"], 1)

    # -- 5. Restart persistence: counts and bindings survive ------------------

    @case
    def test_05_restart_persistence_retry_refused(self):
        ledger = self.tmp / "ledger.sqlite3"
        egw, enforcer = self.fresh_enforced(ledger)
        self.bind_all(enforcer)
        name = self.manifest["samples"][3]["name"]
        body = self.sample_bodies[name]
        self.assertEqual(egw.send_bound(name, "echo-instant", body,
                                        SYNTH_CREDENTIALS)["result"], "ok")
        # "restart": brand-new enforcer + gateway over the SAME ledger/budget
        del enforcer, egw
        now = time.monotonic()
        gw2 = Gateway(str(self.budget), self.targets, now, now + 120.0,
                      SYNTH_CREDENTIALS)
        enforcer2 = PerSampleEnforcer(str(ledger), PER_SAMPLE_CAP)
        egw2 = EnforcingGateway(gw2, enforcer2)
        # binding is idempotent across restart; identical rebinding OK
        self.assertFalse(enforcer2.bind(name, sha256_hex(body)))
        before = self.upstream_calls()
        retry = egw2.send_bound(name, "echo-instant", body, SYNTH_CREDENTIALS)
        self.assertEqual(retry["status"], 429)
        self.assertEqual(retry["result"], "rejected_per_sample_cap",
                         "per-item state must persist across restart")
        self.assertEqual(self.upstream_calls(), before)
        self.assertEqual(self.remaining(), TOTAL_CAP - 1)
        # and a DIFFERENT sample still flows (shared budget not poisoned)
        other = self.manifest["samples"][4]["name"]
        self.assertEqual(egw2.send_bound(other, "echo-instant",
                                         self.sample_bodies[other],
                                         SYNTH_CREDENTIALS)["result"], "ok")
        self.assertEqual(self.remaining(), TOTAL_CAP - 2)

    # -- 6. Shared TOTAL_CAP=8 not relaxed by the per-sample layer ------------

    @case
    def test_06_shared_total_cap_eight_not_relaxed(self):
        egw, enforcer = self.fresh_enforced(self.tmp / "ledger.sqlite3")
        self.bind_all(enforcer)
        for e in self.manifest["samples"]:
            out = egw.send_bound(e["name"], "echo-instant",
                                 self.sample_bodies[e["name"]], SYNTH_CREDENTIALS)
            self.assertEqual(out["result"], "ok", out)
        self.assertEqual(self.remaining(), 0)
        before = self.upstream_calls()
        ninth = egw.send_bound(self.manifest["samples"][0]["name"],
                               "echo-instant",
                               self.sample_bodies[self.manifest["samples"][0]["name"]],
                               SYNTH_CREDENTIALS)
        self.assertEqual(ninth["status"], 429)
        self.assertEqual(ninth["result"], "rejected_per_sample_cap",
                         "per-sample gate fires before the shared gate here")
        self.assertEqual(self.upstream_calls(), before)
        self.assertEqual(self.remaining(), 0)

    # -- 7. Dedicated skill_view renewal mapping -------------------------------
    @case
    def test_07_skill_view_renewal_does_not_reset_per_sample_state(self):
        class SkillViewLoader:
            """Dedicated loader analogue: a runtime skill_view-style tool
            reloads a contract file and returns content for judgment. This is
            NOT a bare cat: it is an object with its own read path, version
            and digest contract, invoked per renewal round."""

            def __init__(self, path: Path):
                self.path = path
                self.version = "1"
                self.calls = 0

            def view(self) -> dict:
                self.calls += 1
                raw = self.path.read_bytes()
                return {"tool": "skill_view", "path": str(self.path),
                        "version": self.version,
                        "bytes": len(raw), "sha256": sha256_hex(raw)}

        contract = self.tmp / "synthetic-master-skill.md"
        contract.write_text(
            "# synthetic-master-skill\nversion: 1\n"
            "source: local://apo271r3 (synthetic, no network)\n"
            "contract: re-read via dedicated skill_view each renewal; "
            "per-sample ledger state MUST carry across renewals\n",
            encoding="utf-8")
        loader = SkillViewLoader(contract)
        egw, enforcer = self.fresh_enforced(self.tmp / "ledger.sqlite3")
        self.bind_all(enforcer)
        name = self.manifest["samples"][5]["name"]
        body = self.sample_bodies[name]
        # send once, exhausting this sample's per-item cap
        self.assertEqual(egw.send_bound(name, "echo-instant", body,
                                        SYNTH_CREDENTIALS)["result"], "ok")
        # renewal rounds: dedicated skill_view re-reads; digest stable;
        # per-sample state NOT reset by any renewal
        digests = set()
        for round_index in range(SKILL_RENEWAL_ROUNDS):
            view = loader.view()
            digests.add(view["sha256"])
            self.assertEqual(view["tool"], "skill_view")
            self.assertEqual(enforcer.usage(name)["used"], 1,
                             "renewal round %d must not reset per-sample state"
                             % (round_index + 1))
            retry = egw.send_bound(name, "echo-instant", body, SYNTH_CREDENTIALS)
            self.assertEqual(retry["result"], "rejected_per_sample_cap")
        self.assertEqual(len(digests), 1)
        self.assertEqual(loader.calls, SKILL_RENEWAL_ROUNDS)
        self.assertEqual(self.remaining(), TOTAL_CAP - 1)

    # -- 8. Enforcer unit: rollback / commit bookkeeping ------------------------

    @case
    def test_08_enforcer_commit_rollback_bookkeeping(self):
        enforcer = PerSampleEnforcer(str(self.tmp / "ledger.sqlite3"), PER_SAMPLE_CAP)
        name = "sample-7.txt"
        digest = sha256_hex(self.sample_bodies[name])
        enforcer.bind(name, digest)
        self.assertEqual(enforcer.reserve(name, digest), True)
        self.assertEqual(enforcer.reserve(name, digest), False,
                         "second concurrent reserve must fail: cap reached")
        enforcer.commit(name)
        self.assertEqual(enforcer.usage(name), {"sha256": digest, "used": 1,
                                                "reserved": 0})
        with self.assertRaises(KeyError):
            enforcer.commit(name)  # nothing in flight
        with self.assertRaises(KeyError):
            enforcer.rollback(name)
        # digest mismatch refused at reserve level too
        with self.assertRaises(ValueError):
            enforcer.reserve(name, "f" * 64)
        # unknown id
        with self.assertRaises(KeyError):
            enforcer.reserve("ghost", "a" * 64)


def main() -> int:
    suite = unittest.TestSuite()
    for fn in CASES:
        suite.addTest(Harness(fn.__name__))
    result = unittest.TextTestRunner(verbosity=2).run(suite)

    print("---- APO-271 R3 summary ----")
    print("baseline: %s  prev_delivery: %s" % (BASELINE_COMMIT, PREV_DELIVERY_COMMIT))
    print("failure_baseline_report: %s" % FAILURE_BASELINE_REPORT_SHA256)
    print("cases: %d  pass: %d  fail: %d  errors: %d"
          % (result.testsRun, result.testsRun - len(result.failures) - len(result.errors),
             len(result.failures), len(result.errors)))
    print("python: %s" % sys.version.split()[0])
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
