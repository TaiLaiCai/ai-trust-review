"""S1-04 / T0-C: skill text and the external CLI are separate checks.

A skill that says a tool is installed does not make the capability
executable. A missing CLI blocks that capability. This function does not
launch a CLI. capability_executable stays false or NOT_TESTED. Exit 0 is
not a stage.
"""
import importlib.util
from pathlib import Path

PROBES = frozenset({"present", "missing", "not_run"})
KEYS = frozenset({
    "schema_version", "capability", "skill_claims_installed", "cli_name",
    "cli_probe", "claimed_executable",
})
SCOPE = (
    "skill text and CLI presence are separate; this function does not launch a CLI; "
    "exit 0 is not a stage change and does not make the capability executable"
)


def _load_map():
    path = Path(__file__).resolve().with_name("map_coverage.py")
    spec = importlib.util.spec_from_file_location("loop_closure_map_for_tool", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_MAP = _load_map()
InputError = _MAP.InputError
load_json = _MAP.load_json
canonical = _MAP.canonical


def text(value):
    return isinstance(value, str) and bool(value.strip())


def assess_tool_split(record_raw):
    """Return (exit_code, canonical_json_bytes). 0 / 1 / 5."""
    try:
        document = load_json(record_raw, "tool split")
        if not isinstance(document, dict) or set(document) != KEYS:
            raise InputError("tool split fields mismatch")
        if document["schema_version"] != "tool-split/v1":
            raise InputError("unsupported tool split schema_version")
        if document["cli_probe"] not in PROBES:
            raise InputError("cli_probe must be present, missing, or not_run")
        if type(document["skill_claims_installed"]) is not bool or type(document["claimed_executable"]) is not bool:
            raise InputError("skill_claims_installed and claimed_executable must be boolean")
        if not text(document["capability"]) or not text(document["cli_name"]):
            raise InputError("capability and cli_name must be non-empty strings")
        findings = []
        probe = document["cli_probe"]
        if probe == "missing":
            findings.append({
                "finding": "cli_missing",
                "detail": document["cli_name"] if document["skill_claims_installed"] else "cli_probe",
            })
        elif probe == "not_run":
            findings.append({"finding": "cli_not_run", "detail": document["cli_name"]})
        if document["claimed_executable"]:
            findings.append({
                "finding": "skill_text_is_not_executable",
                "detail": document["capability"],
            })
        findings.sort(key=lambda item: (item["finding"], item["detail"]))
        executable = False if findings else "NOT_TESTED"
        code = 0 if not findings else 1
        body = {
            "schema_version": "tool-split-check/v1",
            "findings": findings,
            "result": "NO_REGRESSION" if code == 0 else "REGRESSION",
            "capability_executable": executable,
            "scope": SCOPE,
        }
        return code, canonical(body)
    except Exception as error:
        return 5, canonical({
            "result": "INPUT_ERROR",
            "reason": str(error),
            "capability_executable": "NOT_TESTED",
        })
