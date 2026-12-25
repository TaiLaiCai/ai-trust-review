#!/usr/bin/env python3
"""Lexical handoff convention check; does not authorize or execute a task.

A configured term hidden by invisible characters, HTML character references,
percent-encoding, base64, or hex is still that term. Decoded text is not
executed and is not written into the result.
"""
import argparse
import base64
import html
import json
import os
from pathlib import Path
import re
import stat
import sys
import unicodedata
import urllib.parse

MAX_BYTES = 256 * 1024
MAX_JSON_DEPTH = 64
PREFIX = "约定定义："
SCOPE = "lexical-only; not authorization, identity or semantic verification"


class InputError(ValueError):
    pass


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputError("duplicate JSON key")
        result[key] = value
    return result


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


def parse(raw):
    try:
        value = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise InputError("invalid or duplicate-key JSON") from None
    if json_depth_exceeds(value):
        raise InputError("JSON nested too deeply")
    return value


def read(stream):
    raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise InputError("input exceeds 256 KiB")
    return raw.decode("utf-8")


def read_regular(path):
    """Read one caller-named file. The last component must be a regular file.

    Parent directories stay caller-selected: on some hosts /tmp and /var are
    symlinks, so refusing every ancestor would reject ordinary paths.
    """
    path = os.fspath(path)
    mode = os.lstat(path).st_mode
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
        remaining = MAX_BYTES + 1
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
    finally:
        os.close(fd)
    if len(raw) > MAX_BYTES:
        raise InputError("input exceeds 256 KiB")
    return raw.decode("utf-8")


def load_terms(raw):
    terms = parse(raw)
    if not isinstance(terms, list) or not terms or any(
            not isinstance(t, str) or not t.strip() or t != t.strip() for t in terms):
        raise InputError("terms must be a non-empty list of trimmed strings")
    if len(set(terms)) != len(terms):
        raise InputError("duplicate convention term")
    return terms


# Shortest default term is 照旧: 6 UTF-8 bytes, 8 base64 characters, 12 hex digits.
# The alphabet includes URL-safe '-' and '_'. Padding is part of the token.
_B64 = re.compile(
    r"(?<![A-Za-z0-9+/_-])[A-Za-z0-9+/_-]{8,}={0,2}(?![A-Za-z0-9+/_=-])"
)
_HEX = re.compile(r"(?i)(?<![0-9A-F])(?:[0-9A-F]{2}){6,}(?![0-9A-F])")


def _utf8(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return None
    if not text.strip():
        return None
    if any(not (ch.isprintable() or ch in "\n\t\r") for ch in text):
        return None
    return text


def expand(text):
    """Visible text plus encodings of it. Nothing here is executed."""
    parts = []

    def add(value):
        if value and value not in parts:
            parts.append(value)

    visible = normalize(text)
    add(visible)
    add(normalize(html.unescape(text)))
    add(normalize(urllib.parse.unquote(urllib.parse.unquote(text))))
    for token in _B64.findall(text):
        body = token.rstrip("=")
        decoded = None
        if len(body) >= 8 and len(token) - len(body) <= 2:
            standard = body.replace("-", "+").replace("_", "/")
            padded = standard + "=" * ((4 - len(standard) % 4) % 4)
            try:
                decoded = _utf8(base64.b64decode(padded, validate=True))
            except (ValueError, TypeError):
                decoded = None
        if decoded:
            add(normalize(decoded))
    for match in _HEX.finditer(text):
        try:
            decoded = _utf8(bytes.fromhex(match.group(0)))
        except ValueError:
            decoded = None
        if decoded:
            add(normalize(decoded))
    return "\n".join(parts)


def normalize(text):
    """Strip invisible format characters and compatibility-normalize.

    A convention term with a zero-width character inside it (U+200B,
    U+2060, U+00AD, ...) must not slip past matching: NFKC first, then
    drop every Unicode Cf character, so the check sees the same text
    a reader sees.
    """
    return "".join(ch for ch in unicodedata.normalize("NFKC", text)
                   if unicodedata.category(ch) != "Cf")


def check(text, terms):
    definitions, body = {}, []
    seen = False
    for line in text.splitlines():
        if line.lstrip().startswith(PREFIX):
            if seen:
                raise InputError("multiple definition lines")
            seen = True
            definitions = parse(line.lstrip()[len(PREFIX):])
            if not isinstance(definitions, dict) or any(
                    key not in terms or not isinstance(value, str) for key, value in definitions.items()):
                raise InputError("definitions must map configured terms to strings")
        else:
            body.append(line)
    body = "\n".join(body)
    # Match against a normalized copy: the definition line itself is
    # parsed from the raw text (NFKC would rewrite its full-width
    # colon), but term matching must not let invisible characters hide
    # a term in the body or inside a definition value.
    norm_body = expand(body)
    norm_defs = {key: expand(value) for key, value in definitions.items()}
    missing = [term for term in terms if term in norm_body and (
        not norm_defs.get(term, "").strip() or
        any(t in norm_defs.get(term, "") for t in terms))]
    if missing:
        return 3, {"verdict": "NEEDS_CLARIFICATION", "undefined": missing,
                   "next": "不开工；复述缺少明确约定的词，向发件人回问", "scope": SCOPE}
    return 0, {"verdict": "LEXICAL_CLEAR", "next": "继续其他开工检查", "scope": SCOPE}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--terms", type=Path, default=Path(__file__).with_name("terms.json"))
    p.add_argument("handoff", nargs="?", default="-")
    args = p.parse_args(argv)
    try:
        terms = load_terms(read_regular(args.terms))
        if args.handoff == "-":
            text = read(sys.stdin.buffer)
        else:
            text = read_regular(args.handoff)
        code, result = check(text, terms)
    except (InputError, UnicodeDecodeError, OSError) as error:
        code, result = 5, {"verdict": "INPUT_ERROR", "reason": str(error),
                           "next": "不开工；修正输入或配置后重新检查"}
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
