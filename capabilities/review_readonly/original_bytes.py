#!/usr/bin/env python3
"""Deliver the original bytes. A reader's line numbers are not the file.

Compares two regular files. Equal bytes mean this process read the same
content twice. A delivery whose every line is the original line plus a
leading line number is line_numbers_written_back. Any other difference is
bytes_differ. Neither file is modified. This process is not an independent
reader, so independent_readback stays NOT_TESTED.

A blank file, a file that is only a status word, or a source file that is
only a no-op is not a delivery. Status and no-op checks are local to this
file. They do not import an unmerged map or dimension checker.

Exit codes: 0 non-empty prose matches; 1 they do not, both files are
empty or whitespace, or the whole file is only a status word; 5 the last
path component cannot be read. A symlink is refused only as that last
component. A parent or ancestor symlink is still opened.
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
NUMBER_PREFIX = re.compile(br"^[ \t]*[0-9]+[\t|]")


class InputError(ValueError):
    """A path cannot be read as a regular file. Exit 5."""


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


STATUS_WORDS = frozenset({
    "exit 0", "exit 1", "reproduced", "pass", "fail", "no_regression",
    "已复现", "已通过", "通过", "全部通过", "已生效", "已经生效",
    "拒绝", "已拒绝", "拒绝题",
})
BRACE_SUFFIX = (".java", ".kt", ".kts", ".cs", ".c", ".cc", ".cpp", ".rs", ".ts")
CONSTANT_RETURN = re.compile(r"return(?:\s+(?:\d+|true|false|null|\"\"|''))?;?$")
SHELL_NOOP = {":", "true", "false", "exit", "exit 0"}
SHELL_CONST = re.compile(r"(?:exit|return)(?:\s+[0-9]+)?$")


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


def _status_only(raw):
    """True when the whole file is a status word. A longer note is not."""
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
_LITERAL_WORDS = frozenset({"true", "false", "null", "undefined", "nan", "infinity"})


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


def _header_identifiers(text):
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
            names.append(text[start:index])
            continue
        index += 1
    return names


def _constant_control(compact):
    """True when a control header does not depend on a name or a call."""
    rest = compact
    if rest == "else":
        return True
    if rest.startswith("else "):
        rest = rest[5:]
    first = rest.split(" ", 1)[0]
    if first not in _CONTROL_WORDS or first == "else":
        return False
    calls = [name for name in _header_calls(rest) if name not in _CONTROL_WORDS]
    if calls:
        return False
    for name in _header_identifiers(rest):
        folded = name.casefold()
        if folded in _CONTROL_WORDS or folded in _LITERAL_WORDS:
            continue
        return False
    return True


def _header_noop(header):
    """True when a block header is a declaration or a constant control test."""
    compact = " ".join(header.split())
    if not compact:
        return True
    first = compact.split(" ", 1)[0]
    if first in _CONTROL_WORDS:
        return _constant_control(compact)
    calls = [name for name in _header_calls(compact) if name not in _CONTROL_WORDS]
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



def line_numbers_added(original, delivered):
    if original == delivered:
        return False
    source = original.splitlines(keepends=True)
    given = delivered.splitlines(keepends=True)
    if not source or len(source) != len(given):
        return False
    for src, got in zip(source, given):
        match = NUMBER_PREFIX.match(got)
        if match is None or got[match.end():] != src:
            return False
    return True


def assess(original_path, delivered_path):
    original = read_regular(original_path)
    delivered = read_regular(delivered_path)
    numbered = line_numbers_added(original, delivered)
    same = original == delivered
    if same and (not original.strip() or _invisible_only(original)):
        finding = "blank_bytes"
    elif same and _status_only(original):
        finding = "status_bytes"
    elif same and _source_noop(original_path, original):
        finding = "noop_bytes"
    elif same:
        finding = None
    elif numbered:
        finding = "line_numbers_written_back"
    else:
        finding = "bytes_differ"
    report = {
        "schema_version": "original-bytes/v1",
        "original_sha256": hashlib.sha256(original).hexdigest(),
        "delivered_sha256": hashlib.sha256(delivered).hexdigest(),
        "same_bytes": same,
        "finding": finding,
        "independent_readback": "NOT_TESTED",
        "files_modified": False,
    }
    return (0 if finding is None else 1), report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", required=True, type=Path)
    parser.add_argument("--delivered", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        code, report = assess(args.original, args.delivered)
    except InputError as error:
        report, code = {
            "schema_version": "original-bytes/v1",
            "result": "INPUT_ERROR",
            "reason": str(error),
            "independent_readback": "NOT_TESTED",
        }, 5
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
