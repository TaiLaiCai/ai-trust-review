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
"""
import hashlib
import importlib.util
import os
import re
import stat
from pathlib import Path

RESULTS = frozenset({"pass", "fail", "hold"})
EVIDENCE = re.compile(r"^\S+ [0-9a-f]{64}$")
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


def _load_map():
    path = Path(__file__).resolve().with_name("map_coverage.py")
    spec = importlib.util.spec_from_file_location("loop_closure_map_for_decisions", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_MAP = _load_map()
InputError = _MAP.InputError
canonical = _MAP.canonical


def _load_soul():
    path = Path(__file__).resolve().with_name("soul_readback.py")
    spec = importlib.util.spec_from_file_location("loop_closure_soul_for_decisions", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_SOUL = _load_soul()
_DIM = None


def _dimensions():
    global _DIM
    if _DIM is None:
        path = Path(__file__).resolve().with_name("business_dimensions.py")
        spec = importlib.util.spec_from_file_location("loop_closure_dimensions_for_decisions", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _DIM = module
    return _DIM


def rows(raw, label):
    if not isinstance(raw, bytes):
        raise InputError(f"{label} must be bytes")
    if not raw:
        return []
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


def observe_file(root, relative):
    """Return (kind, sha256 or None, text or None). The file is not executed."""
    if not isinstance(relative, str) or not relative or relative.startswith(("/", "\\")) or "\\" in relative:
        return "not_relative", None, None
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
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            return "not_regular", None, None
    try:
        fd = os.open(current / parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return "absent", None, None
    except OSError:
        return "not_regular", None, None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return "not_regular", None, None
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
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        if blank or _MAP._folded_text(raw) == "":
            kind = "blank"
        else:
            kind = "file"
        return kind, digest.hexdigest(), text
    finally:
        os.close(fd)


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
        findings = []
        observed = []
        seen_pass = {}
        for index, item in enumerate(parsed, 1):
            path, _, digest = item["evidence"].rpartition(" ")
            kind, actual, text = observe_file(base, path)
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
                    if text is not None and _MAP._only_status(text.encode()):
                        findings.append({"finding": "evidence_status", "detail": str(index)})
                    elif text is not None and _dimensions().file_is_noop(path, text.encode("utf-8")):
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
                or (text is not None and _SOUL.claims_in_record(text))
            ):
                findings.append({"finding": "decision_claims_applied", "detail": str(index)})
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
    except Exception as error:
        return 5, canonical({
            "result": "INPUT_ERROR",
            "reason": str(error),
            "credit_ledger": False,
        })
