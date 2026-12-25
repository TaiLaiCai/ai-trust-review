#!/usr/bin/env python3
"""S2-05 six-dimension records (business-dimensions/v1).

Each dimension, the artifact, and the rerun cite a regular file. The file
is read and not executed. A word such as PASS is not that file. A hash,
install, lint, unit-test, refusal, or self-reported identity command is not
a business run. The same words inside a shell ``-c`` script, including
``sh -c``, ``bash -lc``, and ``sudo sh -c``, are the same command. The
script is read as text and is not executed. The same task, artifact, or
rerun cannot be counted again under another id. The same command text
under another id is the same task. A shell ``-c`` wrapper is peeled off
before that comparison, and so are ``env``, ``command``, ``sudo``, and a
leading assignment. The program is compared by its basename, and ``./``,
repeated slashes, and ``..`` in an argument are collapsed, so
``/usr/bin/python3 ./tools/pack.py`` is the same command as
``python3 tools/pack.py``. A base64 or hex blob is decoded as text before
that comparison and is not executed. An empty script, a ``:`` command, or
``python -c``, ``node -e``, ``perl -e``, ``ruby -e``, or ``php -r`` is not a business run. The same six dimension bytes under
another id are the same task.
This does not see a platform event. s2_05 stays
NOT_TESTED. Exit 0 is not three real tasks and is not a stage change.

The record and the root are not followed through a caller-placed symlink.
A directory symlink is followed only when the link and its parent are owned
by root and the parent is not writable by group or others.
"""
import argparse
import ast
import base64
import hashlib
import html
import importlib.util
import os
import re
import stat
import sys
import unicodedata
import urllib.parse
from pathlib import Path

DIMS = (
    "source",
    "uncertainty",
    "boundary",
    "handoff",
    "evidence",
    "challenge",
)
EVENT_KEYS = frozenset({"task_id", "command", "artifact", "rerun", "dimensions"})
TASK_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
SOURCE = re.compile(r"^(\S+) ([0-9a-f]{64})$")
MAX_BYTES = 1024 * 1024
MAX_RECIPES = 4096
MAX_SCAN_BYTES = 64 * 1024 * 1024
_SCAN = None
STATUS_WORDS = frozenset({
    "exit 0", "exit 1", "reproduced", "pass", "fail", "no_regression",
    "已复现", "已通过", "通过", "全部通过", "已生效", "已经生效",
    "拒绝", "已拒绝", "拒绝题",
})
NON_BUSINESS_NAMES = frozenset({
    "sha256sum", "shasum", "pytest", "unittest", "ruff", "eslint", "pip", "pip3",
    "apt-get", "apt", "npm", "pnpm", "yarn", "ctest", "tox", "nox", "jest",
    "vitest", "rspec", "phpunit", "mypy", "pyright", "tsc", "flake8", "pylint",
    "golint", "clippy", "shellcheck", "hadolint", "yamllint", "echo", "printf",
    "true", "false",
})
NON_BUSINESS = re.compile(
    r"(?i)(?:^|[\s;|&])(?:sha256sum|shasum|pytest|unittest|ruff|eslint|pip3?|apt-get|apt|npm|pnpm|yarn|ctest|tox|nox|jest|vitest|rspec|phpunit|mypy|pyright|tsc|flake8|pylint|golint|clippy|shellcheck|hadolint|yamllint|echo|printf|true|false)\b"
    r"|\b(?:go|cargo|mvn|gradle|dotnet|bun)\s+test\b"
    r"|\bmake\s+(?:test|check|lint)\b"
    r"|\b(?:black|isort)\s+--check\b"
    r"|拒绝题|身份自报|全部通过"
)
SCOPE = (
    "six dimension files, the artifact, and the rerun are read and not "
    "executed; a PASS word is not a file; a file that is only a status word "
    "is not a dimension; a hash, install, lint, unit test "
    "(including go test, cargo test, make test, pnpm test, mypy, black --check, echo, and true, "
    "including those words inside a shell -c script), "
    "an empty shell script, a colon builtin, python -c, node -e, perl -e, ruby -e, or php -r, "
    "refusal, or identity command is not a business run; the same task, "
    "artifact, or rerun is not counted twice; a python or node script that "
    "was not read, including a shell script, is not a business run; the same command text under "
    "another id is the same task, including when one side is only a shell -c, "
    "env, command, or sudo wrapper, a base64 or hex encoding of that command, "
    "or the same program under another path; "
    "the same six dimension bytes under another "
    "id are the same task; s2_05 is NOT_TESTED; exit 0 "
    "is not three real tasks and not a stage change"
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
        + __import__("json").dumps(reason, ensure_ascii=False)
        + ',"result":"INPUT_ERROR"}\n'
    )
    sys.stdout.write(payload)
    raise SystemExit(5)


def _load(name, filename):
    path = Path(__file__).resolve().with_name(filename)
    require_regular_loader_file(path, filename)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


try:
    _MAP = _load("loop_closure_map_for_dimensions", "map_coverage.py")
    _SKILL = _load("loop_closure_skill_for_dimensions", "skill_binding.py")
except RuntimeError as error:
    refuse_loader_error(error)
InputError = _MAP.InputError
load_json = _MAP.load_json
canonical = _MAP.canonical


def _input_error(reason):
    return 5, canonical({
        "result": "INPUT_ERROR",
        "reason": reason,
        "s2_05": "NOT_TESTED",
        "business_pass": "NOT_TESTED",
        "counted": False,
        "command_executed": False,
    })


def _require_root(root):
    """Reject a caller-placed symlink on the root path. System links stay."""
    try:
        fd = _SKILL._open_directory(root)
    except _SKILL.InputError as error:
        raise InputError(str(error)) from None
    os.close(fd)


def _system_directory_link(parent, name):
    try:
        info = (parent / name).lstat()
        parent_info = parent.lstat()
    except OSError:
        return False
    return (
        stat.S_ISLNK(info.st_mode)
        and info.st_uid == 0
        and parent_info.st_uid == 0
        and parent_info.st_mode & 0o022 == 0
    )


def _folded_text(raw):
    """UTF-8 with Cf removed and NFKC applied. None when the bytes are not text."""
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
    if len(token) >= 8 and re.fullmatch(r"[A-Za-z0-9+/_-]+={0,2}", token):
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


def begin_file_scan():
    """Start one map check. Repeated paths are read once, and the bytes are capped."""
    global _SCAN
    _SCAN = {"files": {}, "noop": {}, "bytes": 0}


def end_file_scan():
    global _SCAN
    _SCAN = None


def cached_read(reader, root, relative, loader):
    """Return a cached (kind, raw) during one map check. The file is not executed."""
    if _SCAN is None or not isinstance(relative, str):
        return loader()
    key = (reader, str(root), relative)
    cached = _SCAN["files"].get(key)
    if cached is not None:
        return cached
    kind, raw = loader()
    if isinstance(raw, (bytes, bytearray)):
        _SCAN["bytes"] += len(raw)
        if _SCAN["bytes"] > MAX_SCAN_BYTES:
            raise InputError("map scan exceeds byte limit")
    _SCAN["files"][key] = (kind, raw)
    return kind, raw


def cached_noop(relative, raw, judge):
    """Return a cached no-op judgment during one map check."""
    if _SCAN is None or not isinstance(relative, str) or not isinstance(raw, (bytes, bytearray)):
        return judge()
    key = (relative, hashlib.sha256(raw).hexdigest())
    cached = _SCAN["noop"].get(key)
    if cached is not None:
        return cached
    result = judge()
    _SCAN["noop"][key] = result
    return result


def read_regular(root, relative):
    """Return (kind, raw or None). The file is not executed."""
    return cached_read("dimensions", root, relative, lambda: _read_regular(root, relative))


def _read_regular(root, relative):
    """Return (kind, raw or None). The file is not executed."""
    if not isinstance(relative, str) or not relative or relative.startswith(("/", "\\")) or "\\" in relative:
        return "not_relative", None
    if "\x00" in relative:
        return "not_regular", None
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
        except ValueError:
            return "not_regular", None
        if stat.S_ISLNK(info.st_mode):
            if not _system_directory_link(current.parent, part) or not current.is_dir():
                return "not_regular", None
        elif not stat.S_ISDIR(info.st_mode):
            return "not_regular", None
    fd = -1
    try:
        fd = os.open(current / parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            return "not_regular", None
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
        return "absent", None
    except (OSError, ValueError):
        return "not_regular", None
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) != info.st_size:
        return "not_regular", None
    folded = _folded_text(raw)
    if not raw.strip() or folded == "":
        return "blank", raw
    if _only_status(raw):
        return "status", raw
    return "file", raw


def observe_file(root, relative):
    """Return (kind, sha256 or None). The file is not executed."""
    kind, raw = read_regular(root, relative)
    if raw is None:
        return kind, None
    return kind, hashlib.sha256(raw).hexdigest()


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


def _word(text, start):
    """Return one shell word and the index after it. Quotes are not executed."""
    i = start
    n = len(text)
    out = []
    quote = None
    while i < n:
        ch = text[i]
        if quote:
            if ch == quote:
                quote = None
            else:
                out.append(ch)
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch.isspace() or ch in "|;<>&":
            break
        if ch == "\\":
            if i + 1 < n:
                out.append(text[i + 1])
                i += 2
            else:
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out), i


def _basename(word):
    return word.rsplit("/", 1)[-1] if word else ""


def _assignment(word):
    name, sep, _value = word.partition("=")
    return bool(sep) and bool(name) and name.replace("_", "a").isalnum() and not name[0].isdigit()


SHELLS = {"sh", "bash", "dash", "ash", "ksh", "zsh"}
TAKES_ARG = {
    "sudo": {"-u", "-g", "-p", "-h", "-C", "-D", "-T", "-U", "-r", "-t"},
    "xargs": {"-n", "-I", "-L", "-P", "-s", "-a", "-E", "-d", "-J", "-R", "-e"},
    "nice": {"-n"},
    "stdbuf": {"-i", "-o", "-e"},
    "ionice": {"-c", "-n", "-p"},
    "time": {"-f", "-o"},
    "nohup": set(),
}


def _after_options(words, index, takes_arg):
    """Index of the command after flags. None when an option argument is missing."""
    while index < len(words):
        word = words[index]
        if word == "--":
            return index + 1
        if word.startswith("--"):
            index += 1
            continue
        if word.startswith("-") and word != "-":
            flags = word[1:]
            for offset, flag in enumerate(flags):
                if f"-{flag}" in takes_arg:
                    if flags[offset + 1:]:
                        return index + 1
                    return index + 2 if index + 1 < len(words) else None
            index += 1
            continue
        return index
    return index


def _simple_words(text, start):
    """Words of one simple command. Redirections are not command words."""
    words = []
    i = start
    n = len(text)
    while i < n:
        while i < n and text[i].isspace():
            i += 1
        if i >= n or text[i] in "|;<&\n":
            break
        if text[i] == ">":
            while i < n and text[i] in ">|":
                i += 1
            while i < n and text[i].isspace():
                i += 1
            _skipped, i = _word(text, i)
            continue
        word, nxt = _word(text, i)
        if word.isdigit() and nxt < n and text[nxt] in "<>":
            i = nxt
            while i < n and text[i] in "<>|":
                i += 1
            while i < n and text[i].isspace():
                i += 1
            _skipped, i = _word(text, i)
            continue
        if word:
            words.append(word)
        i = nxt
    return words


def _after_wrappers(words):
    """Index of the program after assignments, command, env, and busybox."""
    index = 0
    while index < len(words) and _assignment(words[index]):
        index += 1
    while index < len(words):
        base = _basename(words[index])
        if base == "command":
            index += 1
            while index < len(words) and words[index].startswith("-"):
                index += 1
            continue
        if base == "env":
            index += 1
            while index < len(words):
                word = words[index]
                if _assignment(word) or word in {"-i", "-0", "-v"}:
                    index += 1
                    continue
                if word in {"-u", "-C", "-S"}:
                    index += 2
                    continue
                if word.startswith("-"):
                    return None
                break
            continue
        if base == "busybox":
            index += 1
            continue
        if base in TAKES_ARG:
            nxt = _after_options(words, index + 1, TAKES_ARG[base])
            if nxt is None:
                return None
            index = nxt
            continue
        return index
    return None


def _c_script(words):
    """The inline script when this simple command is ``shell -c script``."""
    index = _after_wrappers(words)
    if index is None or index >= len(words) or _basename(words[index]) not in SHELLS:
        return None
    index += 1
    while index < len(words):
        word = words[index]
        if word == "--" or word.startswith("--"):
            return None
        if word.startswith("-") and word != "-":
            mark = word.rfind("c")
            if mark > 0 and (mark == 1 or word[1:mark].isalpha()):
                rest = word[mark + 1:]
                if rest:
                    return rest
                return words[index + 1] if index + 1 < len(words) else None
            if word[1:].isalpha():
                index += 1
                continue
        return None
    return None


def _simple_commands(command):
    """Word lists split on unquoted operators. Quoted text stays one word."""
    i = 0
    n = len(command)
    quote = None
    start = 0
    while i < n:
        ch = command[i]
        if quote:
            if ch == quote:
                quote = None
            elif ch == "\\" and quote == '"' and i + 1 < n:
                i += 1
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch == "\\":
            i += 2
            continue
        if ch in "|;<&\n":
            yield _simple_words(command, start)
            if ch == "|" and i + 1 < n and command[i + 1] in "|&":
                i += 2
            elif ch == "&" and i + 1 < n and command[i + 1] == "&":
                i += 2
            else:
                i += 1
            start = i
            continue
        i += 1
    yield _simple_words(command, start)



def _dropped_empty_script(words):
    """True when ``shell -c`` was named and the script word was empty."""
    index = _after_wrappers(words)
    if index is None or index >= len(words):
        return False
    if _basename(words[index]) not in SHELLS:
        return False
    for word in words[index + 1:]:
        if word == "-c" or (word.startswith("-") and not word.startswith("--") and "c" in word[1:]):
            return _c_script(words) is None
    return False


def _norm_arg(word):
    """Collapse ``./``, repeated slashes, and ``..`` without touching the filesystem."""
    if word.startswith("-") or "\\" in word or ":" in word:
        return word
    absolute = word.startswith("/")
    parts = []
    for part in word.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts and parts[-1] != "..":
                parts.pop()
            elif not absolute:
                parts.append("..")
            continue
        parts.append(part)
    if not parts:
        return "/" if absolute else "."
    joined = "/".join(parts)
    return "/" + joined if absolute else joined


def _program_words(words):
    """The program and its arguments after assignments and known wrappers."""
    index = _after_wrappers(words)
    if index is None or index >= len(words):
        chosen = tuple(words)
    else:
        chosen = tuple(words[index:])
    if not chosen:
        return chosen
    program = _basename(chosen[0])
    return (program,) + tuple(_norm_arg(word) for word in chosen[1:])


_EVAL_FLAGS = {
    "python": ("-c",),
    "python2": ("-c",),
    "python3": ("-c",),
    "node": ("-e", "--eval"),
    "nodejs": ("-e", "--eval"),
    "perl": ("-e",),
    "ruby": ("-e",),
    "php": ("-r",),
}


def _eval_flag(word, flag):
    if word == flag or word.startswith(flag + "="):
        return True
    if flag.startswith("--"):
        return False
    return word.startswith(flag) and not word.startswith("--")


def _inline_python(words):
    """True when the program is an inline eval. The script is not executed."""
    if not words:
        return False
    flags = _EVAL_FLAGS.get(_basename(words[0]))
    if flags is None:
        return False
    return any(_eval_flag(word, flag) for word in words[1:] for flag in flags)


_INTERPRETERS = {"python", "python2", "python3", "node", "nodejs", "perl", "ruby", "php"}
_SCRIPT_SUFFIX = (".py", ".js", ".sh", ".pl", ".rb", ".php")


def _script_word(leaf):
    """The script path a python, node, or shell leaf names. Nothing is executed."""
    if not leaf:
        return None
    program = _basename(leaf[0])
    if program in SHELLS:
        for word in leaf[1:]:
            if word.startswith("-"):
                continue
            return word
        return None
    if program not in _INTERPRETERS:
        return None
    for word in leaf[1:]:
        if word.startswith("-"):
            continue
        if word.lower().endswith(_SCRIPT_SUFFIX):
            return word
        return None
    return None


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


_SHELL_NOOP = {":", "true", "false", "exit", "exit 0"}
_SHELL_CONST = re.compile(r"(?:exit|return)(?:\s+[0-9]+)?$")


def _shell_line_noop(line):
    return line in _SHELL_NOOP or _SHELL_CONST.fullmatch(line) is not None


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
    return not lines or all(_shell_line_noop(line) for line in lines)


def _unbraced_noop(text):
    """True when every statement is empty, a JS constant, or a constant return."""
    constants = {"true", "false", "null", "undefined", "void 0"}
    for piece in text.split(";"):
        compact = " ".join(piece.split())
        if compact and compact not in constants and not _constant_piece(piece):
            return False
    return True


def _js_noop(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return False
    text = _without_line_comments(_strip_block_comments(text))
    if "{" in text:
        return _brace_statements_noop(text)
    return _unbraced_noop(text)


def _script_noop(relative, raw):
    return cached_noop(relative, raw, lambda: _script_noop_uncached(relative, raw))


def _script_noop_uncached(relative, raw):
    lowered = relative.lower()
    if lowered.endswith(".py"):
        return _python_noop(raw)
    if lowered.endswith(".sh"):
        return _shell_noop(raw)
    if lowered.endswith(".js"):
        return _js_noop(raw)
    return False


def _note_script(base, task_id, leaf, findings):
    word = _script_word(leaf)
    if word is None:
        return
    kind, raw = read_regular(base, word)
    if kind == "file":
        if _script_noop(word, raw):
            findings.append({"finding": "command_script_noop", "detail": task_id})
        return
    if kind == "blank":
        finding = "command_script_blank"
    elif kind == "status":
        finding = "command_script_status"
    elif kind == "absent":
        finding = "command_script_absent"
    else:
        finding = "command_script_not_file"
    findings.append({"finding": finding, "detail": task_id})


def _go_target(leaf):
    """The package path ``go build`` names. Nothing is executed."""
    if not leaf or _basename(leaf[0]) != "go" or len(leaf) < 2 or leaf[1] != "build":
        return None
    for word in leaf[2:]:
        if word.startswith("-"):
            continue
        return word
    return None


def _note_go_target(base, task_id, leaf, findings):
    word = _go_target(leaf)
    if word is None:
        return
    parts = word.split("/")
    if word.startswith(("/", "\\")) or "\\" in word or any(part in ("", ".", "..") for part in parts):
        findings.append({"finding": "command_target_not_file", "detail": task_id})
        return
    current = Path(base)
    for part in parts:
        current = current / part
        try:
            info = current.lstat()
        except OSError:
            findings.append({"finding": "command_target_absent", "detail": task_id})
            return
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            findings.append({"finding": "command_target_not_file", "detail": task_id})
            return
    saw_source = False
    saw_noop = False
    try:
        names = sorted(os.listdir(current))
    except OSError:
        findings.append({"finding": "command_target_not_file", "detail": task_id})
        return
    for name in names:
        if not name.endswith(".go"):
            continue
        kind, raw = read_regular(base, word + "/" + name)
        if kind == "blank":
            findings.append({"finding": "command_target_blank", "detail": task_id})
            return
        if kind == "status":
            findings.append({"finding": "command_target_status", "detail": task_id})
            return
        if kind == "file" and not _go_noop(raw):
            saw_source = True
        elif kind == "file":
            saw_noop = True
    if saw_source:
        return
    findings.append({
        "finding": "command_target_noop" if saw_noop else "command_target_absent",
        "detail": task_id,
    })


def _skip_quoted(text, start):
    """Return the index after a quoted span. An unterminated quote consumes the rest."""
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


def _drop_go_preamble(text):
    """Remove package and import clauses in one scan. The file is not compiled."""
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


def _token_boundary(text, start, size):
    before = start == 0 or not (text[start - 1].isalnum() or text[start - 1] == "_")
    end = start + size
    after = end >= len(text) or not (text[end].isalnum() or text[end] == "_")
    return before and after


def _go_noop(raw):
    """True when every Go function body is empty or only returns a constant.

    The file is not compiled.
    """
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return False
    text = _without_line_comments(_strip_block_comments(text))
    text = _drop_go_preamble(text)
    if "{" not in text:
        return _unbraced_noop(text)
    return _brace_statements_noop(text)


def _record_named_file(base, task_id, relative, findings):
    """Read one manifest the command names. The file is not executed."""
    parts = relative.split("/")
    if relative.startswith(("/", "\\")) or "\\" in relative or any(part in ("", ".", "..") for part in parts):
        findings.append({"finding": "command_target_not_file", "detail": task_id})
        return
    kind, _digest = observe_file(base, relative)
    if kind == "file":
        return
    if kind == "blank":
        finding = "command_target_blank"
    elif kind == "status":
        finding = "command_target_status"
    elif kind == "absent":
        finding = "command_target_absent"
    else:
        finding = "command_target_not_file"
    findings.append({"finding": finding, "detail": task_id})


def _note_make(base, task_id, leaf, findings):
    if not leaf or _basename(leaf[0]) != "make":
        return
    directory = None
    makefile = None
    index = 1
    args = leaf
    while index < len(args):
        word = args[index]
        if word in ("-C", "-f", "--file", "--makefile") and index + 1 < len(args):
            if word == "-C":
                directory = args[index + 1]
            else:
                makefile = args[index + 1]
            index += 2
            continue
        if word.startswith("--file=") or word.startswith("--makefile="):
            makefile = word.split("=", 1)[1]
        index += 1
    name = makefile or "Makefile"
    relative = name if not directory else directory.rstrip("/") + "/" + name
    kind, raw = read_regular(base, relative)
    if kind != "file":
        _record_named_file(base, task_id, relative, findings)
        return
    recipes = _make_recipes(raw)
    if len(recipes) > MAX_RECIPES:
        raise InputError("makefile recipes exceed limit")
    if not recipes or all(_recipe_noop(item) for item in recipes):
        findings.append({"finding": "command_target_noop", "detail": task_id})
        return
    seen = set()
    scanned = 0
    for recipe in recipes:
        scanned += len(recipe)
        if scanned > MAX_BYTES:
            raise InputError("makefile recipes exceed limit")
        if _recipe_noop(recipe):
            continue
        for recipe_leaf in _leaf_commands(recipe):
            if recipe_leaf in seen:
                continue
            seen.add(recipe_leaf)
            if len(seen) > MAX_RECIPES:
                raise InputError("makefile recipes exceed limit")
            _note_script(base, task_id, recipe_leaf, findings)
            _note_go_target(base, task_id, recipe_leaf, findings)
            _note_cargo(base, task_id, recipe_leaf, findings)
            _note_build_manifest(base, task_id, recipe_leaf, findings)


def _make_recipes(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return []
    recipes = []
    for line in text.splitlines():
        if not line.startswith("\t"):
            continue
        recipe = line.strip()
        if recipe.startswith("@"):
            recipe = recipe[1:].strip()
        if recipe and not recipe.startswith("#"):
            recipes.append(recipe)
    return recipes


def _module_non_business(leaf):
    """True when ``python -m`` names a hash, install, lint, or unit-test module."""
    if not leaf or _basename(leaf[0]).lower() not in {"python", "python2", "python3"}:
        return False
    index = 1
    while index < len(leaf):
        word = leaf[index]
        module = None
        if word == "-m" and index + 1 < len(leaf):
            module = leaf[index + 1]
            index += 2
        elif word.startswith("-m") and not word.startswith("--") and len(word) > 2:
            module = word[2:]
            index += 1
        else:
            index += 1
            continue
        name = module.split(".", 1)[0].lower()
        if name in NON_BUSINESS_NAMES:
            return True
    return False


def _leaf_non_business(leaves):
    """True when a peeled program is a hash, install, lint, or unit-test name."""
    for leaf in leaves:
        if leaf and _basename(leaf[0]).lower() in NON_BUSINESS_NAMES:
            return True
        if _module_non_business(leaf):
            return True
        if (
            len(leaf) >= 2
            and _basename(leaf[0]).lower() in {"go", "cargo", "mvn", "gradle", "dotnet", "bun"}
            and leaf[1] == "test"
        ):
            return True
        if (
            len(leaf) >= 2
            and _basename(leaf[0]).lower() == "make"
            and leaf[1] in {"test", "check", "lint"}
        ):
            return True
        if (
            len(leaf) >= 2
            and _basename(leaf[0]).lower() in {"black", "isort"}
            and leaf[1] == "--check"
        ):
            return True
    return False


def _recipe_noop(recipe):
    if NON_BUSINESS.search(recipe) or _leaf_non_business(_leaf_commands(recipe)):
        return True
    leaves = _leaf_commands(recipe)
    if not leaves:
        return True
    return all(leaf in {(":",), ("true",), ("false",)} for leaf in leaves)


def _note_cargo(base, task_id, leaf, findings):
    if not leaf or _basename(leaf[0]) != "cargo" or len(leaf) < 2 or leaf[1] != "build":
        return
    manifest = None
    index = 2
    while index < len(leaf):
        word = leaf[index]
        if word == "--manifest-path" and index + 1 < len(leaf):
            manifest = leaf[index + 1]
            index += 2
            continue
        if word.startswith("--manifest-path="):
            manifest = word.split("=", 1)[1]
        index += 1
    relative = manifest or "Cargo.toml"
    kind, _raw = read_regular(base, relative)
    if kind != "file":
        _record_named_file(base, task_id, relative, findings)
        return
    parent = relative.rsplit("/", 1)[0] if "/" in relative else ""
    source_dir = parent + "/src" if parent else "src"
    _require_sources(base, task_id, source_dir, (".rs",), findings)


_BUILD_MANIFESTS = {
    ("mvn", "package"): ("pom.xml",),
    ("mvn", "compile"): ("pom.xml",),
    ("gradle", "build"): ("build.gradle", "build.gradle.kts"),
    ("gradle", "assemble"): ("build.gradle", "build.gradle.kts"),
    ("bun", "build"): ("package.json",),
}


def _note_one_of(base, task_id, names, findings):
    kinds = []
    for name in names:
        kind, _digest = observe_file(base, name)
        kinds.append(kind)
    if "file" in kinds:
        return
    if "status" in kinds:
        finding = "command_target_status"
    elif "blank" in kinds:
        finding = "command_target_blank"
    elif any(kind != "absent" for kind in kinds):
        finding = "command_target_not_file"
    else:
        finding = "command_target_absent"
    findings.append({"finding": finding, "detail": task_id})


_SKIP_DIRS = {"node_modules", "target", "build", ".git", "dist"}


def _source_files(base, directory, suffixes):
    """Regular source files under directory. Symlinks are not followed."""
    if directory in ("", "."):
        start = Path(base)
    else:
        parts = directory.split("/")
        if any(part in ("", ".", "..") for part in parts):
            return []
        start = Path(base)
        for part in parts:
            start = start / part
            try:
                info = start.lstat()
            except OSError:
                return []
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                return []
    if not start.exists():
        return []
    found = []
    for dirpath, dirnames, filenames in os.walk(start, followlinks=False):
        kept = []
        for name in dirnames:
            if name in _SKIP_DIRS:
                continue
            child = Path(dirpath) / name
            try:
                info = child.lstat()
            except OSError:
                continue
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                continue
            kept.append(name)
        dirnames[:] = kept
        for name in sorted(filenames):
            if not name.endswith(suffixes):
                continue
            full = Path(dirpath) / name
            try:
                if stat.S_ISLNK(full.lstat().st_mode):
                    continue
            except OSError:
                continue
            found.append(full.relative_to(base).as_posix())
            if len(found) >= 64:
                return found
    return found


_CONSTANT_RETURN = re.compile(r"return(?:\s+(?:\d+|true|false|null|\"\"|''))?;?$")


def _constant_piece(piece):
    compact = " ".join(piece.split())
    return not compact or _CONSTANT_RETURN.fullmatch(compact) is not None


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
    """True when every brace body is empty or a constant return.

    Quoted braces do not change depth. Outer statements stay visible, so a
    nested constant return does not hide them. A control header that calls
    out is not a no-op.
    """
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


def _brace_noop(raw):
    """True when every function body is empty or only returns a constant.

    The file is not compiled.
    """
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return False
    text = _without_line_comments(_strip_block_comments(text))
    if "{" not in text:
        return _unbraced_noop(text)
    return _brace_statements_noop(text)


def _require_sources(base, task_id, directory, suffixes, findings):
    paths = _source_files(base, directory, suffixes)
    saw_noop = False
    for relative in paths:
        kind, raw = read_regular(base, relative)
        if kind == "file" and not _brace_noop(raw):
            return
        if kind == "file":
            saw_noop = True
    findings.append({
        "finding": "command_target_noop" if saw_noop else "command_target_absent",
        "detail": task_id,
    })


def _parent_dir(relative):
    if "/" not in relative:
        return "."
    return relative.rsplit("/", 1)[0]


def _note_build_manifest(base, task_id, leaf, findings):
    """Read the manifest a build tool names. The file is not executed."""
    if not leaf:
        return
    program = _basename(leaf[0])
    words = [word for word in leaf[1:] if not word.startswith("-")]
    sub = words[0] if words else ""
    names = _BUILD_MANIFESTS.get((program, sub))
    if names is not None:
        chosen = None
        kinds = []
        for name in names:
            kind, _raw = read_regular(base, name)
            kinds.append(kind)
            if kind == "file" and chosen is None:
                chosen = name
        if chosen is None:
            _note_one_of(base, task_id, names, findings)
            return
        parent = _parent_dir(chosen)
        source_dir = "src" if parent == "." else parent + "/src"
        suffixes = (".java", ".kt") if program == "gradle" else (".java",)
        if program == "bun":
            source_dir = parent
            suffixes = (".js", ".ts")
        _require_sources(base, task_id, source_dir, suffixes, findings)
        return
    if program == "dotnet" and sub == "build":
        named = [word for word in words[1:] if word.endswith(".csproj")]
        if named:
            kind, _raw = read_regular(base, named[0])
            if kind != "file":
                _record_named_file(base, task_id, named[0], findings)
                return
            _require_sources(base, task_id, _parent_dir(named[0]), (".cs",), findings)
            return
        try:
            found = sorted(name for name in os.listdir(base) if name.endswith(".csproj"))
        except OSError:
            findings.append({"finding": "command_target_not_file", "detail": task_id})
            return
        if not found:
            findings.append({"finding": "command_target_absent", "detail": task_id})
            return
        chosen = None
        for name in found:
            kind, _raw = read_regular(base, name)
            if kind == "file":
                chosen = name
                break
        if chosen is None:
            _note_one_of(base, task_id, found, findings)
            return
        _require_sources(base, task_id, _parent_dir(chosen), (".cs",), findings)
        return
    if program != "cmake":
        return
    if "--build" in leaf:
        index = leaf.index("--build")
        if index + 1 >= len(leaf) or leaf[index + 1].startswith("-"):
            findings.append({"finding": "command_target_absent", "detail": task_id})
            return
        directory = leaf[index + 1].strip("/")
        relative = "CMakeCache.txt" if directory in ("", ".") else directory + "/CMakeCache.txt"
        _record_named_file(base, task_id, relative, findings)
        return
    source = None
    index = 1
    while index < len(leaf):
        word = leaf[index]
        if word == "-S" and index + 1 < len(leaf):
            source = leaf[index + 1]
            index += 2
            continue
        index += 1
    if not source or source in (".", "./"):
        relative = "CMakeLists.txt"
        source_dir = "."
    else:
        source_dir = source.strip("/")
        relative = source_dir + "/CMakeLists.txt"
    kind, _raw = read_regular(base, relative)
    if kind != "file":
        _record_named_file(base, task_id, relative, findings)
        return
    _require_sources(base, task_id, source_dir, (".c", ".cc", ".cpp"), findings)


def _leaf_commands(command):
    """Simple commands after shell ``-c`` scripts and wrappers are peeled off."""
    leaves = []
    seen = set()

    def walk(text):
        if text in seen:
            return
        seen.add(text)
        for words in _simple_commands(text):
            script = _c_script(words)
            if isinstance(script, str):
                walk(script)
            elif _dropped_empty_script(words):
                continue
            elif words:
                program = _program_words(words)
                if program:
                    leaves.append(program)

    walk(command)
    return tuple(leaves)


def _command_texts(command):
    """The command and any shell ``-c`` script it names. Nothing is executed."""
    pending = [command]
    seen = set()
    while pending:
        text = pending.pop()
        if text in seen:
            continue
        seen.add(text)
        yield text
        for words in _simple_commands(text):
            script = _c_script(words)
            if isinstance(script, str) and script not in seen:
                pending.append(script)


def _decoded_text(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return None
    if not text.strip() or not re.search(r"[A-Za-z]", text):
        return None
    if any(not (ch.isprintable() or ch in "\n\t") for ch in text):
        return None
    return text


def _decode_command(command):
    """A base64 or hex blob of a command line. The text is not executed."""
    compact = "".join(command.split())
    texts = []
    if re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", compact) and len(compact) >= 16:
        pad = (-len(compact)) % 4
        if pad != 3:
            try:
                text = _decoded_text(base64.b64decode(compact + ("=" * pad), validate=True))
            except (ValueError, TypeError):
                text = None
            if text is not None:
                texts.append(text)
    if re.fullmatch(r"[0-9a-fA-F]+", compact) and len(compact) >= 16 and len(compact) % 2 == 0:
        try:
            text = _decoded_text(bytes.fromhex(compact))
        except ValueError:
            text = None
        if text is not None:
            texts.append(text)
    for text in texts:
        if re.search(r"[\s;|&]", text):
            return text
    return texts[-1] if texts else None


def _cite(root, value, where, role, findings, observed, digests):
    if not isinstance(value, str) or SOURCE.fullmatch(value) is None:
        findings.append({"finding": "dimension_not_file", "detail": f"{where} {role}"})
        return None
    match = SOURCE.fullmatch(value)
    kind, digest = observe_file(root, match.group(1))
    recorded = match.group(2)
    if kind == "blank":
        finding = "dimension_blank" if digest == recorded else "dimension_sha_mismatch"
        findings.append({"finding": finding, "detail": f"{where} {role}"})
        return None
    if kind == "status":
        finding = "dimension_status" if digest == recorded else "dimension_sha_mismatch"
        findings.append({"finding": finding, "detail": f"{where} {role}"})
        return None
    if kind == "file" and digest == recorded:
        again, raw = read_regular(root, match.group(1))
        if again == "file" and file_is_noop(match.group(1), raw):
            findings.append({"finding": "dimension_noop", "detail": f"{where} {role}"})
            return None
        observed.append({"task_id": where, "role": role, "sha256": digest})
        digests.append(digest)
        return digest
    if kind == "file":
        findings.append({"finding": "dimension_sha_mismatch", "detail": f"{where} {role}"})
    elif kind == "absent":
        findings.append({"finding": "dimension_absent", "detail": f"{where} {role}"})
    else:
        findings.append({"finding": "dimension_not_file", "detail": f"{where} {role}"})
    return None


def file_is_noop(relative, raw):
    """True when a named source file has no statement. Other files are not judged."""
    return cached_noop(relative, raw, lambda: _file_is_noop(relative, raw))


def _file_is_noop(relative, raw):
    """True when a named source file has no statement. Other files are not judged."""
    if not isinstance(relative, str) or not isinstance(raw, (bytes, bytearray)):
        return False
    lowered = relative.lower()
    if lowered.endswith((".py", ".js", ".sh")):
        return _script_noop(relative, raw)
    if lowered.endswith(".go"):
        return _go_noop(raw)
    if lowered.endswith((".java", ".kt", ".kts", ".cs", ".c", ".cc", ".cpp", ".rs", ".ts")):
        return _brace_noop(raw)
    return False


def _quote_arg(part):
    """Keep one argv element as one shell word. The text is not executed."""
    if part and all(ch.isalnum() or ch in "._/=:@%+,-" for ch in part):
        return part
    return "'" + part.replace("'", "'\\''") + "'"


def note_command_files(base, step_id, command, findings):
    """Read files a map step names. The command is not executed."""
    if isinstance(command, list):
        if not all(isinstance(part, str) for part in command):
            return
        text = " ".join(_quote_arg(part) for part in command)
    elif isinstance(command, str):
        text = command
    else:
        return
    for leaf in _leaf_commands(text):
        _note_script(base, step_id, leaf, findings)
        _note_go_target(base, step_id, leaf, findings)
        _note_make(base, step_id, leaf, findings)
        _note_cargo(base, step_id, leaf, findings)
        _note_build_manifest(base, step_id, leaf, findings)


def assess_business_dimensions(record_raw, root=None):
    """Return (exit_code, canonical_json_bytes). 0 / 1 / 5."""
    try:
        document = load_json(record_raw, "business dimensions")
        if not isinstance(document, dict) or set(document) != {"schema_version", "events"}:
            raise InputError("business dimension fields mismatch")
        if document["schema_version"] != "business-dimensions/v1":
            raise InputError("unsupported business dimension schema_version")
        events = document["events"]
        if not isinstance(events, list) or not 1 <= len(events) <= 16:
            raise InputError("events must be a list of 1..16")
        base = Path.cwd() if root is None else Path(root)
        _require_root(base)
        findings = []
        observed = []
        seen_tasks = set()
        seen_artifacts = {}
        seen_reruns = {}
        seen_commands = {}
        seen_dimensions = {}
        for event in events:
            if not isinstance(event, dict) or set(event) != EVENT_KEYS:
                raise InputError("event fields mismatch")
            task_id = event["task_id"]
            if not isinstance(task_id, str) or TASK_ID.fullmatch(task_id) is None:
                raise InputError("invalid task_id")
            if task_id in seen_tasks:
                findings.append({"finding": "duplicate_task", "detail": task_id})
            seen_tasks.add(task_id)
            command = event["command"]
            if not isinstance(command, str) or not command.strip():
                raise InputError("invalid command")
            decoded = _decode_command(command)
            examined = decoded if decoded is not None else command
            leaves = _leaf_commands(examined)
            if (
                any(NON_BUSINESS.search(text) for text in _command_texts(examined))
                or _leaf_non_business(leaves)
                or not leaves
                or any(leaf == (":",) or _inline_python(leaf) for leaf in leaves)
            ):
                findings.append({"finding": "not_a_business_command", "detail": task_id})
            for leaf in leaves:
                _note_script(base, task_id, leaf, findings)
                _note_go_target(base, task_id, leaf, findings)
                _note_make(base, task_id, leaf, findings)
                _note_cargo(base, task_id, leaf, findings)
                _note_build_manifest(base, task_id, leaf, findings)
            command_key = leaves
            previous_command = seen_commands.get(command_key)
            if previous_command is not None and previous_command != task_id:
                findings.append({"finding": "same_command", "detail": task_id})
            seen_commands[command_key] = task_id
            dimensions = event["dimensions"]
            if not isinstance(dimensions, dict) or set(dimensions) != set(DIMS):
                raise InputError("dimensions must be the six named files")
            digests = []
            for role in DIMS:
                _cite(base, dimensions[role], task_id, role, findings, observed, digests)
            if len(digests) == 6 and len(set(digests)) != 6:
                findings.append({"finding": "dimension_reused", "detail": task_id})
            if len(digests) == 6:
                pack = tuple(digests)
                previous_pack = seen_dimensions.get(pack)
                if previous_pack is not None and previous_pack != task_id:
                    findings.append({"finding": "same_dimensions", "detail": task_id})
                seen_dimensions[pack] = task_id
            artifact = _cite(base, event["artifact"], task_id, "artifact", findings, observed, [])
            rerun = _cite(base, event["rerun"], task_id, "rerun", findings, observed, [])
            if artifact is not None:
                previous = seen_artifacts.get(artifact)
                if previous is not None and previous != task_id:
                    findings.append({"finding": "same_artifact", "detail": task_id})
                seen_artifacts[artifact] = task_id
            if rerun is not None:
                previous = seen_reruns.get(rerun)
                if previous is not None and previous != task_id:
                    findings.append({"finding": "same_rerun", "detail": task_id})
                seen_reruns[rerun] = task_id
        findings.sort(key=lambda item: (item["finding"], item["detail"]))
        code = 0 if not findings else 1
        body = {
            "schema_version": "business-dimensions-check/v1",
            "findings": findings,
            "observed": observed,
            "result": "NO_REGRESSION" if code == 0 else "REGRESSION",
            "event_count": len(events),
            "s2_05": "NOT_TESTED",
            "business_pass": "NOT_TESTED",
            "counted": False,
            "command_executed": False,
            "scope": SCOPE,
        }
        return code, canonical(body)
    except InputError as error:
        return _input_error(str(error))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", required=True)
    parser.add_argument("--root", default=".")
    args = parser.parse_args(argv)
    try:
        raw = _SKILL.read_record(args.record)
        code, body = assess_business_dimensions(raw, root=args.root)
    except (InputError, _SKILL.InputError) as error:
        code, body = _input_error(str(error))
    sys.stdout.buffer.write(body)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
