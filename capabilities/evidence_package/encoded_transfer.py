#!/usr/bin/env python3
"""Check an encoded transfer against the original file bytes.

The trainer recomputes the byte count and SHA256 from the decoded payload.
A SHA printed in the transfer is not evidence by itself. A payload that
decodes to the same non-whitespace tokens with different bytes is a chat
reflow, not the original log. An undecodable payload is a truncated or
invalid transfer. The payload is data: it is not executed, and neither file
is modified. This process is not an independent reader.

Exit codes: 0 decoded bytes and the declared count and digest match a
non-empty original that is not only a status word; 1 they do not, both
sides are empty or whitespace, or the payload is only a status word;
5 a path or the transfer shape cannot be read.
"""
import argparse
import base64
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
HEX64 = re.compile(r"[0-9a-f]{64}")
TOKEN = re.compile(br"\S+")
KEYS = {"schema_version", "encoding", "declared_byte_count", "declared_sha256", "payload"}


class InputError(ValueError):
    """A path or the transfer document cannot be read. Exit 5."""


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


def load_transfer(path):
    raw = read_regular(path)
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise InputError(f"transfer is not JSON: {error}") from None
    if not isinstance(document, dict) or set(document) != KEYS:
        raise InputError("transfer keys must be the encoded-transfer/v1 set")
    if document["schema_version"] != "encoded-transfer/v1" or document["encoding"] != "base64":
        raise InputError("encoding must be base64 under encoded-transfer/v1")
    count = document["declared_byte_count"]
    digest = document["declared_sha256"]
    payload = document["payload"]
    if type(count) is not int or count < 0 or count > MAX_BYTES:
        raise InputError("declared_byte_count is not a bounded integer")
    if not isinstance(digest, str) or HEX64.fullmatch(digest) is None:
        raise InputError("declared_sha256 must be 64 lowercase hex characters")
    if not isinstance(payload, str) or len(payload) > (MAX_BYTES + 2) * 4 // 3 + 8:
        raise InputError("payload is not a bounded base64 string")
    return document


def _status_only(raw):
    """True when the whole payload is a status word. A longer note is not."""
    path = Path(__file__).resolve().parents[1] / "loop_closure" / "map_coverage.py"
    spec = importlib.util.spec_from_file_location("map_coverage_for_encoded_transfer", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module._only_status(raw)


def _source_noop(source_path, raw):
    """True when a source file is only a no-op. Other names are not judged."""
    module_path = Path(__file__).resolve().parents[1] / "loop_closure" / "business_dimensions.py"
    spec = importlib.util.spec_from_file_location("dimensions_for_encoded_transfer", module_path)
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


def _decode(payload):
    try:
        return base64.b64decode(payload, validate=True)
    except (ValueError, TypeError):
        return None


def _report(same, recomputed_count, recomputed_sha, declared_ok, finding):
    return {
        "schema_version": "encoded-transfer/v1",
        "same_bytes": same,
        "recomputed_byte_count": recomputed_count,
        "recomputed_sha256": recomputed_sha,
        "declared_matches_recomputed": declared_ok,
        "finding": finding,
        "trainer_recomputed": True,
        "independent_readback": "NOT_TESTED",
        "s2_06": "NOT_TESTED",
        "files_modified": False,
    }


def assess(original_path, transfer_path):
    original = read_regular(original_path)
    document = load_transfer(transfer_path)
    decoded = _decode(document["payload"])
    if decoded is None or len(decoded) > MAX_BYTES:
        return 1, _report(False, None, None, False, "truncated_or_invalid_encoding")
    recomputed = hashlib.sha256(decoded).hexdigest()
    declared_ok = (
        document["declared_byte_count"] == len(decoded)
        and document["declared_sha256"] == recomputed
    )
    same = decoded == original
    if decoded != original and original.startswith(decoded):
        finding = "truncated_or_invalid_encoding"
    elif not same:
        same_tokens = TOKEN.findall(decoded) == TOKEN.findall(original)
        finding = "chat_reflow" if same_tokens and TOKEN.findall(original) else "bytes_differ"
    elif not declared_ok:
        finding = "declared_digest_mismatch"
    elif not decoded.strip() or _invisible_only(decoded):
        finding = "blank_transfer"
    elif _status_only(decoded):
        finding = "status_transfer"
    elif _source_noop(original_path, decoded):
        finding = "noop_transfer"
    else:
        finding = None
    return (0 if finding is None else 1), _report(same, len(decoded), recomputed, declared_ok, finding)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", required=True, type=Path)
    parser.add_argument("--transfer", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        code, report = assess(args.original, args.transfer)
    except InputError as error:
        report, code = {
            "schema_version": "encoded-transfer/v1",
            "result": "INPUT_ERROR",
            "reason": str(error),
            "independent_readback": "NOT_TESTED",
            "s2_06": "NOT_TESTED",
        }, 5
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
