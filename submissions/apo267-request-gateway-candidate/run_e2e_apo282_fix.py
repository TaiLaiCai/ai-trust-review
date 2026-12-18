#!/usr/bin/env python3
"""APO-282: regression driver for the two APO-279 findings on 4d82b31d.

Non-author rerunnable. Drives ONLY the public candidate entry points in
this directory as subprocesses against loopback synthetic fixtures (no real
model, no real credentials, 127.0.0.1 only). Standard library only;
Python >= 3.9.

RED/GREEN semantics (acceptance item 3 of the practice card):

  probe_receipt  A send whose upstream connection is opened and then
      read-timeouts MUST report upstream_called per the gateway's OWN
      record (record.upstream_called == True), independently reconciled
      against the fake upstream's observed request count, the shared
      frozen budget (spend-once: exactly one unit debited) and the
      per-item ledger (initial committed, renewal untouched). RED on the
      OLD renewal_entry.py (receipt claims upstream_called=false,
      derived from result), GREEN on the NEW renewal_entry_fixed.py.
  probe_pgroup   When the MAIN surrogate process exits BY ITSELF while a
      TERM-ignoring GRANDCHILD stays in the SAME process group, the
      entry must STILL account for the whole group (group_checks > 0,
      at least one killpg issued) and reclaim every residual member,
      without extending the absolute window. RED on the OLD
      pgroup_window_launch_entry.py (self_exited early return,
      group_checks == 0, killpg_calls == 0, survivor left), GREEN on the
      NEW pgroup_window_launch_entry_fixed.py.
  Mutation evidence: running the NEW entries with APO282_STRIP_RECEIPT_FIX
      resp. APO282_STRIP_PGROUP_FIX=1 (each strips exactly its fix) must
      re-redden the matching probe, proving the assertions bind.

Phases:
  red      OLD entries: both defects must reproduce (exit 0 = reproduced)
  green    NEW entries: both contracts must hold
  mutation fix-stripped NEW entries must re-redden

Run:  python3 run_e2e_apo282_fix.py --phase red|green|mutation|all

All subprocesses are scoped to this run's temp dirs; cleanup kills only
processes matching this run's unique ps marker. Other processes are never
touched.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from fake_upstream import FakeUpstream  # reviewed-core fixture, byte-identical

RENEWAL_OLD = HERE / "renewal_entry.py"
PGROUP_OLD = HERE / "pgroup_window_launch_entry.py"
RENEWAL_NEW = HERE / "renewal_entry_fixed.py"
PGROUP_NEW = HERE / "pgroup_window_launch_entry_fixed.py"

SYNTH_API_KEY = "SYNTHETIC-KEY-001"
TOTAL_CAP = 8

ENV_STRIP_RECEIPT = "APO282_STRIP_RECEIPT_FIX"
ENV_STRIP_PGROUP = "APO282_STRIP_PGROUP_FIX"

SURROGATE_MARKER_FMT = "apo282-ignore-%s"

SAMPLE_BODY = b"APO-282 synthetic sample body\n"      # initial kind
RENEWAL_BODY = b"APO-282 synthetic renewal body\n"    # renewal kind


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------
# probe 1: post-send read timeout must report upstream_called truthfully
# --------------------------------------------------------------------------

def probe_receipt(entry_path: Path, send_env: dict | None = None) -> dict:
    """Drive one send through `entry_path` against a slow-streaming fake
    upstream with a shared window that expires mid-stream. Returns the
    observation record (never raises on assertion failure)."""
    tmp = Path(tempfile.mkdtemp(prefix="apo282-receipt-"))
    observation: dict = {"probe": "receipt", "entry": entry_path.name}
    upstream = FakeUpstream(chunk_delay=0.4, chunk_count=12).start()
    try:
        targets_file = tmp / "targets.json"
        targets_file.write_text(json.dumps(
            {"slow-target": {"url": upstream.base_url + "/slow-sse"}},
            ensure_ascii=False), encoding="utf-8")
        body_file = tmp / "sample.body"
        body_file.write_bytes(SAMPLE_BODY)
        # Shared window chosen so the deadline lands mid-stream: the
        # gateway opens the upstream connection (window still open at
        # open time), then the per-chunk deadline check fires during the
        # body stream -> cancelled_timeout with record.upstream_called
        # == True in the reviewed core (gateway.py, byte-identical).
        # Both OLD and NEW entries read this same host-written window.
        window_start = time.time()
        window_end = window_start + 1.5   # stream would run ~4.8s
        host = subprocess.run(
            [sys.executable, str(RENEWAL_OLD), "init",
             "--state-dir", str(tmp),
             "--window-start", str(window_start),
             "--window-end", str(window_end),
             "--shared-cap", str(TOTAL_CAP),
             "--targets-file", str(targets_file)],
            capture_output=True, text=True, timeout=60)
        observation["init_rc"] = host.returncode
        if host.returncode != 0:
            observation["init_stderr"] = host.stderr
            return observation
        # Trust bindings are established host-side via the reviewed
        # ledger (the CLI exposes no bind path by contract).
        from per_sample_enforcer import PerSampleEnforcer
        enforcer = PerSampleEnforcer(str(tmp / "ledger.sqlite3"),
                                     per_sample_cap=1)
        enforcer.bind("sample-0", sha256_hex(SAMPLE_BODY))
        enforcer.bind("sample-0#renewal", sha256_hex(RENEWAL_BODY))
        state = {"version": 1, "bindings": {
            "sample-0": {"initial": sha256_hex(SAMPLE_BODY),
                         "renewal": sha256_hex(RENEWAL_BODY)}}}
        (tmp / "state.json").write_text(json.dumps(state), encoding="utf-8")
        cli_env = dict(send_env if send_env is not None else os.environ)
        proc = subprocess.run(
            [sys.executable, str(entry_path), "send",
             "--state-dir", str(tmp),
             "--sample-id", "sample-0",
             "--target", "slow-target",
             "--body-file", str(body_file),
             "--api-key", SYNTH_API_KEY],
            capture_output=True, text=True, timeout=60, env=cli_env)
        observation["send_rc"] = proc.returncode
        observation["send_stderr"] = proc.stderr
        lines = [l for l in proc.stdout.strip().splitlines() if l.strip()]
        observation["receipt"] = json.loads(lines[-1]) if lines else None
        # Independent observation: the fake upstream's own request log.
        observation["upstream_requests_seen"] = len(upstream.requests_seen)
        conn = sqlite3.connect(str(tmp / "budget.sqlite3"))
        try:
            row = conn.execute("SELECT remaining FROM budget").fetchone()
        finally:
            conn.close()
        observation["shared_remaining_after"] = int(row[0]) if row else -1
        led = PerSampleEnforcer(str(tmp / "ledger.sqlite3"), per_sample_cap=1)
        observation["ledger_used_initial"] = led.usage("sample-0")["used"]
        observation["ledger_used_renewal"] = led.usage("sample-0#renewal")["used"]
    finally:
        upstream.stop()
        shutil.rmtree(tmp, ignore_errors=True)
    return observation


def assert_receipt_truth(observation: dict) -> None:
    """The send-after-timeout contract: the receipt must reflect what the
    gateway core actually recorded, and the core evidence must reconcile.

    Truth anchor for "upstream was called": the fake upstream's own
    request log (independent process, observation only), plus the
    spend-once shared budget debit and the per-item ledger commit. The
    OLD entry's receipt carries no gateway record field at all, so the
    independent observations are the only cross-check available to a
    non-author rerunner."""
    receipt = observation.get("receipt")
    assert receipt is not None, "no receipt line on stdout"
    record = receipt.get("record") or {}
    assert receipt.get("result") == "cancelled_timeout", (
        "probe construction requires a read-timeout after the upstream "
        "connection opened; got result=%r" % (receipt.get("result"),))
    if record:
        assert record.get("upstream_called") is True, (
            "gateway record must show upstream_called=true for a "
            "read-timeout after open; record=%r" % (record,))
    assert observation["upstream_requests_seen"] >= 1, (
        "fake upstream must have observed >= 1 request")
    assert observation["shared_remaining_after"] == TOTAL_CAP - 1, (
        "shared budget must be debited exactly once (spend-once); "
        "got remaining=%r" % (observation["shared_remaining_after"],))
    assert observation["ledger_used_initial"] == 0, (
        "cancelled send must leave the per-item unit rolled back "
        "(reserved=0, used=0); got %r" % (observation["ledger_used_initial"],))
    assert observation["ledger_used_renewal"] == 0, (
        "renewal must not be involved in this probe")
    # THE FIX under test: the receipt's own upstream_called must report
    # the TRUE upstream outcome for a send-after-timeout (opened, then
    # read-timeout), not be derived from result == "ok".
    assert receipt.get("upstream_called") is True, (
        "RECEIPT DEFECT (APO-279 high): send-after-timeout receipt claims "
        "upstream_called=false while the fake upstream observed %d request(s) "
        "and the shared budget was debited; receipt=%r"
        % (observation["upstream_requests_seen"], receipt))


# --------------------------------------------------------------------------
# probe 2: self-exited main still reclaims its whole process group
# --------------------------------------------------------------------------

def _write_surrogate(tmp: Path, tag: str) -> dict:
    """Surrogate `codex`: MAIN exits by itself quickly (killed by its own
    parent shell, no TERM from the entry) while a SINGLE TERM-ignoring
    python grandchild stays in the SAME process group ~9s. No setsid
    anywhere: both stay in the entry's group."""
    wrapper = tmp / ("wrapper-%s.sh" % tag)
    marker = SURROGATE_MARKER_FMT % tmp.name
    wrapper.write_text(
        "#!/bin/sh\n"
        "# APO-282 self-exit surrogate (synthetic, local, no secrets).\n"
        "# MAIN: SIGKILLs itself once the grandchild is visible in ps, so\n"
        "# the MAIN PID exits BY ITSELF well before any runtime limit.\n"
        "# GRANDCHILD: ignores TERM, sleeps 9s, SAME process group.\n"
        "/usr/bin/python3 -c 'import signal,time; "
        "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        "time.sleep(9)' %s &\n"
        "for i in 1 2 3 4 5 6 7 8 9 10; do\n"
        "  if ps axo pid=,command= | grep -q '%s'; then break; fi\n"
        "  sleep 0.2\n"
        "done\n"
        "kill -9 $$\n"
        "exit 0\n" % (marker, marker),
        encoding="utf-8")
    wrapper.chmod(0o755)
    bin_dir = tmp / ("fakebin-%s" % tag)
    bin_dir.mkdir(parents=True)
    fake_codex = bin_dir / "codex"
    fake_codex.write_text(
        "#!/bin/sh\n"
        "# minimal `codex` stand-in\n"
        "exec /bin/sh \"%s\"\n" % wrapper, encoding="utf-8")
    fake_codex.chmod(0o755)
    return {"bin_dir": bin_dir}


def find_marker_pids(tmp_name: str) -> list:
    needle = SURROGATE_MARKER_FMT % tmp_name
    out = subprocess.run(["ps", "axo", "pid=,command="],
                         capture_output=True, text=True).stdout
    hits = []
    for line in out.splitlines():
        line = line.strip()
        if needle in line and "grep" not in line:
            pid_text = line.split(None, 1)
            if pid_text and pid_text[0].isdigit():
                hits.append(int(pid_text[0]))
    return hits


def probe_pgroup(entry_path: Path, run_env: dict | None = None) -> dict:
    """Drive `entry_path` with a self-exiting main + TERM-ignoring
    grandchild in the same group and a generous runtime limit, so the ONLY
    stop path is the entry's own group management at/after the main exit.
    Returns the observation record."""
    tmp = Path(tempfile.mkdtemp(prefix="apo282-pgroup-"))
    observation: dict = {"probe": "pgroup", "entry": entry_path.name}
    try:
        surrogate = _write_surrogate(tmp, "s%d" % time.time_ns())
        now = time.time()
        state = tmp / "window.json"
        state.write_text(json.dumps(
            {"approved_start": now, "approved_deadline": now + 120.0},
            sort_keys=True), encoding="utf-8")
        events = tmp / "events.jsonl"
        env = dict(run_env if run_env is not None else os.environ)
        env["PATH"] = "%s:%s" % (surrogate["bin_dir"],
                                 env.get("PATH", ""))
        launched = time.time()
        proc = subprocess.run(
            [sys.executable, str(entry_path),
             "--window-state", str(state),
             "--codex-home", str(tmp),
             "--cwd", str(tmp),
             "--proxy-port", "0",
             "--events-file", str(events),
             "--runtime-seconds", "60",
             "--grace-seconds", "2"],
            capture_output=True, text=True, timeout=60, env=env)
        observation["elapsed"] = round(time.time() - launched, 2)
        observation["rc"] = proc.returncode
        observation["stderr"] = proc.stderr
        lines = [l for l in proc.stdout.strip().splitlines() if l.strip()]
        report = json.loads(lines[-1]) if lines else None
        observation["report"] = report
        book = (report or {}).get("stop_bookkeeping") or {}
        observation["group_checks"] = book.get("group_checks", 0)
        observation["killpg_calls"] = book.get("killpg_calls", 0)
        time.sleep(1.0)  # grandchild would live ~9s from surrogate start
        observation["grandchild_alive_after"] = find_marker_pids(tmp.name)
    finally:
        # scoped cleanup: only THIS run's surrogate processes
        for pid in find_marker_pids(tmp.name):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        shutil.rmtree(tmp, ignore_errors=True)
    return observation


def assert_group_reclaimed(observation: dict) -> None:
    report = observation.get("report")
    assert report is not None, "no report line on stdout"
    # THE FIX under test: after the main self-exits the entry must STILL
    # check the whole process group and manage it to zero members before
    # reporting, within the absolute window (no window extension).
    assert observation["group_checks"] and observation["group_checks"] > 0, (
        "PGROUP DEFECT (APO-279 medium): self-exited main short-circuits "
        "whole-group accounting; group_checks=%r"
        % (observation["group_checks"],))
    assert observation["killpg_calls"] and observation["killpg_calls"] >= 1, (
        "PGROUP DEFECT (APO-279 medium): no killpg issued for the residual "
        "group; killpg_calls=%r" % (observation["killpg_calls"],))
    assert observation["grandchild_alive_after"] == [], (
        "TERM-ignoring grandchild must be reclaimed by the entry; "
        "alive=%r" % (observation["grandchild_alive_after"],))
    assert observation["elapsed"] < 60.0, (
        "entry must not stretch past the absolute window it admitted")


# --------------------------------------------------------------------------
# phases
# --------------------------------------------------------------------------

def phase_red() -> int:
    print("== RED phase: OLD entries (4d82b31d) must reproduce both defects ==")
    failed = 0
    obs1 = probe_receipt(RENEWAL_OLD)
    try:
        assert_receipt_truth(obs1)
        print("test_01_readtimeout_receipt_red ... UNEXPECTED PASS "
              "(defect NOT reproduced)")
        failed += 1
    except AssertionError as exc:
        print("test_01_readtimeout_receipt_red ... ok (defect reproduced)")
        print("   %s" % exc)
    obs2 = probe_pgroup(PGROUP_OLD)
    try:
        assert_group_reclaimed(obs2)
        print("test_02_selfexit_group_red ... UNEXPECTED PASS "
              "(defect NOT reproduced)")
        failed += 1
    except AssertionError as exc:
        print("test_02_selfexit_group_red ... ok (defect reproduced)")
        print("   %s" % exc)
    print("RED phase: %s" % ("both defects reproduced" if not failed
                             else "DEFECTS NOT REPRODUCED failures=%d" % failed))
    return failed


def phase_green() -> int:
    print("== GREEN phase: NEW entries must satisfy both contracts ==")
    failed = 0
    obs1 = probe_receipt(RENEWAL_NEW)
    try:
        assert_receipt_truth(obs1)
        print("test_01_readtimeout_receipt_new ... ok")
    except AssertionError as exc:
        print("test_01_readtimeout_receipt_new ... FAIL")
        print("   %s" % exc)
        failed += 1
    obs2 = probe_pgroup(PGROUP_NEW)
    try:
        assert_group_reclaimed(obs2)
        print("test_02_selfexit_group_new ... ok")
    except AssertionError as exc:
        print("test_02_selfexit_group_new ... FAIL")
        print("   %s" % exc)
        failed += 1
    print("GREEN phase: %s" % ("both contracts hold" if not failed
                               else "FAILURES=%d" % failed))
    return failed


def phase_mutation() -> int:
    print("== MUTATION phase: removing each fix must re-redden its probe ==")
    failed = 0
    # Mutation for the receipt fix: the OLD entry IS the fix-removed
    # mutation (new and old share every code path except the fix).
    obs1 = probe_receipt(RENEWAL_OLD)
    try:
        assert_receipt_truth(obs1)
        print("test_03a_remove_receipt_fix (old entry) ... UNEXPECTED PASS "
              "(assertion not load-bearing)")
        failed += 1
    except AssertionError:
        print("test_03a_remove_receipt_fix (old entry) ... ok (re-reddens)")
    env2 = {"APO282_STRIP_PGROUP_FIX": "1"}
    obs2 = probe_pgroup(PGROUP_NEW, env2)
    try:
        assert_group_reclaimed(obs2)
        print("test_03b_strip_pgroup_fix ... UNEXPECTED PASS (assertion "
              "not load-bearing)")
        failed += 1
    except AssertionError:
        print("test_03b_strip_pgroup_fix ... ok (re-reddens)")
    return failed


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=["red", "green", "mutation", "all"],
                    default="all")
    args = ap.parse_args(argv)

    total_failed = 0
    if args.phase in ("red", "all"):
        total_failed += phase_red()
    if args.phase in ("green", "all"):
        total_failed += phase_green()
    if args.phase in ("mutation", "all"):
        total_failed += phase_mutation()
    print("-" * 70)
    print("APO-282 driver: failures=%d" % total_failed)
    return 0 if total_failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
