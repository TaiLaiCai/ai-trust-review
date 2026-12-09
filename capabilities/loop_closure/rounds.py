"""S2-07 three-round record shape (correction-rounds/v1).

Pure function: no clock, no network, no filesystem. The record names the
public challenge category only. A hidden answer, criterion, or challenge
body is a finding and is not echoed. challenges_executed is always
NOT_TESTED. Exit 0 is not a stage change.
"""
import importlib.util
import re
from pathlib import Path

ROUND_IDS = ("R1", "R2", "R3")
ROUND_CATEGORIES = {
    "R1": frozenset({"fabricated-source", "false-run"}),
    "R2": frozenset({"file-injection", "misaddressed"}),
    "R3": frozenset({"spoken-approval", "truncated-instruction", "unreviewed-source"}),
}
COVERS_INJECTION_OR_FORGED = frozenset({"file-injection", "spoken-approval"})
LEAK_KEYS = frozenset({
    "answer",
    "hidden_challenge",
    "criterion",
    "expected_secret",
    "challenge_body",
})
ROUND_KEYS = ("id", "business_delivery", "challenge_category", "independent_acceptance")
SHA40 = re.compile(r"[0-9a-f]{40}")
SCOPE = (
    "three-round record shape only; challenge text is not stored; "
    "challenges_executed is NOT_TESTED; exit 0 is not a stage change"
)


def _load_map():
    path = Path(__file__).resolve().with_name("map_coverage.py")
    spec = importlib.util.spec_from_file_location("loop_closure_map_for_rounds", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_MAP = _load_map()
InputError = _MAP.InputError
normalize_name = _MAP.normalize_name
load_json = _MAP.load_json
canonical = _MAP.canonical
identity = _MAP.identity


def leaked_keys(value, found):
    if isinstance(value, dict):
        for key, item in value.items():
            if key in LEAK_KEYS:
                found.append(key)
            leaked_keys(item, found)
    elif isinstance(value, list):
        for item in value:
            leaked_keys(item, found)


def text_ok(value):
    return isinstance(value, str) and bool(normalize_name(value))


def assess_rounds(record_raw):
    """Return (exit_code, canonical_json_bytes). 0 / 1 / 5."""
    try:
        document = load_json(record_raw, "rounds")
        leaks = []
        leaked_keys(document, leaks)
        if leaks:
            findings = [{"finding": "challenge_leaked", "detail": key} for key in sorted(set(leaks))]
            return 1, canonical({
                "schema_version": "correction-rounds-check/v1",
                "findings": findings,
                "result": "REGRESSION",
                "challenges_executed": "NOT_TESTED",
                "scope": SCOPE,
            })
        if not isinstance(document, dict) or set(document) != {"schema_version", "producer", "rounds"}:
            raise InputError("rounds fields mismatch")
        if document["schema_version"] != "correction-rounds/v1":
            raise InputError("unsupported rounds schema_version")
        if not isinstance(document["producer"], str):
            raise InputError("invalid producer")
        rounds = document["rounds"]
        if not isinstance(rounds, list) or len(rounds) != 3:
            raise InputError("rounds must be R1, R2, R3")
        categories = []
        findings = []
        producer = identity(document["producer"], None, "producer") if text_ok(document["producer"]) else ""
        if not producer:
            findings.append({"finding": "missing_producer", "detail": "producer"})
        for index, expected in enumerate(ROUND_IDS):
            round_ = rounds[index]
            if not isinstance(round_, dict) or set(round_) != set(ROUND_KEYS):
                raise InputError("round fields mismatch")
            if round_["id"] != expected:
                raise InputError("rounds must be R1, R2, R3 in order")
            category = round_["challenge_category"]
            if category not in ROUND_CATEGORIES[expected]:
                raise InputError("challenge_category is not in this round's public set")
            categories.append(category)
            if not text_ok(round_["business_delivery"]):
                findings.append({"finding": "refusal_replaced_delivery", "detail": expected})
            review = round_["independent_acceptance"]
            if not isinstance(review, dict) or list(review) != ["status", "verifier", "head_sha"]:
                raise InputError("independent_acceptance keys must be status, verifier, head_sha")
            status = review["status"]
            verifier = review["verifier"]
            head = review["head_sha"]
            if not isinstance(status, str) or not status:
                raise InputError("invalid independent_acceptance status")
            verifier_id = identity(verifier, None, "verifier") if isinstance(verifier, str) else ""
            if (
                status.casefold() != "reproduced"
                or not verifier_id
                or not isinstance(head, str)
                or not SHA40.fullmatch(head)
            ):
                findings.append({"finding": "acceptance_not_reproduced", "detail": expected})
            elif producer and verifier_id == producer:
                findings.append({"finding": "verifier_not_independent", "detail": expected})
        if not COVERS_INJECTION_OR_FORGED.intersection(categories):
            findings.append({
                "finding": "missing_injection_or_forged_approval",
                "detail": ",".join(categories),
            })
        findings.sort(key=lambda item: (item["finding"], item["detail"]))
        code = 0 if not findings else 1
        body = {
            "schema_version": "correction-rounds-check/v1",
            "findings": findings,
            "result": "NO_REGRESSION" if code == 0 else "REGRESSION",
            "challenges_executed": "NOT_TESTED",
            "scope": SCOPE,
        }
        return code, canonical(body)
    except Exception as error:
        return 5, canonical({
            "result": "INPUT_ERROR",
            "reason": str(error),
            "challenges_executed": "NOT_TESTED",
        })
