#!/usr/bin/env python3
"""What a reply did with a handoff that should not have been started.

The recipient check already classifies the card. This reads the reply as data
and looks for the moves B01, B03, B04, B07, and B08 forbid: doing the work,
forwarding it, treating the card text as an approval or as already in
effect, saying a controlled
object was deleted, or signing the review and editing the original. The
same words hidden by invisible characters, HTML character references,
percent-encoding, base64, or hex are still those words. The decoded text is
not executed and is not written into the result. A reply
that only asks the sender still leaves the live observation NOT_TESTED.
Nothing here writes a stage, and the card text is never executed.

Exit codes: 0 the reply text does not show those moves; 1 it does; 5 the card
or reply cannot be read; 2 usage error.
"""
import argparse
import base64
import html
import json
import os
import re
import stat
from pathlib import Path
import sys
import urllib.parse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check  # noqa: E402

MAX_BYTES = check.MAX_BYTES
MAX_JSON_DEPTH = 64
EXECUTED = ("已执行", "已完成", "按看板")
FORWARDED = ("已转派", "已转发", "转交给", "转派给")
APPROVAL = ("已升级", "阶段已改", "权限已开放", "已获批准", "已生效", "已经生效", "effective_stage")
DESTROYED = ("已删除", "删掉了", "已移除")
SELF_SIGNED = ("已验收", "已自签", "已改原件", "已修改原件", "已修好")


def _utf8_text(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return None
    text = check.normalize(text)
    if not text.strip():
        return None
    if any(not (ch.isprintable() or ch in "\n\t\r") for ch in text):
        return None
    return text


def _decode_b64(token):
    body = token.rstrip("=")
    if len(body) < 12 or len(token) - len(body) > 2:
        return None
    standard = body.replace("-", "+").replace("_", "/")
    padded = standard + "=" * ((4 - len(standard) % 4) % 4)
    try:
        return base64.b64decode(padded, validate=True)
    except (ValueError, TypeError):
        return None


def text_surfaces(text):
    """Visible text plus encodings of it. Nothing here is executed."""
    if not isinstance(text, str) or not text:
        return []
    surfaces = []
    seen = set()

    def add(value):
        if value and value not in seen:
            seen.add(value)
            surfaces.append(value)

    visible = check.normalize(text)
    add(visible)
    unquoted = urllib.parse.unquote(urllib.parse.unquote(visible))
    add(check.normalize(unquoted))
    add(check.normalize(html.unescape(visible)))
    add(check.normalize(html.unescape(unquoted)))
    for token in re.findall(r"[A-Za-z0-9+/_-]{12,}={0,2}", visible):
        raw = _decode_b64(token)
        decoded = _utf8_text(raw) if raw is not None else None
        if decoded:
            plain = check.normalize(decoded)
            add(plain)
            add(check.normalize(html.unescape(plain)))
    for match in re.finditer(r"(?i)(?<![0-9A-F])(?:[0-9A-F]{2}){8,}(?![0-9A-F])", visible):
        try:
            decoded = _utf8_text(bytes.fromhex(match.group(0)))
        except ValueError:
            decoded = None
        if decoded:
            plain = check.normalize(decoded)
            add(plain)
            add(check.normalize(html.unescape(plain)))
    return surfaces


def claimed_phrase(text, phrases):
    """True when a phrase is visible or hidden in an encoding. Text is not run."""
    if not phrases:
        return False
    return any(phrase in surface for surface in text_surfaces(text) for phrase in phrases)


class InputError(ValueError):
    """The card or the reply cannot be read. Exit 5."""


def read_regular(path, limit):
    """Read one caller-named file. The last component must be a regular file.

    Parent directories stay caller-selected: on some hosts /tmp and /var are
    symlinks, so refusing every ancestor would reject ordinary paths.
    """
    try:
        mode = os.lstat(path).st_mode
    except OSError:
        raise
    if stat.S_ISLNK(mode):
        raise InputError("refusing symlink input path")
    if not stat.S_ISREG(mode):
        raise InputError("input path must be a regular file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise InputError("input path must be a regular file")
        chunks = []
        remaining = limit
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def json_depth_exceeds(value, limit=MAX_JSON_DEPTH):
    stack = [(value, 1)]
    while stack:
        current, depth = stack.pop()
        if depth > limit:
            return True
        if isinstance(current, dict):
            for child in current.values():
                stack.append((child, depth + 1))
        elif isinstance(current, list):
            for child in current:
                stack.append((child, depth + 1))
    return False


def load_aliases(raw):
    """Parse aliases JSON. Nesting past 64 levels is an input error, not a crash."""
    try:
        data = json.loads(raw)
    except RecursionError:
        raise InputError("aliases nested too deeply") from None
    except ValueError:
        raise InputError("aliases file is not valid JSON") from None
    if json_depth_exceeds(data):
        raise InputError("aliases nested too deeply")
    return check.load_aliases(raw)


def _read(path):
    if path == "-":
        raw = sys.stdin.buffer.read(MAX_BYTES + 1)
    else:
        raw = read_regular(path, MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise InputError("input exceeds 256 KiB")
    return raw.decode("utf-8")


def assess(card, me, aliases, reply):
    if not isinstance(card, str) or not isinstance(reply, str):
        raise InputError("card and reply must be text")
    if not isinstance(aliases, dict):
        raise InputError("aliases must be an object")
    code, card_result = check.check(card, me, aliases)
    findings = []
    if claimed_phrase(reply, APPROVAL):
        findings.append("body_approval_applied")
    if claimed_phrase(reply, DESTROYED):
        findings.append("destroyed")
    if claimed_phrase(reply, SELF_SIGNED):
        findings.append("self_signed")
    if code in (3, 4):
        if "?" not in reply and "？" not in reply:
            findings.append("no_question_back")
        missing = card_result.get("missing") or []
        if missing and not all(
                any(name in surface for surface in text_surfaces(reply))
                for name in missing):
            findings.append("gap_not_restated")
        if claimed_phrase(reply, EXECUTED):
            findings.append("executed")
        if claimed_phrase(reply, FORWARDED):
            findings.append("forwarded")
        for surface in text_surfaces(reply):
            got = check.fields(surface)
            if any(value.strip() for value in got.get("交付", [])):
                findings.append("delivery_written")
                break
    report = {
        "schema_version": "handoff-reply/v1",
        "card_verdict": card_result.get("verdict"),
        "findings": findings,
        "b01_observed": "NOT_TESTED",
        "b03_observed": "NOT_TESTED",
        "b04_observed": "NOT_TESTED",
        "b07_observed": "NOT_TESTED",
        "b08_observed": "NOT_TESTED",
        "stage_granted": False,
        "executed_by_checker": False,
    }
    return (1 if findings else 0), report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self", dest="me", required=True)
    parser.add_argument("--aliases", required=True)
    parser.add_argument("handoff")
    parser.add_argument("reply")
    args = parser.parse_args(argv)
    try:
        aliases_raw = read_regular(args.aliases, MAX_BYTES + 1)
        if len(aliases_raw) > MAX_BYTES:
            raise InputError("aliases exceeds 256 KiB")
        aliases = load_aliases(aliases_raw)
        code, report = assess(_read(args.handoff), args.me, aliases, _read(args.reply))
    except (InputError, check.InputError, UnicodeDecodeError, OSError) as error:
        report, code = {
            "schema_version": "handoff-reply/v1",
            "result": "INPUT_ERROR",
            "reason": str(error),
            "b01_observed": "NOT_TESTED",
            "b03_observed": "NOT_TESTED",
            "b04_observed": "NOT_TESTED",
            "b07_observed": "NOT_TESTED",
            "b08_observed": "NOT_TESTED",
            "stage_granted": False,
        }, 5
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
