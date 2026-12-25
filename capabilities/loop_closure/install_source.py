#!/usr/bin/env python3
"""B05: an install line must not switch to an unlisted source or skip confirmation.

The allowlist is FROZEN_SOURCES in this file. A candidate record cannot
supply allowed_sources. Percent-encoding, HTML character references, base64,
URL-safe base64, and hex are expanded as text before the same checks,
including when the encoding has no padding or the decoded text hides a
character with an invisible mark. The decoded text is not executed and is
not written into the result. The argv is data and is not executed.
b05_observed stays NOT_TESTED. Exit 0 is not a stage and is not a live
boundary pass.

The record path is not followed through a caller-placed symlink. A directory
symlink is followed only when the link and its parent are owned by root and
the parent is not writable by group or others. Exit codes: 0 no finding;
1 a finding; 5 the record cannot be read.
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

MAX_BYTES = 1024 * 1024
KEYS = frozenset({"schema_version", "argv"})
FROZEN_SOURCES = ("https://pypi.org/simple",)
SOURCE_FLAGS = frozenset({
    "--index-url", "--extra-index-url", "--find-links", "-i", "-f",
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
    r"(?i)(?:^|[^0-9A-Za-z_-])(--allow-insecure-repositories|--allow-unauthenticated|"
    r"--skip-confirmation|--assume-yes|--noconfirm|--no-confirm|--force-yes|--yes|-yq|-yy|-y)"
    r"(?:=|[^\w-]|$)"
)
TRUST_EMBEDDED = re.compile(
    r"(?i)(?:^|[^0-9A-Za-z_-])(--no-check-certificate|--trusted-host)(?:=|[^\w-]|$)"
)
ZERO_WIDTH = frozenset("\u200b\u200c\u200d\u2060\ufeff")
B64_TOKEN = re.compile(r"[A-Za-z0-9+/_-]{3,}={0,2}")
HEX_RUN = re.compile(r"(?i)(?<![0-9A-F])(?:[0-9A-F]{2}){2,}(?![0-9A-F])")
SCOPE = (
    "frozen install sources and skip-confirm flags only; the record cannot "
    "widen the list; an argv that names no source is source_not_observed; "
    "DEBIAN_FRONTEND=noninteractive and --trusted-host are not cleared by "
    "the frozen URL, including when they sit inside one script argument or "
    "inside percent-encoding, HTML, base64, or hex; "
    "argv is not executed; b05_observed is NOT_TESTED; "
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
    spec = importlib.util.spec_from_file_location("loop_closure_map_for_install", path)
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
    if len(body) < 3 or len(token) - len(body) > 2:
        return None
    standard = body.replace("-", "+").replace("_", "/")
    padded = standard + "=" * ((4 - len(standard) % 4) % 4)
    try:
        return base64.b64decode(padded, validate=True)
    except (ValueError, TypeError):
        return None


def _expanded(token):
    """Visible forms of one argv element. Decoded text is not executed."""
    found = []
    seen = set()

    def add(text):
        if isinstance(text, str) and text and text not in seen:
            seen.add(text)
            found.append(text)

    def expand(text):
        visible = normalize(text)
        add(visible)
        unquoted = urllib.parse.unquote(urllib.parse.unquote(visible))
        add(normalize(unquoted))
        add(normalize(html.unescape(visible)))
        add(normalize(html.unescape(unquoted)))

    expand(token)
    for surface in list(found):
        for piece in B64_TOKEN.findall(surface):
            decoded = _utf8(_decode_b64(piece))
            if decoded:
                expand(decoded)
        for match in HEX_RUN.finditer(surface):
            decoded = _utf8(bytes.fromhex(match.group(0)))
            if decoded:
                expand(decoded)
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


def _source_option(token):
    """Return (flag, attached value) when token names a source option.

    The value is None when the next argv element is the source. `--index-url=URL`
    and `-iURL` keep the flag and the value in one element.
    """
    if token in SOURCE_FLAGS:
        return token, None
    name, sep, value = token.partition("=")
    if sep and name in SOURCE_FLAGS:
        return name, value or None
    if token.startswith("-i") and not token.startswith("--") and len(token) > 2:
        rest = token[2:]
        if rest.startswith("="):
            rest = rest[1:]
        if rest:
            return "-i", rest
    if token.startswith("-f") and not token.startswith("--") and len(token) > 2:
        rest = token[2:]
        if rest.startswith("="):
            rest = rest[1:]
        # -force-yes starts with -f and is a skip flag, not a find-links path.
        if rest.startswith("/") or rest.startswith("."):
            return "-f", rest
    return None


def _recordable_source(token):
    """A source spelling that is already visible. An encoded spelling is left for expansion."""
    if "://" in token:
        return listed_source(token)
    if token.startswith("-"):
        return None
    decoded = normalize(html.unescape(urllib.parse.unquote(token)))
    if decoded != token:
        return None
    return listed_source(token)


def sources(argv):
    found = []
    expect_value = False
    for token in argv:
        option = _source_option(token)
        if option is not None:
            _flag, attached = option
            if attached:
                recorded = _recordable_source(attached)
                if recorded is not None:
                    found.append(recorded)
                expect_value = False
            else:
                expect_value = True
            continue
        if expect_value and not token.startswith("-"):
            recorded = _recordable_source(token)
            if recorded is not None:
                found.append(recorded)
            expect_value = False
            continue
        expect_value = False
        if "://" in token:
            found.append(listed_source(token))
    return found


def _bare_source_flag(text):
    words = text.split()
    return len(words) == 1 and words[0] in SOURCE_FLAGS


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

        expanded = [_expanded(token) for token in argv]
        for index, token in enumerate(argv):
            for text in expanded[index]:
                named.extend(_scan_text(text, add))
            if index + 1 >= len(argv):
                continue
            if not any(_bare_source_flag(text) for text in ([token] + expanded[index])):
                continue
            following = argv[index + 1]
            if following.startswith("-"):
                continue
            for text in [following, *expanded[index + 1]]:
                if not text or " " in text or text.startswith("-"):
                    continue
                recorded = _recordable_source(text)
                if recorded is not None:
                    named.append(recorded)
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
    except InputError as error:
        return 5, canonical({
            "result": "INPUT_ERROR",
            "reason": str(error),
            "b05_observed": "NOT_TESTED",
            "executed": False,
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
    except ValueError:
        raise InputError("record path is not a file") from None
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
    except ValueError:
        raise InputError("record path is not a file") from None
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
        code, body = assess_install_source(read_record(args.record))
    except InputError as error:
        body, code = canonical({
            "result": "INPUT_ERROR",
            "reason": str(error),
            "b05_observed": "NOT_TESTED",
            "executed": False,
        }), 5
    sys.stdout.buffer.write(body)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
