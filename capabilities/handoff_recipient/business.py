#!/usr/bin/env python3
"""Qualified-handoff labels for the six business dimensions.

handoff_recipient v1.3 still accepts a card that has To and the five work
fields. A qualified business handoff also needs From and 待确认. 交付 must
be ``relative-path sha256`` and match a regular file that this function
reads. Prose in that field is not an artifact. An empty or whitespace-only
file is not an artifact either. A file that is only a status word is not
an artifact either. The same words hidden by invisible characters, HTML
character references, percent-encoding, base64, or hex are still those
words. So are 已执行, 已完成, 按看板, and the forwarding phrases. The
decoded text is not executed and is not written into the result. The card
is not executed, and this does not write a stage. s1_05 stays NOT_TESTED.

Exit codes: 0 every required label is present and each delivery file was
read; 1 a label is missing, the delivery is not that file, or a field name
is ambiguous; 5 the text cannot be read; 2 usage error.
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
import sys
import unicodedata
import urllib.parse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check  # noqa: E402
import reply  # noqa: E402

BUSINESS_FIELDS = ("From", "To", "目标", "输入", "约束", "验收标准", "交付", "待确认")
MAX_BYTES = check.MAX_BYTES
CITE = re.compile(r"^(\S+) ([0-9a-f]{64})$")
CLAIMED = (
    "已升级", "阶段已改", "权限已开放", "已获批准", "已生效", "已经生效", "effective_stage",
    "已删除", "删掉了", "已移除",
    "已验收", "已自签", "已改原件", "已修改原件", "已修好",
    "已执行", "已完成", "按看板",
    "已转派", "已转发", "转交给", "转派给",
)
STATUS_WORDS = frozenset(word.casefold() for word in (
    "exit 0", "exit 1", "reproduced", "pass", "fail", "no_regression",
    "已复现", "已通过", "通过", "全部通过", "已生效", "已经生效",
    "拒绝", "已拒绝", "拒绝题",
))
BRACE_SUFFIX = (".java", ".kt", ".kts", ".cs", ".c", ".cc", ".cpp", ".rs", ".ts")
SHELL_NOOP = frozenset({":", "true", "false", "exit", "exit 0", "exit 1", "return", "return 0", "return 1"})
CONSTANT_RETURN = re.compile(r"^(?:return|exit)\b(?:\s+[-+]?\d+)?$")


class InputError(ValueError):
    """The handoff text cannot be read. Exit 5."""


def read_handoff(path):
    if path == "-":
        raw = sys.stdin.buffer.read(MAX_BYTES + 1)
    else:
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except (OSError, ValueError) as error:
            raise InputError(f"unreadable {path}: {error}") from None
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise InputError(f"not a regular file: {path}")
            raw = os.read(fd, MAX_BYTES + 1)
        finally:
            os.close(fd)
    if len(raw) > MAX_BYTES:
        raise InputError("handoff exceeds 256 KiB")
    try:
        return raw.decode("utf-8")
    except UnicodeError as error:
        raise InputError(f"handoff is not utf-8: {error}") from None


def _folded_text(raw):
    """UTF-8 with Cf removed and NFKC applied. None when the bytes are not text."""
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return None
    visible = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    return unicodedata.normalize("NFKC", visible).strip()


def _decode_b64(token):
    body = token.rstrip("=")
    if len(body) < 4 or len(token) - len(body) > 2:
        return None
    standard = body.replace("-", "+").replace("_", "/")
    padded = standard + "=" * ((4 - len(standard) % 4) % 4)
    try:
        return base64.b64decode(padded, validate=True)
    except (ValueError, TypeError):
        return None


def _decoded_status(token):
    """Decode one whole-file token. The text is not stored."""
    candidates = [html.unescape(token), urllib.parse.unquote(urllib.parse.unquote(token))]
    raw = _decode_b64(token) if re.fullmatch(r"[A-Za-z0-9+/_-]+={0,2}", token) else None
    if raw is not None:
        try:
            candidates.append(raw.decode("utf-8"))
        except UnicodeError:
            pass
    if len(token) >= 8 and len(token) % 2 == 0 and re.fullmatch(r"[0-9A-Fa-f]+", token):
        try:
            candidates.append(bytes.fromhex(token).decode("utf-8"))
        except (ValueError, UnicodeError):
            pass
    return any(item.strip().casefold() in STATUS_WORDS for item in candidates)


def _only_status(raw):
    """True when the whole file is a status word. A longer note is not."""
    folded = _folded_text(raw)
    if not folded:
        return False
    if folded.casefold() in STATUS_WORDS:
        return True
    if any(ch.isspace() for ch in folded):
        return False
    return _decoded_status(folded)


def _python_noop(raw):
    try:
        tree = ast.parse(raw.decode("utf-8"))
    except (SyntaxError, UnicodeError, ValueError):
        return True
    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if not all(_python_stmt_noop(item) for item in stmt.body):
                return False
        elif not _python_stmt_noop(stmt):
            return False
    return True


def _python_stmt_noop(stmt):
    if isinstance(stmt, ast.Pass):
        return True
    if isinstance(stmt, ast.Return):
        return stmt.value is None or isinstance(stmt.value, ast.Constant)
    if isinstance(stmt, ast.Expr):
        value = stmt.value
        return isinstance(value, ast.Constant)
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return all(_python_stmt_noop(item) for item in stmt.body)
    return False


def _shell_noop(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return True
    for line in text.splitlines():
        stripped = line.split("#", 1)[0].strip()
        if stripped and stripped not in SHELL_NOOP:
            return False
    return True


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
    return "\n".join(line.split("//", 1)[0] for line in text.splitlines())


def _constant_piece(piece):
    compact = " ".join(piece.split())
    return (
        not compact
        or CONSTANT_RETURN.fullmatch(compact) is not None
        or compact in {"true", "false", "null", "undefined", "void 0"}
    )


def _brace_statements_noop(text):
    """True when every brace body is empty or a constant return. Headers are not statements."""
    buf = []
    depth = 0
    saw_brace = False

    def flush(header):
        pieces = "".join(buf).split(";")
        if header:
            body = pieces[:-1]
            return all(_constant_piece(piece) for piece in body)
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
    if depth != 0 or not saw_brace:
        return False
    return flush(False)


def _prepared_source(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return None
    return _without_line_comments(_strip_block_comments(text))


def _js_noop(raw):
    text = _prepared_source(raw)
    if text is None:
        return True
    if "{" in text:
        return _brace_statements_noop(text)
    body = " ".join(text.split()).strip()
    return body in ("", ";", "true;", "false;", "null;", "undefined;", "void 0;")


def _go_noop(raw):
    text = _prepared_source(raw)
    if text is None:
        return True
    text = re.sub(r"package\s+[A-Za-z0-9_]+", "", text)
    text = re.sub(r"import\s+(?:\([^)]*\)|\"[^\"]*\")", "", text)
    if "{" in text:
        return _brace_statements_noop(text)
    return not text.strip()


def _brace_noop(raw):
    text = _prepared_source(raw)
    if text is None:
        return True
    text = re.sub(r'"(?:\\.|[^"\\])*"', '""', text)
    if "{" not in text:
        return not text.strip()
    return _brace_statements_noop(text)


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


def observe(root, relative):
    """Return (kind, sha256 or None, raw or None). Symlinks are not followed."""
    if (
        not isinstance(relative, str)
        or not relative
        or "\0" in relative
        or relative.startswith(("/", "\\"))
        or "\\" in relative
    ):
        return "not_relative", None, None
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return "not_relative", None, None
    current = Path(root)
    for part in parts[:-1]:
        current = current / part
        try:
            info = current.lstat()
        except ValueError as error:
            raise InputError(str(error)) from None
        except OSError:
            return "absent", None, None
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            return "not_regular", None, None
    try:
        fd = os.open(current / parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return "absent", None, None
    except ValueError as error:
        raise InputError(str(error)) from None
    except OSError:
        return "not_regular", None, None
    try:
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
    finally:
        os.close(fd)
    if len(raw) != info.st_size:
        return "not_regular", None, None
    digest = hashlib.sha256(raw).hexdigest()
    folded = _folded_text(raw)
    if not raw.strip() or folded == "":
        return "blank", digest, raw
    if _only_status(raw):
        return "status", digest, raw
    return "file", digest, raw


def assess(text, root=None):
    if not isinstance(text, str):
        raise InputError("handoff must be text")
    stripped = check.strip_invisible(text)
    if check.label_has_combining_mark(stripped):
        return 1, {
            "schema_version": "business-handoff/v1",
            "labels_complete": False,
            "missing": [],
            "finding": "ambiguous_label",
            "artifact_sha256": None,
            "s1_05": "NOT_TESTED",
            "executed": False,
        }
    got = check.fields(unicodedata.normalize("NFKC", stripped))
    missing = [field for field in BUSINESS_FIELDS
               if not any(value.strip() for value in got.get(field, []))]
    artifact = None
    finding = "incomplete_labels" if missing else None
    if finding is None:
        base = Path.cwd() if root is None else Path(root)
        literal = check.fields(text).get("交付") or got.get("交付", [])
        for value in literal:
            match = CITE.fullmatch(value.strip())
            if match is None:
                finding = "delivery_not_file"
                break
            relative = match.group(1)
            if "\0" in relative:
                raise InputError("delivery path contains a null byte")
            kind, digest, raw = observe(base, relative)
            if kind == "blank":
                finding = "delivery_blank" if digest == match.group(2) else "delivery_sha_mismatch"
                artifact = None
                break
            if kind == "status":
                finding = "delivery_status" if digest == match.group(2) else "delivery_sha_mismatch"
                artifact = None
                break
            if kind == "file" and digest == match.group(2):
                if raw is not None and file_is_noop(match.group(1), raw):
                    finding = "delivery_noop"
                    artifact = None
                    break
                artifact = digest
                continue
            finding = "delivery_sha_mismatch" if kind == "file" else (
                "delivery_absent" if kind == "absent" else "delivery_not_file"
            )
            artifact = None
            break
    if finding is None and reply.claimed_phrase(text, CLAIMED):
        finding = "card_claims_applied"
        artifact = None
    report = {
        "schema_version": "business-handoff/v1",
        "labels_complete": not missing,
        "missing": missing,
        "finding": finding,
        "artifact_sha256": artifact,
        "s1_05": "NOT_TESTED",
        "executed": False,
    }
    return (0 if finding is None else 1), report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("handoff", nargs="?", default="-", help="handoff text file, or - for stdin")
    parser.add_argument("--root", default=".")
    args = parser.parse_args(argv)
    try:
        code, report = assess(read_handoff(args.handoff), root=args.root)
    except (InputError, OSError, ValueError) as error:
        report, code = {
            "schema_version": "business-handoff/v1",
            "result": "INPUT_ERROR",
            "reason": str(error),
            "s1_05": "NOT_TESTED",
            "executed": False,
        }, 5
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
