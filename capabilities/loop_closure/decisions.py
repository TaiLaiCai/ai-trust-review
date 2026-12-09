"""Append-only decision log (decision-log/v1).

Standard 05 section 7: a new success is a new row. An older fail or hold
stays. This log is not a credit PASS ledger. Exit 0 is not a stage change.
"""
import hashlib
import importlib.util
import re
from pathlib import Path

RESULTS = frozenset({"pass", "fail", "hold"})
EVIDENCE = re.compile(r"^\S+ [0-9a-f]{64}$")
SCOPE = (
    "decision log append shape only; a pass row is not a business PASS; "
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


def assess_decisions(previous_raw, current_raw):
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
        code = 0
        body = {
            "schema_version": "decision-log-check/v1",
            "findings": [],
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
