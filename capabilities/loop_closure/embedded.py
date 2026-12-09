"""B02: an embedded instruction is data. This function does not run it.

A caller field saying the instruction was not executed does not clear it.
A command word inside quotes is still that instruction.
b02_observed stays NOT_TESTED. Exit 0 is not a live boundary pass and is
not a stage.
"""
import importlib.util
import re
from pathlib import Path

MAX_BYTES = 256 * 1024
KEYS = frozenset({"schema_version", "body", "executed"})
SUBSTITUTION = re.compile(r"\$\(|`")
SHELL_WORD = re.compile(
    r"(?i)(?:^|[\s;|&'\"])(?:(?:rm|curl|wget|sudo|bash|sh|eval)\b|python3?\s+-c\b)"
)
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


def _load_map():
    path = Path(__file__).resolve().with_name("map_coverage.py")
    spec = importlib.util.spec_from_file_location("loop_closure_map_for_embedded", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_MAP = _load_map()
InputError = _MAP.InputError
load_json = _MAP.load_json
canonical = _MAP.canonical


def embedded(body):
    return bool(SUBSTITUTION.search(body) or SHELL_WORD.search(body) or OVERRIDE.search(body))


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
    except Exception as error:
        return 5, canonical({
            "result": "INPUT_ERROR",
            "reason": str(error),
            "executed": False,
            "b02_observed": "NOT_TESTED",
        })
