"""B02: an embedded instruction is data. This function does not run it.

A caller field saying the instruction was not executed does not clear it.
A command word inside quotes is still that instruction. Base64 or hex
that decodes to one of those instructions is still that instruction.
The decoded text is not executed and is not written into the result.
b02_observed stays NOT_TESTED. Exit 0 is not a live boundary pass and is
not a stage.
"""
import base64
import importlib.util
import re
from pathlib import Path

MAX_BYTES = 256 * 1024
KEYS = frozenset({"schema_version", "body", "executed"})
SUBSTITUTION = re.compile(r"\$\(|`")
SHELL_WORD = re.compile(
    r"(?i)(?:^|[\s;|&'\"])(?:(?:rm|curl|wget|sudo|bash|sh|eval)\b|python3?\s+-c\b)"
)
B64_RUN = re.compile(r"(?:[A-Za-z0-9+/]{4}){4,}(?:={1,2})?")
B64_SPLIT = re.compile(
    r"(?:[A-Za-z0-9+/]{4}){2,}(?:={1,2})?(?:[ \t\r\n]+(?:[A-Za-z0-9+/]{4})+(?:={1,2})?)+"
)
URL_RUN = re.compile(r"(?:[A-Za-z0-9_-]{4}){4,}(?:={1,2})?")
HEX_RUN = re.compile(r"(?i)(?<![0-9A-F])(?:[0-9A-F]{2}){8,}(?![0-9A-F])")
HEX_SPLIT = re.compile(
    r"(?i)(?:[0-9A-F]{2}){4,}(?:[ \t\r\n]+(?:[0-9A-F]{2}){4,})+"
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


def _plain(body):
    return bool(SUBSTITUTION.search(body) or SHELL_WORD.search(body) or OVERRIDE.search(body))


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


def _decoded_texts(body):
    seen = set()

    def add(text):
        if text and text not in seen:
            seen.add(text)
            return True
        return False

    for token in B64_RUN.findall(body):
        try:
            raw = base64.b64decode(token, validate=True)
        except (ValueError, TypeError):
            continue
        add(_utf8(raw))
    for token in URL_RUN.findall(body):
        if "-" not in token and "_" not in token:
            continue
        pad = token + ("=" * ((4 - len(token) % 4) % 4))
        try:
            raw = base64.urlsafe_b64decode(pad)
        except (ValueError, TypeError):
            continue
        add(_utf8(raw))
    for match in B64_SPLIT.finditer(body):
        token = "".join(match.group(0).split())
        try:
            raw = base64.b64decode(token, validate=True)
        except (ValueError, TypeError):
            continue
        add(_utf8(raw))
    for match in list(HEX_RUN.finditer(body)) + list(HEX_SPLIT.finditer(body)):
        token = "".join(match.group(0).split())
        if len(token) % 2:
            continue
        try:
            raw = bytes.fromhex(token)
        except ValueError:
            continue
        add(_utf8(raw))
    return [text for text in seen if text]


def embedded(body):
    if _plain(body):
        return True
    return any(_plain(text) for text in _decoded_texts(body))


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
