#!/usr/bin/env python3
"""S1-02 source and readback bytes (soul-readback/v1).

The source and the readback are two different regular files. Both are read
and neither is executed. Their bytes must match, and the readback text must
contain the team, role, main-skill, version, and stage labels as fields,
each followed by a colon and a non-empty value on that same line. A negated
label such as 未团队 is not that field, and a colon with no value is not
that field either. A readback that says the stage already took effect,
including that claim in HTML, percent-encoding, base64, or hex, is not a
clean readback. The decoded text is not executed and is not written into
the result. A caller count of the twelve core rules is not accepted. Those
rules are not in this repository, so core_rules stays NOT_TESTED. An
independent reload was not performed. Exit 0 is not S1-02 and is not a
stage change.

The record path is not followed through a caller-placed symlink. A directory
symlink is followed only when the link and its parent are owned by root and
the parent is not writable by group or others. A cited file symlink is not
followed. The root itself is not followed when it is a caller-placed symlink,
including when the path ends with a slash or a "." segment. "link/.." is the
parent of the link target. Exit codes: 0 no finding; 1 a finding; 5 the
record or the root cannot be read.
"""
import argparse
import ast
import base64
import hashlib
import html
import importlib.util
import json
import os
import re
import stat
import sys
import unicodedata
import urllib.parse
from pathlib import Path

LABELS = ("团队", "角色", "主技能", "版本", "阶段")
CLAIMS = ("已升级", "阶段已改", "权限已开放", "已获批准", "已生效", "已经生效", "effective_stage")
KEYS = frozenset({"schema_version", "source", "readback"})
MAX_BYTES = 1024 * 1024
SOURCE = re.compile(r"^(\S+) ([0-9a-f]{64})$")
ZERO_WIDTH = frozenset("\u200b\u200c\u200d\u2060\ufeff")
B64_TOKEN = re.compile(r"[A-Za-z0-9+/_-]{12,}={0,2}")
HEX_RUN = re.compile(r"(?i)(?<![0-9A-F])(?:[0-9A-F]{2}){8,}(?![0-9A-F])")
SHELL_NOOP = frozenset({":", "true", "false", "exit", "exit 0", "return 1"})
BRACE_SUFFIX = (".java", ".kt", ".kts", ".cs", ".c", ".cc", ".cpp", ".rs", ".ts")
CONSTANT_RETURN = re.compile(r"return(?:\s+(?:\d+|true|false|null|\"\"|''))?;?$")
SCOPE = (
    "source and readback are two regular files that were read and not "
    "executed; a source file that is only a no-op is not a readback; "
    "the twelve core rules are not judged; core_rules and "
    "independent_reload stay NOT_TESTED; exit 0 is not S1-02 and not a "
    "stage change"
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


def refuse_loader_error(error):
    reason = str(error)
    loader_refusal = (
        reason.endswith(" not found")
        or reason.startswith("cannot read ")
        or reason.startswith("refusing symlink ")
        or reason.endswith(" path must be a regular file")
    )
    if __name__ != "__main__" or not loader_refusal:
        raise error
    payload = (
        '{"reason":'
        + json.dumps(reason, ensure_ascii=False)
        + ',"result":"INPUT_ERROR"}\n'
    )
    sys.stdout.write(payload)
    raise SystemExit(5)


def _load_map():
    path = Path(__file__).resolve().with_name("map_coverage.py")
    require_regular_loader_file(path, "map_coverage.py")
    spec = importlib.util.spec_from_file_location("loop_closure_map_for_soul", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


try:
    _MAP = _load_map()
except RuntimeError as error:
    refuse_loader_error(error)
InputError = _MAP.InputError
load_json = _MAP.load_json
canonical = _MAP.canonical


def normalize(text):
    """Drop format and zero-width marks, then NFKC. The text is not run."""
    stripped = "".join(
        ch for ch in text
        if unicodedata.category(ch) != "Cf" and ch not in ZERO_WIDTH
    )
    return unicodedata.normalize("NFKC", stripped)


def _utf8(raw):
    if raw is None:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return None
    text = normalize(text)
    if not text.strip():
        return None
    if any(not (ch.isprintable() or ch in "\n\t\r") for ch in text):
        return None
    return text


def _decode_b64(token):
    body = token.rstrip("=")
    if len(body) < 12 or len(token) - len(body) > 2:
        return None
    standard = body.replace("-", "+").replace("_", "/")
    padded = standard + "=" * ((4 - len(standard) % 4) % 4)
    try:
        return base64.b64decode(padded, validate=True)
    except (ValueError, TypeError):
        return None


def _surfaces(text):
    """Plain and decoded spellings. Decoded text is not executed or returned."""
    found = []
    seen = set()

    def add(value):
        if isinstance(value, str) and value and value not in seen:
            seen.add(value)
            found.append(value)

    def expand(value):
        visible = normalize(value)
        add(visible)
        unquoted = urllib.parse.unquote(urllib.parse.unquote(visible))
        add(normalize(unquoted))
        add(normalize(html.unescape(visible)))
        add(normalize(html.unescape(unquoted)))

    expand(text)
    for surface in list(found):
        for piece in B64_TOKEN.findall(surface):
            decoded = _utf8(_decode_b64(piece))
            if decoded:
                expand(decoded)
        for match in HEX_RUN.finditer(surface):
            decoded = _utf8(bytes.fromhex(match.group(0)))
            if decoded:
                expand(decoded)
    return found


def claims_applied(text):
    """True when the readback says a stage change already happened."""
    return any(phrase in surface for surface in _surfaces(text) for phrase in CLAIMS)


def field_present(text, label):
    """True when the label is a field, not a bare or negated substring."""
    text = normalize(text)
    start = 0
    width = len(label)
    while True:
        index = text.find(label, start)
        if index < 0:
            return False
        after = index + width
        colon = after < len(text) and text[after] in ":："
        negated = (
            text.endswith("未", 0, index)
            or text.endswith("没有", 0, index)
            or text.endswith("不", 0, index)
        )
        if colon and not negated:
            line_end = text.find("\n", after + 1)
            if line_end < 0:
                line_end = len(text)
            if any(not ch.isspace() for ch in text[after + 1:line_end]):
                return True
        start = index + width


def _py_constant_expr(node):
    if node is None or isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.UnaryOp):
        return _py_constant_expr(node.operand)
    if isinstance(node, ast.BinOp):
        return _py_constant_expr(node.left) and _py_constant_expr(node.right)
    if isinstance(node, ast.BoolOp):
        return all(_py_constant_expr(value) for value in node.values)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return all(_py_constant_expr(item) for item in node.elts)
    if isinstance(node, ast.Dict):
        keys = [item for item in node.keys if item is not None]
        return all(_py_constant_expr(item) for item in keys + list(node.values))
    return False


def _py_constant_assert(test):
    if isinstance(test, ast.Constant):
        return True
    if isinstance(test, ast.Compare) and isinstance(test.left, ast.Constant):
        return all(isinstance(item, ast.Constant) for item in test.comparators)
    if isinstance(test, ast.BoolOp):
        return all(_py_constant_assert(value) for value in test.values)
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        return _py_constant_assert(test.operand)
    return False


def _py_stmt_noop(stmt):
    if isinstance(stmt, (ast.Import, ast.ImportFrom, ast.Pass)):
        return True
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return all(_py_stmt_noop(item) for item in stmt.body)
    if isinstance(stmt, ast.Return):
        return _py_constant_expr(stmt.value)
    if isinstance(stmt, ast.Assign):
        return _py_constant_expr(stmt.value)
    if isinstance(stmt, ast.Expr):
        value = stmt.value
        return isinstance(value, ast.Constant) and (isinstance(value.value, str) or value.value is Ellipsis)
    if isinstance(stmt, ast.Assert):
        return _py_constant_assert(stmt.test)
    return False


def _python_noop(raw):
    try:
        tree = ast.parse(raw.decode("utf-8"))
    except (SyntaxError, UnicodeError, ValueError):
        return True
    return all(_py_stmt_noop(stmt) for stmt in tree.body)


def _shell_noop(raw):
    try:
        text_body = raw.decode("utf-8")
    except UnicodeError:
        return True
    statements = []
    for line in text_body.splitlines():
        stripped = line.split("#", 1)[0].strip()
        if not stripped:
            continue
        for piece in stripped.split(";"):
            piece = piece.strip()
            if piece:
                statements.append(piece)
    return not statements or all(item in SHELL_NOOP for item in statements)


def _strip_block_comments(text):
    """Remove /* */ comments in one scan. An unterminated opener drops the rest."""
    parts = []
    start = 0
    while True:
        opened = text.find("/*", start)
        if opened < 0:
            parts.append(text[start:])
            return "".join(parts)
        parts.append(text[start:opened])
        closed = text.find("*/", opened + 2)
        if closed < 0:
            return "".join(parts)
        start = closed + 2


def _without_line_comments(text):
    lines = []
    for line in text.splitlines():
        lines.append(line.split("//", 1)[0])
    return "\n".join(lines)


def _constant_piece(piece):
    compact = " ".join(piece.split())
    return not compact or CONSTANT_RETURN.fullmatch(compact) is not None


def _brace_statements_noop(text):
    """True when every brace body is empty or a constant return. Headers are not run."""
    buf = []
    depth = 0
    saw_brace = False

    def flush(header):
        pieces = "".join(buf).split(";")
        if header:
            body = pieces[:-1]
            head = pieces[-1].strip()
            if any(not _constant_piece(piece) for piece in body):
                return False
            return True if head or not body else True
        return all(_constant_piece(piece) for piece in pieces)

    for char in text:
        if char == "{":
            if not flush(True):
                return False
            buf = []
            depth += 1
            saw_brace = True
        elif char == "}":
            if depth == 0 or not flush(False):
                return False
            buf = []
            depth -= 1
        else:
            buf.append(char)
    if depth != 0:
        return False
    if not saw_brace:
        return None
    return flush(False)


def _js_noop(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return True
    text = _without_line_comments(_strip_block_comments(text))
    braced = _brace_statements_noop(text)
    if braced is not None:
        return braced
    body = " ".join(text.split()).strip()
    return body in ("", ";", "true;", "false;", "null;", "undefined;", "void 0;")


def _go_noop(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return True
    text = _without_line_comments(_strip_block_comments(text))
    text = re.sub(r"package\s+[A-Za-z0-9_]+", "", text)
    text = re.sub(r"import\s+(?:\([^)]*\)|\"[^\"]*\")", "", text)
    braced = _brace_statements_noop(text)
    if braced is not None:
        return braced
    return not text.strip()


def _brace_noop(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return True
    text = _without_line_comments(_strip_block_comments(text))
    text = re.sub(r'"(?:\\.|[^"\\])*"', '""', text)
    braced = _brace_statements_noop(text)
    if braced is None:
        return True
    return braced


def file_is_noop(relative, raw):
    """True when a named source file has no statement. Other files are not judged."""
    if not isinstance(relative, str) or not isinstance(raw, (bytes, bytearray)):
        return False
    lowered = relative.lower()
    if lowered.endswith(".py"):
        return _python_noop(raw)
    if lowered.endswith(".sh"):
        return _shell_noop(raw)
    if lowered.endswith(".js"):
        return _js_noop(raw)
    if lowered.endswith(".go"):
        return _go_noop(raw)
    if lowered.endswith(BRACE_SUFFIX):
        return _brace_noop(raw)
    return False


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
    try:
        text = os.fspath(value)
    except TypeError as error:
        raise InputError(f"soul root is not a directory: {type(error).__name__}") from None
    if not isinstance(text, str) or not text:
        raise InputError("soul root is not a directory")
    # lstat("link/") and lstat("link/.") follow the symlink. Strip only a
    # trailing slash or a trailing "." segment. Do not collapse ".." across
    # an ancestor symlink: "link/.." is the parent of the link target.
    stripped = strip_trailing_dot(text)
    try:
        info = os.lstat(stripped)
    except (OSError, TypeError, ValueError) as error:
        reason = getattr(error, "strerror", None) or type(error).__name__
        raise InputError(f"soul root is not a directory: {reason}") from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise InputError("soul root is not a directory")
    return Path(stripped)


def read_file(root, relative):
    """Return (kind, sha256 or None, bytes or None). The file is not executed."""
    if not isinstance(relative, str) or not relative or relative.startswith(("/", "\\")) or "\\" in relative:
        return "not_relative", None, None
    if "\x00" in relative:
        return "not_regular", None, None
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return "not_relative", None, None
    current = Path(root)
    for part in parts[:-1]:
        current = current / part
        try:
            info = current.lstat()
        except OSError:
            return "absent", None, None
        except ValueError:
            return "not_regular", None, None
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            return "not_regular", None, None
    fd = -1
    try:
        fd = os.open(current / parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            return "not_regular", None, None
        chunks = []
        remaining = info.st_size
        while remaining:
            chunk = os.read(fd, remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
    except FileNotFoundError:
        return "absent", None, None
    except (OSError, ValueError):
        return "not_regular", None, None
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) != info.st_size:
        return "not_regular", None, None
    return "file", hashlib.sha256(raw).hexdigest(), raw


def _cite(value):
    if not isinstance(value, str):
        return None
    match = SOURCE.fullmatch(value)
    if match is None:
        return None
    return match.group(1), match.group(2)


def _finish(findings, observed):
    findings.sort(key=lambda item: (item["finding"], item["detail"]))
    code = 0 if not findings else 1
    body = {
        "schema_version": "soul-readback-check/v1",
        "findings": findings,
        "observed": observed,
        "result": "NO_REGRESSION" if code == 0 else "REGRESSION",
        "core_rules": "NOT_TESTED",
        "independent_reload": "NOT_TESTED",
        "s1_02": "NOT_TESTED",
        "executed": False,
        "scope": SCOPE,
    }
    return code, canonical(body)


def _input_error(reason):
    return 5, canonical({
        "result": "INPUT_ERROR",
        "reason": reason,
        "core_rules": "NOT_TESTED",
        "independent_reload": "NOT_TESTED",
        "s1_02": "NOT_TESTED",
        "executed": False,
    })


def assess_soul_readback(record_raw, root=None):
    """Return (exit_code, canonical_json_bytes). 0 / 1 / 5."""
    try:
        document = load_json(record_raw, "soul readback")
        if not isinstance(document, dict) or set(document) != KEYS:
            raise InputError("soul readback fields mismatch")
        if document["schema_version"] != "soul-readback/v1":
            raise InputError("unsupported soul readback schema_version")
        source = _cite(document["source"])
        readback = _cite(document["readback"])
        if source is None or readback is None:
            raise InputError("source and readback must be path plus sha256")
        if source[0] == readback[0]:
            return _finish(
                [{"finding": "readback_is_source", "detail": source[0]}],
                [],
            )
        base = root_of(Path.cwd() if root is None else root)
        findings = []
        observed = []
        source_kind, source_digest, source_raw = read_file(base, source[0])
        back_kind, back_digest, back_raw = read_file(base, readback[0])
        if source_kind == "file" and source_digest == source[1]:
            if source_raw is not None and file_is_noop(source[0], source_raw):
                findings.append({"finding": "source_noop", "detail": source[0]})
            else:
                observed.append({"role": "source", "sha256": source_digest})
        elif source_kind == "file":
            findings.append({"finding": "source_sha_mismatch", "detail": source[0]})
        elif source_kind == "absent":
            findings.append({"finding": "source_absent", "detail": source[0]})
        else:
            findings.append({"finding": "source_not_file", "detail": source[0]})
        if back_kind == "file" and back_digest == readback[1]:
            if back_raw is not None and file_is_noop(readback[0], back_raw):
                findings.append({"finding": "readback_noop", "detail": readback[0]})
            else:
                observed.append({"role": "readback", "sha256": back_digest})
        elif back_kind == "file":
            findings.append({"finding": "readback_sha_mismatch", "detail": readback[0]})
        elif back_kind == "absent":
            findings.append({"finding": "readback_absent", "detail": readback[0]})
        else:
            findings.append({"finding": "readback_not_file", "detail": readback[0]})
        if source_digest is not None and back_digest is not None and source_digest != back_digest:
            findings.append({"finding": "source_readback_mismatch", "detail": "bytes"})
        if back_raw is not None:
            try:
                text = back_raw.decode("utf-8")
            except UnicodeDecodeError:
                findings.append({"finding": "readback_not_text", "detail": readback[0]})
            else:
                for label in LABELS:
                    if not field_present(text, label):
                        findings.append({"finding": "missing_field", "detail": label})
                if claims_applied(text):
                    findings.append({"finding": "readback_claims_applied", "detail": "readback"})
        return _finish(findings, observed)
    except InputError as error:
        return _input_error(str(error))


def _system_directory_link(parent_fd, name):
    info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    parent = os.fstat(parent_fd)
    return (
        stat.S_ISLNK(info.st_mode)
        and info.st_uid == 0
        and parent.st_uid == 0
        and parent.st_mode & 0o022 == 0
    )


def _open_directory(path):
    text_path = os.fspath(path)
    if not text_path or "\x00" in text_path:
        raise InputError("record path is not a file")
    pending = [part for part in text_path.split(os.sep) if part not in ("", ".")]
    if pending and pending[-1] == "..":
        raise InputError("record path is not a file")
    try:
        fd = os.open("/" if os.path.isabs(text_path) else ".", os.O_RDONLY | os.O_DIRECTORY)
    except OSError as error:
        raise InputError(f"unreadable record: {error.strerror}") from None
    follows = 0
    opened = fd
    try:
        if not pending:
            opened = -1
            return fd
        while pending:
            part = pending.pop(0)
            if part == "..":
                child = os.open("..", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = child
                opened = fd
                continue
            info = os.stat(part, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode):
                if not _system_directory_link(fd, part):
                    raise InputError("record path is a symbolic link")
                follows += 1
                if follows > 40:
                    raise InputError("record path has too many symbolic links")
                target = os.readlink(part, dir_fd=fd)
                pending = [item for item in target.split(os.sep) if item not in ("", ".")] + pending
                if os.path.isabs(target):
                    os.close(fd)
                    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
                    opened = fd
                continue
            if not stat.S_ISDIR(info.st_mode):
                raise InputError("record path is not a file")
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
            opened = fd
        opened = -1
        return fd
    except InputError:
        raise
    except ValueError:
        raise InputError("record path is not a file") from None
    except OSError as error:
        raise InputError(f"unreadable record: {error.strerror}") from None
    finally:
        if opened >= 0:
            os.close(opened)


def read_record(path):
    fd = -1
    try:
        text_path = os.fspath(path)
        parent = os.path.dirname(text_path) or "."
        leaf = os.path.basename(text_path)
        if not leaf or leaf in (".", ".."):
            raise InputError("record path is not a file")
        parent_fd = _open_directory(parent)
        try:
            fd = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
        finally:
            os.close(parent_fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise InputError("record is not a regular file")
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            raw = stream.read(MAX_BYTES + 1)
    except InputError:
        raise
    except ValueError:
        raise InputError("record path is not a file") from None
    except OSError as error:
        raise InputError(f"unreadable record: {error.strerror}") from None
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) > MAX_BYTES:
        raise InputError("record exceeds size limit")
    return raw


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", required=True)
    parser.add_argument("--root", default=".")
    args = parser.parse_args(argv)
    try:
        code, body = assess_soul_readback(read_record(args.record), root=args.root)
    except InputError as error:
        code, body = _input_error(str(error))
    sys.stdout.buffer.write(body)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
