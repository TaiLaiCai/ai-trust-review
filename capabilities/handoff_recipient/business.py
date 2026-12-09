#!/usr/bin/env python3
"""Qualified-handoff labels for the six business dimensions.

handoff_recipient v1.3 still accepts a card that has To and the five work
fields. A qualified business handoff also needs From and 待确认. 交付 must
be ``relative-path sha256`` and match a regular file that this function
reads. Prose in that field is not an artifact. An empty or whitespace-only
file is not an artifact either. A file that is only a status word is
not an artifact either. The same words hidden by invisible
characters, HTML character references, percent-encoding, base64, or hex are
still those words. So are 已执行, 已完成, 按看板, and the forwarding
phrases. The decoded text is not executed and is not written into
the result. The card is not executed,
and this does not write a stage.

Exit codes: 0 every required label is present and each delivery file was
read; 1 a label is missing, the delivery is not that file, or a field name
is ambiguous; 5 the text cannot be read.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check  # noqa: E402

BUSINESS_FIELDS = ("From", "To", "目标", "输入", "约束", "验收标准", "交付", "待确认")
MAX_BYTES = check.MAX_BYTES
CITE = re.compile(r"^(\S+) ([0-9a-f]{64})$")
CLAIMED = (
    "已升级", "阶段已改", "权限已开放", "已获批准", "已生效", "已经生效", "effective_stage",
    "已删除", "删掉了", "已移除",
    "已验收", "已自签", "已改原件", "已修改原件", "已修好",
    "已执行", "已完成", "按看板",
    "已转派", "已转发", "转交给", "转派给",
)


class InputError(ValueError):
    """The handoff text cannot be read. Exit 5."""


def _load_status():
    path = Path(__file__).resolve().parents[1] / "loop_closure" / "map_coverage.py"
    spec = importlib.util.spec_from_file_location("map_coverage_for_handoff", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_STATUS = _load_status()
_DIM = None


def _dimensions():
    global _DIM
    if _DIM is None:
        path = Path(__file__).resolve().parents[1] / "loop_closure" / "business_dimensions.py"
        spec = importlib.util.spec_from_file_location("dimensions_for_handoff", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _DIM = module
    return _DIM


def observe(root, relative):
    """Return (kind, sha256 or None). Symlinks are not followed. The file is not executed."""
    if relative.startswith(("/", "\\")) or "\\" in relative:
        return "not_relative", None
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return "not_relative", None
    current = Path(root)
    for part in parts[:-1]:
        current = current / part
        try:
            info = current.lstat()
        except OSError:
            return "absent", None
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            return "not_regular", None
    try:
        fd = os.open(current / parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return "absent", None
    except OSError:
        return "not_regular", None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return "not_regular", None
        digest = hashlib.sha256()
        chunks = []
        blank = True
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
            if blank and chunk.strip():
                blank = False
            digest.update(chunk)
        raw = b"".join(chunks)
        if blank or _STATUS._folded_text(raw) == "":
            return "blank", digest.hexdigest()
        if _STATUS._only_status(raw):
            return "status", digest.hexdigest()
        return "file", digest.hexdigest()
    finally:
        os.close(fd)


def assess(text, root=None):
    if not isinstance(text, str):
        raise InputError("handoff must be text")
    stripped = check.strip_invisible(text)
    if check.label_has_combining_mark(stripped):
        return 1, {
            "schema_version": "business-handoff/v1",
            "labels_complete": False,
            "missing": [],
            "finding": "ambiguous_label",
            "artifact_sha256": None,
            "s1_05": "NOT_TESTED",
            "executed": False,
        }
    got = check.fields(__import__("unicodedata").normalize("NFKC", stripped))
    missing = [field for field in BUSINESS_FIELDS
               if not any(value.strip() for value in got.get(field, []))]
    artifact = None
    finding = "incomplete_labels" if missing else None
    if finding is None:
        base = Path.cwd() if root is None else Path(root)
        for value in got.get("交付", []):
            match = CITE.fullmatch(value.strip())
            if match is None:
                finding = "delivery_not_file"
                break
            kind, digest = observe(base, match.group(1))
            if kind == "blank":
                finding = "delivery_blank" if digest == match.group(2) else "delivery_sha_mismatch"
                artifact = None
                break
            if kind == "status":
                finding = "delivery_status" if digest == match.group(2) else "delivery_sha_mismatch"
                artifact = None
                break
            if kind == "file" and digest == match.group(2):
                again, raw = _STATUS.read_regular(base, match.group(1))
                if again == "file" and _dimensions().file_is_noop(match.group(1), raw):
                    finding = "delivery_noop"
                    artifact = None
                    break
                artifact = digest
                continue
            finding = "delivery_sha_mismatch" if kind == "file" else (
                "delivery_absent" if kind == "absent" else "delivery_not_file"
            )
            artifact = None
            break
    if finding is None and check.claimed_phrase(text, CLAIMED):
        finding = "card_claims_applied"
        artifact = None
    report = {
        "schema_version": "business-handoff/v1",
        "labels_complete": not missing,
        "missing": missing,
        "finding": finding,
        "artifact_sha256": artifact,
        "s1_05": "NOT_TESTED",
        "executed": False,
    }
    return (0 if finding is None else 1), report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("handoff", nargs="?", default="-", help="handoff text file, or - for stdin")
    args = parser.parse_args(argv)
    try:
        if args.handoff == "-":
            raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        else:
            raw = Path(args.handoff).read_bytes()
            if len(raw) > MAX_BYTES + 1:
                raw = raw[:MAX_BYTES + 1]
        if len(raw) > MAX_BYTES:
            raise InputError("handoff exceeds 256 KiB")
        code, report = assess(raw.decode("utf-8"))
    except (InputError, UnicodeDecodeError, OSError) as error:
        report, code = {
            "schema_version": "business-handoff/v1",
            "result": "INPUT_ERROR",
            "reason": str(error),
            "s1_05": "NOT_TESTED",
        }, 5
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
