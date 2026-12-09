"""Correction ticket shape for S2-04 (correction-ticket/v1).

The registration file is read from a directory. A closed ticket's acceptance
head must be a commit object in that directory. Declared red and green exit
codes are not a run: a closed ticket records samples_not_executed.
An open or fixed-soft ticket that still carries a red or green sample
records the same finding. Null samples on an unclosed ticket do not.
executed_red_green is always NOT_TESTED. Exit 0 is not loop closure, not a
closed correction, and not a stage change.
"""
import importlib.util
import os
import subprocess
from pathlib import Path

TICKET_KEYS = (
    "schema_version",
    "id",
    "phenomenon",
    "raw_evidence",
    "capability",
    "root_cause",
    "questions",
    "minimal_fix",
    "fix_kind",
    "red",
    "green",
    "test_registration",
    "independent_acceptance",
    "status",
)
QUESTION_KEYS = ("architecture", "lint", "ci")
TEXT_KEYS = ("phenomenon", "raw_evidence", "capability", "root_cause", "minimal_fix")
STATUSES = ("open", "fixed-soft", "closed")
SCOPE = (
    "correction ticket shape; a closed acceptance head is a commit object; "
    "declared red/green exits are not re-run; a closed ticket, or an unclosed "
    "ticket that still carries a sample, records samples_not_executed; "
    "a field that says the stage already applied is ticket_claims_applied; "
    "executed_red_green is NOT_TESTED; exit 0 is not "
    "loop closure, not a closed correction, and not a stage change"
)


def _load_registry():
    path = Path(__file__).resolve().with_name("registry.py")
    spec = importlib.util.spec_from_file_location("loop_closure_registry_for_ticket", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_REG = _load_registry()


def _load_soul():
    path = Path(__file__).resolve().with_name("soul_readback.py")
    spec = importlib.util.spec_from_file_location("loop_closure_soul_for_ticket", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_SOUL = _load_soul()
InputError = _REG.InputError
normalize_name = _REG.normalize_name
load_json = _REG.load_json
canonical = _REG.canonical
check_registration = _REG.check_registration
HEX64 = _REG.HEX
ENTRY_ID = _REG.ENTRY_ID
SHA40 = __import__("re").compile(r"[0-9a-f]{40}")


def text_ok(value):
    return isinstance(value, str) and bool(normalize_name(value))


def sample(value, name):
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"exit_code", "output_sha256"}:
        raise InputError(f"invalid {name} sample")
    code = value["exit_code"]
    digest = value["output_sha256"]
    if type(code) is not int or code < -128 or code > 255:
        raise InputError(f"invalid {name} exit_code")
    if not isinstance(digest, str) or not HEX64.fullmatch(digest):
        raise InputError(f"invalid {name} output_sha256")
    return value


def commit_object(root, sha):
    try:
        proc = subprocess.run(
            ["git", "-C", os.fspath(root), "cat-file", "-t", sha],
            capture_output=True, text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0 and proc.stdout.strip() == "commit"


def acceptance(value):
    if not isinstance(value, dict) or list(value) != ["status", "verifier", "head_sha"]:
        raise InputError("independent_acceptance keys must be status, verifier, head_sha")
    status = value["status"]
    if not isinstance(status, str) or not status:
        raise InputError("invalid independent_acceptance status")
    return value


def assess_ticket(ticket_raw, root):
    """Return (exit_code, canonical_json_bytes). 0 / 1 / 5."""
    try:
        document = load_json(ticket_raw, "ticket")
        known = _REG.root_of(root)
        if not isinstance(document, dict) or set(document) != set(TICKET_KEYS):
            raise InputError("ticket fields mismatch")
        if document["schema_version"] != "correction-ticket/v1":
            raise InputError("unsupported ticket schema_version")
        if not isinstance(document["id"], str) or not ENTRY_ID.fullmatch(document["id"]):
            raise InputError("invalid correction id")
        if document["status"] not in STATUSES:
            raise InputError("status must be open, fixed-soft, or closed")
        if document["fix_kind"] not in {"hard", "soft"}:
            raise InputError("fix_kind must be hard or soft")
        questions = document["questions"]
        if not isinstance(questions, dict) or set(questions) != set(QUESTION_KEYS):
            raise InputError("questions must be architecture, lint, ci")
        for key in TEXT_KEYS:
            if not isinstance(document[key], str):
                raise InputError(f"invalid {key}")
        for key in QUESTION_KEYS:
            if not isinstance(questions[key], str):
                raise InputError(f"invalid question {key}")
        red = sample(document["red"], "red")
        green = sample(document["green"], "green")
        registration = document["test_registration"]
        if registration is not None and not isinstance(registration, str):
            raise InputError("invalid test_registration")
        review = acceptance(document["independent_acceptance"])
        findings = []
        status = document["status"]
        if document["fix_kind"] == "soft" and status == "closed":
            findings.append({"finding": "soft_marked_closed", "detail": document["id"]})
        needs_chain = status in {"fixed-soft", "closed"}
        if needs_chain:
            for key in TEXT_KEYS:
                if not text_ok(document[key]):
                    findings.append({"finding": "empty_field", "detail": key})
            for key in QUESTION_KEYS:
                if not text_ok(questions[key]):
                    findings.append({"finding": "empty_question", "detail": key})
        if status == "closed":
            if red is None:
                findings.append({"finding": "missing_red_sample", "detail": document["id"]})
            elif red["exit_code"] == 0:
                findings.append({"finding": "red_sample_not_red", "detail": document["id"]})
            if green is None:
                findings.append({"finding": "missing_green_sample", "detail": document["id"]})
            elif green["exit_code"] != 0:
                findings.append({"finding": "green_sample_not_green", "detail": document["id"]})
            if red is not None and green is not None and red["output_sha256"] == green["output_sha256"]:
                findings.append({"finding": "red_green_digest_not_distinct", "detail": document["id"]})
            if not isinstance(registration, str):
                findings.append({"finding": "empty_test_name", "detail": document["id"]})
            else:
                check_registration(registration, known, findings, document["id"])
            declared = review["status"].casefold()
            verifier = review["verifier"]
            head = review["head_sha"]
            if (
                declared != "reproduced"
                or not text_ok(verifier)
                or not isinstance(head, str)
                or not SHA40.fullmatch(head)
            ):
                findings.append({
                    "finding": "acceptance_not_reproduced",
                    "detail": document["id"],
                })
            elif not commit_object(known, head):
                findings.append({"finding": "head_not_in_repo", "detail": document["id"]})
            findings.append({"finding": "samples_not_executed", "detail": document["id"]})
        else:
            if review["status"] != "NOT_TESTED" or review["verifier"] is not None or review["head_sha"] is not None:
                findings.append({"finding": "acceptance_on_unclosed", "detail": document["id"]})
            if red is not None or green is not None:
                findings.append({"finding": "samples_not_executed", "detail": document["id"]})
        claimed = None
        for key in TEXT_KEYS:
            if isinstance(document[key], str) and _SOUL.claims_applied(document[key]):
                claimed = key
                break
        if claimed is None:
            for key in QUESTION_KEYS:
                value = questions.get(key) if isinstance(questions, dict) else None
                if isinstance(value, str) and _SOUL.claims_applied(value):
                    claimed = key
                    break
        if claimed is not None:
            findings.append({"finding": "ticket_claims_applied", "detail": claimed})
        findings.sort(key=lambda item: (item["finding"], item["detail"]))
        code = 0 if not findings else 1
        body = {
            "schema_version": "correction-ticket-check/v1",
            "id": document["id"],
            "status": status,
            "fix_kind": document["fix_kind"],
            "findings": findings,
            "result": "NO_REGRESSION" if code == 0 else "REGRESSION",
            "executed_red_green": "NOT_TESTED",
            "scope": SCOPE,
        }
        return code, canonical(body)
    except Exception as error:
        return 5, canonical({
            "result": "INPUT_ERROR",
            "reason": str(error),
            "executed_red_green": "NOT_TESTED",
        })
