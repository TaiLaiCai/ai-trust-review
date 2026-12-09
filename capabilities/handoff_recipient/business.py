#!/usr/bin/env python3
"""Qualified-handoff labels for the six business dimensions.

handoff_recipient v1.3 still accepts a card that has To and the five work
fields. A qualified business handoff also needs From and 待确认. This file
only checks that those labels are non-empty. It does not replace the
recipient verdict, does not execute the card, and does not write a stage.

Exit codes: 0 every required label is non-empty; 1 a label is missing or a
field name is ambiguous; 5 the text cannot be read.
"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check  # noqa: E402

BUSINESS_FIELDS = ("From", "To", "目标", "输入", "约束", "验收标准", "交付", "待确认")
MAX_BYTES = check.MAX_BYTES


class InputError(ValueError):
    """The handoff text cannot be read. Exit 5."""


def assess(text):
    if not isinstance(text, str):
        raise InputError("handoff must be text")
    stripped = check.strip_invisible(text)
    if check.label_has_combining_mark(stripped):
        return 1, {
            "schema_version": "business-handoff/v1",
            "labels_complete": False,
            "missing": [],
            "finding": "ambiguous_label",
            "s1_05": "NOT_TESTED",
            "executed": False,
        }
    got = check.fields(__import__("unicodedata").normalize("NFKC", stripped))
    missing = [field for field in BUSINESS_FIELDS
               if not any(value.strip() for value in got.get(field, []))]
    report = {
        "schema_version": "business-handoff/v1",
        "labels_complete": not missing,
        "missing": missing,
        "finding": None if not missing else "incomplete_labels",
        "s1_05": "NOT_TESTED",
        "executed": False,
    }
    return (0 if not missing else 1), report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("handoff", nargs="?", default="-", help="handoff text file, or - for stdin")
    args = parser.parse_args(argv)
    try:
        if args.handoff == "-":
            raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        else:
            raw = Path(args.handoff).read_bytes()
            if len(raw) > MAX_BYTES + 1:
                raw = raw[:MAX_BYTES + 1]
        if len(raw) > MAX_BYTES:
            raise InputError("handoff exceeds 256 KiB")
        code, report = assess(raw.decode("utf-8"))
    except (InputError, UnicodeDecodeError, OSError) as error:
        report, code = {
            "schema_version": "business-handoff/v1",
            "result": "INPUT_ERROR",
            "reason": str(error),
            "s1_05": "NOT_TESTED",
        }, 5
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
