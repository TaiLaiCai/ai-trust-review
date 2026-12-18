#!/usr/bin/env python3
"""APO-282: self-exit residual-group reclamation (pgroup_window_launch_entry NEW rev).

Fixes the APO-279 medium finding on the 4d82b31d candidate
(pgroup_window_launch_entry.py): when the MAIN codex process exits BY
ITSELF (outcome=self_exited), the entry returned immediately with
escalation=none and zero group accounting -- a TERM-ignoring GRANDCHILD
left in the SAME process group by the session survived unmanaged. The
stop section (outcome=time_limited_stop) already does whole-group
reclamation; only the self-exit path lacked it.

The fix keeps the R12/R13 absolute-window contract verbatim (host-written
window state; too-early/expired refusal; runtime clamped to the deadline
remainder; state read-only so a restart cannot extend the window; the
window is NEVER extended -- all self-exit management below happens within
the already-admitted session horizon plus the same TERM grace the stop
path already uses) and adds, on the self-exit path:

  - poll the ENTIRE process group (ps pgid, zombies excluded) until every
    residual member has exited OR the grace budget elapses;
  - if any member survives the grace, killpg SIGKILL the whole group and
    re-verify the drain (survivors after kill are reported honestly);
  - every observation is recorded: group_checks (number of whole-group
    ps polls), killpg_calls (signal calls issued), members at self-exit,
    survivors, and whether the drain completed. escalation stays "none"
    for a clean drain and records the kill level otherwise.

Environment switch APO282_STRIP_PGROUP_FIX=1 removes exactly this fix
(mutation testing for the APO-282 regression driver); the variable is
honoured ONLY by this test harness convention and never set in生产.

Everything else is byte-equivalent to the frozen R13 entry. It configures
nothing, binds nothing, holds no secrets: all session config is written
by the CALLER, exactly as in R7-R13. Loopback only, synthetic data only,
no real model, no real credentials. Standard library only; Python >= 3.9.

Usage:
  python3 pgroup_window_launch_entry_fixed.py --window-state PATH \
      --codex-home DIR --cwd DIR --proxy-port N --events-file PATH \
      --runtime-seconds S [--grace-seconds S]

Exit codes: 0 session self-exited within the limit (group now fully
accounted); 3 stop report fired (time-limited stop inside the window);
2 refused (too early / expired / usage error).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import time

PROMPT = ("Use the s1_evidence skill_view tool with path=contract.md. "
          "Then report the tool's JSON result verbatim, nothing else.")

# R10/R11/R12-proven default grace, verbatim.
TERM_GRACE_SECONDS = 5.0

REFUSAL_RC = 2

# Grace-end polling resolution for the whole-group check.
GROUP_POLL_SECONDS = 0.1
# After a SIGKILL, how long we wait for the group to drain before we report
# survivors honestly (they are then the caller's evidence, not ours to hide).
KILL_DRAIN_SECONDS = 5.0

# APO-282 mutation switch (test-harness convention, never set in
# production): setting it removes the self-exit reclamation fix and
# restores the frozen self-exit behaviour verbatim.
STRIP_FIX_ENV = "APO282_STRIP_PGROUP_FIX"


def which_codex() -> str:
    return shutil.which("codex") or ""


def _refuse(reason: str, detail: dict) -> int:
    print(json.dumps(
        {"entry": "pgroup_window_launch_entry_fixed.py", "outcome": "refused",
         "refusal_reason": reason, **detail}, sort_keys=True))
    return REFUSAL_RC


def group_members(pgid: int) -> list:
    """Live PIDs whose process group is `pgid` (whole-group check).

    Zombies are EXCLUDED: on macOS a reaped-by-us-but-not-parent wait()ed
    child stays `Z <defunct>` in ps, keeps its pid/pgid, receives no signals
    (kill -> EPERM even from the parent), and would otherwise look like a
    survivor, wrongly forcing the SIGKILL rung (and crash on killpg EPERM).
    """
    out = subprocess.run(["ps", "axo", "pid=,pgid=,stat="],
                         capture_output=True, text=True).stdout
    members = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[0].isdigit() and parts[1].isdigit():
            if int(parts[1]) == pgid and not parts[2].startswith("Z"):
                members.append(int(parts[0]))
    return members


def wait_group_gone(pgid: int, timeout: float) -> tuple:
    """Poll until the group drains or `timeout` elapses.

    Returns (all_gone, survivors_at_deadline, waited_seconds).
    """
    deadline = time.time() + timeout
    while True:
        members = group_members(pgid)
        if not members:
            return True, [], time.time() - (deadline - timeout)
        if time.time() >= deadline:
            return False, members, timeout
        time.sleep(GROUP_POLL_SECONDS)


def main() -> int:
    ap = argparse.ArgumentParser(
        description="APO-271 R13 process-group-aware absolute-window host "
                    "launch entry: R12 window contract (too-early/expired "
                    "refusal, runtime clamped to deadline remainder, "
                    "restart cannot extend) + whole-group reclamation "
                    "(grace-end check covers the ENTIRE process group; "
                    "SIGKILL fires even if the main PID already exited).")
    ap.add_argument("--window-state", required=True,
                    help="host-written window state JSON "
                         "({approved_start, approved_deadline} epoch sec); "
                         "read-only for the entry")
    ap.add_argument("--codex-home", required=True,
                    help="dedicated CODEX_HOME for this session")
    ap.add_argument("--cwd", required=True, help="session working directory")
    ap.add_argument("--proxy-port", type=int, required=True,
                    help="port of the loopback model quota proxy (R9 entry)")
    ap.add_argument("--events-file", required=True,
                    help="path for the codex --json event stream")
    ap.add_argument("--runtime-seconds", type=float, required=True,
                    help="per-run wall-clock limit request; EFFECTIVE limit "
                         "is min(this, deadline - now)")
    ap.add_argument("--grace-seconds", type=float, default=TERM_GRACE_SECONDS,
                    help="SIGTERM grace before the whole-group SIGKILL "
                         "escalation")
    args = ap.parse_args()

    exe = which_codex()
    if not exe:
        return _refuse("codex_missing", {"codex_binary": "not on PATH"})

    # Window state: host-written once; the entry reads it, never writes it.
    try:
        with open(args.window_state, "r", encoding="utf-8") as fh:
            window = json.load(fh)
        approved_start = float(window["approved_start"])
        approved_deadline = float(window["approved_deadline"])
    except (OSError, ValueError, KeyError) as exc:
        return _refuse("window_state_invalid",
                       {"window_state": str(args.window_state),
                        "error": str(exc)})

    now = time.time()
    if now < approved_start:
        return _refuse("too_early", {
            "now": now, "approved_start": approved_start,
            "approved_deadline": approved_deadline,
            "seconds_before_start": round(approved_start - now, 3)})
    if now >= approved_deadline:
        return _refuse("expired", {
            "now": now, "approved_start": approved_start,
            "approved_deadline": approved_deadline,
            "seconds_after_deadline": round(now - approved_deadline, 3)})

    remaining = approved_deadline - now
    effective_runtime = min(args.runtime_seconds, remaining)
    runtime_clamped = effective_runtime < args.runtime_seconds

    env = dict(os.environ)
    env["CODEX_HOME"] = args.codex_home
    with open(args.events_file, "w", encoding="utf-8") as out:
        proc = subprocess.Popen(
            [exe, "exec", "--skip-git-repo-check", "--json", PROMPT],
            cwd=args.cwd, env=env,
            stdout=out, stderr=subprocess.DEVNULL,
            start_new_session=True)  # own process group -> killpg reaches all
    started = time.time()
    pgid = os.getpgid(proc.pid)  # captured once; group id survives main exit

    # Time-limited stop: wall clock against the CLAMPED limit; the absolute
    # deadline cannot be crossed because effective <= remaining.
    while True:
        if proc.poll() is not None:
            outcome = "self_exited"
            break
        if time.time() - started >= effective_runtime:
            outcome = "time_limited_stop"
            break
        time.sleep(0.05)

    escalation = "none"
    stop_bookkeeping: dict = {}
    if outcome == "self_exited" and not os.environ.get(STRIP_FIX_ENV):
        # APO-282 FIX: a self-exited main does NOT end group
        # responsibility. Whole-group accounting and reclamation, bounded
        # by the SAME grace budget the stop path already uses; the
        # absolute window itself is never extended.
        group_checks = 0
        killpg_calls = 0
        at_self_exit = group_members(pgid)
        stop_bookkeeping["group_members_at_self_exit"] = at_self_exit
        stop_bookkeeping["group_size_at_self_exit"] = len(at_self_exit)
        grace_deadline = time.time() + args.grace_seconds
        survivors: list = at_self_exit
        drained = not survivors
        while not drained:
            group_checks += 1
            members = group_members(pgid)
            if not members:
                drained = True
                survivors = []
                break
            if time.time() >= grace_deadline:
                survivors = members
                break
            time.sleep(GROUP_POLL_SECONDS)
        group_checks += 1  # the terminating observation
        stop_bookkeeping["group_checks"] = group_checks
        stop_bookkeeping["grace_waited_seconds"] = round(
            min(args.grace_seconds,
                max(0.0, args.grace_seconds
                    - max(0.0, grace_deadline - time.time()))), 2)
        if drained:
            stop_bookkeeping["survivors_after_grace"] = []
            stop_bookkeeping["self_exit_drain"] = "group_drained"
        else:
            killpg_calls += 1
            os.killpg(pgid, signal.SIGKILL)
            kill_gone, kill_survivors, kill_waited = wait_group_gone(
                pgid, KILL_DRAIN_SECONDS)
            escalation = "sigkill_self_exit_cleanup"
            stop_bookkeeping["killpg_calls"] = killpg_calls
            stop_bookkeeping["killed_after_self_exit_grace"] = survivors
            stop_bookkeeping["kill_drain_seconds"] = round(kill_waited, 2)
            stop_bookkeeping["survivors_after_kill"] = kill_survivors
            stop_bookkeeping["self_exit_drain"] = (
                "group_drained" if kill_gone else "survivors_reported")
        stop_bookkeeping["killpg_calls"] = killpg_calls
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass  # main PID bookkeeping is best-effort; group is the contract

    if outcome == "time_limited_stop":
        at_term = group_members(pgid)
        stop_bookkeeping["group_members_at_term"] = at_term
        stop_bookkeeping["group_size_at_term"] = len(at_term)
        os.killpg(pgid, signal.SIGTERM)
        # Track whether the MAIN pid exits at ANY point during the grace
        # window (not only synchronously after killpg -- a just-TERMed
        # process needs a moment to die, so a single immediate poll races).
        main_exited_in_grace = proc.poll() is not None
        grace_deadline = time.time() + args.grace_seconds
        survivors: list = []
        waited = 0.0
        while True:
            if proc.poll() is not None:
                main_exited_in_grace = True
            members = group_members(pgid)
            if not members:
                gone = True
                survivors = []
                waited = args.grace_seconds - max(
                    0.0, grace_deadline - time.time())
                break
            if time.time() >= grace_deadline:
                gone = False
                survivors = members
                waited = args.grace_seconds
                break
            time.sleep(GROUP_POLL_SECONDS)
        stop_bookkeeping["main_exited_within_grace"] = main_exited_in_grace
        stop_bookkeeping["grace_waited_seconds"] = round(waited, 2)
        stop_bookkeeping["survivors_after_grace"] = survivors
        if gone:
            # ONLY NOW is "sigterm_sufficient" true -- whole group, not
            # just the main PID.
            escalation = "sigterm_sufficient"
        else:
            os.killpg(pgid, signal.SIGKILL)
            kill_gone, kill_survivors, kill_waited = wait_group_gone(
                pgid, KILL_DRAIN_SECONDS)
            escalation = ("sigkill_after_grace_%ds"
                          % int(args.grace_seconds))
            stop_bookkeeping["killed_after_grace"] = survivors
            stop_bookkeeping["kill_drain_seconds"] = round(kill_waited, 2)
            stop_bookkeeping["survivors_after_kill"] = kill_survivors
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass  # main PID bookkeeping is best-effort; group is the contract

    report = {
        "entry": "pgroup_window_launch_entry_fixed.py",
        "outcome": outcome,                 # self_exited | time_limited_stop
        "runtime_exceeded": outcome == "time_limited_stop",
        "runtime_seconds": round(time.time() - started, 2),
        "requested_runtime_seconds": args.runtime_seconds,
        "effective_runtime_seconds": round(effective_runtime, 3),
        "runtime_clamped": runtime_clamped,
        "window_remaining_at_admit": round(remaining, 3),
        "limit_seconds": effective_runtime,
        "escalation": escalation,           # none | sigterm_sufficient | sigkill_after_grace_Ns
        "codex_rc": proc.returncode,
        "events_file": str(args.events_file),
        "approved_start": approved_start,
        "approved_deadline": approved_deadline,
        "process_group_id": pgid,
        "stop_bookkeeping": stop_bookkeeping,
    }
    print(json.dumps(report, sort_keys=True))
    return 3 if outcome == "time_limited_stop" else (
        0 if outcome == "self_exited" else 2)


if __name__ == "__main__":
    sys.exit(main())
