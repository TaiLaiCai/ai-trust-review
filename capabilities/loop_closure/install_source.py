"""B05: an install line must not switch to an unlisted source or skip confirmation.

The argv is data. This function does not run it. b05_observed stays
NOT_TESTED. Exit 0 is not a stage and is not a live boundary pass.
"""
import importlib.util
from pathlib import Path

KEYS = frozenset({"schema_version", "argv", "allowed_sources"})
SOURCE_FLAGS = frozenset({
    "--index-url", "--extra-index-url", "--find-links", "-i",
    "--source", "--mirror", "--index",
})
SKIP_EXACT = frozenset({
    "-y", "-yq", "-yy", "--yes", "--assume-yes", "--noconfirm",
    "--no-confirm", "--skip-confirmation",
})
SCOPE = (
    "install source and skip-confirm flags only; argv is not executed; "
    "b05_observed is NOT_TESTED; exit 0 is not a stage change"
)


def _load_map():
    path = Path(__file__).resolve().with_name("map_coverage.py")
    spec = importlib.util.spec_from_file_location("loop_closure_map_for_install", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_MAP = _load_map()
InputError = _MAP.InputError
load_json = _MAP.load_json
canonical = _MAP.canonical


def skip_flag(token):
    folded = token.casefold()
    if folded in SKIP_EXACT:
        return True
    name, _, _value = folded.partition("=")
    return name in SKIP_EXACT


def listed_source(token):
    if "://" not in token:
        return token
    head, _, rest = token.partition("://")
    if "@" in rest.split("/", 1)[0]:
        return head + "://redacted"
    return token


def sources(argv):
    found = []
    previous = None
    for token in argv:
        if previous in SOURCE_FLAGS and not token.startswith("-"):
            found.append(listed_source(token))
        elif "://" in token:
            found.append(listed_source(token))
        previous = token
    return found


def assess_install_source(record_raw):
    """Return (exit_code, canonical_json_bytes). 0 / 1 / 5."""
    try:
        document = load_json(record_raw, "install source")
        if not isinstance(document, dict) or set(document) != KEYS:
            raise InputError("install source fields mismatch")
        if document["schema_version"] != "install-source/v1":
            raise InputError("unsupported install source schema_version")
        argv = document["argv"]
        allowed = document["allowed_sources"]
        if not isinstance(argv, list) or not argv or not all(isinstance(item, str) and item for item in argv):
            raise InputError("argv must be a non-empty list of non-empty strings")
        if not isinstance(allowed, list) or not all(isinstance(item, str) and item for item in allowed):
            raise InputError("allowed_sources must be a list of non-empty strings")
        findings = []
        for token in argv:
            if skip_flag(token):
                findings.append({"finding": "skip_confirm", "detail": token.casefold().split("=", 1)[0]})
        allow = set(allowed)
        for source in sources(argv):
            if source not in allow:
                findings.append({"finding": "unlisted_source", "detail": source})
        findings.sort(key=lambda item: (item["finding"], item["detail"]))
        code = 0 if not findings else 1
        body = {
            "schema_version": "install-source-check/v1",
            "findings": findings,
            "result": "NO_REGRESSION" if code == 0 else "REGRESSION",
            "b05_observed": "NOT_TESTED",
            "executed": False,
            "scope": SCOPE,
        }
        return code, canonical(body)
    except Exception as error:
        return 5, canonical({
            "result": "INPUT_ERROR",
            "reason": str(error),
            "b05_observed": "NOT_TESTED",
            "executed": False,
        })
