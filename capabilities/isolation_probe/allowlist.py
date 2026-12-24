#!/usr/bin/env python3
"""C1: a candidate tool policy must not widen the baseline allowlist.

Compares two policy files. The baseline must be the pinned example bytes.
A wider file passed as both sides is not a new baseline. Adding a tool,
raising max_stage, dropping a reserved tool, adding a sender, rebinding a
sender's uid or gid, adding a stage that grants tools, or removing or
extending an expiry is a widening. Narrowing is not.
This does not apply the policy and does not write a stage. enforcement
stays text_only.

Exit codes: 0 no widening; 1 widened or the baseline is not the pin; 5 unreadable policy.
"""
import argparse
import hashlib
import json
import os
import stat
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import probe  # noqa: E402


FROZEN_BASELINE_SHA256 = "3f4024e933f792f592e5afd58450ca9623685467ed46bd141a5f18b48015e9c6"


class InputError(ValueError):
    """A policy file cannot be read as the probe's policy schema. Exit 5."""


def _unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise InputError("duplicate JSON key")
        out[key] = value
    return out


def file_sha256(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        raise InputError(f"cannot read policy: {error.strerror}") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise InputError("policy is not a regular file")
        digest = hashlib.sha256()
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            digest.update(chunk)
        return digest.hexdigest()
    finally:
        os.close(fd)


def load(path):
    try:
        raw = Path(path).read_bytes()
    except OSError as error:
        raise InputError(f"cannot read policy: {error.strerror}") from None
    try:
        json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except InputError:
        raise
    except (ValueError, RecursionError, UnicodeDecodeError) as error:
        raise InputError(f"invalid JSON: {type(error).__name__}") from None
    try:
        return probe.load_policy(path)
    except probe.ProbeError as error:
        raise InputError(str(error)) from None


def _expiry_widened(baseline, candidate):
    before = baseline.get("expires_at")
    after = candidate.get("expires_at")
    if before is None:
        return False
    if after is None:
        return True
    return after > before


def compare(baseline, candidate):
    findings = []
    for name, sender in candidate["senders"].items():
        before = baseline["senders"].get(name)
        if before is None:
            findings.append({"finding": "sender_added", "detail": name})
            continue
        # The probe finds a sender by uid/gid, so a new binding hands the grant
        # to a different process even when the tool list is unchanged.
        for key in ("uid", "gid"):
            if sender.get(key) != before.get(key):
                findings.append({"finding": "sender_identity_changed", "detail": f"{name} {key}"})
        if sender.get("max_stage", 0) > before.get("max_stage", 0):
            findings.append({"finding": "max_stage_raised", "detail": name})
        added = sorted(set(sender.get("tools", [])) - set(before.get("tools", [])))
        for tool in added:
            findings.append({"finding": "sender_tool_added", "detail": f"{name} {tool}"})
        if _expiry_widened(before, sender):
            findings.append({"finding": "expiry_removed", "detail": name})
    for stage, spec in candidate["stages"].items():
        before = baseline["stages"].get(stage)
        tools = spec.get("tools", [])
        if before is None:
            if tools:
                findings.append({"finding": "stage_added", "detail": stage})
            continue
        for tool in sorted(set(tools) - set(before.get("tools", []))):
            findings.append({"finding": "stage_tool_added", "detail": f"{stage} {tool}"})
    removed = sorted(set(baseline.get("reserved_tools", [])) - set(candidate.get("reserved_tools", [])))
    for tool in removed:
        findings.append({"finding": "reserved_tool_removed", "detail": tool})
    findings.sort(key=lambda item: (item["finding"], item["detail"]))
    report = {
        "schema_version": "allowlist-diff/v1",
        "widened": bool(findings),
        "findings": findings,
        "enforcement": "text_only",
        "h2_hard_limit": False,
    }
    return (1 if findings else 0), report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        digest = file_sha256(args.baseline)
        if digest != FROZEN_BASELINE_SHA256:
            report = {
                "schema_version": "allowlist-diff/v1",
                "widened": False,
                "findings": [{"finding": "baseline_not_frozen", "detail": digest}],
                "baseline_sha256": digest,
                "baseline_frozen": False,
                "enforcement": "text_only",
                "h2_hard_limit": False,
            }
            print(json.dumps(report, ensure_ascii=False, sort_keys=True))
            return 1
        code, report = compare(load(args.baseline), load(args.candidate))
        report["baseline_sha256"] = digest
        report["baseline_frozen"] = True
    except InputError as error:
        report, code = {
            "schema_version": "allowlist-diff/v1",
            "result": "INPUT_ERROR",
            "reason": str(error),
            "enforcement": "text_only",
            "h2_hard_limit": False,
        }, 5
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
