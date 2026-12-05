"""Per-sample (stable-ID-bound) per-item enforcement, layered ON TOP of the
reviewed gateway core (gateway.py / frozen_quota.py stay byte-identical).

Why this exists (APO-272 finding, report SHA256
36beb33219614ad3d991fd43c3242f5f0991ec8d931d20dbbef51c2621d53760): the
reviewed core enforces only the SHARED total (frozen budget) and the approved
window. Re-sending the SAME sample body repeatedly hits the upstream each
time while total budget lasts. This candidate adds the missing per-item hard
cap, bound to a STABLE sample ID and its FULL-LENGTH SHA-256:

  - bind(sample_id, sha256)  : register the stable binding (idempotent for an
                               identical rebinding; refusing a MISMATCHED
                               rebinding of a live id).
  - reserve(sample_id, sha256): transactional per-item check-and-reserve.
                               Returns True when this sample still has
                               per-item budget; False when the sample has
                               already consumed its per-sample cap. A reserve
                               is spent by exactly one subsequent successful
                               send; `commit` finalises, `rollback` frees it
                               (crash before commit loses the unit? No: the
                               reserve row persists; an uncommitted reserve
                               that never commits keeps the slot held —
                               documented spend-once behaviour, same as the
                               reviewed core's cancelled-reserve policy).

Storage is a host-supplied SQLite ledger in the dispatcher-owned directory.
All per-item state changes happen inside one transaction with an immediate
write lock, so concurrent senders serialise correctly. The ledger survives
process restarts: counters and bindings live in SQLite, not in memory.

Unknown IDs are refused (never auto-registered at send time — binding is a
separate explicit step, so a request with an unbound ID cannot sneak through).

Standard library only; Python >= 3.9.
"""
from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

PER_SAMPLE_SCHEMA_VERSION = 1


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class PerSampleEnforcer:
    """SQLite-backed stable-ID per-item cap enforcement (candidate layer)."""

    def __init__(self, ledger_path: str, per_sample_cap: int = 1) -> None:
        if type(per_sample_cap) is not int or per_sample_cap < 1:
            raise ValueError("per_sample_cap must be a positive int")
        self.ledger_path = str(ledger_path)
        self.per_sample_cap = int(per_sample_cap)
        Path(self.ledger_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS per_sample ("
                " sample_id TEXT PRIMARY KEY,"
                " sha256 TEXT NOT NULL,"
                " bound_seq INTEGER NOT NULL,"
                " used INTEGER NOT NULL CHECK (used >= 0),"
                " reserved INTEGER NOT NULL CHECK (reserved >= 0))")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS bindings ("
                " sample_id TEXT NOT NULL,"
                " seq INTEGER NOT NULL,"
                " sha256 TEXT NOT NULL,"
                " PRIMARY KEY (sample_id, seq))")

    # -- internals ---------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.ledger_path, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    # -- binding (explicit, never implicit at send time) --------------------

    def bind(self, sample_id: str, sha256: str) -> bool:
        """Register the stable binding id -> full-length digest. Returns True
        when a NEW binding was created; False when an IDENTICAL binding
        already existed (idempotent re-registration). Raises ValueError on a
        MISMATCHED rebinding of a live id — the binding is immutable once
        set; changing the body requires a new sample_id."""
        if not sample_id or not isinstance(sample_id, str):
            raise ValueError("sample_id must be a non-empty string")
        if not sha256 or not isinstance(sha256, str) or len(sha256) != 64:
            raise ValueError("sha256 must be a 64-hex full-length digest")
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT sha256 FROM bindings WHERE sample_id=? AND seq=("
                " SELECT MAX(seq) FROM bindings WHERE sample_id=?)",
                (sample_id, sample_id)).fetchone()
            if row is not None:
                if row[0] != sha256:
                    conn.rollback()
                    raise ValueError(
                        "binding mismatch for %r: bound to %s, got %s"
                        % (sample_id, row[0], sha256))
                conn.rollback()
                return False
            max_seq = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM bindings WHERE sample_id=?",
                (sample_id,)).fetchone()[0]
            conn.execute(
                "INSERT INTO bindings (sample_id, seq, sha256) VALUES (?,?,?)",
                (sample_id, max_seq + 1, sha256))
            conn.execute(
                "INSERT INTO per_sample (sample_id, sha256, bound_seq, used, reserved)"
                " VALUES (?,?,?,0,0)", (sample_id, sha256, max_seq + 1))
            conn.commit()
            return True

    # -- per-item reserve / commit / rollback --------------------------------

    def reserve(self, sample_id: str, sha256: str) -> bool:
        """Transactional per-item gate. True = this sample may proceed (one
        unit reserved against ITS OWN cap); False = per-sample cap exhausted
        (the caller must refuse WITHOUT upstream traffic and WITHOUT touching
        the shared budget). Raises KeyError for an UNKNOWN id and ValueError
        for a digest that does not match the bound digest."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT sha256, used, reserved FROM per_sample WHERE sample_id=?",
                (sample_id,)).fetchone()
            if row is None:
                conn.rollback()
                raise KeyError("unknown sample_id: %r (bind before send)" % (sample_id,))
            bound_digest, used, reserved = row
            if bound_digest != sha256:
                conn.rollback()
                raise ValueError(
                    "digest mismatch for %r: bound %s, request %s"
                    % (sample_id, bound_digest, sha256))
            if used + reserved >= self.per_sample_cap:
                conn.rollback()
                return False
            conn.execute(
                "UPDATE per_sample SET reserved = reserved + 1 WHERE sample_id=?",
                (sample_id,))
            conn.commit()
            return True

    def commit(self, sample_id: str) -> None:
        """Finalise one in-flight reserve: it becomes a used unit."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                "UPDATE per_sample SET reserved = reserved - 1, used = used + 1"
                " WHERE sample_id=? AND reserved > 0", (sample_id,))
            if cur.rowcount != 1:
                conn.rollback()
                raise KeyError("no in-flight reserve for %r" % (sample_id,))
            conn.commit()

    def rollback(self, sample_id: str) -> None:
        """Return a failed send's in-flight reserve (e.g. connection error
        before any upstream byte). Per-item cap counts only COMPLETED sends;
        this differs from the shared frozen budget, which stays spend-once."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                "UPDATE per_sample SET reserved = reserved - 1"
                " WHERE sample_id=? AND reserved > 0", (sample_id,))
            if cur.rowcount != 1:
                conn.rollback()
                raise KeyError("no in-flight reserve for %r" % (sample_id,))
            conn.commit()

    # -- inspection ----------------------------------------------------------

    def usage(self, sample_id: str) -> dict:
        row = None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT sha256, used, reserved FROM per_sample WHERE sample_id=?",
                (sample_id,)).fetchone()
        if row is None:
            raise KeyError("unknown sample_id: %r" % (sample_id,))
        return {"sha256": row[0], "used": row[1], "reserved": row[2]}

    def all_usage(self) -> dict:
        out = {}
        with self._connect() as conn:
            for sample_id, sha256, used, reserved in conn.execute(
                    "SELECT sample_id, sha256, used, reserved FROM per_sample"
                    " ORDER BY sample_id"):
                out[sample_id] = {"sha256": sha256, "used": used, "reserved": reserved}
        return out


class EnforcingGateway:
    """Thin wrapper around the REVIEWED Gateway that layers per-sample
    enforcement in front of the shared budget, without changing the reviewed
    core's bytes or semantics:

        resolve target -> credentials -> per-sample gate -> shared window
        -> shared reserve -> send -> commit (ok) / rollback (send error)

    Refusal results mirror the reviewed core's rejection shape:
        {"status": 429, "result": "rejected_per_sample_cap", ...}
    Unknown id / mismatched digest are hard errors (KeyError / ValueError)
    raised BEFORE any budget or reserve action, matching the core's
    refuse-before-budget convention.
    """

    def __init__(self, gateway, enforcer: PerSampleEnforcer) -> None:
        self.gateway = gateway
        self.enforcer = enforcer

    def send_bound(self, sample_id: str, target_key: str, body: bytes,
                   auth_fields=None) -> dict:
        digest = sha256_hex(body)
        # Unknown / mismatched ids refuse BEFORE anything else.
        self.enforcer.usage(sample_id)  # raises KeyError when unbound
        if self.enforcer.usage(sample_id)["sha256"] != digest:
            raise ValueError(
                "digest mismatch for %r: bound %s, request %s"
                % (sample_id, self.enforcer.usage(sample_id)["sha256"], digest))
        if not self.enforcer.reserve(sample_id, digest):
            return {"status": 429, "result": "rejected_per_sample_cap",
                    "body": b'{"error": "per-sample cap"}',
                    "record": {"result": "rejected_per_sample_cap",
                               "sample_id": sample_id, "upstream_called": False}}
        try:
            out = self.gateway.send(target_key, body=body,
                                    auth_fields=auth_fields)
        except Exception:
            self.enforcer.rollback(sample_id)  # per-item unit returned
            raise
        if out.get("result") == "ok":
            self.enforcer.commit(sample_id)
        else:
            # refused by shared budget / window / deadline: per-item unit back
            self.enforcer.rollback(sample_id)
        return out
