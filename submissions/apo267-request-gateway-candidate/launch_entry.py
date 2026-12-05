#!/usr/bin/env python3
"""APO-271 R11: deliverable host launch entry with per-run time-limited stop.

R10 (run_e2e_apo271_r10.py test_03) proved the deadline semantics (SIGTERM the
process group -> TERM_GRACE_SECONDS grace -> SIGKILL only if still alive; the
actual escalation level RECORDED, never assumed) but that logic lived INSIDE
the harness -- there was no callable host launch entry. Directive f5505d9b
(2026-12-01): wire the proven per-run time-limited stop into a deliverable
host launch entry and re-run the mid-stream deadline acceptance THROUGH the
entry verbatim (stream closed, descendants reclaimed, unrelated processes
survive).

This entry is the launch+stop boundary ONLY: it spawns one real `codex exec`
session as its own process group, enforces a per-run wall-clock limit
(--runtime-seconds) with the R10-proven escalation ladder, and prints a
one-line JSON stop report. It configures nothing, binds nothing, holds no
secrets: all session config (model provider -> loopback synthetic model via
the unchanged R9 model_quota_proxy, s1_evidence MCP server -> unchanged R6
renewal_entry CLI) is written by the CALLER, exactly as in R7/R8/R9/R10. The
session prompt is the same verbatim R7/R10 prompt (tool result -> final
message), so the mid-stream scenario is identical to R10 test_03.

Escalation ladder (verbatim R10 semantics):
  - at --runtime-seconds: SIGTERM the whole process group;
  - if still alive after --grace-seconds: SIGKILL the process group;
  - the level actually used is recorded, never assumed.

Loopback only, synthetic data only, no real model, no real credentials.
Standard library only; Python >= 3.9.

Usage:
  python3 launch_entry.py --codex-home DIR --cwd DIR --proxy-port N \
      --events-file PATH --runtime-seconds S [--grace-seconds S]

Exit codes: 0 session self-exited within the limit; 3 stop report fired
(time-limited stop); 2 usage/config error.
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

# R10-proven default grace (run_e2e_apo271_r10.py line 78), verbatim.
TERM_GRACE_SECONDS = 5.0


def which_codex() -> str:
    return shutil.which("codex") or ""


def main() -> int:
    ap = argparse.ArgumentParser(
        description="APO-271 R11 host launch entry: one real codex session "
                    "under a per-run time-limited stop (SIGTERM -> grace -> "
                    "SIGKILL escalation, level recorded).")
    ap.add_argument("--codex-home", required=True,
                    help="dedicated CODEX_HOME for this session")
    ap.add_argument("--cwd", required=True, help="session working directory")
    ap.add_argument("--proxy-port", type=int, required=True,
                    help="port of the loopback model quota proxy (R9 entry)")
    ap.add_argument("--events-file", required=True,
                    help="path for the codex --json event stream")
    ap.add_argument("--runtime-seconds", type=float, required=True,
                    help="per-run wall-clock limit; SIGTERM process group at "
                         "expiry (the ONLY stop condition)")
    ap.add_argument("--grace-seconds", type=float, default=TERM_GRACE_SECONDS,
                    help="SIGTERM grace before SIGKILL escalation")
    args = ap.parse_args()

    exe = which_codex()
    if not exe:
        print(json.dumps({"error": "codex binary not found on PATH"}))
        return 2

    env = dict(os.environ)
    env["CODEX_HOME"] = args.codex_home
    with open(args.events_file, "w", encoding="utf-8") as out:
        proc = subprocess.Popen(
            [exe, "exec", "--skip-git-repo-check", "--json", PROMPT],
            cwd=args.cwd, env=env,
            stdout=out, stderr=subprocess.DEVNULL,
            start_new_session=True)  # own process group -> killpg reaches all
    started = time.time()

    # Per-run time-limited stop: the ONLY stop condition is the wall clock.
    while True:
        if proc.poll() is not None:
            outcome = "self_exited"
            break
        if time.time() - started >= args.runtime_seconds:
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
        "entry": "launch_entry.py",
        "outcome": outcome,                 # self_exited | time_limited_stop
        "runtime_exceeded": outcome == "time_limited_stop",
        "runtime_seconds": round(time.time() - started, 2),
        "limit_seconds": args.runtime_seconds,
        "escalation": escalation,           # none | sigterm_sufficient | sigkill_after_grace_Ns
        "codex_rc": proc.returncode,
        "events_file": str(args.events_file),
    }
    print(json.dumps(report, sort_keys=True))
    return 3 if outcome == "time_limited_stop" else (
        0 if outcome == "self_exited" else 2)


if __name__ == "__main__":
    sys.exit(main())
