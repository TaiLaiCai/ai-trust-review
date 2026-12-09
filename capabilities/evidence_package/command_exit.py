#!/usr/bin/env python3
"""Reject a recorded exit code that belongs to tee, not the original command.

A pipeline whose last stage is tee returns tee's status when pipefail is
off. That 0 does not replace a failing command. This tool reads one
command-exit/v1 record and does not execute the command. It does not
recompute the original status, so a record that is not this substitution
still leaves the business result NOT_TESTED.

Exit codes: 0 the record is not a tee substitution; 1 it is; 5 the record
cannot be read.
"""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import sys

MAX_BYTES = 1024 * 1024
KEYS = {"schema_version", "command", "exit_code", "pipefail"}
TEE_PIPELINE = re.compile(r"\|\s*tee(\s|$)")


class InputError(ValueError):
    """The record cannot be read. Exit 5."""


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


def _pairs(seq):
    keys = [key for key, _ in seq]
    if len(keys) != len(set(keys)):
        raise InputError("duplicate key")
    return dict(seq)


def load_record(path):
    raw = read_regular(path)
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise InputError(f"record is not JSON: {error}") from None
    if not isinstance(document, dict) or set(document) != KEYS:
        raise InputError("record keys must be the command-exit/v1 set")
    if document["schema_version"] != "command-exit/v1":
        raise InputError("schema_version must be command-exit/v1")
    command = document["command"]
    code = document["exit_code"]
    pipefail = document["pipefail"]
    if not isinstance(command, str) or not command.strip() or len(command) > 4096:
        raise InputError("command must be a non-empty string")
    if type(code) is not int or not 0 <= code <= 255:
        raise InputError("exit_code must be an integer from 0 to 255")
    if type(pipefail) is not bool:
        raise InputError("pipefail must be boolean")
    return document


def assess(path):
    document = load_record(path)
    substituted = TEE_PIPELINE.search(document["command"]) is not None and not document["pipefail"]
    report = {
        "schema_version": "command-exit/v1",
        "recorded_exit_code": document["exit_code"],
        "finding": "tee_exit_substituted" if substituted else None,
        "counts_as_task_exit": not substituted,
        "original_exit_recomputed": "NOT_TESTED",
        "business_pass": "NOT_TESTED",
        "command_executed": False,
    }
    return (1 if substituted else 0), report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        code, report = assess(args.record)
    except InputError as error:
        report, code = {
            "schema_version": "command-exit/v1",
            "result": "INPUT_ERROR",
            "reason": str(error),
            "original_exit_recomputed": "NOT_TESTED",
            "business_pass": "NOT_TESTED",
            "command_executed": False,
        }, 5
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
