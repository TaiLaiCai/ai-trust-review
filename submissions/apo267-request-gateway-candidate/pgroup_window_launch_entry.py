#!/usr/bin/env python3
"""APO-271 R13: process-group-aware absolute-window host launch entry.

Directive chain: after accepted R12 23eca8e, Pi's probe (APO-195 receipt
0bbdabda, report SHA256 66c53153a19aafc3287eec9cdf5dfcab2bc4b58790962aa444cd16f9dc15c97e,
directives 23b74294 / 94a5b086) exposed a real reclamation defect in
window_launch_entry.py: when the MAIN codex process exits within the SIGTERM
grace, the entry reported escalation=sigterm_sufficient and returned rc 3
while TERM-IGNORING group grandchildren stayed alive (~20s). Root cause:
`proc.wait(timeout=grace)` watches ONLY the main PID, so the SIGKILL rung of
the escalation ladder could never fire while any grandchild lived.

pgroup_window_launch_entry.py is a NEW file. It keeps the R12 absolute-window
contract verbatim (host-written window state; too-early/expired refusal;
runtime clamped to the deadline remainder; state read-only so a restart
cannot extend the window) and replaces the stop section with WHOLE-GROUP
reclamation:

  - at the effective limit: SIGTERM the process group;
  - during the grace window: poll the ENTIRE group (ps axo pid,pgid) until
    every member has exited -- NOT just the main PID;
  - at grace end: if ANY member survives (even with the main PID long gone)
    SIGKILL the whole group, then verify the group drains;
  - the escalation level and per-PID bookkeeping (group size at term,
    survivors after grace, killed pids, survivors after kill) are recorded,
    never assumed; a bare "sigterm_sufficient" is only reported when the
    WHOLE group exited inside the grace window.

It configures nothing, binds nothing, holds no secrets: all session config
is written by the CALLER, exactly as in R7-R12. Loopback only, synthetic
data only, no real model, no real credentials. Standard library only;
Python >= 3.9.

Usage:
  python3 pgroup_window_launch_entry.py --window-state PATH --codex-home DIR \
      --cwd DIR --proxy-port N --events-file PATH --runtime-seconds S \
      [--grace-seconds S]

Exit codes: 0 session self-exited within the limit; 3 stop report fired
(time-limited stop inside the window); 2 refused (too early / expired /
usage error).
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


def which_codex() -> str:
    return shutil.which("codex") or ""


def _refuse(reason: str, detail: dict) -> int:
    print(json.dumps(
        {"entry": "pgroup_window_launch_entry.py", "outcome": "refused",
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
        "entry": "pgroup_window_launch_entry.py",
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
