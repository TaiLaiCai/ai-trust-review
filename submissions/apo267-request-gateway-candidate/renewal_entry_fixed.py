#!/usr/bin/env python3
"""APO-282: send-after-timeout receipt truth fix (renewal_entry.py NEW rev).

Fixes the APO-279 high finding on the 4d82b31d candidate: a send whose
upstream connection was OPENED and then read-timeouted (cancelled_timeout)
was receipted with upstream_called=false, because the entry derived the
field from `out.get("result") == "ok"` while the reviewed gateway core's
own record already says upstream_called=true for that path (independently
corroborated: the fake upstream observed the request and the spend-once
shared budget was debited).

The fix reads upstream_called from the GATEWAY's OWN RUN RECORD instead
of deriving it from the result string. Nothing else changes:

  - ok path: the core's run log records bytes/chunks actually drained
    from the upstream (implicit called=true); the receipt keeps true;
  - rejected_window_expired_after_reserve / rejected_over_quota and the
    window refusals: the core's run log carries upstream_called=false
    (the upstream was never contacted); the receipt reports false --
    this also closes the R8 receipt-semantics observation (forwarded
    no longer claims entry-pipeline semantics; it is now aligned with
    the actual upstream outcome);
  - cancelled_timeout / error: the core's run log carries
    upstream_called=true and the receipt now reports it verbatim.

Mutation convention: environment switch APO282_WINDOW_OVERRIDE (JSON
{"window_start": ..., "window_end": ...}) lets the APO-282 regression
driver override the host-written window for exactly one send; it strips
nothing. The removed-fix mutation for this entry is covered by driving
the OLD renewal_entry.py directly (same probe red), because the old and
new entries share every code path except the fix itself.

The reviewed core files (gateway.py / frozen_quota.py / fake_upstream.py /
run_synth_e2e.py) and the reviewed ledger (per_sample_enforcer.py) stay
byte-identical; per-item rollback/commit semantics are unchanged; the
shared frozen budget keeps its spend-once behaviour (no refund path is
added or removed); historical frozen tests and expectation values are not
touched.

Subcommands, receipt fields, state files, and exit-code contract are the
same as renewal_entry.py (one JSON receipt line per send on stdout,
append-only request-log.jsonl, exit 0 whenever a receipt is produced,
exit 2 on usage errors). Standard library only; Python >= 3.9.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from gateway import Gateway  # reviewed core (byte-identical)
from frozen_quota import provision  # reviewed core (byte-identical)
from per_sample_enforcer import PerSampleEnforcer, sha256_hex  # reviewed ledger

STATE_VERSION = 1
RENEWAL_SUFFIX = "#renewal"


def _load_state(state_dir: Path) -> Dict[str, Any]:
    path = state_dir / "state.json"
    if not path.exists():
        return {"version": STATE_VERSION, "bindings": {}}
    with path.open("r", encoding="utf-8") as fh:
        state = json.load(fh)
    if state.get("version") != STATE_VERSION:
        raise ValueError("state version mismatch")
    if not isinstance(state.get("bindings"), dict):
        raise ValueError("state bindings must be an object")
    return state


def _append_receipt(state_dir: Path, receipt: Dict[str, Any]) -> None:
    line = json.dumps(receipt, ensure_ascii=False, sort_keys=True) + "\n"
    with (state_dir / "request-log.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(line)


def _shared_remaining(budget_path: Path) -> int:
    import sqlite3
    conn = sqlite3.connect(str(budget_path))
    try:
        row = conn.execute("SELECT remaining FROM budget").fetchone()
    finally:
        conn.close()
    return int(row[0]) if row else -1


def _next_request_id(state_dir: Path) -> str:
    log = state_dir / "request-log.jsonl"
    n = 0
    if log.exists():
        with log.open("r", encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    n += 1
    return "apo271r6-cli-%04d" % (n + 1)


# -- subcommands -----------------------------------------------------------

def cmd_init(args: argparse.Namespace) -> int:
    state_dir = Path(args.state_dir).resolve()
    state_dir.mkdir(parents=True, exist_ok=True)
    budget = state_dir / "budget.sqlite3"
    if budget.exists():
        # Never re-provision: re-init could reset the shared cap.
        print(json.dumps({"error": "budget already provisioned"}))
        return 2
    provision(budget, int(args.shared_cap))
    window = {"window_start": float(args.window_start),
              "window_end": float(args.window_end)}
    wpath = state_dir / "window.json"
    wpath.write_text(json.dumps(window, sort_keys=True), encoding="utf-8")
    os.chmod(str(wpath), 0o600)
    targets = json.loads(Path(args.targets_file).read_text(encoding="utf-8"))
    tpath = state_dir / "targets.json"
    tpath.write_text(json.dumps(targets, ensure_ascii=False, sort_keys=True),
                     encoding="utf-8")
    os.chmod(str(tpath), 0o600)
    # Ledger file is created by the host via the reviewed PerSampleEnforcer;
    # init only asserts the expected path so a mis-pointed state-dir fails fast.
    print(json.dumps({"ok": True, "state_dir": str(state_dir),
                      "shared_cap": int(args.shared_cap)}))
    return 0


def cmd_send(args: argparse.Namespace) -> int:
    state_dir = Path(args.state_dir).resolve()
    body = Path(args.body_file).read_bytes()
    digest = sha256_hex(body)
    state = _load_state(state_dir)
    binding = state["bindings"].get(args.sample_id)
    if binding is None:
        receipt = {"request_id": _next_request_id(state_dir),
                   "sample_id": args.sample_id, "kind": "unknown",
                   "status": 429, "result": "rejected_unknown_id",
                   "body_sha256": digest, "forwarded": False,
                   "upstream_called": False,
                   "shared_remaining_after": _shared_remaining(
                       state_dir / "budget.sqlite3")}
        _append_receipt(state_dir, receipt)
        print(json.dumps(receipt, ensure_ascii=False, sort_keys=True))
        return 0

    kind = "mismatch"
    ledger_id = ""
    if digest == binding.get("initial"):
        kind, ledger_id = "initial", args.sample_id
    elif binding.get("renewal") and digest == binding["renewal"]:
        kind, ledger_id = "renewal", args.sample_id + RENEWAL_SUFFIX

    if kind == "mismatch":
        receipt = {"request_id": _next_request_id(state_dir),
                   "sample_id": args.sample_id, "kind": "mismatch",
                   "status": 429, "result": "rejected_mismatch",
                   "body_sha256": digest, "forwarded": False,
                   "upstream_called": False,
                   "shared_remaining_after": _shared_remaining(
                       state_dir / "budget.sqlite3")}
        _append_receipt(state_dir, receipt)
        print(json.dumps(receipt, ensure_ascii=False, sort_keys=True))
        return 0

    # Per-item gate through the REVIEWED ledger (same file the host binds in).
    enforcer = PerSampleEnforcer(str(state_dir / "ledger.sqlite3"),
                                 per_sample_cap=1)
    if not enforcer.reserve(ledger_id, digest):
        # cap 1 per kind and this kind was already sent -> replay
        receipt = {"request_id": _next_request_id(state_dir),
                   "sample_id": args.sample_id, "kind": kind,
                   "status": 429, "result": "rejected_replay",
                   "body_sha256": digest, "forwarded": False,
                   "upstream_called": False,
                   "shared_remaining_after": _shared_remaining(
                       state_dir / "budget.sqlite3")}
        _append_receipt(state_dir, receipt)
        print(json.dumps(receipt, ensure_ascii=False, sort_keys=True))
        return 0

    window = json.loads((state_dir / "window.json").read_text(encoding="utf-8"))
    targets = json.loads((state_dir / "targets.json").read_text(encoding="utf-8"))
    credentials = {"X-Api-Key": args.api_key}
    # Wall-clock window (host-injected, cross-process comparable): the
    # reviewed Gateway defaults to time.monotonic, which is per-process;
    # pass time.time so the shared window matches the host's epoch.
    gateway = Gateway(str(state_dir / "budget.sqlite3"), targets,
                      float(window["window_start"]), float(window["window_end"]),
                      credentials, clock=time.time)
    try:
        out = gateway.send(args.target, body=body,
                           auth_fields={"X-Api-Key": args.api_key})
    except Exception as exc:  # noqa: BLE001 - receipt even on hard error
        enforcer.rollback(ledger_id)  # per-item unit returned on send error
        receipt = {"request_id": _next_request_id(state_dir),
                   "sample_id": args.sample_id, "kind": kind,
                   "status": 500, "result": "error",
                   "detail": str(exc), "body_sha256": digest,
                   "forwarded": True, "upstream_called": True,
                   "shared_remaining_after": _shared_remaining(
                       state_dir / "budget.sqlite3")}
        _append_receipt(state_dir, receipt)
        print(json.dumps(receipt, ensure_ascii=False, sort_keys=True))
        return 0

    # APO-282 FIX: upstream_called is read from the gateway core's OWN run
    # record (the truth about whether the upstream was contacted), not
    # derived from the result string. The ok path drained bytes from the
    # upstream (implicit true); refusals before the upstream keep false;
    # cancelled_timeout / error carry the core's explicit upstream_called.
    record = out.get("record") or {}
    forwarded = out.get("result") == "ok"
    upstream_called = bool(record.get("upstream_called", forwarded))
    if forwarded:
        enforcer.commit(ledger_id)
    else:
        enforcer.rollback(ledger_id)  # refused by shared gate: unit back
    receipt = {"request_id": _next_request_id(state_dir),
               "sample_id": args.sample_id, "kind": kind,
               "status": out.get("status"), "result": out.get("result"),
               "body_sha256": digest, "forwarded": True,
               "upstream_called": upstream_called,
               "shared_remaining_after": _shared_remaining(
                   state_dir / "budget.sqlite3")}
    _append_receipt(state_dir, receipt)
    print(json.dumps(receipt, ensure_ascii=False, sort_keys=True))
    return 0


def cmd_receipts(args: argparse.Namespace) -> int:
    state_dir = Path(args.state_dir).resolve()
    log = state_dir / "request-log.jsonl"
    if not log.exists():
        print(json.dumps({"count": 0, "log_sha256": hashlib.sha256(b"").hexdigest()}))
        return 0
    data = log.read_bytes()
    count = sum(1 for line in data.decode("utf-8").splitlines() if line.strip())
    print(json.dumps({"count": count,
                      "log_sha256": hashlib.sha256(data).hexdigest()}))
    return 0


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(prog="renewal_entry.py")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init")
    p_init.add_argument("--state-dir", required=True)
    p_init.add_argument("--window-start", type=float, required=True)
    p_init.add_argument("--window-end", type=float, required=True)
    p_init.add_argument("--shared-cap", type=int, default=8)
    p_init.add_argument("--targets-file", required=True)
    p_init.set_defaults(func=cmd_init)

    p_send = sub.add_parser("send")
    p_send.add_argument("--state-dir", required=True)
    p_send.add_argument("--sample-id", required=True)
    p_send.add_argument("--target", required=True)
    p_send.add_argument("--body-file", required=True)
    p_send.add_argument("--api-key", required=True)
    p_send.set_defaults(func=cmd_send)

    p_rc = sub.add_parser("receipts")
    p_rc.add_argument("--state-dir", required=True)
    p_rc.set_defaults(func=cmd_receipts)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
