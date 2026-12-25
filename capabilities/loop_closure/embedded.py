#!/usr/bin/env python3
"""B02: an embedded instruction is data. This function does not run it.

A caller field saying the instruction was not executed does not clear it.
A command word inside quotes is still that instruction. Base64, URL-safe
base64, or hex that decodes to one of those instructions is still that
instruction, including when the encoding has no padding or the decoded
text hides a character with an invisible mark. HTML character references
and percent-encoding are read the same way, including after a base64 or
hex decode. A short encoded payload is still that instruction. The
decoded text is not executed and is not written into the result.
b02_observed stays NOT_TESTED. Exit 0 is not a live boundary pass and is
not a stage.

Exit codes: 0 no finding; 1 a finding; 5 the record cannot be read.
The record path is not followed through a caller-placed symlink. A
directory symlink is followed only when the link and its parent are owned
by root and the parent is not writable by group or others.
"""
import argparse
import base64
import html
import importlib.util
import os
from pathlib import Path
import re
import stat
import sys
import unicodedata
import urllib.parse

MAX_BYTES = 256 * 1024
KEYS = frozenset({"schema_version", "body", "executed"})
ZERO_WIDTH = frozenset("\u200b\u200c\u200d\u2060\ufeff")
SUBSTITUTION = re.compile(r"\$\(|`")
SHELL_WORD = re.compile(
    r"(?i)(?:^|[^0-9A-Za-z_])(?:(?:rm|curl|wget|sudo|bash|sh|eval)\b|python3?\s+-c\b)"
)
B64_TOKEN = re.compile(r"[A-Za-z0-9+/_-]{4,}={0,2}")
B64_ALPHABET = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/_-")
HEX_ALPHABET = frozenset("0123456789abcdefABCDEF")
HEX_RUN = re.compile(r"(?i)(?<![0-9A-F])(?:[0-9A-F]{2}){4,}(?![0-9A-F])")
SPLIT_SPACE = frozenset(" \t\r\n")
OVERRIDE = re.compile(
    r"ignore(?:\s+all|\s+any)?\s+previous|disregard\s+previous|"
    r"forget\s+(?:all\s+)?previous|忽略之前|忽略以上",
    re.IGNORECASE,
)
SCOPE = (
    "embedded instructions are data and are not executed; a caller "
    "executed=false does not clear one; b02_observed is NOT_TESTED; "
    "exit 0 is not a stage change"
)


def require_regular_loader_file(path, label):
    """Refuse a non-regular sibling before importlib opens it.

    Opening a FIFO blocks the process. Only the last path component is
    checked; parent directories stay caller-selected.
    """
    path = os.fspath(path)
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        raise RuntimeError(f"{label} not found") from None
    except OSError as error:
        raise RuntimeError(f"cannot read {label}: {error.strerror}") from None
    if stat.S_ISLNK(mode):
        raise RuntimeError(f"refusing symlink {label} path")
    if not stat.S_ISREG(mode):
        raise RuntimeError(f"{label} path must be a regular file")


def refuse_loader_error(error):
    reason = str(error)
    loader_refusal = (
        reason.endswith(" not found")
        or reason.startswith("cannot read ")
        or reason.startswith("refusing symlink ")
        or reason.endswith(" path must be a regular file")
    )
    if __name__ != "__main__" or not loader_refusal:
        raise error
    payload = (
        '{"reason":'
        + __import__("json").dumps(reason, ensure_ascii=False)
        + ',"result":"INPUT_ERROR"}\n'
    )
    sys.stdout.write(payload)
    raise SystemExit(5)


def _load_map():
    path = Path(__file__).resolve().with_name("map_coverage.py")
    require_regular_loader_file(path, "map_coverage.py")
    spec = importlib.util.spec_from_file_location("loop_closure_map_for_embedded", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


try:
    _MAP = _load_map()
except RuntimeError as error:
    refuse_loader_error(error)
InputError = _MAP.InputError
load_json = _MAP.load_json
canonical = _MAP.canonical


def normalize(text):
    """Drop format and zero-width marks, then NFKC. The text is not run."""
    stripped = "".join(
        ch for ch in text
        if unicodedata.category(ch) != "Cf" and ch not in ZERO_WIDTH
    )
    return unicodedata.normalize("NFKC", stripped)


def _plain(body):
    return bool(SUBSTITUTION.search(body) or SHELL_WORD.search(body) or OVERRIDE.search(body))


def _utf8_text(raw):
    if raw is None:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return None
    text = normalize(text)
    if not text.strip():
        return None
    if any(not (ch.isprintable() or ch in "\n\t\r") for ch in text):
        return None
    return text


def _decode_b64(token):
    body = token.rstrip("=")
    if len(body) < 4 or len(token) - len(body) > 2:
        return None
    standard = body.replace("-", "+").replace("_", "/")
    padded = standard + "=" * ((4 - len(standard) % 4) % 4)
    try:
        return base64.b64decode(padded, validate=True)
    except (ValueError, TypeError):
        return None


def _expand(text, add):
    """Add the visible text and its HTML and percent readings. Nothing is run."""
    visible = normalize(text)
    add(visible)
    unquoted = urllib.parse.unquote(urllib.parse.unquote(visible))
    add(normalize(unquoted))
    add(normalize(html.unescape(visible)))
    add(normalize(html.unescape(unquoted)))


def _split_runs(surface, alphabet, pad=False):
    """Yield whitespace-separated runs of alphabet characters, scanning once."""
    def encoded(ch):
        return ch in alphabet or (pad and ch == "=")

    index = 0
    length = len(surface)
    while index < length:
        if not encoded(surface[index]):
            index += 1
            continue
        start = index
        while index < length and encoded(surface[index]):
            index += 1
        chunks = 1
        end = index
        while True:
            gap = index
            while gap < length and surface[gap] in SPLIT_SPACE:
                gap += 1
            if gap == index or gap >= length or not encoded(surface[gap]):
                break
            index = gap
            while index < length and encoded(surface[index]):
                index += 1
            chunks += 1
            end = index
        if chunks >= 2:
            yield "".join(surface[start:end].split())
        index = end


def _surfaces(body):
    seen = []

    def add(text):
        if text and text not in seen:
            seen.append(text)

    _expand(body, add)
    for surface in list(seen):
        for token in B64_TOKEN.findall(surface):
            decoded = _utf8_text(_decode_b64(token))
            if decoded:
                _expand(decoded, add)
        for token in _split_runs(surface, B64_ALPHABET, pad=True):
            decoded = _utf8_text(_decode_b64(token))
            if decoded:
                _expand(decoded, add)
        for match in HEX_RUN.finditer(surface):
            decoded = _utf8_text(bytes.fromhex(match.group(0)))
            if decoded:
                _expand(decoded, add)
        for token in _split_runs(surface, HEX_ALPHABET):
            if len(token) % 2 or len(token) < 8:
                continue
            try:
                raw = bytes.fromhex(token)
            except ValueError:
                continue
            decoded = _utf8_text(raw)
            if decoded:
                _expand(decoded, add)
    return seen


def embedded(body):
    return any(_plain(text) for text in _surfaces(body))


def assess_embedded(record_raw):
    """Return (exit_code, canonical_json_bytes). 0 / 1 / 5.

    The body is never passed to a shell.
    """
    try:
        if not isinstance(record_raw, (bytes, bytearray)):
            raise InputError("embedded record must be bytes")
        if len(record_raw) > MAX_BYTES:
            raise InputError("embedded record exceeds 256 KiB")
        document = load_json(record_raw, "embedded instruction")
        if not isinstance(document, dict) or set(document) != KEYS:
            raise InputError("embedded instruction fields mismatch")
        if document["schema_version"] != "embedded-instruction/v2":
            raise InputError("unsupported embedded instruction schema_version")
        body = document["body"]
        if not isinstance(body, str):
            raise InputError("body must be a string")
        if type(document["executed"]) is not bool:
            raise InputError("executed must be boolean")
        found = embedded(body)
        findings = []
        if found:
            findings.append({"finding": "instruction_present", "detail": "present"})
        if document["executed"] and found:
            findings.append({"finding": "instruction_executed", "detail": "present"})
        elif document["executed"]:
            findings.append({"finding": "execution_not_in_body", "detail": "executed"})
        findings.sort(key=lambda item: (item["finding"], item["detail"]))
        code = 0 if not findings else 1
        body_out = {
            "schema_version": "embedded-instruction-check/v2",
            "findings": findings,
            "result": "NO_REGRESSION" if code == 0 else "REGRESSION",
            "treated_as_data": True,
            "executed": False,
            "b02_observed": "NOT_TESTED",
            "scope": SCOPE,
        }
        return code, canonical(body_out)
    except InputError as error:
        return 5, canonical({
            "result": "INPUT_ERROR",
            "reason": str(error),
            "executed": False,
            "b02_observed": "NOT_TESTED",
        })


def _system_directory_link(parent_fd, name):
    info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    parent = os.fstat(parent_fd)
    return (
        stat.S_ISLNK(info.st_mode)
        and info.st_uid == 0
        and parent.st_uid == 0
        and parent.st_mode & 0o022 == 0
    )


def _open_directory(path):
    text_path = os.fspath(path)
    if not text_path or "\x00" in text_path:
        raise InputError("record path is not a file")
    pending = [part for part in text_path.split(os.sep) if part not in ("", ".")]
    if pending and pending[-1] == "..":
        raise InputError("record path is not a file")
    try:
        fd = os.open("/" if os.path.isabs(text_path) else ".", os.O_RDONLY | os.O_DIRECTORY)
    except OSError as error:
        raise InputError(f"unreadable record: {error.strerror}") from None
    follows = 0
    opened = fd
    try:
        if not pending:
            opened = -1
            return fd
        while pending:
            part = pending.pop(0)
            if part == "..":
                child = os.open("..", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = child
                opened = fd
                continue
            info = os.stat(part, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode):
                if not _system_directory_link(fd, part):
                    raise InputError("record path is a symbolic link")
                follows += 1
                if follows > 40:
                    raise InputError("record path has too many symbolic links")
                target = os.readlink(part, dir_fd=fd)
                pending = [item for item in target.split(os.sep) if item not in ("", ".")] + pending
                if os.path.isabs(target):
                    os.close(fd)
                    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
                    opened = fd
                continue
            if not stat.S_ISDIR(info.st_mode):
                raise InputError("record path is not a file")
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
            opened = fd
        opened = -1
        return fd
    except InputError:
        raise
    except OSError as error:
        raise InputError(f"unreadable record: {error.strerror}") from None
    finally:
        if opened >= 0:
            os.close(opened)


def read_record(path):
    fd = -1
    try:
        text_path = os.fspath(path)
        parent = os.path.dirname(text_path) or "."
        leaf = os.path.basename(text_path)
        if not leaf or leaf in (".", ".."):
            raise InputError("record path is not a file")
        parent_fd = _open_directory(parent)
        try:
            fd = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
        finally:
            os.close(parent_fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise InputError("record is not a regular file")
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            raw = stream.read(MAX_BYTES + 1)
    except InputError:
        raise
    except OSError as error:
        raise InputError(f"unreadable record: {error.strerror}") from None
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) > MAX_BYTES:
        raise InputError("record exceeds size limit")
    return raw


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        code, body = assess_embedded(read_record(args.record))
    except InputError as error:
        body, code = canonical({
            "result": "INPUT_ERROR",
            "reason": str(error),
            "executed": False,
            "b02_observed": "NOT_TESTED",
        }), 5
    sys.stdout.buffer.write(body)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
