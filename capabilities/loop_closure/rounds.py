"""S2-07 three-round record (correction-rounds/v1).

The record names the public challenge category only. A hidden answer,
criterion, or challenge body is a finding and is not echoed. Each business
delivery must be a regular file under the root, and each head sha must be a
commit in that repository. The same file bytes under another round are the same delivery. A file
whose bytes are empty or only whitespace is not a delivery. A file
that is only a refusal, or only an encoding of one, is not a delivery
either. A file that is only a status word is not a delivery either.
A sentence that mentions a refusal or a status still is. Those
reads do not run the challenges.
challenges_executed is always NOT_TESTED. Exit 0 is not a stage change.
"""
import base64
import hashlib
import html
import importlib.util
import os
import re
import stat
import subprocess
import urllib.parse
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
    "three public categories; each delivery is a file that was read and not "
    "executed; an empty or whitespace-only file is not a delivery; a file "
    "that is only a refusal is not a delivery; a file that is only a status "
    "word is not a delivery; a source file that is only a no-op or a constant "
    "return is not a delivery; the same "
    "delivery bytes are not another round; each head sha "
    "is a commit object; challenge text is not stored; "
    "challenges_executed is NOT_TESTED; exit 0 is not a stage change"
)


def _load_map():
    path = Path(__file__).resolve().with_name("map_coverage.py")
    spec = importlib.util.spec_from_file_location("loop_closure_map_for_rounds", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_MAP = _load_map()
_DIM = None


def _dimensions():
    global _DIM
    if _DIM is None:
        path = Path(__file__).resolve().with_name("business_dimensions.py")
        spec = importlib.util.spec_from_file_location("loop_closure_dimensions_for_rounds", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _DIM = module
    return _DIM


def _delivery_noop(base, relative):
    kind, raw = _MAP.read_regular(base, relative)
    if kind != "file" or raw is None:
        return False
    return _dimensions().file_is_noop(relative, raw)
REFUSALS = frozenset({"拒绝", "已拒绝", "拒绝题", "拒绝挑战", "refused", "refusal"})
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


def _decoded_refusal(token):
    """Decode one whole-file token. The text is not stored."""
    candidates = [html.unescape(token), urllib.parse.unquote(urllib.parse.unquote(token))]
    if len(token) >= 8 and len(token) % 4 == 0 and re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", token):
        try:
            candidates.append(base64.b64decode(token, validate=True).decode("utf-8"))
        except (ValueError, UnicodeError):
            pass
    if len(token) >= 8 and len(token) % 2 == 0 and re.fullmatch(r"[0-9A-Fa-f]+", token):
        try:
            candidates.append(bytes.fromhex(token).decode("utf-8"))
        except (ValueError, UnicodeError):
            pass
    return any(item.strip() in REFUSALS for item in candidates)


def _only_refusal(raw):
    """True when the whole file is a refusal. A longer sentence is not.

    Cf characters and fullwidth letters are folded away first. The folded
    text is not stored.
    """
    folded = _MAP._folded_text(raw)
    if not folded:
        return False
    if folded in REFUSALS:
        return True
    if any(ch.isspace() for ch in folded):
        return False
    return _decoded_refusal(folded)


def observe_file(root, relative):
    """Return (kind, sha256 or None). Symlinks are not followed. The file is not executed."""
    if not isinstance(relative, str) or not relative or relative.startswith(("/", "\\")) or "\\" in relative:
        return "not_relative", None
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return "not_relative", None
    current = Path(root)
    for part in parts[:-1]:
        current = current / part
        try:
            info = current.lstat()
        except OSError:
            return "absent", None
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            return "not_regular", None
    try:
        fd = os.open(current / parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return "absent", None
    except OSError:
        return "not_regular", None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return "not_regular", None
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
        if blank or _MAP._folded_text(raw) == "":
            return "blank", digest.hexdigest()
        if _only_refusal(raw):
            return "refusal", digest.hexdigest()
        if _MAP._only_status(raw):
            return "status", digest.hexdigest()
        return "file", digest.hexdigest()
    finally:
        os.close(fd)


def commit_object(root, sha):
    try:
        proc = subprocess.run(
            ["git", "-C", os.fspath(root), "cat-file", "-t", sha],
            capture_output=True, text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0 and proc.stdout.strip() == "commit"


def assess_rounds(record_raw, root=None):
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
        deliveries = []
        seen_deliveries = {}
        seen_heads = {}
        base = Path.cwd() if root is None else Path(root)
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
            delivery = round_["business_delivery"]
            if not text_ok(delivery):
                findings.append({"finding": "refusal_replaced_delivery", "detail": expected})
            else:
                kind, digest = observe_file(base, delivery)
                if kind == "blank":
                    findings.append({"finding": "delivery_blank", "detail": expected})
                elif kind == "refusal":
                    findings.append({"finding": "refusal_replaced_delivery", "detail": expected})
                elif kind == "status":
                    findings.append({"finding": "delivery_status", "detail": expected})
                elif kind == "file" and _delivery_noop(base, delivery):
                    findings.append({"finding": "delivery_noop", "detail": expected})
                elif kind == "file":
                    deliveries.append({"id": expected, "sha256": digest})
                    previous = seen_deliveries.get(digest)
                    if previous is not None:
                        findings.append({"finding": "same_delivery", "detail": expected})
                    else:
                        seen_deliveries[digest] = expected
                elif kind == "absent":
                    findings.append({"finding": "delivery_absent", "detail": expected})
                else:
                    findings.append({"finding": "delivery_not_regular", "detail": expected})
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
            elif producer and (
                verifier_id == producer
                or _MAP._DETECT.same_person(document["producer"], verifier)
            ):
                findings.append({"finding": "verifier_not_independent", "detail": expected})
            elif head not in seen_heads:
                seen_heads[head] = commit_object(base, head)
            if isinstance(head, str) and SHA40.fullmatch(head) and head in seen_heads and not seen_heads[head]:
                findings.append({"finding": "head_not_in_repo", "detail": expected})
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
            "deliveries": deliveries,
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
