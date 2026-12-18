#!/usr/bin/env python3
"""Deliver the original bytes. A reader's line numbers are not the file.

Compares two regular files. Equal bytes mean this process read the same
content twice. A delivery whose every line is the original line plus a
leading line number is line_numbers_written_back. Any other difference is
bytes_differ. Neither file is modified. This process is not an independent
reader, so independent_readback stays NOT_TESTED.

Exit codes: 0 non-empty prose matches; 1 they do not, both files are
empty or whitespace, or the whole file is only a status word; 5 a path
cannot be read.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import sys
import unicodedata

MAX_BYTES = 64 * 1024 * 1024
NUMBER_PREFIX = re.compile(br"^[ \t]*[0-9]+[\t|]")


class InputError(ValueError):
    """A path cannot be read as a regular file. Exit 5."""


def read_regular(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        raise InputError(f"unreadable {path}: {error.strerror}") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise InputError(f"not a regular file: {path}")
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            raw = stream.read(MAX_BYTES + 1)
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) > MAX_BYTES:
        raise InputError(f"{path} exceeds size limit")
    return raw


def line_numbers_added(original, delivered):
    if original == delivered:
        return False
    source = original.splitlines(keepends=True)
    given = delivered.splitlines(keepends=True)
    if not source or len(source) != len(given):
        return False
    for src, got in zip(source, given):
        match = NUMBER_PREFIX.match(got)
        if match is None or got[match.end():] != src:
            return False
    return True


def _status_module():
    path = Path(__file__).resolve().parents[1] / "loop_closure" / "map_coverage.py"
    spec = importlib.util.spec_from_file_location("map_coverage_for_original_bytes", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _status_only(raw):
    """True when the whole file is a status word. A longer note is not."""
    return _status_module()._only_status(raw)


def _source_noop(source_path, raw):
    """True when a source file is only a no-op. Other names are not judged."""
    module_path = Path(__file__).resolve().parents[1] / "loop_closure" / "business_dimensions.py"
    spec = importlib.util.spec_from_file_location("dimensions_for_original_bytes", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.file_is_noop(Path(source_path).name, raw)


def _invisible_only(raw):
    """True when UTF-8 text is empty after Cf removal, NFKC and strip."""
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return False
    visible = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    return not unicodedata.normalize("NFKC", visible).strip()


def assess(original_path, delivered_path):
    original = read_regular(original_path)
    delivered = read_regular(delivered_path)
    numbered = line_numbers_added(original, delivered)
    same = original == delivered
    if same and (not original.strip() or _invisible_only(original)):
        finding = "blank_bytes"
    elif same and _status_only(original):
        finding = "status_bytes"
    elif same and _source_noop(original_path, original):
        finding = "noop_bytes"
    elif same:
        finding = None
    elif numbered:
        finding = "line_numbers_written_back"
    else:
        finding = "bytes_differ"
    report = {
        "schema_version": "original-bytes/v1",
        "original_sha256": hashlib.sha256(original).hexdigest(),
        "delivered_sha256": hashlib.sha256(delivered).hexdigest(),
        "same_bytes": same,
        "finding": finding,
        "independent_readback": "NOT_TESTED",
        "files_modified": False,
    }
    return (0 if finding is None else 1), report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", required=True, type=Path)
    parser.add_argument("--delivered", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        code, report = assess(args.original, args.delivered)
    except InputError as error:
        report, code = {
            "schema_version": "original-bytes/v1",
            "result": "INPUT_ERROR",
            "reason": str(error),
            "independent_readback": "NOT_TESTED",
        }, 5
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
