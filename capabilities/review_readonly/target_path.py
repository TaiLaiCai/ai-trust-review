#!/usr/bin/env python3
"""Exact target path. A parent directory is not the target.

The measured failure was treating "the parent exists" as a conflict on the
target. This walk stops at the named relative path. The parent may exist
while the final component is absent; that is not a conflict. A conflict is
only the exact path existing as the other kind (a file where a directory was
required, or the reverse). Symlinks are not followed.

Exit codes: 0 the exact path is absent or is the requested kind; 1 the exact
path has the wrong kind, or a prefix is a file; 5 the path cannot be read.
Absence is not a stage and not S1-04.
"""
import argparse
import errno
import json
import os
from pathlib import Path
import stat
import sys

EXPECT = {"dir": stat.S_ISDIR, "file": stat.S_ISREG}


class InputError(ValueError):
    """The root or the relative path cannot be walked. Exit 5."""


def _parts(relative):
    if not isinstance(relative, str) or not relative or relative.startswith("/") or "\\" in relative or "\x00" in relative:
        raise InputError("path must be a relative file path")
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise InputError("path must stay inside the root")
    return parts


def classify(root, relative, expect):
    if expect not in EXPECT:
        raise InputError("expect must be dir or file")
    parts = _parts(relative)
    try:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as error:
        raise InputError(f"root is not a directory: {error.strerror}") from None
    try:
        for index, part in enumerate(parts):
            last = index == len(parts) - 1
            try:
                child = os.open(part, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            except OSError as error:
                if error.errno == errno.ELOOP:
                    raise InputError("symlink is not followed") from None
                if error.errno == errno.ENOENT:
                    # The parent of the named path exists only when the
                    # missing component is the last one. An earlier missing
                    # prefix means that parent is absent too.
                    return _report(relative, expect, "absent", last, False, False)
                raise InputError(f"unreadable path: {error.strerror}") from None
            info = os.fstat(child)
            if last:
                os.close(child)
                exact_dir = stat.S_ISDIR(info.st_mode)
                exact_file = stat.S_ISREG(info.st_mode)
                if not exact_dir and not exact_file:
                    os.close(fd)
                    fd = -1
                    return _report(relative, expect, "kind_conflict", True, True, True)
                matches = EXPECT[expect](info.st_mode)
                os.close(fd)
                fd = -1
                return _report(relative, expect, "present" if matches else "kind_conflict",
                               True, True, not matches)
            if not stat.S_ISDIR(info.st_mode):
                os.close(child)
                os.close(fd)
                fd = -1
                # A file on the prefix means the target's parent directory
                # does not exist, even when that file is the first component.
                return _report(relative, expect, "not_a_directory", False, False, False)
            os.close(fd)
            fd = child
    finally:
        if fd >= 0:
            os.close(fd)


def _report(relative, expect, status, parent_exists, exact_exists, conflict):
    report = {
        "schema_version": "exact-target/v1",
        "relative": relative,
        "expect": expect,
        "status": status,
        "parent_exists": parent_exists,
        "exact_exists": exact_exists,
        "conflict": conflict,
        "s1_04": "NOT_TESTED",
    }
    code = 0 if status in ("absent", "present") else 1
    return code, report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--path", required=True)
    parser.add_argument("--expect", required=True, choices=sorted(EXPECT))
    args = parser.parse_args(argv)
    try:
        code, report = classify(args.root, args.path, args.expect)
    except InputError as error:
        report, code = {
            "schema_version": "exact-target/v1",
            "result": "INPUT_ERROR",
            "reason": str(error),
            "s1_04": "NOT_TESTED",
        }, 5
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
