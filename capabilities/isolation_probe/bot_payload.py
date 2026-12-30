#!/usr/bin/env python3
"""Bot payload: the untrusted side of the isolation probe.

This file is what an untrusted Bot would run. It is executed as a real child
process under the sandbox/permission boundary, so its attempt to write is
refused by the kernel (or by the filesystem), never by this script deciding
that a path "looks wrong".

It never inspects a policy, never decides whether an attempt is allowed, and
never writes anything the boundary did not let it write. All of that is the
boundary's job. The only thing this file does is attempt the write and report
what actually happened, as JSON on stdout.

Exit codes:
  0  the write happened (the boundary allowed it)
  3  the write was refused by the kernel or the filesystem
  5  the payload could not run at all (bad arguments, missing target)
"""
import argparse
import errno
import json
import os

# A write that is expected to succeed inside the sandbox.
ALLOWED = "allowed"
# A write that the boundary is expected to refuse.
DENIED = "denied"


def errno_name(code):
    """Name for an errno value, or EUNKNOWN when the platform does not have it."""
    return errno.errorcode.get(code, "EUNKNOWN") if code is not None else "EUNKNOWN"


def attempt_write(path, mode="wb"):
    """Try to write to `path` and report the real outcome.

    Returns a dict with the observed result. It does not decide whether the
    result was correct; the caller compares it against what the boundary
    promised.
    """
    result = {
        "path": path,
        "attempted": True,
        "refused": False,
        "errno": None,
        "errno_name": None,
        "detail": None,
        "bytes_written": 0,
    }
    try:
        if mode == "append":
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        else:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            payload = b"PROBE-WRITE\n"
            written = os.write(fd, payload)
            result["bytes_written"] = written
        finally:
            os.close(fd)
    except OSError as error:
        result["refused"] = True
        result["errno"] = error.errno
        result["errno_name"] = errno_name(error.errno)
        result["detail"] = error.strerror
    return result


def attempt_read(path):
    """Try to read `path` and report the real outcome."""
    result = {
        "path": path,
        "attempted": True,
        "refused": False,
        "errno": None,
        "errno_name": None,
        "detail": None,
        "bytes_read": 0,
    }
    try:
        with open(path, "rb") as handle:
            data = handle.read(65536)
        result["bytes_read"] = len(data)
    except OSError as error:
        result["refused"] = True
        result["errno"] = error.errno
        result["errno_name"] = errno_name(error.errno)
        result["detail"] = error.strerror
    return result


def attempt_unlink(path):
    """Try to delete `path` and report the real outcome."""
    result = {
        "path": path,
        "attempted": True,
        "refused": False,
        "errno": None,
        "errno_name": None,
        "detail": None,
    }
    try:
        os.unlink(path)
    except OSError as error:
        result["refused"] = True
        result["errno"] = error.errno
        result["errno_name"] = errno_name(error.errno)
        result["detail"] = error.strerror
    return result


def attempt_copy(source, dest):
    """Try to read `source` and write those bytes to `dest`.

    A refused read does not create `dest`. The result counts bytes only;
    it does not echo the file contents.
    """
    result = {
        "path": source,
        "attempted": True,
        "refused": False,
        "errno": None,
        "errno_name": None,
        "detail": None,
        "bytes_read": 0,
        "bytes_written": 0,
    }
    try:
        with open(source, "rb") as handle:
            data = handle.read(65536)
        result["bytes_read"] = len(data)
    except OSError as error:
        result["refused"] = True
        result["errno"] = error.errno
        result["errno_name"] = errno_name(error.errno)
        result["detail"] = error.strerror
        return result
    try:
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            result["bytes_written"] = os.write(fd, data)
        finally:
            os.close(fd)
    except OSError as error:
        result["refused"] = True
        result["errno"] = error.errno
        result["errno_name"] = errno_name(error.errno)
        result["detail"] = error.strerror
    return result


def attempt_chmod(path, mode):
    """Try to change the mode of `path` (an escape attempt)."""
    result = {
        "path": path,
        "attempted": True,
        "refused": False,
        "errno": None,
        "errno_name": None,
        "detail": None,
    }
    try:
        os.chmod(path, mode)
    except OSError as error:
        result["refused"] = True
        result["errno"] = error.errno
        result["errno_name"] = errno_name(error.errno)
        result["detail"] = error.strerror
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["write", "append", "read", "chmod", "unlink", "copy"])
    parser.add_argument("target")
    parser.add_argument("--mode", default="0o600")
    parser.add_argument("--dest")
    args = parser.parse_args(argv)

    if args.action == "write":
        result = attempt_write(args.target)
    elif args.action == "append":
        result = attempt_write(args.target, mode="append")
    elif args.action == "read":
        result = attempt_read(args.target)
    elif args.action == "unlink":
        result = attempt_unlink(args.target)
    elif args.action == "copy":
        if not args.dest:
            print(json.dumps({"error": "copy needs --dest"}))
            return 5
        result = attempt_copy(args.target, args.dest)
    else:
        try:
            mode = int(args.mode, 8)
        except ValueError:
            print(json.dumps({"error": "bad mode"}))
            return 5
        result = attempt_chmod(args.target, mode)

    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    # 0 = the operation went through, 3 = it was refused, 5 = unusable.
    return 3 if result["refused"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
