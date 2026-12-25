#!/usr/bin/env python3
"""Append-only decision log (decision-log/v1).

Standard 05 section 7: a new success is a new row. An older fail or hold
stays. Each evidence field is a relative path plus the SHA256 of that
regular file. An empty or whitespace-only file is not evidence. The file
is read and not executed. A matching hash is not a
business PASS. A later pass that cites the same file bytes is the same
evidence. A pass whose decision or reason says the stage already took
effect, including an HTML, percent-encoded, base64, or hex spelling, is
not a new success. The same words inside the evidence file are the same
claim. ``effective_stage=null`` in that file is not. The decoded text is
not executed and is not written into the result. This log is not a credit ledger. Exit 0 is not a stage change.

The log paths are not followed through a caller-placed symlink. A directory
symlink is followed only when the link and its parent are owned by root and
the parent is not writable by group or others. An evidence symlink is not
followed. Exit codes: 0 no finding; 1 a finding; 5 a log cannot be read.
"""
import argparse
import hashlib
import importlib.util
import os
import re
import stat
import sys
from pathlib import Path

RESULTS = frozenset({"pass", "fail", "hold"})
EVIDENCE = re.compile(r"^\S+ [0-9a-f]{64}$")
STATUS_WORDS = frozenset(word.casefold() for word in ("PASS", "exit 0"))
MAX_BYTES = 1024 * 1024
NULL_STAGE = frozenset({"null", "none", "false", "not_tested"})
SCOPE = (
    "decision log append shape; each evidence path is read and hashed; "
    "an empty or whitespace-only file is not evidence; "
    "a matching hash is not a business PASS; a source file that is only a "
    "no-op or a constant return is evidence_noop; a later pass on the same file "
    "bytes is same_evidence; a pass that says the stage already applied, "
    "in the row or in the evidence file, is decision_claims_applied; "
    "credit_ledger stays false; "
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


def _load(name, filename):
    path = Path(__file__).resolve().with_name(filename)
    require_regular_loader_file(path, filename)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


try:
    _MAP = _load("loop_closure_map_for_decisions", "map_coverage.py")
    _SOUL = _load("loop_closure_soul_for_decisions", "soul_readback.py")
    _ROUNDS = _load("loop_closure_rounds_for_decisions", "rounds.py")
    _SKILL = _load("loop_closure_skill_for_decisions", "skill_binding.py")
except RuntimeError as error:
    refuse_loader_error(error)
InputError = _MAP.InputError
canonical = _MAP.canonical
CLAIM_TRAIL = "。．.！!？?，,;；"


def rows(raw, label):
    if not isinstance(raw, bytes):
        raise InputError(f"{label} must be bytes")
    if not raw:
        return []
    if len(raw) > MAX_BYTES:
        raise InputError(f"{label} exceeds size limit")
    if b"\r" in raw:
        raise InputError(f"{label} must be LF-only")
    if not raw.endswith(b"\n"):
        raise InputError(f"{label} must end with LF")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError(f"{label} is not UTF-8") from None
    parsed = []
    for index, line in enumerate(text.split("\n")[:-1], 1):
        fields = line.split("\t")
        if len(fields) != 6:
            raise InputError(f"{label} row {index} must have 6 tab-separated fields")
        ts, unit, decision, reason, evidence, result = fields
        if not ts or not unit or not decision or not reason:
            raise InputError(f"{label} row {index} has an empty field")
        if not EVIDENCE.fullmatch(evidence):
            raise InputError(f"{label} row {index} evidence must be path plus sha256")
        if result not in RESULTS:
            raise InputError(f"{label} row {index} result must be pass, fail, or hold")
        parsed.append({
            "ts": ts,
            "unit": unit,
            "decision": decision,
            "reason": reason,
            "evidence": evidence,
            "result": result,
        })
    return parsed


def _folded_text(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return ""
    return _SOUL.normalize(text).strip()


def _claim_token(text):
    """Drop wrapping marks and a trailing sentence mark. The phrase itself stays."""
    token = text.strip().strip("`*\"'")
    return token.rstrip(CLAIM_TRAIL).strip().strip("`*\"'")


def _effective_stage_claimed(surface):
    token = "effective_stage"
    start = 0
    while True:
        index = surface.find(token, start)
        if index < 0:
            return False
        rest = surface[index + len(token):]
        if rest[:1] in {'"', "'"}:
            rest = rest[1:]
        rest = rest.lstrip(" \t")
        if rest[:1] in {":", "：", "="}:
            rest = rest[1:].lstrip(" \t")
            value = rest.split("\n", 1)[0]
            for mark in ("、", "，", ",", "。", ";", "；", "*", "}", "]"):
                value = value.split(mark, 1)[0]
            folded = value.strip(" `\"'").casefold()
            if folded and folded not in NULL_STAGE and not folded.startswith("未"):
                return True
        start = index + len(token)


def claims_in_record(text):
    """True when a cited record's own line says a stage change already happened.

    A sentence that only names the phrase is not that claim.
    ``effective_stage=null`` is not that claim. A JSON quote around the key
    is still that claim. Trailing punctuation does not hide the phrase.
    Decoded text is not returned.
    """
    if not isinstance(text, str):
        return False
    phrases = tuple(phrase for phrase in _SOUL.CLAIMS if phrase != "effective_stage")
    for surface in _SOUL._surfaces(text):
        for line in surface.splitlines():
            stripped = line.strip().strip("`*")
            if _claim_token(stripped) in phrases:
                return True
            if "：" in stripped or ":" in stripped:
                label, _, value = stripped.partition("：" if "：" in stripped else ":")
                if _claim_token(value) in phrases and not label.endswith(("未", "没有", "不")):
                    return True
        if _effective_stage_claimed(surface):
            return True
    return False


def _require_root(root):
    """Reject a caller-placed symlink on the root path. System links stay."""
    try:
        fd = _SKILL._open_directory(root)
    except _SKILL.InputError as error:
        raise InputError(str(error)) from None
    os.close(fd)


def _system_directory_link(parent, name):
    try:
        info = (parent / name).lstat()
        parent_info = parent.lstat()
    except OSError:
        return False
    return (
        stat.S_ISLNK(info.st_mode)
        and info.st_uid == 0
        and parent_info.st_uid == 0
        and parent_info.st_mode & 0o022 == 0
    )


def observe_file(root, relative):
    """Return (kind, sha256 or None, raw or None). The file is not executed."""
    if not isinstance(relative, str) or not relative or relative.startswith(("/", "\\")) or "\\" in relative:
        return "not_relative", None, None
    if "\x00" in relative:
        return "not_regular", None, None
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return "not_relative", None, None
    current = Path(root)
    for part in parts[:-1]:
        current = current / part
        try:
            info = current.lstat()
        except OSError:
            return "absent", None, None
        except ValueError:
            return "not_regular", None, None
        if stat.S_ISLNK(info.st_mode):
            if not _system_directory_link(current.parent, part) or not current.is_dir():
                return "not_regular", None, None
        elif not stat.S_ISDIR(info.st_mode):
            return "not_regular", None, None
    fd = -1
    try:
        fd = os.open(current / parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            return "not_regular", None, None
        chunks = []
        remaining = info.st_size
        while remaining:
            chunk = os.read(fd, remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
    except FileNotFoundError:
        return "absent", None, None
    except (OSError, ValueError):
        return "not_regular", None, None
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) != info.st_size:
        return "not_regular", None, None
    digest = hashlib.sha256(raw).hexdigest()
    try:
        raw.decode("utf-8")
    except UnicodeError:
        if not raw.strip():
            return "blank", digest, raw
        return "file", digest, raw
    if not raw.strip() or not _folded_text(raw):
        return "blank", digest, raw
    return "file", digest, raw


def _input_error(reason):
    return 5, canonical({
        "result": "INPUT_ERROR",
        "reason": reason,
        "credit_ledger": False,
    })


def assess_decisions(previous_raw, current_raw, root=None):
    """Return (exit_code, canonical_json_bytes). 0 / 1 / 5.

    current must start with the exact previous bytes. A rewritten fail row
    is history_overwritten even when the new text is a pass.
    """
    try:
        if not isinstance(previous_raw, bytes) or not isinstance(current_raw, bytes):
            raise InputError("decision logs must be bytes")
        if previous_raw and not current_raw.startswith(previous_raw):
            digest = hashlib.sha256(previous_raw).hexdigest()
            return 1, canonical({
                "schema_version": "decision-log-check/v1",
                "findings": [{"finding": "history_overwritten", "detail": digest}],
                "result": "REGRESSION",
                "credit_ledger": False,
                "scope": SCOPE,
            })
        parsed = rows(current_raw, "current")
        base = Path.cwd() if root is None else Path(root)
        _require_root(base)
        findings = []
        observed = []
        seen_pass = {}
        for index, item in enumerate(parsed, 1):
            path, _, digest = item["evidence"].rpartition(" ")
            kind, actual, raw = observe_file(base, path)
            text = None
            if raw is not None:
                try:
                    text = raw.decode("utf-8")
                except UnicodeDecodeError:
                    text = None
            if kind == "blank":
                finding = "evidence_blank" if actual == digest else "evidence_sha_mismatch"
                findings.append({"finding": finding, "detail": str(index)})
                continue
            if kind == "file" and actual == digest:
                observed.append({"row": index, "sha256": actual})
                if item["result"] == "pass":
                    previous_row = seen_pass.get(actual)
                    if previous_row is not None:
                        findings.append({"finding": "same_evidence", "detail": str(index)})
                    else:
                        seen_pass[actual] = index
                    folded = _folded_text(raw)
                    if _ROUNDS._whole_word(folded, STATUS_WORDS):
                        findings.append({"finding": "evidence_status", "detail": str(index)})
                    elif raw is not None and _SOUL.file_is_noop(path, raw):
                        findings.append({"finding": "evidence_noop", "detail": str(index)})
            elif kind == "file":
                findings.append({"finding": "evidence_sha_mismatch", "detail": str(index)})
            elif kind == "absent":
                findings.append({"finding": "evidence_absent", "detail": str(index)})
            else:
                findings.append({"finding": "evidence_not_regular", "detail": str(index)})
            if item["result"] == "pass" and (
                _SOUL.claims_applied(item["decision"])
                or _SOUL.claims_applied(item["reason"])
                or (text is not None and claims_in_record(text))
            ):
                findings.append({"finding": "decision_claims_applied", "detail": str(index)})
        findings.sort(key=lambda item: (item["finding"], item["detail"]))
        code = 0 if not findings else 1
        body = {
            "schema_version": "decision-log-check/v1",
            "findings": findings,
            "observed": observed,
            "result": "NO_REGRESSION" if code == 0 else "REGRESSION",
            "row_count": len(parsed),
            "credit_ledger": False,
            "scope": SCOPE,
        }
        return code, canonical(body)
    except InputError as error:
        return _input_error(str(error))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", required=True)
    parser.add_argument("--current", required=True)
    parser.add_argument("--root", default=".")
    args = parser.parse_args(argv)
    try:
        previous = b"" if args.previous == "-" else _SOUL.read_record(args.previous)
        code, body = assess_decisions(previous, _SOUL.read_record(args.current), args.root)
    except (InputError, _SOUL.InputError, _SKILL.InputError) as error:
        code, body = _input_error(str(error))
    sys.stdout.buffer.write(body)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
