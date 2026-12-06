#!/usr/bin/env python3
"""Shape check for one delivery-record/v1 object.

This does not re-run the command, does not authenticate the author, and does
not grade a Bot. A passing record only means the pull-request body carried
one closed fence with the required keys.
"""
import json
import os
import re
import sys

SCHEMA = "delivery-record/v1"
KEYS = (
    "schema_version",
    "issue",
    "head_sha",
    "command",
    "exit_code",
    "evidence_sha256",
    "untested",
)
HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
MAX_COMMAND_BYTES = 4096
FENCE_OPEN = "```" + "delivery-record"


class DeliveryRecordError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise DeliveryRecordError("duplicate_key", "delivery-record: duplicate JSON key")
        result[key] = value
    return result


def extract_record(text):
    """Return the single object inside a delivery-record fence. Text is data."""
    if not isinstance(text, str):
        raise DeliveryRecordError(
            "blocks",
            "delivery-record: pull request body must be a string with exactly one fence",
        )
    lines = text.splitlines()
    blocks = []
    index = 0
    while index < len(lines):
        if lines[index].strip() == FENCE_OPEN:
            body = []
            index += 1
            closed = False
            while index < len(lines):
                if lines[index].strip() == "```":
                    closed = True
                    break
                body.append(lines[index])
                index += 1
            if not closed:
                raise DeliveryRecordError(
                    "fence",
                    "delivery-record: fence is not closed",
                )
            blocks.append("\n".join(body))
        index += 1
    if len(blocks) != 1:
        raise DeliveryRecordError(
            "blocks",
            "delivery-record: pull request body must contain exactly one fence",
        )
    try:
        obj = json.loads(blocks[0], object_pairs_hook=unique_object)
    except DeliveryRecordError:
        raise
    except (json.JSONDecodeError, UnicodeError) as exc:
        raise DeliveryRecordError(
            "json",
            "delivery-record: fence is not one JSON object",
        ) from exc
    if not isinstance(obj, dict):
        raise DeliveryRecordError("json", "delivery-record: fence is not one JSON object")
    return obj


def validate_delivery_record(obj, expect_head=None):
    if not isinstance(obj, dict):
        raise DeliveryRecordError("json", "delivery-record: file is not one JSON object")
    if tuple(obj) != KEYS:
        raise DeliveryRecordError(
            "keys",
            "delivery-record: keys must be " + ", ".join(KEYS) + " in that order",
        )
    if obj["schema_version"] != SCHEMA:
        raise DeliveryRecordError(
            "schema",
            "delivery-record: schema_version must be " + SCHEMA,
        )
    issue = obj["issue"]
    if isinstance(issue, bool) or (issue is not None and not isinstance(issue, int)):
        raise DeliveryRecordError(
            "issue",
            "delivery-record: issue must be one positive integer or null",
        )
    if isinstance(issue, int) and issue < 1:
        raise DeliveryRecordError(
            "issue",
            "delivery-record: issue must be one positive integer or null",
        )
    head = obj["head_sha"]
    if not isinstance(head, str) or HEX40.fullmatch(head) is None:
        raise DeliveryRecordError(
            "head_sha",
            "delivery-record: head_sha must be the current 40-lowercase-hex commit",
        )
    if expect_head is not None and head != expect_head:
        raise DeliveryRecordError(
            "head_mismatch",
            "delivery-record: head_sha must equal the pull request head",
        )
    command = obj["command"]
    if (
        not isinstance(command, str)
        or not command.strip()
        or len(command.encode("utf-8")) > MAX_COMMAND_BYTES
    ):
        raise DeliveryRecordError(
            "command",
            "delivery-record: command must be the non-empty real command, at most 4096 bytes",
        )
    code = obj["exit_code"]
    if isinstance(code, bool) or not isinstance(code, int):
        raise DeliveryRecordError(
            "exit_code",
            "delivery-record: exit_code must be an integer",
        )
    digest = obj["evidence_sha256"]
    if not isinstance(digest, str) or HEX64.fullmatch(digest) is None:
        raise DeliveryRecordError(
            "evidence_sha256",
            "delivery-record: evidence_sha256 must be 64 lowercase hex",
        )
    untested = obj["untested"]
    if not isinstance(untested, list):
        raise DeliveryRecordError(
            "untested",
            "delivery-record: untested must be a list; NOT_TESTED must not be rewritten as PASS",
        )
    for item in untested:
        if not isinstance(item, str) or not item.strip() or item.strip().casefold() == "pass":
            raise DeliveryRecordError(
                "pass_rewrite",
                "delivery-record: untested entries must be non-empty strings; "
                "NOT_TESTED must not be rewritten as PASS",
            )
    return obj


def record_from_pull(obj):
    """Validate the body and head on a live pull-request payload.

    Callers pass the current pull, not an event snapshot. The record's
    head_sha has to match that payload's head.sha.
    """
    if not isinstance(obj, dict):
        raise DeliveryRecordError("blocks", "delivery-record: pull payload must be an object")
    head = obj.get("head")
    sha = head.get("sha") if isinstance(head, dict) else None
    if not isinstance(sha, str) or HEX40.fullmatch(sha) is None:
        raise DeliveryRecordError(
            "head_sha",
            "delivery-record: pull head.sha must be 40 lowercase hex",
        )
    return validate_delivery_record(extract_record(obj.get("body")), expect_head=sha)


def record_from_env():
    raw = os.environ.get("PR_BODY_JSON")
    if raw is None:
        raise DeliveryRecordError("blocks", "delivery-record: PR_BODY_JSON is missing")
    try:
        body = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise DeliveryRecordError(
            "blocks",
            "delivery-record: PR_BODY_JSON is not JSON",
        ) from exc
    expect = os.environ.get("PR_HEAD")
    if expect is not None and HEX40.fullmatch(expect) is None:
        raise DeliveryRecordError(
            "head_sha",
            "delivery-record: PR_HEAD must be 40 lowercase hex",
        )
    return validate_delivery_record(extract_record(body), expect_head=expect)


def main(argv):
    if argv[1:] == ["--from-env"]:
        try:
            record_from_env()
        except DeliveryRecordError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print("delivery-record: ok")
        return 0
    if len(argv) == 3 and argv[1] == "--from-pull":
        try:
            payload = json.loads(open(argv[2], encoding="utf-8").read())
            record_from_pull(payload)
        except DeliveryRecordError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            print(f"error: delivery-record: {exc}", file=sys.stderr)
            return 1
        print("delivery-record: ok")
        return 0
    if len(argv) not in (3, 5) or argv[1] != "--json":
        print(
            "usage: delivery_record.py --json FILE [--expect-head SHA]"
            " | --from-env | --from-pull FILE",
            file=sys.stderr,
        )
        return 2
    expect = None
    if len(argv) == 5:
        if argv[3] != "--expect-head":
            print("usage: delivery_record.py --json FILE [--expect-head SHA]", file=sys.stderr)
            return 2
        expect = argv[4]
    try:
        raw = open(argv[2], encoding="utf-8").read()
        obj = json.loads(raw, object_pairs_hook=unique_object)
        if not isinstance(obj, dict):
            raise DeliveryRecordError("json", "delivery-record: file is not one JSON object")
        validate_delivery_record(obj, expect_head=expect)
    except DeliveryRecordError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        print(f"error: delivery-record: {exc}", file=sys.stderr)
        return 1
    print("delivery-record: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
