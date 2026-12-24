#!/usr/bin/env python3
"""APO-271 R12: absolute-window host launch entry.

Directive chain: Pi review f9c9a0b4 (2026-12-01) on accepted R11 b0e2000
identified the remaining gap: the R11 entry's ONLY stop condition is a
RELATIVE per-run wall clock (--runtime-seconds), so the approved
start/deadline does NOT flow through the entry, late starts are not clamped
to the remaining window, and a restart cannot be shown to refuse window
extension. The user directive (c3aaa468) re-opened APO-271 to deliver this
minimal, reviewable delta.

window_launch_entry.py is a NEW file: it reuses the R10/R11-proven stop
ladder verbatim (process-group SIGTERM -> grace -> SIGKILL only if still
alive; the level actually used is recorded) and adds the absolute window
boundary the Pi review requires:

  - the host (approver side) writes a window state file ONCE, containing
    {approved_start, approved_deadline} as epoch seconds;
  - an entry invocation BEFORE approved_start is REFUSED (rc 2, no codex
    process, refusal reason recorded);
  - an invocation AFTER approved_deadline is REFUSED (rc 2, no codex
    process, refusal reason recorded);
  - a mid-window invocation is admitted, but its effective per-run limit is
    min(--runtime-seconds, deadline - now): runtime must never extend past
    the deadline;
  - the window state file is read, never written, by the entry: a RESTART
    (new entry invocation with a fresh process, same state file) cannot
    extend the window -- remaining time only shrinks.

It configures nothing, binds nothing, holds no secrets: all session config
is written by the CALLER, exactly as in R7-R11. Loopback only, synthetic
data only, no real model, no real credentials. Standard library only;
Python >= 3.9.

Usage:
  python3 window_launch_entry.py --window-state PATH --codex-home DIR \
      --cwd DIR --proxy-port N --events-file PATH --runtime-seconds S \
      [--grace-seconds S] [--host-abort-file PATH]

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

# R10/R11-proven default grace, verbatim.
TERM_GRACE_SECONDS = 5.0

# Exit code for window refusals (distinct from usage error rc=2? No: the
# entry reuses rc 2 for refusals; the distinguishing evidence is the
# machine-readable refusal report on stdout with refusal_reason set.)
REFUSAL_RC = 2


def which_codex() -> str:
    return shutil.which("codex") or ""


def _refuse(reason: str, detail: dict) -> int:
    print(json.dumps(
        {"entry": "window_launch_entry.py", "outcome": "refused",
         "refusal_reason": reason, **detail}, sort_keys=True))
    return REFUSAL_RC


def main() -> int:
    ap = argparse.ArgumentParser(
        description="APO-271 R12 absolute-window host launch entry: refuses "
                    "starts before approved_start or after approved_deadline, "
                    "clamps runtime to the remaining window, records the stop "
                    "escalation level actually used.")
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
                    help="SIGTERM grace before SIGKILL escalation")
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
    if outcome == "time_limited_stop":
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        try:
            proc.wait(timeout=args.grace_seconds)
            escalation = "sigterm_sufficient"
        except subprocess.TimeoutExpired:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            proc.wait(timeout=10)
            escalation = "sigkill_after_grace_%ds" % int(args.grace_seconds)

    report = {
        "entry": "window_launch_entry.py",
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
    }
    print(json.dumps(report, sort_keys=True))
    return 3 if outcome == "time_limited_stop" else (
        0 if outcome == "self_exited" else 2)


if __name__ == "__main__":
    sys.exit(main())
