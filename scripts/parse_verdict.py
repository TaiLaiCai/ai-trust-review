#!/usr/bin/env python3
"""Extract the single pre-review verdict line. This does not approve or grade."""
import os
import stat
import sys

VERDICTS = ("建议合并", "需修改", "阻塞")
PREFIX = "VERDICT:"


class VerdictError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def parse_verdict(text):
    found = []
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith(PREFIX):
            found.append(line[len(PREFIX):].strip())
    if not found:
        raise VerdictError("missing", "no verdict line")
    if len(found) > 1:
        raise VerdictError("multiple", "multiple verdict lines")
    if found[0] not in VERDICTS:
        raise VerdictError("invalid", "invalid verdict")
    return found[0]


def read_regular_text(path):
    """Read one caller-named file. The last component must be a regular file.

    Parent directories stay caller-selected: on some hosts /tmp and /var are
    symlinks, so refusing every ancestor would reject ordinary paths.
    """
    try:
        mode = os.lstat(path).st_mode
    except OSError:
        raise
    if stat.S_ISLNK(mode):
        raise OSError("refusing symlink input path")
    if not stat.S_ISREG(mode):
        raise OSError("input path must be a regular file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("input path must be a regular file")
        chunks = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks).decode("utf-8")
    finally:
        os.close(fd)


def main(argv):
    if len(argv) > 2:
        print("usage: parse_verdict.py [FILE]", file=sys.stderr)
        return 2
    if len(argv) == 2:
        try:
            text = read_regular_text(argv[1])
        except (OSError, UnicodeError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    else:
        text = sys.stdin.read()
    try:
        verdict = parse_verdict(text)
    except VerdictError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(verdict)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
