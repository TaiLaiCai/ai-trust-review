"""Map coverage and author/verifier independence (loop-map/v1).

No clock and no network. A measured source is a relative path plus the
SHA256 of that regular file. An empty or whitespace-only file is not a
measurement. A file that is only a status word, such as ``exit 0`` or
``reproduced``, is not a measurement either. The file is read and not
executed. Step
commands are not run. The same measured bytes are not another step.
Exit 0 means this call found no map-coverage or
independence finding. It does not mean a loop is closed, and it does not
call the history ratchet.
"""
import base64
import hashlib
import html
import importlib.util
import json
import os
import re
import stat
import unicodedata
import urllib.parse
from pathlib import Path

MAX_BYTES = 1024 * 1024
MAX_STEPS = 64
MAX_JSON_DEPTH = 64
HEX = re.compile(r"[0-9a-f]{64}")
SOURCE = re.compile(r"^(\S+) ([0-9a-f]{64})$")
STEP_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
SCHEMA = "loop-map-check/v1"
SCOPE = (
    "map coverage and independence; each measured source is a file that was "
    "read and not executed; an empty or whitespace-only file is not a "
    "measurement; a file that is only a status word is not a measurement; "
    "a source file that is only a no-op is not a measurement; "
    "the same measured bytes are not another step; a command that names a "
    "script, package, or manifest must have that file read, and a no-op file "
    "is not a step; a step command or "
    "expected that says the stage already applied is step_claims_applied; "
    "exit 0 is not loop closure, not a history ratchet "
    "result, and not a stage change"
)


class InputError(ValueError):
    pass


def require_regular_loader_file(path, label):
    """Refuse a non-regular sibling before importlib opens it.

    Opening a FIFO blocks the process. Only the last path component is
    checked; parent directories stay caller-selected.
    """
    path = os.fspath(path)
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        raise RuntimeError(f"{label} not found") from None
    except OSError as error:
        raise RuntimeError(f"cannot read {label}: {error.strerror}") from None
    if stat.S_ISLNK(mode):
        raise RuntimeError(f"refusing symlink {label} path")
    if not stat.S_ISREG(mode):
        raise RuntimeError(f"{label} path must be a regular file")


def _load_detect():
    path = Path(__file__).resolve().with_name("detect.py")
    require_regular_loader_file(path, "detect.py")
    spec = importlib.util.spec_from_file_location("loop_closure_detect_for_map", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_DETECT = _load_detect()
normalize_name = _DETECT.normalize_name


def canonical(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputError("duplicate JSON key")
        result[key] = value
    return result


def json_depth_exceeds(value, limit=MAX_JSON_DEPTH):
    stack = [(value, 1)]
    while stack:
        current, depth = stack.pop()
        if depth > limit:
            return True
        if isinstance(current, dict):
            for child in current.values():
                stack.append((child, depth + 1))
        elif isinstance(current, list):
            for child in current:
                stack.append((child, depth + 1))
    return False


def load_json(raw, what):
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_BYTES:
        raise InputError(f"expected bounded non-empty {what} bytes")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise InputError(f"invalid {what} JSON bytes") from None
    if json_depth_exceeds(value):
        raise InputError(f"{what} JSON nested too deeply")
    return value


def alias_table(aliases):
    """Map a normalized spelling to one canonical id.

    None means "compare normalized strings only". A dict is caller-supplied
    configuration, never read from the map under review. Cf characters are
    removed and NFKC is applied before casefold, same as detect.normalize_name.
    """
    if aliases is None:
        return None
    if not isinstance(aliases, dict) or not aliases:
        raise InputError("invalid alias configuration")
    table = {}
    for stable, names in aliases.items():
        if not isinstance(names, list):
            raise InputError("invalid alias configuration")
        canonical_id = normalize_name(stable) if isinstance(stable, str) else ""
        if not canonical_id:
            raise InputError("invalid identity")
        for form in [stable, *names]:
            if not isinstance(form, str):
                raise InputError("invalid alias")
            key = normalize_name(form)
            if not key:
                raise InputError("invalid alias")
            previous = table.get(key)
            if previous is not None and previous != canonical_id:
                raise InputError("ambiguous alias")
            table[key] = canonical_id
    return table


def identity(value, table, label):
    if not isinstance(value, str):
        raise InputError(f"invalid {label}")
    key = normalize_name(value)
    if not key:
        return ""
    if table is None:
        return key
    if key not in table:
        raise InputError(f"unknown {label}")
    return table[key]


STATUS_WORDS = frozenset({
    "exit 0", "exit 1", "reproduced", "pass", "fail", "no_regression",
    "not_tested", "blocked", "closed_verified",
    "已复现", "已通过", "通过", "全部通过", "已生效", "已经生效",
    "拒绝", "已拒绝", "拒绝题",
})


def _decoded_status(token):
    """Decode one whole-file token. The text is not stored."""
    candidates = [html.unescape(token), urllib.parse.unquote(urllib.parse.unquote(token))]
    compact = token.replace("-", "+").replace("_", "/")
    pad = (-len(compact)) % 4
    if len(token) >= 4 and pad != 3 and re.fullmatch(r"[A-Za-z0-9+/_-]+={0,2}", token):
        try:
            candidates.append(base64.b64decode(compact + ("=" * pad), validate=True).decode("utf-8"))
        except (ValueError, UnicodeError):
            pass
    if len(token) >= 8 and len(token) % 2 == 0 and re.fullmatch(r"[0-9A-Fa-f]+", token):
        try:
            candidates.append(bytes.fromhex(token).decode("utf-8"))
        except (ValueError, UnicodeError):
            pass
    return any(item.strip().casefold() in STATUS_WORDS for item in candidates)


def _folded_text(raw):
    """UTF-8 with Cf removed and NFKC applied. None when the bytes are not text."""
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return None
    visible = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    return unicodedata.normalize("NFKC", visible).strip()


def _only_status(raw):
    """True when the whole file is a status word. A longer note is not.

    Cf characters and fullwidth letters are folded away before the comparison.
    The folded text is not stored.
    """
    folded = _folded_text(raw)
    if not folded:
        return False
    if folded.casefold() in STATUS_WORDS:
        return True
    if any(ch.isspace() for ch in folded):
        return False
    return _decoded_status(folded)


def _require_map_root(root):
    """Reject a caller-placed symlink root. Ancestors such as /tmp stay readable."""
    try:
        info = os.lstat(root)
    except (OSError, TypeError, ValueError):
        raise InputError("map root is not a directory") from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise InputError("map root is not a directory")


def read_regular(root, relative):
    """Return (kind, raw or None). Symlinks are not followed. The file is not executed."""
    return _dimensions().cached_read("map", root, relative, lambda: _read_regular(root, relative))


def _read_regular(root, relative):
    """Return (kind, raw or None). Symlinks are not followed. The file is not executed."""
    if relative.startswith(("/", "\\")) or "\\" in relative:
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
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            return "not_regular", None
        chunks = []
        blank = True
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_BYTES:
                return "not_regular", None
            chunks.append(chunk)
            if blank and chunk.strip():
                blank = False
        raw = b"".join(chunks)
        if blank or _folded_text(raw) == "":
            return "blank", raw
        if _only_status(raw):
            return "status", raw
        return "file", raw
    finally:
        os.close(fd)


def observe_file(root, relative):
    """Return (kind, sha256 or None). Symlinks are not followed. The file is not executed."""
    kind, raw = read_regular(root, relative)
    if raw is None:
        return kind, None
    return kind, hashlib.sha256(raw).hexdigest()


def record_measured(base, step_id, source, findings, measured):
    """Record one measured-source file, or a finding. The file is not executed."""
    if not evidence_text(source):
        findings.append({"finding": "missing_measured_source", "detail": step_id})
        return
    match = SOURCE.fullmatch(source)
    if match is None:
        findings.append({"finding": "measured_source_not_file", "detail": step_id})
        return
    kind, file_digest = observe_file(base, match.group(1))
    if kind == "blank":
        finding = "measured_source_blank" if file_digest == match.group(2) else "measured_source_sha_mismatch"
        findings.append({"finding": finding, "detail": step_id})
        return
    if kind == "status":
        finding = "measured_source_status" if file_digest == match.group(2) else "measured_source_sha_mismatch"
        findings.append({"finding": finding, "detail": step_id})
        return
    if kind == "file" and file_digest == match.group(2):
        again, raw = read_regular(base, match.group(1))
        if again == "file" and _dimensions().file_is_noop(match.group(1), raw):
            findings.append({"finding": "measured_source_noop", "detail": step_id})
            return
        measured.append({"id": step_id, "sha256": file_digest})
    elif kind == "file":
        findings.append({"finding": "measured_source_sha_mismatch", "detail": step_id})
    elif kind == "absent":
        findings.append({"finding": "measured_source_absent", "detail": step_id})
    else:
        findings.append({"finding": "measured_source_not_file", "detail": step_id})


def note_same_measured(measured, findings):
    """A later step that read the same bytes is not a second measurement."""
    seen = {}
    for item in measured:
        previous = seen.get(item["sha256"])
        if previous is not None:
            findings.append({"finding": "same_measured", "detail": item["id"]})
        else:
            seen[item["sha256"]] = item["id"]


def evidence_text(value):
    """Measured-source text is not an identity. Spaces inside it are allowed.

    Empty after Cf removal, NFKC and strip still counts as missing.
    """
    if not isinstance(value, str):
        return False
    stripped = "".join(ch for ch in value if unicodedata.category(ch) != "Cf")
    return bool(unicodedata.normalize("NFKC", stripped).strip())


_SOUL = None


def _decisions():
    global _SOUL
    if _SOUL is None:
        path = Path(__file__).resolve().with_name("decisions.py")
        try:
            require_regular_loader_file(path, "decisions.py")
            spec = importlib.util.spec_from_file_location("loop_closure_decisions_for_map", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        except RuntimeError as error:
            raise InputError(str(error)) from None
        _SOUL = module
    return _SOUL


def step_claims_applied(step):
    """True when the command or expected line itself says the stage applied.

    A longer note that only mentions the phrase is not that claim. The
    decoded text is not returned.
    """
    texts = []
    command = step.get("command")
    if isinstance(command, str):
        texts.append(command)
    elif isinstance(command, list):
        texts.extend(part for part in command if isinstance(part, str))
    expected = step.get("expected")
    if isinstance(expected, str):
        texts.append(expected)
    soul = _decisions()
    return any(soul.claims_in_record(text) for text in texts)


def valid_command(command):
    if isinstance(command, str):
        return bool(command.strip())
    return (isinstance(command, list) and bool(command)
            and all(isinstance(part, str) and part for part in command))


def parse_map(raw):
    document = load_json(raw, "map")
    if not isinstance(document, dict) or set(document) != {"schema_version", "author", "verifier", "steps"}:
        raise InputError("map fields mismatch")
    if document["schema_version"] != "loop-map/v1":
        raise InputError("unsupported map schema_version")
    if not isinstance(document["author"], str):
        raise InputError("invalid author")
    if not isinstance(document["verifier"], str):
        raise InputError("invalid verifier")
    steps = document["steps"]
    if not isinstance(steps, list):
        raise InputError("steps must be a list")
    if len(steps) > MAX_STEPS:
        raise InputError("too many steps")
    seen = set()
    for step in steps:
        if not isinstance(step, dict) or set(step) != {"id", "command", "expected", "measured_source"}:
            raise InputError("step fields mismatch")
        if not isinstance(step["id"], str) or not STEP_ID.fullmatch(step["id"]):
            raise InputError("invalid step id")
        if step["id"] in seen:
            raise InputError("duplicate step id")
        seen.add(step["id"])
        if not valid_command(step["command"]):
            raise InputError("invalid step command")
        if not isinstance(step["expected"], str) or not step["expected"].strip():
            raise InputError("invalid step expected")
        if not isinstance(step["measured_source"], str):
            raise InputError("invalid measured_source")
    return document


def parse_receipt(raw):
    document = load_json(raw, "receipt")
    if not isinstance(document, dict) or set(document) != {"schema_version", "map_sha256", "steps"}:
        raise InputError("receipt fields mismatch")
    if document["schema_version"] != "loop-map-receipt/v1":
        raise InputError("unsupported receipt schema_version")
    if not isinstance(document["map_sha256"], str) or not HEX.fullmatch(document["map_sha256"]):
        raise InputError("invalid receipt map_sha256")
    steps = document["steps"]
    if not isinstance(steps, list):
        raise InputError("receipt steps must be a list")
    if len(steps) > MAX_STEPS:
        raise InputError("too many steps")
    seen = set()
    for step in steps:
        if not isinstance(step, dict) or set(step) != {"id"}:
            raise InputError("receipt step fields mismatch")
        if not isinstance(step["id"], str) or not STEP_ID.fullmatch(step["id"]):
            raise InputError("invalid receipt step id")
        if step["id"] in seen:
            raise InputError("duplicate receipt step id")
        seen.add(step["id"])
    return document


_DIM = None


def _dimensions():
    global _DIM
    if _DIM is None:
        path = Path(__file__).resolve().with_name("business_dimensions.py")
        try:
            require_regular_loader_file(path, "business_dimensions.py")
            spec = importlib.util.spec_from_file_location("loop_closure_dimensions_for_map", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        except RuntimeError as error:
            raise InputError(str(error)) from None
        _DIM = module
    return _DIM


def assess_map(map_raw, receipt_raw, expected_map_sha256, aliases=None, root=None):
    """Return (exit_code, canonical_json_bytes).

    0 NO_REGRESSION, 1 REGRESSION (findings), 5 INPUT_ERROR.
    Exit 0 is not loop closure.
    """
    try:
        document = parse_map(map_raw)
        receipt = parse_receipt(receipt_raw)
        if not isinstance(expected_map_sha256, str) or not HEX.fullmatch(expected_map_sha256):
            raise InputError("trusted map sha256 required")
        table = alias_table(aliases)
        base = Path.cwd() if root is None else Path(root)
        _require_map_root(base)
        noted = _dimensions()
        noted.begin_file_scan()
        author = identity(document["author"], table, "author")
        verifier = identity(document["verifier"], table, "verifier")
        digest = hashlib.sha256(map_raw).hexdigest()
        findings = []
        if not author:
            findings.append({"finding": "missing_author", "detail": "author normalizes to empty"})
        if not verifier:
            findings.append({"finding": "verifier_not_independent", "detail": "missing verifier"})
        elif author and (author == verifier or _DETECT.same_person(document["author"], document["verifier"])):
            shared = sorted(
                _DETECT.name_forms(document["author"]) & _DETECT.name_forms(document["verifier"])
            )
            shown = shared[0] if shared else author
            findings.append({
                "finding": "author_alias_self_check",
                "detail": f"author {shown!r} and verifier {shown!r} are the same identity",
            })
        if not document["steps"]:
            findings.append({
                "finding": "empty_steps",
                "detail": "map has no steps; a summary status is not evidence",
            })
        measured = []
        for step in document["steps"]:
            record_measured(base, step["id"], step["measured_source"], findings, measured)
            noted.note_command_files(base, step["id"], step["command"], findings)
            if step_claims_applied(step):
                findings.append({"finding": "step_claims_applied", "detail": step["id"]})
        if digest != expected_map_sha256 or receipt["map_sha256"] != digest:
            findings.append({
                "finding": "stale_map_sha",
                "detail": f"bytes {digest} expected {expected_map_sha256} receipt {receipt['map_sha256']}",
            })
        map_ids = {step["id"] for step in document["steps"]}
        receipt_ids = {step["id"] for step in receipt["steps"]}
        for step_id in sorted(map_ids - receipt_ids):
            findings.append({"finding": "coverage_missing", "detail": step_id})
        for step_id in sorted(receipt_ids - map_ids):
            findings.append({"finding": "coverage_extra", "detail": step_id})
        note_same_measured(measured, findings)
        findings.sort(key=lambda item: (item["finding"], item["detail"]))
        code = 0 if not findings else 1
        body = {
            "schema_version": SCHEMA,
            "map_sha256": digest,
            "measured": measured,
            "findings": findings,
            "result": "NO_REGRESSION" if code == 0 else "REGRESSION",
            "scope": SCOPE,
        }
        return code, canonical(body)
    except Exception as error:
        return 5, canonical({"result": "INPUT_ERROR", "reason": str(error)})
    finally:
        if _DIM is not None:
            _DIM.end_file_scan()


CAPABILITY_SCOPE = (
    "capability feature-map coverage; a measured source is a file that was read "
    "and not executed; a reproduced verification head must be a commit object; "
    "a NOT_TESTED verifier stays a finding; the same measured bytes are not "
    "another step; a step command or expected that says the stage already "
    "applied is step_claims_applied; exit 0 is not loop closure, not a "
    "history ratchet result, and not a stage change"
)


def assess_capability_map(map_raw, receipt_raw=None, expected_map_sha256=None, aliases=None, root=None):
    """Check one on-disk feature map. Extra keys are allowed. Exit 0 is not closure.

    `measured_source` or `actual_source` counts as the measured-source field.
    A `tests` list does not. `author` or `producer` counts as the author.
    Only status "reproduced" (any case) can pass the independence check.
    NOT_TESTED, not_tested, FAILED, BLOCKED, PASS, and any other status are findings.
    """
    try:
        document = load_json(map_raw, "map")
        if not isinstance(document, dict):
            raise InputError("map must be an object")
        table = alias_table(aliases)
        base = Path.cwd() if root is None else Path(root)
        _require_map_root(base)
        _dimensions().begin_file_scan()
        findings = []
        author_value = document["author"] if "author" in document else document.get("producer")
        if not isinstance(author_value, str):
            author = ""
            findings.append({"finding": "missing_author", "detail": "feature map has no author or producer string"})
        else:
            author = identity(author_value, table, "author")
            if not author:
                findings.append({"finding": "missing_author", "detail": "author normalizes to empty"})
        block = document.get("independent_verification")
        verifier_value = block.get("verifier") if isinstance(block, dict) else None
        status = block.get("status") if isinstance(block, dict) else None
        reproduced = isinstance(status, str) and status.casefold() == "reproduced"
        if not isinstance(verifier_value, str) or not reproduced:
            verifier = ""
            findings.append({
                "finding": "verifier_not_independent",
                "detail": "missing verifier" if not isinstance(verifier_value, str) else f"verification status is {status!r}",
            })
        else:
            verifier = identity(verifier_value, table, "verifier")
            if not verifier:
                findings.append({"finding": "verifier_not_independent", "detail": "missing verifier"})
        if author and verifier and (
            author == verifier
            or (
                isinstance(author_value, str)
                and isinstance(verifier_value, str)
                and _DETECT.same_person(author_value, verifier_value)
            )
        ):
            shared = []
            if isinstance(author_value, str) and isinstance(verifier_value, str):
                shared = sorted(_DETECT.name_forms(author_value) & _DETECT.name_forms(verifier_value))
            shown = shared[0] if shared else author
            findings.append({
                "finding": "author_alias_self_check",
                "detail": f"author {shown!r} and verifier {shown!r} are the same identity",
            })
        if reproduced:
            head = block.get("head_sha") if isinstance(block, dict) else None
            if (
                not isinstance(head, str)
                or not re.fullmatch(r"[0-9a-f]{40}", head)
                or not _DETECT.commit_object(base, head)
            ):
                findings.append({"finding": "head_not_in_repo", "detail": "independent_verification"})
        steps = document.get("steps")
        map_ids = set()
        measured = []
        if not isinstance(steps, list) or not steps:
            findings.append({"finding": "empty_steps", "detail": "feature map has no steps"})
        else:
            if len(steps) > MAX_STEPS:
                raise InputError("too many steps")
            for step in steps:
                if not isinstance(step, dict):
                    raise InputError("step must be an object")
                step_id = step.get("id")
                if not isinstance(step_id, str) or not STEP_ID.fullmatch(step_id) or step_id in map_ids:
                    raise InputError("invalid or duplicate step id")
                map_ids.add(step_id)
                if not valid_command(step.get("command")):
                    findings.append({"finding": "missing_command", "detail": step_id})
                expected = step.get("expected")
                if not isinstance(expected, str) or not expected.strip():
                    findings.append({"finding": "missing_expected", "detail": step_id})
                if step_claims_applied(step):
                    findings.append({"finding": "step_claims_applied", "detail": step_id})
                if valid_command(step.get("command")):
                    _dimensions().note_command_files(base, step_id, step.get("command"), findings)
                source = step["measured_source"] if "measured_source" in step else step.get("actual_source")
                record_measured(base, step_id, source, findings, measured)
        digest = hashlib.sha256(map_raw).hexdigest()
        if expected_map_sha256 is None:
            findings.append({"finding": "stale_map_sha", "detail": f"trusted map sha256 absent for {digest}"})
        elif not isinstance(expected_map_sha256, str) or not HEX.fullmatch(expected_map_sha256):
            raise InputError("trusted map sha256 required")
        elif expected_map_sha256 != digest:
            findings.append({
                "finding": "stale_map_sha",
                "detail": f"bytes {digest} expected {expected_map_sha256}",
            })
        if receipt_raw is None:
            findings.append({"finding": "coverage_missing", "detail": "receipt absent"})
        else:
            receipt = parse_receipt(receipt_raw)
            if receipt["map_sha256"] != digest:
                findings.append({
                    "finding": "stale_map_sha",
                    "detail": f"bytes {digest} receipt {receipt['map_sha256']}",
                })
            receipt_ids = {step["id"] for step in receipt["steps"]}
            for step_id in sorted(map_ids - receipt_ids):
                findings.append({"finding": "coverage_missing", "detail": step_id})
            for step_id in sorted(receipt_ids - map_ids):
                findings.append({"finding": "coverage_extra", "detail": step_id})
        note_same_measured(measured, findings)
        findings.sort(key=lambda item: (item["finding"], item["detail"]))
        code = 0 if not findings else 1
        body = {
            "schema_version": "capability-map-check/v1",
            "map_sha256": digest,
            "measured": measured,
            "findings": findings,
            "result": "NO_REGRESSION" if code == 0 else "REGRESSION",
            "scope": CAPABILITY_SCOPE,
        }
        return code, canonical(body)
    except Exception as error:
        return 5, canonical({"result": "INPUT_ERROR", "reason": str(error)})
    finally:
        if _DIM is not None:
            _DIM.end_file_scan()
