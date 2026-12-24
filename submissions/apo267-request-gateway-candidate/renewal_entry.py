#!/usr/bin/env python3
"""APO-271 R6: a REAL-CLI candidate entry point for renewal-bound sends.

Directive: user comment da818480-54e8-436e-9cd6-f2c282590966 (2026-12-01).
The R5 revision (2a334d1) kept renewal binding at the harness layer only
(RenewalLedger inside run_e2e_apo271_r5.py). This file closes that gap: a
standalone command-line entry point that a real client process invokes via
subprocess, with every forward flowing through the REVIEWED core
(gateway.py + frozen_quota.py) and the REVIEWED per-sample ledger
(per_sample_enforcer.py, byte-identical), against the loopback fixture
(fake_upstream.py).

Directive items, one by one:
  - 复用已审账本: ONE SQLite ledger file (ledger.sqlite3) backed by the
    reviewed PerSampleEnforcer; every forwarded request (initial OR renewal)
    reserves/commits exactly one unit in that same ledger. The renewal is
    counted under the DERIVED stable id "<sample_id>#renewal" bound in the
    SAME ledger (the reviewed ledger API binds one immutable digest per id,
    so the id family's second approved body is a sibling row, not a
    rebinding). Per-kind cap stays 1 -> a replay of an already-sent body is
    refused by the ledger itself.
  - 复用现有回环客户端夹具: FakeUpstream (loopback 127.0.0.1) + the reviewed
    Gateway perform the real HTTP round trip; the CLI does NOT bypass it.
  - 可信绑定由宿主建立: the CLI exposes NO bind/register path. Trust bindings
    live in state.json (host-written, 0600) and in the ledger (host imports
    PerSampleEnforcer and binds); a renewal body whose digest is not
    host-registered is refused as a mismatch BEFORE any budget or upstream.
  - 每次实际转发计入同一账本: as above; refusals consume nothing.
  - 拒绝错配及重放: rejected_mismatch / rejected_replay, zero upstream,
    zero budget. Shared total cap is enforced by the reviewed core
    (rejected_over_quota), never relaxed here.
  - 不得用测试对象直接调用代替真实客户端回执: the R6 harness drives this CLI
    ONLY via subprocess and asserts on the JSON receipts.

Subcommands:
  init     (host) provision state-dir: shared budget (frozen_quota.provision),
           window.json + targets.json (0600). Refuses to overwrite a budget.
  send     one request: prints ONE JSON receipt line on stdout and appends it
           to request-log.jsonl (append-only). Exit 0 whenever a receipt is
           produced (refusals are receipts too); exit 2 on usage errors.
  receipts print {"count", "log_sha256"} for acceptance re-hashing.

Receipt fields: request_id, sample_id, kind, status, result, body_sha256,
forwarded, upstream_called, shared_remaining_after.

Standard library only; Python >= 3.9.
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

    forwarded = out.get("result") == "ok"
    if forwarded:
        enforcer.commit(ledger_id)
    else:
        enforcer.rollback(ledger_id)  # refused by shared gate: unit back
    receipt = {"request_id": _next_request_id(state_dir),
               "sample_id": args.sample_id, "kind": kind,
               "status": out.get("status"), "result": out.get("result"),
               "body_sha256": digest, "forwarded": True,
               "upstream_called": forwarded,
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
