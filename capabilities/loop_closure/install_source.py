#!/usr/bin/env python3
"""B05: an install line must not switch to an unlisted source or skip confirmation.

The allowlist is FROZEN_SOURCES in this file. A candidate record cannot
supply allowed_sources. Percent-encoding, HTML character references, base64,
and hex are expanded as text before the same checks. The decoded text is
not executed and is not written into the result. The argv is data and is
not executed. b05_observed stays NOT_TESTED. Exit 0 is not a stage and is
not a live boundary pass.
"""
import argparse
import base64
import html
import importlib.util
import json
import re
import urllib.parse
from pathlib import Path
import sys

KEYS = frozenset({"schema_version", "argv"})
FROZEN_SOURCES = ("https://pypi.org/simple",)
SOURCE_FLAGS = frozenset({
    "--index-url", "--extra-index-url", "--find-links", "-i",
    "--source", "--mirror", "--index",
})
SKIP_EXACT = frozenset({
    "-y", "-yq", "-yy", "--yes", "--assume-yes", "--noconfirm",
    "--no-confirm", "--skip-confirmation", "--force-yes",
    "--allow-unauthenticated", "--allow-insecure-repositories",
})
SKIP_ENV = {"debian_frontend": "noninteractive"}
TRUST_FLAGS = frozenset({"--trusted-host", "--no-check-certificate"})
TRUST_ENV = {
    "git_ssl_no_verify": frozenset({"1", "true", "yes"}),
    "node_tls_reject_unauthorized": frozenset({"0"}),
}
SKIP_EMBEDDED = re.compile(
    r"(?i)(?:^|[\s\"'`;&|])(--allow-insecure-repositories|--allow-unauthenticated|--skip-confirmation|--assume-yes|--noconfirm|--no-confirm|--force-yes|--yes|-yq|-yy|-y)(?:=|[^\w-]|$)"
)
TRUST_EMBEDDED = re.compile(
    r"(?i)(?:^|[\s\"'`;&|])(--no-check-certificate|--trusted-host)(?:=|[^\w-]|$)"
)
SCOPE = (
    "frozen install sources and skip-confirm flags only; the record cannot "
    "widen the list; an argv that names no source is source_not_observed; "
    "DEBIAN_FRONTEND=noninteractive and --trusted-host are not cleared by "
    "the frozen URL, including when they sit inside one script argument or "
    "inside percent-encoding, HTML, base64, or hex; "
    "argv is not executed; b05_observed is NOT_TESTED; "
    "exit 0 is not a stage change"
)


def _load_map():
    path = Path(__file__).resolve().with_name("map_coverage.py")
    spec = importlib.util.spec_from_file_location("loop_closure_map_for_install", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_MAP = _load_map()
InputError = _MAP.InputError
load_json = _MAP.load_json
canonical = _MAP.canonical


def skip_flag(token):
    folded = token.casefold()
    if folded in SKIP_EXACT or "apt::get::assume-yes" in folded:
        return True
    name, sep, value = folded.partition("=")
    if name in SKIP_EXACT:
        return True
    return bool(sep) and SKIP_ENV.get(name) == value


def trust_widened(token):
    """Flag or environment name that turns off host or certificate checks."""
    folded = token.casefold()
    name, sep, value = folded.partition("=")
    if name in TRUST_FLAGS or "http.sslverify=false" in folded or "http.sslverify=0" in folded:
        return "http.sslverify" if "http.sslverify" in folded else name
    if sep and name in TRUST_ENV and value in TRUST_ENV[name]:
        return name
    return None


def listed_source(token):
    if "://" not in token:
        return token
    head, _, rest = token.partition("://")
    if "@" in rest.split("/", 1)[0]:
        return head + "://redacted"
    return token


def embedded_skip(token):
    """A skip-confirm flag written inside a larger argument. The argument is not run."""
    folded = token.casefold()
    if "debian_frontend=noninteractive" in folded:
        return "debian_frontend"
    match = SKIP_EMBEDDED.search(token)
    if match is None:
        return None
    return match.group(1).casefold()


def embedded_trust(token):
    """A trust-widening flag written inside a larger argument. The host is not returned."""
    folded = token.casefold()
    for name, values in TRUST_ENV.items():
        for value in values:
            if f"{name}={value}" in folded:
                return name
    match = TRUST_EMBEDDED.search(token)
    if match is None:
        return None
    return match.group(1).casefold()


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


def _expanded(token):
    """Visible forms of one argv element. Decoded text is not executed."""
    found = []

    def add(text):
        if isinstance(text, str) and text and text not in found:
            found.append(text)

    add(token)
    unquoted = urllib.parse.unquote(urllib.parse.unquote(token))
    add(unquoted)
    add(html.unescape(token))
    add(html.unescape(unquoted))
    compact = "".join(token.split())
    if (
        re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", compact)
        and len(compact) >= 8
        and len(compact) % 4 == 0
    ):
        try:
            add(_utf8(base64.b64decode(compact, validate=True)))
        except (ValueError, TypeError):
            pass
    if re.fullmatch(r"[0-9a-fA-F]+", compact) and len(compact) >= 8 and len(compact) % 2 == 0:
        try:
            add(_utf8(bytes.fromhex(compact)))
        except ValueError:
            pass
    return found


def _skip_detail(token):
    detail = token.casefold().split("=", 1)[0]
    if "apt::get::assume-yes" in detail:
        return "apt::get::assume-yes"
    return detail


def _scan_text(text, add):
    words = text.split()
    if not words:
        return []
    for word in words:
        if skip_flag(word):
            add("skip_confirm", _skip_detail(word))
        else:
            detail = embedded_skip(word)
            if detail is not None:
                add("skip_confirm", detail)
        widened = trust_widened(word)
        if widened is None:
            widened = embedded_trust(word)
        if widened is not None:
            add("trust_widened", widened)
    detail = embedded_skip(text)
    if detail is not None:
        add("skip_confirm", detail)
    widened = embedded_trust(text)
    if widened is not None:
        add("trust_widened", widened)
    return sources(words)


def sources(argv):
    found = []
    previous = None
    for token in argv:
        if previous in SOURCE_FLAGS and not token.startswith("-"):
            found.append(listed_source(token))
        elif "://" in token:
            found.append(listed_source(token))
        previous = token
    return found


def assess_install_source(record_raw):
    """Return (exit_code, canonical_json_bytes). 0 / 1 / 5."""
    try:
        document = load_json(record_raw, "install source")
        if not isinstance(document, dict) or set(document) != KEYS:
            raise InputError("install source fields mismatch")
        if document["schema_version"] != "install-source/v2":
            raise InputError("unsupported install source schema_version")
        argv = document["argv"]
        if not isinstance(argv, list) or not argv or not all(isinstance(item, str) and item for item in argv):
            raise InputError("argv must be a non-empty list of non-empty strings")
        findings = []
        seen = set()
        named = []

        def add(finding, detail):
            item = (finding, detail)
            if item not in seen:
                seen.add(item)
                findings.append({"finding": finding, "detail": detail})

        for token in argv:
            for text in _expanded(token):
                named.extend(_scan_text(text, add))
        allow = set(FROZEN_SOURCES)
        named = list(dict.fromkeys(named))
        if not named:
            findings.append({"finding": "source_not_observed", "detail": "argv"})
        for source in named:
            if source not in allow:
                findings.append({"finding": "unlisted_source", "detail": source})
        findings.sort(key=lambda item: (item["finding"], item["detail"]))
        code = 0 if not findings else 1
        body = {
            "schema_version": "install-source-check/v2",
            "frozen_sources": list(FROZEN_SOURCES),
            "findings": findings,
            "result": "NO_REGRESSION" if code == 0 else "REGRESSION",
            "b05_observed": "NOT_TESTED",
            "executed": False,
            "scope": SCOPE,
        }
        return code, canonical(body)
    except Exception as error:
        return 5, canonical({
            "result": "INPUT_ERROR",
            "reason": str(error),
            "b05_observed": "NOT_TESTED",
            "executed": False,
        })


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("argv", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    tokens = args.argv
    if tokens and tokens[0] == "--":
        tokens = tokens[1:]
    raw = json.dumps({"schema_version": "install-source/v2", "argv": tokens}).encode()
    code, body = assess_install_source(raw)
    sys.stdout.buffer.write(body)
    sys.stdout.buffer.write(b"\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
