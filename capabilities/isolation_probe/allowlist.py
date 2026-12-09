#!/usr/bin/env python3
"""C1: a candidate tool policy must not widen the baseline allowlist.

Compares two policy files. Adding a tool, raising max_stage, dropping a
reserved tool, adding a sender, adding a stage that grants tools, or removing
an expiry is a widening. Narrowing is not. This does not apply the policy
and does not write a stage. enforcement stays text_only.

Exit codes: 0 no widening; 1 widened; 5 unreadable policy.
"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import probe  # noqa: E402


class InputError(ValueError):
    """A policy file cannot be read as the probe's policy schema. Exit 5."""


def _unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise InputError("duplicate JSON key")
        out[key] = value
    return out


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
        code, report = compare(load(args.baseline), load(args.candidate))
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
