"""Correction-index columns and markdown registry tables.

The registration path is read from a directory root. Caller-supplied source
bytes are not that file. The file is not executed. Exit 0 means this call
found no column or test-name finding. It does not mean a correction was red
then green, and it does not mean a loop is closed.

old_impl_sha256 and new_impl_sha256 are a relative path plus the SHA256 of
that regular file. A bare digest is not the file. The file is not executed.
old_impl_red_green is always NOT_TESTED. This module does not run an old
implementation and does not invent that result.
"""
import ast
import hashlib
import importlib.util
import os
import re
import stat
from datetime import datetime
from pathlib import Path

TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d)?[+-]\d\d:\d\d")
HEX = re.compile(r"[0-9a-f]{64}")
ENTRY_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
TAG = re.compile(r"<[^>\n]*>")
HIDE_CHECKS = (
    re.compile(r"display\s*:\s*none", re.IGNORECASE),
    re.compile(r"display\s*(?:&#0*58;|&#x0*3a;|&colon;)\s*none", re.IGNORECASE),
    re.compile(r"visibility\s*:\s*hidden", re.IGNORECASE),
    re.compile(r"(?:^|[\s<])hidden(?:\s|=|>|/|$)", re.IGNORECASE),
    re.compile(r"aria-hidden\s*=\s*[\"']?\s*true", re.IGNORECASE),
    re.compile(r"font-size\s*:\s*0(?:\.0+)?(?!\d)", re.IGNORECASE),
    re.compile(r"opacity\s*:\s*0(?:\.0+)?(?!\d)", re.IGNORECASE),
)
REQUIRED_COLUMNS = (
    "id",
    "closed",
    "fix_kind",
    "test_registration",
    "old_impl_sha256",
    "new_impl_sha256",
    "registered_by",
    "closed_at",
)
ENTRY_KEYS = set(REQUIRED_COLUMNS)
MAX_REGISTRATION_BYTES = 1024 * 1024
MAX_ENTRIES = 256
MAX_TABLE_BYTES = 1024 * 1024
MAX_SCAN_BYTES = 64 * 1024 * 1024
_SCAN = None
INDEX_SCOPE = (
    "correction index columns; the registration file and each implementation "
    "file are read and not executed; a bare implementation digest is not the "
    "file; a pass, ellipsis, or docstring body is not a test; a def nested "
    "in another function is not collected; caller source "
    "bytes are refused; a soft fix marked closed is a "
    "finding and is not rewritten to hard; old-implementation red/green is "
    "NOT_TESTED; CI execution is not checked; exit 0 is not loop closure and "
    "not a stage change"
)
TABLE_SCOPE = (
    "registry column structure; the registration file and each implementation "
    "file are read and not executed; a bare implementation digest is not the "
    "file; a hidden column is a finding; a soft fix marked closed is a "
    "finding and is not rewritten to hard; exit 0 is not loop closure and "
    "not a stage change"
)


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


def _load_map():
    path = Path(__file__).resolve().with_name("map_coverage.py")
    require_regular_loader_file(path, "map_coverage.py")
    spec = importlib.util.spec_from_file_location("loop_closure_map_for_registry", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_MAP = _load_map()
InputError = _MAP.InputError
normalize_name = _MAP.normalize_name
load_json = _MAP.load_json
canonical = _MAP.canonical


def timestamp(value):
    """The one timestamp parser from issue #22: YYYY-MM-DDTHH:MM[:SS]±HH:MM."""
    if not isinstance(value, str) or not TIME.fullmatch(value):
        raise InputError("invalid timestamp format")
    try:
        offset = value[-6:]
        if int(offset[1:3]) > 23 or int(offset[4:]) > 59:
            raise ValueError("offset")
        return datetime.fromisoformat(value)
    except ValueError:
        raise InputError("invalid calendar time or offset") from None


def strip_trailing_dot(text):
    """Drop trailing slashes and trailing '.' segments. Leave '..' in place."""
    absolute = text.startswith("/")
    while len(text) > 1 and text.endswith("/"):
        text = text[:-1]
    while text.endswith("/."):
        text = text[:-2]
        while len(text) > 1 and text.endswith("/"):
            text = text[:-1]
        if not text:
            text = "/" if absolute else "."
    return text


def root_of(value):
    if isinstance(value, dict) or isinstance(value, (bytes, bytearray)):
        raise InputError("caller source bytes are not the registration file")
    try:
        text = os.fspath(value)
    except TypeError as error:
        raise InputError(f"registration root is not a directory: {type(error).__name__}") from None
    if not isinstance(text, str) or not text:
        raise InputError("registration root is not a directory")
    # lstat("link/") and lstat("link/.") follow the symlink. Strip only a
    # trailing slash or a trailing "." segment. Do not collapse ".." across
    # an ancestor symlink: "link/.." is the parent of the link target.
    stripped = strip_trailing_dot(text)
    try:
        info = os.lstat(stripped)
    except (OSError, TypeError, ValueError) as error:
        reason = getattr(error, "strerror", None) or type(error).__name__
        raise InputError(f"registration root is not a directory: {reason}") from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise InputError("registration root is not a directory")
    return Path(stripped)


def _begin_scan():
    global _SCAN
    _SCAN = {"files": {}, "trees": {}, "bytes": 0}


def _end_scan():
    global _SCAN
    _SCAN = None


def _charge(raw):
    if _SCAN is None or not isinstance(raw, (bytes, bytearray)):
        return
    _SCAN["bytes"] += len(raw)
    if _SCAN["bytes"] > MAX_SCAN_BYTES:
        raise InputError("registry scan exceeds byte limit")


def read_registration(root, relative):
    """Return file bytes, or None when the path is not a regular file. Not executed."""
    if _SCAN is not None and isinstance(relative, str):
        key = (str(root), relative)
        if key in _SCAN["files"]:
            return _SCAN["files"][key]
    blob = _read_registration(root, relative)
    if _SCAN is not None and isinstance(relative, str):
        _charge(blob)
        _SCAN["files"][(str(root), relative)] = blob
    return blob


def _read_registration(root, relative):
    """Return file bytes, or None when the path is not a regular file. Not executed."""
    if not isinstance(relative, str) or not relative or relative.startswith(("/", "\\")) or "\\" in relative:
        return None
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    current = Path(root)
    for part in parts[:-1]:
        current = current / part
        try:
            info = current.lstat()
        except OSError:
            return None
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            return None
    try:
        fd = os.open(current / parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_REGISTRATION_BYTES:
            return None
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_REGISTRATION_BYTES:
                return None
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def visible_text(raw):
    return TAG.sub("", COMMENT.sub("", raw))


def concealed(raw):
    if COMMENT.search(raw) or any(pattern.search(raw) for pattern in HIDE_CHECKS):
        return True
    return bool(raw.strip()) and not normalize_name(visible_text(raw))


def concealed_label(raw):
    inners = [match[4:-3] for match in COMMENT.findall(raw)]
    label = normalize_name(visible_text(raw)) or normalize_name(" ".join(inners))
    return label or "unnamed"


def observe_impl(root, value, where, label, findings, observed):
    """Return the digest to compare, or raise InputError. The file is not executed."""
    if not isinstance(value, str):
        raise InputError(f"invalid {label}")
    if HEX.fullmatch(value):
        findings.append({"finding": "impl_bytes_not_observed", "detail": f"{where} {label}"})
        return value
    match = _MAP.SOURCE.fullmatch(value)
    if match is None:
        raise InputError(f"invalid {label}")
    relative = match.group(1)
    if _SCAN is not None:
        cached = _SCAN["files"].get(("impl", str(root), relative))
        if cached is not None:
            kind, file_digest = cached
        else:
            kind, raw = _MAP.read_regular(root, relative)
            _charge(raw)
            file_digest = None if raw is None else hashlib.sha256(raw).hexdigest()
            _SCAN["files"][("impl", str(root), relative)] = (kind, file_digest)
    else:
        kind, file_digest = _MAP.observe_file(root, relative)
    recorded = match.group(2)
    if kind == "blank":
        finding = "impl_blank" if file_digest == recorded else "impl_sha_mismatch"
        findings.append({"finding": finding, "detail": f"{where} {label}"})
        return recorded
    if kind == "status":
        finding = "impl_status" if file_digest == recorded else "impl_sha_mismatch"
        findings.append({"finding": finding, "detail": f"{where} {label}"})
        return recorded
    if kind == "file" and file_digest == recorded:
        observed.append({"id": where, "role": label, "sha256": file_digest})
        return file_digest
    if kind == "file":
        findings.append({"finding": "impl_sha_mismatch", "detail": f"{where} {label}"})
    elif kind == "absent":
        findings.append({"finding": "impl_file_absent", "detail": f"{where} {label}"})
    else:
        findings.append({"finding": "impl_bytes_not_observed", "detail": f"{where} {label}"})
    return recorded


def check_registration(value, root, findings, where):
    text = value.strip() if isinstance(value, str) else ""
    if "::" not in text or not normalize_name(text):
        findings.append({"finding": "empty_test_name", "detail": where})
        return
    path, _, name = text.partition("::")
    if not path or not normalize_name(name):
        findings.append({"finding": "empty_test_name", "detail": where})
        return
    blob = read_registration(root, path)
    if blob is None:
        findings.append({"finding": "missing_test_name", "detail": text})
        return
    cached = _SCAN["trees"].get((str(root), path)) if _SCAN is not None else None
    if cached is None and (_SCAN is None or (str(root), path) not in _SCAN["trees"]):
        try:
            tree = ast.parse(blob.decode("utf-8"))
        except (SyntaxError, UnicodeDecodeError, ValueError):
            tree = None
        if _SCAN is not None:
            _SCAN["trees"][(str(root), path)] = tree
    else:
        tree = cached
    if tree is None:
        findings.append({"finding": "missing_test_name", "detail": text})
        return
    for node in _collected_nodes(tree):
        if node.name == name:
            if _body_is_placeholder(node):
                findings.append({"finding": "registration_empty", "detail": text})
            return
    findings.append({"finding": "missing_test_name", "detail": text})


def _collected_nodes(tree):
    """Module-level and class-body functions. Nested defs are not collected."""
    found = []

    def walk(statements):
        for node in statements:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found.append(node)
            elif isinstance(node, ast.ClassDef):
                walk(node.body)

    walk(tree.body)
    return found


def _constant_expr(node):
    """True when an expression is built only from constants. The file is not run."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub, ast.Invert, ast.Not)):
        return _constant_expr(node.operand)
    if isinstance(node, ast.BinOp):
        return _constant_expr(node.left) and _constant_expr(node.right)
    if isinstance(node, ast.BoolOp):
        return all(_constant_expr(value) for value in node.values)
    if isinstance(node, ast.Compare):
        return _constant_expr(node.left) and all(_constant_expr(item) for item in node.comparators)
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return all(_constant_expr(item) for item in node.elts)
    if isinstance(node, ast.Dict):
        return all(
            key is not None and _constant_expr(key) and _constant_expr(value)
            for key, value in zip(node.keys, node.values)
        )
    return False


def _constant_assert(test):
    """True when an assert's condition is only constants. The file is not run."""
    return _constant_expr(test)


def _stmt_is_placeholder(stmt):
    if isinstance(stmt, ast.Pass):
        return True
    if isinstance(stmt, ast.Return):
        return stmt.value is None or (isinstance(stmt.value, ast.Constant) and stmt.value.value is None)
    if isinstance(stmt, ast.Expr):
        value = stmt.value
        return isinstance(value, ast.Constant) and (isinstance(value.value, str) or value.value is Ellipsis)
    if isinstance(stmt, ast.Assert):
        return _constant_assert(stmt.test)
    return False


def _body_is_placeholder(node):
    """True when the function body does not contain a check. The file is not run."""
    return all(_stmt_is_placeholder(stmt) for stmt in node.body)


def finish(schema, findings, scope, extra):
    findings.sort(key=lambda item: (item["finding"], item["detail"]))
    code = 0 if not findings else 1
    body = {
        "schema_version": schema,
        "findings": findings,
        "result": "NO_REGRESSION" if code == 0 else "REGRESSION",
        "scope": scope,
    }
    body.update(extra)
    return code, canonical(body)


def assess_index(index_raw, root):
    """Return (exit_code, canonical_json_bytes). 0 / 1 / 5. Never a red/green PASS."""
    try:
        document = load_json(index_raw, "index")
        known = root_of(root)
        if not isinstance(document, dict) or set(document) != {"schema_version", "entries"}:
            raise InputError("index fields mismatch")
        if document["schema_version"] != "correction-index/v1":
            raise InputError("unsupported index schema_version")
        entries = document["entries"]
        if not isinstance(entries, list):
            raise InputError("entries must be a list")
        if len(entries) > MAX_ENTRIES:
            raise InputError("too many correction entries")
        _begin_scan()
        findings, listed, seen, observed, previous = [], [], set(), [], None
        for entry in entries:
            if not isinstance(entry, dict) or set(entry) != ENTRY_KEYS:
                raise InputError("entry fields mismatch")
            if not isinstance(entry["id"], str) or not ENTRY_ID.fullmatch(entry["id"]):
                raise InputError("invalid correction id")
            if entry["id"] in seen:
                raise InputError("duplicate correction id")
            seen.add(entry["id"])
            if type(entry["closed"]) is not bool:
                raise InputError("closed must be a boolean")
            if entry["fix_kind"] not in {"hard", "soft"}:
                raise InputError("fix_kind must be hard or soft")
            if entry["fix_kind"] == "soft" and entry["closed"] is True:
                findings.append({"finding": "soft_marked_closed", "detail": entry["id"]})
            if not isinstance(entry["test_registration"], str):
                raise InputError("invalid test_registration")
            old = observe_impl(known, entry["old_impl_sha256"], entry["id"], "old_impl_sha256", findings, observed)
            new = observe_impl(known, entry["new_impl_sha256"], entry["id"], "new_impl_sha256", findings, observed)
            if not isinstance(entry["registered_by"], str) or not normalize_name(entry["registered_by"]):
                raise InputError("invalid registered_by")
            moment = timestamp(entry["closed_at"])
            if previous is not None and moment <= previous:
                raise InputError("correction timestamps not strictly increasing")
            previous = moment
            if old == new:
                findings.append({"finding": "impl_sha_not_distinct", "detail": entry["id"]})
            check_registration(entry["test_registration"], known, findings, entry["id"])
            listed.append({"id": entry["id"], "closed": entry["closed"], "fix_kind": entry["fix_kind"]})
        listed.sort(key=lambda item: item["id"])
        return finish(
            "correction-index-check/v1",
            findings,
            INDEX_SCOPE,
            {"entries": listed, "implementations": observed, "old_impl_red_green": "NOT_TESTED"},
        )
    except Exception as error:
        return 5, canonical({
            "result": "INPUT_ERROR",
            "reason": str(error),
            "old_impl_red_green": "NOT_TESTED",
        })
    finally:
        _end_scan()


def row_cells(line):
    text = line.strip()
    if not text.startswith("|") or not text.endswith("|"):
        raise InputError("registry row must start and end with |")
    return [part.strip() for part in text[1:-1].split("|")]


def separator(cells):
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", cell.replace(" ", "")) for cell in cells)


def assess_registry_table(table_text, root):
    """Return (exit_code, canonical_json_bytes). Hidden or missing columns are exit 1."""
    try:
        known = root_of(root)
        if not isinstance(table_text, str) or not table_text.strip():
            raise InputError("registry table is empty")
        if len(table_text.encode("utf-8")) > MAX_TABLE_BYTES:
            raise InputError("registry table exceeds byte limit")
        _begin_scan()
        lines = [line.strip() for line in table_text.splitlines() if line.strip()]
        parsed = [row_cells(line) for line in lines]
        if len(parsed) < 2 or not separator(parsed[1]) or separator(parsed[0]):
            raise InputError("registry table needs a header and a separator")
        if any(separator(row) for row in parsed[2:]):
            raise InputError("registry table has more than one header")
        header, rows = parsed[0], parsed[2:]
        if len(rows) > MAX_ENTRIES:
            raise InputError("too many registry rows")
        if len(parsed[1]) != len(header):
            raise InputError("separator width mismatch")
        findings = []
        observed = []
        visible = []
        for raw in header:
            if concealed(raw):
                findings.append({"finding": "hidden_table_column", "detail": concealed_label(raw)})
                visible.append("")
            else:
                visible.append(normalize_name(visible_text(raw)))
        if visible != list(REQUIRED_COLUMNS):
            findings.append({
                "finding": "registry_columns_mismatch",
                "detail": " ".join(name or "?" for name in visible),
            })
        test_at = visible.index("test_registration") if "test_registration" in visible else None
        columns = {name: index for index, name in enumerate(visible) if name}
        for number, row in enumerate(rows, 1):
            if len(row) != len(header):
                raise InputError("registry row width mismatch")
            for index, raw in enumerate(row):
                if concealed(raw):
                    label = visible[index] or concealed_label(header[index])
                    findings.append({
                        "finding": "hidden_table_column",
                        "detail": f"row {number} {label}",
                    })
            if test_at is not None and not concealed(row[test_at]):
                check_registration(visible_text(row[test_at]), known, findings, f"row {number}")
            if visible == list(REQUIRED_COLUMNS):
                if not ENTRY_ID.fullmatch(visible_text(row[columns["id"]]).strip()):
                    raise InputError("invalid registry id")
                closed_cell = visible_text(row[columns["closed"]]).strip()
                kind_cell = visible_text(row[columns["fix_kind"]]).strip()
                if closed_cell not in {"true", "false"}:
                    raise InputError("invalid closed cell")
                if kind_cell not in {"hard", "soft"}:
                    raise InputError("invalid fix_kind cell")
                if closed_cell == "true" and kind_cell == "soft":
                    findings.append({"finding": "soft_marked_closed", "detail": f"row {number}"})
                old = visible_text(row[columns["old_impl_sha256"]]).strip()
                new = visible_text(row[columns["new_impl_sha256"]]).strip()
                old_digest = observe_impl(known, old, f"row {number}", "old_impl_sha256", findings, observed)
                new_digest = observe_impl(known, new, f"row {number}", "new_impl_sha256", findings, observed)
                if old_digest == new_digest:
                    findings.append({"finding": "impl_sha_not_distinct", "detail": f"row {number}"})
                if not normalize_name(visible_text(row[columns["registered_by"]])):
                    raise InputError("invalid registered_by")
                timestamp(visible_text(row[columns["closed_at"]]).strip())
        return finish(
            "registry-table/v1",
            findings,
            TABLE_SCOPE,
            {"columns": [name for name in visible if name], "implementations": observed},
        )
    except Exception as error:
        return 5, canonical({"result": "INPUT_ERROR", "reason": str(error)})
    finally:
        _end_scan()
