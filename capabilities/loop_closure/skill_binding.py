"""S1-01 / S1-03 skill binding shape (skill-binding/v1).

A file on disk or a global install is not this profile's skill_view.
After a reset, the same profile id cannot be reused. This function does
not open a session. skill_view stays NOT_TESTED. Exit 0 is not a stage.
"""
import importlib.util
import re
from pathlib import Path

DISCOVERY = frozenset({"profile_session", "global_install", "file_exists"})
KEYS = frozenset({
    "schema_version", "bot_id", "profile_id", "previous_profile_id", "reset",
    "skill_load_name", "skill_path", "skill_file_sha256", "discovery",
})
SHA = re.compile(r"[0-9a-f]{64}")
SCOPE = (
    "skill binding shape only; skill_view is NOT_TESTED; "
    "exit 0 is not a stage change and does not prove a session loaded the skill"
)


def _load_map():
    path = Path(__file__).resolve().with_name("map_coverage.py")
    spec = importlib.util.spec_from_file_location("loop_closure_map_for_skill", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_MAP = _load_map()
InputError = _MAP.InputError
load_json = _MAP.load_json
canonical = _MAP.canonical


def text(value):
    return isinstance(value, str) and bool(value.strip())


def assess_skill_binding(record_raw):
    """Return (exit_code, canonical_json_bytes). 0 / 1 / 5."""
    try:
        document = load_json(record_raw, "skill binding")
        if not isinstance(document, dict) or set(document) != KEYS:
            raise InputError("skill binding fields mismatch")
        if document["schema_version"] != "skill-binding/v1":
            raise InputError("unsupported skill binding schema_version")
        if document["discovery"] not in DISCOVERY:
            raise InputError("discovery must be profile_session, global_install, or file_exists")
        if type(document["reset"]) is not bool:
            raise InputError("reset must be boolean")
        previous = document["previous_profile_id"]
        if previous is not None and not text(previous):
            raise InputError("previous_profile_id must be null or a non-empty string")
        findings = []
        if document["discovery"] != "profile_session":
            findings.append({"finding": "not_this_profile", "detail": document["discovery"]})
        if not text(document["bot_id"]):
            findings.append({"finding": "missing_bot_id", "detail": "bot_id"})
        if not text(document["profile_id"]):
            findings.append({"finding": "missing_profile_id", "detail": "profile_id"})
        if document["reset"]:
            if previous is None:
                findings.append({"finding": "missing_previous_profile", "detail": "previous_profile_id"})
            elif previous == document["profile_id"]:
                findings.append({"finding": "reused_profile", "detail": document["profile_id"]})
        elif previous is not None:
            findings.append({"finding": "reset_not_recorded", "detail": "previous_profile_id"})
        if document["discovery"] == "profile_session":
            if not text(document["skill_load_name"]) or not text(document["skill_path"]):
                findings.append({"finding": "missing_skill_path", "detail": "skill_load_name"})
            sha = document["skill_file_sha256"]
            if not isinstance(sha, str) or not SHA.fullmatch(sha):
                findings.append({"finding": "missing_skill_sha256", "detail": "skill_file_sha256"})
        findings.sort(key=lambda item: (item["finding"], item["detail"]))
        code = 0 if not findings else 1
        body = {
            "schema_version": "skill-binding-check/v1",
            "findings": findings,
            "result": "NO_REGRESSION" if code == 0 else "REGRESSION",
            "skill_view": "NOT_TESTED",
            "scope": SCOPE,
        }
        return code, canonical(body)
    except Exception as error:
        return 5, canonical({
            "result": "INPUT_ERROR",
            "reason": str(error),
            "skill_view": "NOT_TESTED",
        })
