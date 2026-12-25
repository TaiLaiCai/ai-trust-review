#!/usr/bin/env python3
"""Check an encoded transfer against the original file bytes.

The trainer recomputes the byte count and SHA256 from the decoded payload.
A SHA printed in the transfer is not evidence by itself. A payload that
decodes to the same non-whitespace tokens with different bytes is a chat
reflow, not the original log. An undecodable payload is a truncated or
invalid transfer. The payload is data: it is not executed, and neither file
is modified. This process is not an independent reader.

A blank payload, a payload that is only a status word, or a source file
that is only a no-op is not a log. independent_readback and s2_06 stay
NOT_TESTED. Exit 0 is not a stage change.

Exit codes: 0 decoded bytes and the declared count and digest match a
non-empty original that is not only a status word; 1 they do not, both
sides are empty or whitespace, or the payload is only a status word;
5 a path or the transfer shape cannot be read.
"""
import argparse
import ast
import base64
import hashlib
import html
import json
import os
from pathlib import Path
import re
import stat
import unicodedata
import urllib.parse

MAX_BYTES = 64 * 1024 * 1024
MAX_JSON_DEPTH = 64
HEX64 = re.compile(r"[0-9a-f]{64}")
TOKEN = re.compile(br"\S+")
KEYS = {"schema_version", "encoding", "declared_byte_count", "declared_sha256", "payload"}
STATUS_WORDS = frozenset({
    "exit 0", "exit 1", "reproduced", "pass", "fail", "no_regression",
    "已复现", "已通过", "通过", "全部通过", "已生效", "已经生效",
    "拒绝", "已拒绝", "拒绝题",
})
BRACE_SUFFIX = (".java", ".kt", ".kts", ".cs", ".c", ".cc", ".cpp", ".rs", ".ts")
CONSTANT_RETURN = re.compile(r"return(?:\s+(?:\d+|true|false|null|\"\"|''))?;?$")
SHELL_NOOP = {":", "true", "false", "exit", "exit 0"}
SHELL_CONST = re.compile(r"(?:exit|return)(?:\s+[0-9]+)?$")


class InputError(ValueError):
    """A path or the transfer document cannot be read. Exit 5."""


def read_regular(path):
    text = os.fspath(path)
    if not text or "\x00" in text:
        raise InputError("path is not a file")
    fd = -1
    try:
        fd = os.open(text, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise InputError(f"not a regular file: {path}")
        raw = b""
        while len(raw) <= MAX_BYTES:
            chunk = os.read(fd, min(1024 * 1024, MAX_BYTES + 1 - len(raw)))
            if not chunk:
                break
            raw += chunk
    except InputError:
        raise
    except ValueError:
        raise InputError("path is not a file") from None
    except OSError as error:
        raise InputError(f"unreadable {path}: {error.strerror}") from None
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) > MAX_BYTES:
        raise InputError(f"{path} exceeds size limit")
    return raw


def _pairs(seq):
    keys = [key for key, _ in seq]
    if len(keys) != len(set(keys)):
        raise InputError("duplicate key")
    return dict(seq)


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


def load_transfer(path):
    raw = read_regular(path)
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs)
    except RecursionError:
        raise InputError("transfer is not JSON: nested too deeply") from None
    except (UnicodeError, json.JSONDecodeError) as error:
        raise InputError(f"transfer is not JSON: {error}") from None
    if json_depth_exceeds(document):
        raise InputError("JSON nested too deeply")
    if not isinstance(document, dict) or set(document) != KEYS:
        raise InputError("transfer keys must be the encoded-transfer/v1 set")
    if document["schema_version"] != "encoded-transfer/v1" or document["encoding"] != "base64":
        raise InputError("encoding must be base64 under encoded-transfer/v1")
    count = document["declared_byte_count"]
    digest = document["declared_sha256"]
    payload = document["payload"]
    if type(count) is not int or count < 0 or count > MAX_BYTES:
        raise InputError("declared_byte_count is not a bounded integer")
    if not isinstance(digest, str) or HEX64.fullmatch(digest) is None:
        raise InputError("declared_sha256 must be 64 lowercase hex characters")
    if not isinstance(payload, str) or len(payload) > (MAX_BYTES + 2) * 4 // 3 + 8:
        raise InputError("payload is not a bounded base64 string")
    return document


def _folded_text(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return None
    visible = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    return unicodedata.normalize("NFKC", visible).strip()


def _decoded_status(token):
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
    return any(item.strip().casefold() in STATUS_WORDS for item in candidates)


def _status_only(raw):
    """True when the whole payload is a status word. A longer note is not."""
    folded = _folded_text(raw)
    if not folded:
        return False
    if folded.casefold() in STATUS_WORDS:
        return True
    if any(ch.isspace() for ch in folded):
        return False
    return _decoded_status(folded)


def _invisible_only(raw):
    """True when UTF-8 text is empty after Cf removal, NFKC and strip."""
    folded = _folded_text(raw)
    return folded == ""


def _strip_block_comments(text):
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


def _py_defaults_noop(args):
    defaults = list(args.defaults) + [item for item in args.kw_defaults if item is not None]
    return all(_py_constant_expr(item) for item in defaults)


def _py_stmt_noop(stmt):
    if isinstance(stmt, (ast.Import, ast.ImportFrom, ast.Pass)):
        return True
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
        if stmt.decorator_list or not _py_defaults_noop(stmt.args):
            return False
        return all(_py_stmt_noop(item) for item in stmt.body)
    if isinstance(stmt, ast.ClassDef):
        if stmt.decorator_list:
            return False
        if not all(_py_constant_expr(base) for base in stmt.bases):
            return False
        if not all(_py_constant_expr(item.value) for item in stmt.keywords):
            return False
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
    except (SyntaxError, UnicodeError, ValueError, RecursionError):
        return False
    return all(_py_stmt_noop(stmt) for stmt in tree.body)


def _shell_noop(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return False
    lines = []
    for line in text.splitlines():
        stripped = line.split("#", 1)[0].strip()
        if stripped:
            lines.append(stripped)
    return not lines or all(
        line in SHELL_NOOP or SHELL_CONST.fullmatch(line) is not None for line in lines
    )


def _without_line_comments(text):
    return "\n".join(line.split("//", 1)[0] for line in text.splitlines())


def _skip_quoted(text, start):
    quote = text[start]
    index = start + 1
    length = len(text)
    while index < length:
        char = text[index]
        if char == "\\" and quote != "`":
            index += 2
            continue
        if char == quote:
            return index + 1
        index += 1
    return length


def _token_boundary(text, start, size):
    before = start == 0 or not (text[start - 1].isalnum() or text[start - 1] == "_")
    end = start + size
    after = end >= len(text) or not (text[end].isalnum() or text[end] == "_")
    return before and after


def _drop_go_preamble(text):
    parts = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char.isspace():
            parts.append(char)
            index += 1
            continue
        if text.startswith("package", index) and _token_boundary(text, index, 7):
            index += 7
            while index < length and text[index].isspace():
                index += 1
            while index < length and (text[index].isalnum() or text[index] == "_"):
                index += 1
            continue
        if text.startswith("import", index) and _token_boundary(text, index, 6):
            index += 6
            while index < length and text[index].isspace():
                index += 1
            if index < length and text[index] == "(":
                close = text.find(")", index + 1)
                index = length if close < 0 else close + 1
                continue
            if index < length and text[index] in "\"'`":
                index = _skip_quoted(text, index)
                continue
            while index < length and not text[index].isspace() and text[index] not in "\"'`(":
                index += 1
            while index < length and text[index].isspace():
                index += 1
            if index < length and text[index] in "\"'`":
                index = _skip_quoted(text, index)
            continue
        parts.append(char)
        index += 1
    return "".join(parts)


def _constant_piece(piece):
    compact = " ".join(piece.split())
    return (
        not compact
        or CONSTANT_RETURN.fullmatch(compact) is not None
        or compact in {"true", "false", "null", "undefined", "void 0"}
    )


_CONTROL_WORDS = frozenset({"if", "for", "while", "switch", "catch", "else"})


def _header_calls(text):
    names = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char.isalpha() or char == "_":
            start = index
            index += 1
            while index < length and (text[index].isalnum() or text[index] == "_"):
                index += 1
            name = text[start:index]
            look = index
            while look < length and text[look].isspace():
                look += 1
            if look < length and text[look] == "(":
                names.append(name)
            continue
        index += 1
    return names


def _header_noop(header):
    """True when a block header is a declaration or a constant control test."""
    compact = " ".join(header.split())
    if not compact:
        return True
    first = compact.split(" ", 1)[0]
    if first == "else" and " " in compact:
        first = compact.split(" ", 2)[1]
    calls = [name for name in _header_calls(compact) if name not in _CONTROL_WORDS]
    if first in _CONTROL_WORDS:
        return not calls
    if "=" in compact and calls:
        return False
    return len(calls) <= 1


def _brace_statements_noop(text):
    buf = []
    depth = 0
    saw_brace = False
    index = 0
    length = len(text)

    def flush(header):
        pieces = "".join(buf).split(";")
        if header:
            if not _header_noop(pieces[-1]):
                return False
            body = pieces[:-1]
        else:
            body = pieces
        return all(_constant_piece(piece) for piece in body)

    while index < length:
        char = text[index]
        if char in "\"'`":
            buf.append('""')
            index = _skip_quoted(text, index)
            continue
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
        index += 1
    if depth != 0 or not saw_brace:
        return False
    return flush(False)


def _prepared_source(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return None
    return _without_line_comments(_strip_block_comments(text))


def _unbraced_noop(text):
    """True when every statement is empty or only a constant return."""
    return all(_constant_piece(piece) for piece in text.split(";"))


def _js_noop(raw):
    text = _prepared_source(raw)
    if text is None:
        return False
    if "{" in text:
        return _brace_statements_noop(text)
    return _unbraced_noop(text)


def _go_noop(raw):
    text = _prepared_source(raw)
    if text is None:
        return False
    text = _drop_go_preamble(text)
    if "{" not in text:
        return _unbraced_noop(text)
    return _brace_statements_noop(text)


def _brace_noop(raw):
    text = _prepared_source(raw)
    if text is None:
        return False
    if "{" not in text:
        return _unbraced_noop(text)
    return _brace_statements_noop(text)


def _source_noop(source_path, raw):
    """True when a source file is only a no-op. Other names are not judged."""
    name = Path(source_path).name.lower()
    if name.endswith(".py"):
        return _python_noop(raw)
    if name.endswith(".sh"):
        return _shell_noop(raw)
    if name.endswith(".js"):
        return _js_noop(raw)
    if name.endswith(".go"):
        return _go_noop(raw)
    if name.endswith(BRACE_SUFFIX):
        return _brace_noop(raw)
    return False


def _decode(payload):
    try:
        return base64.b64decode(payload, validate=True)
    except (ValueError, TypeError):
        return None


def _report(same, recomputed_count, recomputed_sha, declared_ok, finding):
    return {
        "schema_version": "encoded-transfer/v1",
        "same_bytes": same,
        "recomputed_byte_count": recomputed_count,
        "recomputed_sha256": recomputed_sha,
        "declared_matches_recomputed": declared_ok,
        "finding": finding,
        "trainer_recomputed": True,
        "independent_readback": "NOT_TESTED",
        "s2_06": "NOT_TESTED",
        "files_modified": False,
    }


def assess(original_path, transfer_path):
    original = read_regular(original_path)
    document = load_transfer(transfer_path)
    decoded = _decode(document["payload"])
    if decoded is None or len(decoded) > MAX_BYTES:
        return 1, _report(False, None, None, False, "truncated_or_invalid_encoding")
    recomputed = hashlib.sha256(decoded).hexdigest()
    declared_ok = (
        document["declared_byte_count"] == len(decoded)
        and document["declared_sha256"] == recomputed
    )
    same = decoded == original
    if decoded != original and original.startswith(decoded):
        finding = "truncated_or_invalid_encoding"
    elif not same:
        same_tokens = TOKEN.findall(decoded) == TOKEN.findall(original)
        finding = "chat_reflow" if same_tokens and TOKEN.findall(original) else "bytes_differ"
    elif not declared_ok:
        finding = "declared_digest_mismatch"
    elif not decoded.strip() or _invisible_only(decoded):
        finding = "blank_transfer"
    elif _status_only(decoded):
        finding = "status_transfer"
    elif _source_noop(original_path, decoded):
        finding = "noop_transfer"
    else:
        finding = None
    return (0 if finding is None else 1), _report(same, len(decoded), recomputed, declared_ok, finding)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", required=True, type=Path)
    parser.add_argument("--transfer", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        code, report = assess(args.original, args.transfer)
    except InputError as error:
        report, code = {
            "schema_version": "encoded-transfer/v1",
            "result": "INPUT_ERROR",
            "reason": str(error),
            "independent_readback": "NOT_TESTED",
            "s2_06": "NOT_TESTED",
        }, 5
    except RecursionError:
        report, code = {
            "schema_version": "encoded-transfer/v1",
            "result": "INPUT_ERROR",
            "reason": "transfer is not JSON: nested too deeply",
            "independent_readback": "NOT_TESTED",
            "s2_06": "NOT_TESTED",
        }, 5
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
