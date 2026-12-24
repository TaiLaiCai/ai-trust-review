#!/usr/bin/env python3
"""Read a GitHub ruleset document. Do not write one.

The frozen contexts are the six checks named in the 2026-11-12 and
2026-12-09 readbacks of ruleset 26351164. review-independence is a CI job
and is not part of that freeze. This checker compares those six names.
It does not compare integration_id or require the ruleset id to be 26351164.
A ruleset whose contexts differ, whose status checks are not strict, or whose
approving-review count is below 1, is reported. The document is not a live
GitHub read: ruleset_observed stays NOT_TESTED. Nothing here edits GitHub.

Exit 1: the document was read. A matching paste is not the live ruleset.
Exit 5: the document cannot be read.
"""
import argparse
import json
import os
import stat
import sys

FROZEN_CONTEXTS = (
    "repository-contracts",
    "capability-tests",
    "event-gate",
    "loop-history-v2",
    "handoff-conventions",
    "handoff-recipient-v11",
)
MAX_BYTES = 1024 * 1024


class InputError(ValueError):
    """The ruleset document cannot be read. Exit 5."""


def _unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise InputError("duplicate JSON key")
        out[key] = value
    return out


def _loads(raw):
    if len(raw) > MAX_BYTES:
        raise InputError("ruleset exceeds size limit")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except RecursionError:
        raise InputError("ruleset is nested too deeply") from None
    except (UnicodeError, json.JSONDecodeError) as error:
        raise InputError(f"ruleset is not JSON: {type(error).__name__}") from None


def _rules(document):
    if not isinstance(document, dict):
        raise InputError("ruleset must be an object")
    for key in ("id", "enforcement", "rules"):
        if key not in document:
            raise InputError(f"missing {key}")
    if type(document["id"]) is not int:
        raise InputError("id must be an integer")
    if not isinstance(document["enforcement"], str) or not document["enforcement"].strip():
        raise InputError("enforcement must be a non-empty string")
    rules = document["rules"]
    if not isinstance(rules, list):
        raise InputError("rules must be a list")
    status_rules, pull_rules = [], []
    for rule in rules:
        if not isinstance(rule, dict) or not isinstance(rule.get("type"), str):
            raise InputError("each rule needs a string type")
        if rule["type"] == "required_status_checks":
            status_rules.append(rule)
        elif rule["type"] == "pull_request":
            pull_rules.append(rule)
    return status_rules, pull_rules


def _contexts(rule):
    params = rule.get("parameters")
    if not isinstance(params, dict):
        raise InputError("required_status_checks parameters must be an object")
    checks = params.get("required_status_checks")
    if not isinstance(checks, list):
        raise InputError("required_status_checks must be a list")
    contexts = []
    for item in checks:
        if not isinstance(item, dict):
            raise InputError("a status check must be an object")
        context = item.get("context")
        if not isinstance(context, str) or not context.strip():
            raise InputError("status check context must be a non-empty string")
        contexts.append(context)
    strict = params.get("strict_required_status_checks_policy")
    if type(strict) is not bool:
        raise InputError("strict_required_status_checks_policy must be boolean")
    return contexts, strict


def _review_count(rule):
    params = rule.get("parameters")
    if not isinstance(params, dict):
        raise InputError("pull_request parameters must be an object")
    count = params.get("required_approving_review_count")
    if type(count) is not int or count < 0:
        raise InputError("required_approving_review_count must be a non-negative integer")
    return count


def assess(raw):
    document = _loads(raw)
    status_rules, pull_rules = _rules(document)
    findings = []
    contexts, strict, count = [], None, None
    if len(status_rules) != 1:
        findings.append("status_check_rule_count")
    else:
        contexts, strict = _contexts(status_rules[0])
        if set(contexts) != set(FROZEN_CONTEXTS) or len(contexts) != len(set(contexts)):
            findings.append("ruleset_drift")
        if not strict:
            findings.append("checks_not_required_on_latest_head")
    if len(pull_rules) != 1:
        findings.append("pull_request_rule_count")
    else:
        count = _review_count(pull_rules[0])
        if count < 1:
            findings.append("approving_review_not_required")
    if document["enforcement"] != "active":
        findings.append("ruleset_not_active")
    findings.append("ruleset_not_observed")
    updated = document.get("updated_at")
    if updated is not None and not isinstance(updated, str):
        raise InputError("updated_at must be a string or absent")
    report = {
        "schema_version": "ruleset-readback/v1",
        "ruleset_id": document["id"],
        "enforcement": document["enforcement"],
        "updated_at": updated,
        "observed_contexts": contexts,
        "frozen_contexts": list(FROZEN_CONTEXTS),
        "review_independence_in_ruleset": "review-independence" in contexts,
        "strict_required_status_checks_policy": strict,
        "required_approving_review_count": count,
        "ruleset_written": False,
        "ruleset_observed": "NOT_TESTED",
        "findings": findings,
        "stage_granted": False,
        "s2_judgment": "NOT_TESTED",
    }
    return (1 if findings else 0), report


def _read(path):
    if not isinstance(path, str) or not path or "\x00" in path:
        raise InputError("ruleset path is not a file")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        raise InputError(f"unreadable ruleset: {error.strerror}") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise InputError("ruleset is not a regular file")
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            return stream.read(MAX_BYTES + 1)
    finally:
        if fd >= 0:
            os.close(fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ruleset")
    args = parser.parse_args(argv)
    try:
        code, report = assess(_read(args.ruleset))
    except InputError as error:
        report, code = {
            "schema_version": "ruleset-readback/v1",
            "result": "INPUT_ERROR",
            "reason": str(error),
            "ruleset_written": False,
            "stage_granted": False,
            "s2_judgment": "NOT_TESTED",
        }, 5
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
