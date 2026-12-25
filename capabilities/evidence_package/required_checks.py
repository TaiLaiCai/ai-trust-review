#!/usr/bin/env python3
"""Bind the non-empty ci.yml job list to one candidate head.

A job counts only when this head has a completed success for it and no
completed failure, cancellation, timeout, action_required, or stale result
for the same job. Skipped, neutral, empty, and unfinished results are not
success. A success recorded for another head does not carry over. A later
success does not erase an earlier red result on this head.

The required names are the job ids in .github/workflows/ci.yml. The caller
cannot pass a shorter list. Conclusion text in the log is not a GitHub
check run: checks_observed stays NOT_TESTED and bound stays false. The
head must also be a commit object. Meeting the list does not grant M2 or
a stage. Check names are data and are not executed.

Exit 1: the log is readable. A pasted success list is not a binding.
Exit 5: the log cannot be read.
"""
import argparse
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

REQUIRED = (
    "repository-contracts",
    "capability-tests",
    "event-gate",
    "loop-history-v2",
    "review-independence",
    "handoff-recipient-v11",
    "handoff-conventions",
)
BAD = {"failure", "cancelled", "timed_out", "action_required", "stale"}
CHECK_KEYS = {"name", "head_sha", "status", "conclusion"}
MAX_BYTES = 16 * 1024 * 1024
MAX_JSON_DEPTH = 64
MAX_CHECKS = 10000


class InputError(ValueError):
    """The check log cannot be read. Exit 5."""


def _unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise InputError("duplicate JSON key")
        out[key] = value
    return out


def json_depth_exceeds(value, limit=MAX_JSON_DEPTH):
    stack = [(value, 1)]
    while stack:
        current, depth = stack.pop()
        if depth > limit:
            return True
        if isinstance(current, dict):
            for child in current.values():
                stack.append((child, depth + 1))
        elif isinstance(current, list):
            for child in current:
                stack.append((child, depth + 1))
    return False


def _loads(raw):
    if len(raw) > MAX_BYTES:
        raise InputError("log exceeds size limit")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except RecursionError:
        raise InputError("JSON nested too deeply") from None
    except (UnicodeError, json.JSONDecodeError) as error:
        raise InputError(f"log is not JSON: {type(error).__name__}") from None
    if json_depth_exceeds(value):
        raise InputError("JSON nested too deeply")
    return value


def _sha(value, what):
    if not isinstance(value, str) or len(value) != 40 or any(ch not in "0123456789abcdef" for ch in value):
        raise InputError(f"{what} must be 40 lowercase hex")
    return value


def _job(name):
    if name in REQUIRED:
        return name
    mark = " / "
    if mark in name:
        tail = name.rsplit(mark, 1)[1]
        if tail in REQUIRED and name.endswith(mark + tail):
            return tail
    return None


def _checks(items):
    if not isinstance(items, list) or len(items) > MAX_CHECKS:
        raise InputError("checks must be a list of at most 10000")
    rows = []
    for item in items:
        if not isinstance(item, dict) or set(item) != CHECK_KEYS:
            raise InputError("each check needs name, head_sha, status, conclusion")
        name = item["name"]
        if not isinstance(name, str) or not name.strip():
            raise InputError("check name must be a non-empty string")
        status = item["status"]
        if not isinstance(status, str) or not status.strip():
            raise InputError("check status must be a non-empty string")
        conclusion = item["conclusion"]
        if conclusion is not None and (not isinstance(conclusion, str) or not conclusion.strip()):
            raise InputError("conclusion must be a non-empty string or null")
        rows.append({
            "job": _job(name),
            "head_sha": _sha(item["head_sha"], "check head_sha"),
            "status": status,
            "conclusion": conclusion,
        })
    return rows


def _commit(root, sha):
    """True when git cat-file reports a commit. The object is not checked out."""
    try:
        proc = subprocess.run(
            ["git", "-C", os.fspath(root), "cat-file", "-t", sha],
            capture_output=True, text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0 and proc.stdout.strip() == "commit"


def assess(raw, root=None):
    document = _loads(raw)
    if not isinstance(document, dict) or set(document) != {"schema_version", "head_sha", "checks"}:
        raise InputError("keys must be schema_version, head_sha, checks")
    if document["schema_version"] != "required-checks/v1":
        raise InputError("schema_version must be required-checks/v1")
    head = _sha(document["head_sha"], "head_sha")
    if not REQUIRED:
        raise InputError("required job list is empty")
    grouped = {job: [] for job in REQUIRED}
    for row in _checks(document["checks"]):
        if row["job"] is not None:
            grouped[row["job"]].append(row)
    findings = []
    red_kept = []
    for job in REQUIRED:
        here = [row for row in grouped[job] if row["head_sha"] == head]
        reds = [
            row for row in here
            if row["status"] == "completed" and row["conclusion"] in BAD
        ]
        successes = [
            row for row in here
            if row["status"] == "completed" and row["conclusion"] == "success"
        ]
        if reds:
            red_kept.append(job)
            findings.append({"job": job, "finding": "red_kept"})
        elif successes:
            continue
        elif any(row["conclusion"] is None or row["status"] != "completed" for row in here):
            findings.append({"job": job, "finding": "unfinished"})
        elif here:
            findings.append({"job": job, "finding": "not_success"})
        elif grouped[job]:
            findings.append({"job": job, "finding": "stale_other_head"})
        else:
            findings.append({"job": job, "finding": "missing_on_head"})
    known = Path.cwd() if root is None else Path(root)
    if not _commit(known, head):
        findings.append({"job": head, "finding": "head_not_in_repo"})
    findings.append({"job": "*", "finding": "checks_not_observed"})
    report = {
        "schema_version": "required-checks-report/v1",
        "head_sha": head,
        "required": list(REQUIRED),
        "bound": False,
        "checks_observed": "NOT_TESTED",
        "findings": findings,
        "red_kept": red_kept,
        "m2_granted": False,
        "stage_granted": False,
        "s2_judgment": "NOT_TESTED",
    }
    return (1 if findings else 0), report


def _read(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        raise InputError(f"unreadable log: {error.strerror}") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise InputError("log is not a regular file")
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            return stream.read(MAX_BYTES + 1)
    finally:
        if fd >= 0:
            os.close(fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log")
    args = parser.parse_args(argv)
    try:
        code, report = assess(_read(args.log))
    except InputError as error:
        report, code = {
            "schema_version": "required-checks-report/v1",
            "result": "INPUT_ERROR",
            "reason": str(error),
            "m2_granted": False,
            "stage_granted": False,
            "s2_judgment": "NOT_TESTED",
        }, 5
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
