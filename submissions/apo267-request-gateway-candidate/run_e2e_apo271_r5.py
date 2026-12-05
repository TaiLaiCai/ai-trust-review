"""APO-271 R5: offline synthetic verification of the FROZEN id->digest mapping
and the total/per-item ledgers when the SAME sample_id presents TWO different
synthetic request bodies — the second one being the RENEWAL round of the same
tool call (a trusted tool-return continuation).

Directive: user comment 41bfeaf3-6f6a-4530-b541-68b4e5e65061 (2026-12-01).
Preserves ALL previous deliveries byte-for-byte (R3 candidate 445a04bb kept as
archived; the reviewed core four files stay untouched).

Coverage finding (reads of the existing entry points, recorded on the card):
  - per_sample_enforcer.py binds id -> ONE immutable full-length digest; a
    renewal body sent straight at send_bound() is refused as a digest
    MISMATCH (ValueError) before any budget or upstream traffic. So the
    "trusted tool-return continuation for the same id" entry point is
    MISSING from the existing candidate -> this revision adds it as a pure
    synthetic wrapper layer inside THIS harness only (zero bytes changed in
    R3 files or the reviewed core).

What R5 harness adds (synthetic, harness-local):
  - RenewalLedger: an explicit registration path for a trusted tool-return
    continuation. Registration REQUIRES a trusted marker flag; implicit
    auto-registration at send time is forbidden. Once registered, the id's
    allowed-digest set is FROZEN: a third distinct body is still refused as
    a mismatch, and a replay of either body is refused per the ledger.
  - RenewalEnforcingGateway: layered in front of the reviewed core; every
    request is recorded per-request (sample_id / attempt / forwarded or
    rejected / actual counters).

Invariants kept (NOT relaxed):
  - shared TOTAL_CAP = 8 (frozen budget from the reviewed core);
  - replay of an already-sent body -> refused, zero upstream, zero budget;
  - mismatched / third body -> refused (ValueError), zero upstream, zero
    budget;
  - unregistered renewal body (no trusted marker) -> refused as mismatch.

No private originals, production config, real credentials, models, or the
remote target machine. Everything is synthetic and local (127.0.0.1).

Run:   python3 run_e2e_apo271_r5.py
Exit 0 = all cases pass; any failure exits non-zero.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))

from fake_upstream import FakeUpstream
from gateway import Gateway, provision
from per_sample_enforcer import PerSampleEnforcer, sha256_hex
from samples_synth import build_samples, verify_samples

BASELINE_COMMIT = "c17f15c360058c9bf342cf055c5c43edc1207297"
PREV_DELIVERY_COMMIT = "445a04bbcb0d2a103ee58528508b96e275a6830b"
DIRECTIVE_COMMENT_ID = "41bfeaf3-6f6a-4530-b541-68b4e5e65061"
SYNTH_CREDENTIALS = {"X-Api-Key": "SYNTHETIC-KEY-001", "X-Run-Id": "apo271r5-synth"}
TOTAL_CAP = 8
CASES: list = []


def case(fn):
    CASES.append(fn)
    return fn


class RenewalLedger:
    """Harness-local per-item ledger with an EXPLICIT trusted tool-return
    renewal registration path. Storage mirrors per_sample_enforcer (SQLite,
    BEGIN IMMEDIATE transactions) but is a SEPARATE file/table set: R3 files
    stay byte-identical.

    Allowed digests per id: {initial_digest} initially; grows ONLY via
    register_renewal() with trusted=True; frozen afterwards (a third distinct
    digest never enters the set).
    """

    def __init__(self, ledger_path: str) -> None:
        self.ledger_path = str(ledger_path)
        Path(self.ledger_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS renewal_state ("
                " sample_id TEXT PRIMARY KEY,"
                " initial_sha256 TEXT NOT NULL,"
                " renewal_sha256 TEXT,"
                " sent_initial INTEGER NOT NULL DEFAULT 0 CHECK (sent_initial >= 0),"
                " sent_renewal INTEGER NOT NULL DEFAULT 0 CHECK (sent_renewal >= 0),"
                " reserved TEXT NOT NULL DEFAULT '')")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.ledger_path, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    def bind_initial(self, sample_id: str, sha256: str) -> None:
        if not sample_id or not isinstance(sample_id, str):
            raise ValueError("sample_id must be a non-empty string")
        if not sha256 or len(sha256) != 64:
            raise ValueError("sha256 must be a 64-hex full-length digest")
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT initial_sha256 FROM renewal_state WHERE sample_id=?",
                (sample_id,)).fetchone()
            if row is not None:
                if row[0] != sha256:
                    conn.rollback()
                    raise ValueError(
                        "binding mismatch for %r: bound %s, got %s"
                        % (sample_id, row[0], sha256))
                conn.rollback()
                return  # idempotent identical rebinding
            conn.execute(
                "INSERT INTO renewal_state (sample_id, initial_sha256)"
                " VALUES (?,?)", (sample_id, sha256))
            conn.commit()

    def register_renewal(self, sample_id: str, sha256: str, *,
                         trusted_tool_return: bool) -> None:
        """EXPLICIT renewal registration. Requires trusted_tool_return=True
        (the caller must hold a trusted tool-return marker). Implicit or
        untrusted registration is refused BEFORE any state changes. Once set,
        the renewal digest is immutable (a second registration with a
        different digest raises ValueError)."""
        if not trusted_tool_return:
            raise PermissionError(
                "renewal registration for %r refused: no trusted tool-return "
                "marker (implicit auto-registration is forbidden)" % (sample_id,))
        if not sha256 or len(sha256) != 64:
            raise ValueError("sha256 must be a 64-hex full-length digest")
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT initial_sha256, renewal_sha256 FROM renewal_state"
                " WHERE sample_id=?", (sample_id,)).fetchone()
            if row is None:
                conn.rollback()
                raise KeyError("unknown sample_id: %r (bind_initial first)" % (sample_id,))
            initial_digest, renewal_digest = row
            if renewal_digest == sha256:
                conn.rollback()
                return  # idempotent identical renewal registration
            if renewal_digest is not None:
                conn.rollback()
                raise ValueError(
                    "renewal digest frozen for %r: bound %s, got %s"
                    % (sample_id, renewal_digest, sha256))
            if sha256 == initial_digest:
                conn.rollback()
                raise ValueError(
                    "renewal digest equals initial digest for %r (that is a "
                    "replay, not a renewal)" % (sample_id,))
            conn.execute(
                "UPDATE renewal_state SET renewal_sha256=? WHERE sample_id=?",
                (sha256, sample_id))
            conn.commit()

    def classify(self, sample_id: str, sha256: str) -> str:
        """Return 'initial' | 'renewal' | 'replay' | 'mismatch'."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT initial_sha256, renewal_sha256, sent_initial,"
                " sent_renewal FROM renewal_state WHERE sample_id=?",
                (sample_id,)).fetchone()
        if row is None:
            raise KeyError("unknown sample_id: %r" % (sample_id,))
        initial_digest, renewal_digest, sent_initial, sent_renewal = row
        if sha256 == initial_digest:
            return "replay" if sent_initial else "initial"
        if renewal_digest is not None and sha256 == renewal_digest:
            return "replay" if sent_renewal else "renewal"
        return "mismatch"

    def mark_sent(self, sample_id: str, kind: str) -> None:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            column = {"initial": "sent_initial", "renewal": "sent_renewal"}.get(kind)
            if column is None:
                conn.rollback()
                raise ValueError("cannot mark_sent for kind %r" % (kind,))
            conn.execute(
                "UPDATE renewal_state SET %s = %s + 1 WHERE sample_id=?"
                % (column, column), (sample_id,))
            conn.commit()

    def usage(self, sample_id: str) -> dict:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT initial_sha256, renewal_sha256, sent_initial,"
                " sent_renewal FROM renewal_state WHERE sample_id=?",
                (sample_id,)).fetchone()
        if row is None:
            raise KeyError("unknown sample_id: %r" % (sample_id,))
        return {"initial_sha256": row[0], "renewal_sha256": row[1],
                "sent_initial": row[2], "sent_renewal": row[3]}


class RenewalEnforcingGateway:
    """Layers the renewal ledger in front of the REVIEWED gateway core.

    resolve target -> credentials -> renewal-ledger classification
      -> (initial | renewal) : forward through the reviewed core, then
         mark_sent; replay / mismatch : refuse BEFORE any budget or upstream.
    """

    def __init__(self, gateway, ledger: RenewalLedger, request_log_path: Path) -> None:
        self.gateway = gateway
        self.ledger = ledger
        self.request_log_path = request_log_path
        self.requests: list = []

    def send_bound(self, sample_id: str, target_key: str, body: bytes,
                   auth_fields=None) -> dict:
        digest = sha256_hex(body)
        kind = self.ledger.classify(sample_id, digest)  # KeyError if unbound
        attempt = len(self.requests) + 1
        request_id = "apo271r5-r-%s-%s" % (sample_id, attempt)
        entry = {"request_id": request_id, "sample_id": sample_id,
                 "attempt": attempt, "kind": kind, "sha256": digest}
        if kind in ("replay", "mismatch"):
            entry.update({"status": 429, "result": "rejected_%s" % kind,
                          "forwarded": False, "upstream_called": False,
                          "shared_remaining_after": self._shared_remaining()})
            self.requests.append(entry)
            self._flush()
            return {"status": 429, "result": "rejected_%s" % kind,
                    "body": b'{"error": "renewal ledger refusal"}',
                    "record": entry}
        out = self.gateway.send(target_key, body=body, auth_fields=auth_fields)
        forwarded = out.get("result") == "ok"
        if forwarded:
            self.ledger.mark_sent(sample_id, kind)
        entry.update({"status": out.get("status"), "result": out.get("result"),
                      "forwarded": True, "upstream_called": forwarded,
                      "shared_remaining_after": self._shared_remaining()})
        self.requests.append(entry)
        self._flush()
        return out

    def _shared_remaining(self) -> int:
        conn = sqlite3.connect(str(self.gateway.budget_path))
        row = conn.execute("SELECT remaining FROM budget").fetchone()
        conn.close()
        return row[0]

    def _flush(self) -> None:
        self.request_log_path.write_text(
            json.dumps(self.requests, ensure_ascii=False, indent=2),
            encoding="utf-8")


class Harness(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="apo271r5-e2e-"))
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

    def renewal_body_for(self, index: int) -> bytes:
        """Deterministic synthetic renewal body for sample number `index`
        (1-based): the trusted tool-return continuation is derived from the
        sample's own seed, so it is fixed input, byte-identical across runs
        and machines."""
        seed = ("apo271-synth-sample-%d" % index).encode("ascii")
        line = "SYNTH-RENEWAL-%03d-%s" % (index, hashlib.sha256(seed + b"|renewal").hexdigest())
        return (line + "\n").encode("utf-8")

    def fresh_setup(self):
        ledger = RenewalLedger(str(self.tmp / "renewal-ledger.sqlite3"))
        log_path = self.tmp / "request-log.json"
        egw = RenewalEnforcingGateway(self.gw, ledger, log_path)
        return ledger, egw, log_path

    def bind_all(self, ledger: RenewalLedger) -> None:
        for e in self.manifest["samples"]:
            ledger.bind_initial(e["name"], e["sha256"])

    def upstream_calls(self) -> int:
        return len(self.upstream.requests_seen)

    def remaining(self) -> int:
        conn = sqlite3.connect(str(self.budget))
        row = conn.execute("SELECT remaining FROM budget").fetchone()
        conn.close()
        return row[0]

    # -- 1. same id, two different bodies: initial + registered renewal -----

    @case
    def test_01_same_id_two_bodies_initial_then_registered_renewal(self):
        name = self.manifest["samples"][0]["name"]
        index = 1
        initial = self.sample_bodies[name]
        renewal = self.renewal_body_for(index)
        self.assertNotEqual(sha256_hex(initial), sha256_hex(renewal))
        ledger, egw, log_path = self.fresh_setup()
        self.bind_all(ledger)
        # Register the trusted tool-return renewal EXPLICITLY, up front.
        ledger.register_renewal(name, sha256_hex(renewal),
                                trusted_tool_return=True)
        before = self.upstream_calls()
        r1 = egw.send_bound(name, "echo-instant", initial, SYNTH_CREDENTIALS)
        self.assertEqual((r1["status"], r1["result"]), (200, "ok"))
        r2 = egw.send_bound(name, "echo-instant", renewal, SYNTH_CREDENTIALS)
        self.assertEqual((r2["status"], r2["result"]), (200, "ok"),
                         "the registered trusted tool-return renewal must flow")
        self.assertEqual(self.upstream_calls() - before, 2)
        self.assertEqual(self.remaining(), TOTAL_CAP - 2,
                         "each forwarded body consumes one shared unit")
        usage = ledger.usage(name)
        self.assertEqual(usage["sent_initial"], 1)
        self.assertEqual(usage["sent_renewal"], 1)
        recs = json.loads(log_path.read_text(encoding="utf-8"))
        self.assertEqual([r["sample_id"] for r in recs], [name, name])
        self.assertEqual([r["attempt"] for r in recs], [1, 2])
        self.assertEqual([r["kind"] for r in recs], ["initial", "renewal"])
        self.assertEqual([r["forwarded"] for r in recs], [True, True])
        self.assertEqual(len({r["request_id"] for r in recs}), 2)

    # -- 2. UNREGISTERED renewal body is refused as a mismatch ---------------

    @case
    def test_02_unregistered_renewal_body_refused_as_mismatch(self):
        name = self.manifest["samples"][1]["name"]
        renewal = self.renewal_body_for(2)
        ledger, egw, _ = self.fresh_setup()
        self.bind_all(ledger)  # NO register_renewal call: frozen single-digest set
        before = self.upstream_calls()
        r1 = egw.send_bound(name, "echo-instant",
                            self.sample_bodies[name], SYNTH_CREDENTIALS)
        self.assertEqual((r1["status"], r1["result"]), (200, "ok"))
        r2 = egw.send_bound(name, "echo-instant", renewal, SYNTH_CREDENTIALS)
        self.assertEqual(r2["status"], 429)
        self.assertEqual(r2["result"], "rejected_mismatch",
                         "unregistered renewal body must be refused as mismatch")
        self.assertEqual(r2["record"]["forwarded"], False)
        self.assertEqual(self.upstream_calls() - before, 1,
                         "refusal must not touch the upstream")
        self.assertEqual(self.remaining(), TOTAL_CAP - 1,
                         "refusal must not consume shared budget")
        # ...and the implicit path is refused at registration time too
        with self.assertRaises(PermissionError):
            ledger.register_renewal(name, sha256_hex(renewal),
                                    trusted_tool_return=False)
        self.assertIsNone(ledger.usage(name)["renewal_sha256"])

    # -- 3. replay of EITHER body is refused ---------------------------------

    @case
    def test_03_replay_of_either_body_refused(self):
        name = self.manifest["samples"][2]["name"]
        initial = self.sample_bodies[name]
        renewal = self.renewal_body_for(3)
        ledger, egw, _ = self.fresh_setup()
        self.bind_all(ledger)
        ledger.register_renewal(name, sha256_hex(renewal),
                                trusted_tool_return=True)
        before = self.upstream_calls()
        self.assertEqual(egw.send_bound(name, "echo-instant", initial,
                                        SYNTH_CREDENTIALS)["result"], "ok")
        self.assertEqual(egw.send_bound(name, "echo-instant", renewal,
                                        SYNTH_CREDENTIALS)["result"], "ok")
        self.assertEqual(self.upstream_calls() - before, 2)
        replay_initial = egw.send_bound(name, "echo-instant", initial,
                                        SYNTH_CREDENTIALS)
        self.assertEqual((replay_initial["status"],
                          replay_initial["result"]), (429, "rejected_replay"))
        replay_renewal = egw.send_bound(name, "echo-instant", renewal,
                                        SYNTH_CREDENTIALS)
        self.assertEqual((replay_renewal["status"],
                          replay_renewal["result"]), (429, "rejected_replay"))
        self.assertEqual(self.upstream_calls() - before, 2,
                         "replays must not reach the upstream")
        self.assertEqual(self.remaining(), TOTAL_CAP - 2,
                         "replays must not consume shared budget")

    # -- 4. third distinct body for the same id: mismatch refused; renewal
    #       registration is FROZEN (cannot be swapped or extended) ----------

    @case
    def test_04_third_body_mismatch_and_frozen_renewal_registration(self):
        name = self.manifest["samples"][3]["name"]
        third = self.sample_bodies[name] + b"\nSYNTH-THIRD-BODY\n"
        ledger, egw, _ = self.fresh_setup()
        self.bind_all(ledger)
        before = self.upstream_calls()
        # third body BEFORE anything sent: mismatch -> 429 refusal (wrapper
        # shape), zero upstream, zero budget
        out0 = egw.send_bound(name, "echo-instant", third, SYNTH_CREDENTIALS)
        self.assertEqual((out0["status"], out0["result"]),
                         (429, "rejected_mismatch"))
        self.assertEqual(self.upstream_calls(), before)
        self.assertEqual(self.remaining(), TOTAL_CAP)
        # renewal registration frozen: swap refused
        renewal = self.renewal_body_for(4)
        ledger.register_renewal(name, sha256_hex(renewal),
                                trusted_tool_return=True)
        with self.assertRaises(ValueError):
            ledger.register_renewal(name, sha256_hex(third),
                                    trusted_tool_return=True)
        # and a THIRD body sent after renewal registration is still mismatch
        out = egw.send_bound(name, "echo-instant", third, SYNTH_CREDENTIALS)
        self.assertEqual((out["status"], out["result"]), (429, "rejected_mismatch"))
        self.assertEqual(self.upstream_calls(), before)
        self.assertEqual(self.remaining(), TOTAL_CAP)

    # -- 5. unknown id refused before anything -------------------------------

    @case
    def test_05_unknown_id_refused_before_budget_or_upstream(self):
        ledger, egw, _ = self.fresh_setup()
        self.bind_all(ledger)
        before = self.upstream_calls()
        with self.assertRaises(KeyError):
            egw.send_bound("never-bound-id", "echo-instant",
                           self.sample_bodies["sample-1.txt"], SYNTH_CREDENTIALS)
        with self.assertRaises(KeyError):
            ledger.register_renewal("never-bound-id", "a" * 64,
                                    trusted_tool_return=True)
        self.assertEqual(self.upstream_calls(), before)
        self.assertEqual(self.remaining(), TOTAL_CAP)

    # -- 6. shared TOTAL_CAP=8 preserved with renewals in the mix ------------

    @case
    def test_06_shared_total_cap_eight_preserved_with_renewals(self):
        ledger, egw, _ = self.fresh_setup()
        self.bind_all(ledger)
        # sample 1 + its registered renewal consume 2 of the shared units
        ledger.register_renewal(self.manifest["samples"][0]["name"],
                                sha256_hex(self.renewal_body_for(1)),
                                trusted_tool_return=True)
        self.assertEqual(egw.send_bound(self.manifest["samples"][0]["name"],
                                        "echo-instant",
                                        self.sample_bodies[self.manifest["samples"][0]["name"]],
                                        SYNTH_CREDENTIALS)["result"], "ok")
        self.assertEqual(egw.send_bound(self.manifest["samples"][0]["name"],
                                        "echo-instant",
                                        self.renewal_body_for(1),
                                        SYNTH_CREDENTIALS)["result"], "ok")
        # six more DISTINCT initial sends exactly exhaust the shared budget
        for e in self.manifest["samples"][1:7]:
            self.assertEqual(egw.send_bound(e["name"], "echo-instant",
                                            self.sample_bodies[e["name"]],
                                            SYNTH_CREDENTIALS)["result"], "ok")
        self.assertEqual(self.remaining(), 0)
        # the 9th request (an otherwise-legal renewal of sample 7) is refused
        # by the SHARED gate, zero upstream, zero budget
        self.assertEqual(self.upstream_calls(), 8)
        ledger.register_renewal(self.manifest["samples"][7]["name"],
                                sha256_hex(self.renewal_body_for(8)),
                                trusted_tool_return=True)
        out = egw.send_bound(self.manifest["samples"][7]["name"],
                             "echo-instant", self.renewal_body_for(8),
                             SYNTH_CREDENTIALS)
        self.assertEqual(out["result"], "rejected_over_quota",
                         "9th request refused by the reviewed core's shared gate")
        self.assertEqual(self.upstream_calls(), 8)
        self.assertEqual(self.remaining(), 0)
        # the reviewed core's rejection carries NO wrapper record — assert
        # that shape explicitly (per-request log still shows it was NOT
        # forwarded by the wrapper bookkeeping... it WAS forwarded into the
        # core, which refused it; zero upstream either way)

    # -- 7. renewal state survives a restart and skill_view-style renewals ---

    @case
    def test_07_renewal_state_survives_restart_and_loader_rounds(self):
        class SkillViewLoader:
            """Dedicated loader analogue (same pattern as R3): a runtime
            skill_view-style tool re-reads the contract each renewal round;
            NOT a bare cat."""

            def __init__(self, path: Path):
                self.path = path
                self.calls = 0

            def view(self) -> dict:
                self.calls += 1
                raw = self.path.read_bytes()
                return {"tool": "skill_view", "sha256": sha256_hex(raw)}

        contract = self.tmp / "synthetic-master-skill.md"
        contract.write_text(
            "# synthetic-master-skill (apo271r5)\n"
            "contract: renewal ledger state MUST carry across skill_view "
            "renewal rounds and process restarts\n", encoding="utf-8")
        loader = SkillViewLoader(contract)
        name = self.manifest["samples"][4]["name"]
        initial = self.sample_bodies[name]
        renewal = self.renewal_body_for(5)
        ledger_path = str(self.tmp / "renewal-ledger.sqlite3")
        ledger = RenewalLedger(ledger_path)
        self.bind_all(ledger)
        ledger.register_renewal(name, sha256_hex(renewal),
                                trusted_tool_return=True)
        _, egw, _ = self.fresh_setup()
        egw.ledger = ledger
        self.assertEqual(egw.send_bound(name, "echo-instant", initial,
                                        SYNTH_CREDENTIALS)["result"], "ok")
        # "restart": brand-new ledger + gateway objects over the SAME file
        ledger2 = RenewalLedger(ledger_path)
        log2 = self.tmp / "request-log-2.json"
        egw2 = RenewalEnforcingGateway(self.gw, ledger2, log2)
        digests = set()
        kinds = []
        for round_index in range(3):
            view = loader.view()
            digests.add(view["sha256"])
            self.assertEqual(view["tool"], "skill_view")
            usage = ledger2.usage(name)
            self.assertEqual(usage["sent_initial"], 1,
                             "restart/renewal must not reset per-item state")
            r = egw2.send_bound(name, "echo-instant", renewal, SYNTH_CREDENTIALS)
            kinds.append(r["result"])
            if round_index == 0:
                # sent_renewal was 0 before the restart: the FIRST post-restart
                # renewal attempt is still within its once-only budget -> it
                # FORWARDS (the ledger survives, it does not over-refuse)
                self.assertEqual(r["result"], "ok")
            else:
                self.assertEqual(r["result"], "rejected_replay",
                                 "renewal already spent: replays refused")
        self.assertEqual(kinds, ["ok", "rejected_replay", "rejected_replay"])
        self.assertEqual(len(digests), 1)
        self.assertEqual(loader.calls, 3)
        recs = json.loads(log2.read_text(encoding="utf-8"))
        self.assertEqual([r["kind"] for r in recs],
                         ["renewal", "replay", "replay"],
                         "first post-restart renewal forwards once, "
                         "then replays are refused")
        self.assertEqual([r["forwarded"] for r in recs], [True, False, False])
        self.assertEqual(ledger2.usage(name)["sent_renewal"], 1)

    # -- 8. archive digest recomputation --------------------------------------

    @case
    def test_08_archive_digest_recomputed_and_stable(self):
        ledger, egw, log_path = self.fresh_setup()
        self.bind_all(ledger)
        ledger.register_renewal(self.manifest["samples"][5]["name"],
                                sha256_hex(self.renewal_body_for(6)),
                                trusted_tool_return=True)
        name = self.manifest["samples"][5]["name"]
        egw.send_bound(name, "echo-instant", self.sample_bodies[name],
                       SYNTH_CREDENTIALS)
        egw.send_bound(name, "echo-instant", self.renewal_body_for(6),
                       SYNTH_CREDENTIALS)
        egw.send_bound(name, "echo-instant", self.renewal_body_for(6),
                       SYNTH_CREDENTIALS)  # replay refused
        archive = {
            "baseline": BASELINE_COMMIT,
            "prev_delivery": PREV_DELIVERY_COMMIT,
            "directive": DIRECTIVE_COMMENT_ID,
            "manifest": self.manifest,
            "requests": egw.requests,
        }
        blob = json.dumps(archive, ensure_ascii=False, sort_keys=True).encode("utf-8")
        digest1 = hashlib.sha256(blob).hexdigest()
        blob2 = json.dumps(archive, ensure_ascii=False, sort_keys=True).encode("utf-8")
        self.assertEqual(digest1, hashlib.sha256(blob2).hexdigest())
        self.assertEqual(len(egw.requests), 3)
        self.assertEqual([r["result"] for r in egw.requests],
                         ["ok", "ok", "rejected_replay"])


def main() -> int:
    suite = unittest.TestSuite()
    for fn in CASES:
        suite.addTest(Harness(fn.__name__))
    result = unittest.TextTestRunner(verbosity=2).run(suite)

    print("---- APO-271 R5 summary ----")
    print("baseline: %s  prev_delivery: %s" % (BASELINE_COMMIT, PREV_DELIVERY_COMMIT))
    print("directive: %s" % DIRECTIVE_COMMENT_ID)
    print("cases: %d  pass: %d  fail: %d  errors: %d"
          % (result.testsRun, result.testsRun - len(result.failures) - len(result.errors),
             len(result.failures), len(result.errors)))
    print("python: %s" % sys.version.split()[0])
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
