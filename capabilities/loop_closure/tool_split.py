#!/usr/bin/env python3
"""S1-04 / T0-C: skill text and the external CLI are separate checks.

The CLI is observed by looking it up on PATH. The lookup does not run the
file. A caller's claim that the tool is installed is not that observation.
Finding the file does not make the capability executable. A script whose
only statements are no-ops is not a mounted tool. Exit 0 is not a stage.

Exit codes: 0 no finding; 1 a finding; 5 the record cannot be read.
"""
import argparse
import ast
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import sys

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}")
MAX_CLI = 1024 * 1024
KEYS = frozenset({
    "schema_version", "capability", "skill_claims_installed", "cli_name",
    "claimed_executable",
})
SHELL_NOOP = frozenset({":", "true", "false", "exit", "exit 0", "return 1"})
SCOPE = (
    "PATH lookup only; the file is read and not executed; whitespace is empty; "
    "a no-op script is not a mounted tool; "
    "a skill sentence that claims "
    "the tool is installed is not that lookup; exit 0 is not a stage change "
    "and does not make the capability executable"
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
    spec = importlib.util.spec_from_file_location("loop_closure_map_for_tool", path)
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


def text(value):
    return isinstance(value, str) and bool(value.strip())


def content_bytes(path):
    """Return the file bytes, or None when it is not a regular file. Not executed."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None
        chunks = []
        total = 0
        while total <= MAX_CLI:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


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


def python_noop(raw):
    try:
        tree = ast.parse(raw.decode("utf-8"))
    except (SyntaxError, UnicodeError, ValueError):
        return True
    return all(_py_stmt_noop(stmt) for stmt in tree.body)


def shell_noop(raw):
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


def script_noop(name, raw):
    """True when a PATH file is only a no-op script. A binary is not judged."""
    if not raw or b"\0" in raw[:4096]:
        return False
    if name.endswith(".py") and python_noop(raw):
        return True
    if name.endswith(".sh") and shell_noop(raw):
        return True
    try:
        body = raw.decode("utf-8")
    except UnicodeError:
        return False
    lines = body.splitlines()
    first = lines[0] if lines else ""
    if first.startswith("#!"):
        if "python" in first:
            return python_noop(raw)
        if "sh" in first or "bash" in first:
            return shell_noop(raw)
        return False
    return shell_noop(raw)


def on_path(name):
    """Return found, empty, noop, or missing for one PATH segment.

    A symlink is followed only to see the target. The first executable regular
    file is the one a command lookup would run. An empty executable, or one
    whose bytes are only whitespace, is not a mounted tool. The file is not
    executed.
    """
    if not isinstance(name, str) or NAME.fullmatch(name) is None:
        raise InputError("cli_name must be one PATH segment")
    path = os.environ.get("PATH")
    if path is None:
        return "missing"
    for directory in path.split(os.pathsep):
        if not directory:
            directory = "."
        candidate = os.path.join(directory, name)
        try:
            info = os.stat(candidate, follow_symlinks=True)
        except OSError:
            continue
        if not (stat.S_ISREG(info.st_mode) and info.st_mode & 0o111):
            continue
        if info.st_size == 0:
            return "empty"
        raw = content_bytes(candidate)
        if raw is None:
            return "missing"
        if not raw.strip():
            return "empty"
        if script_noop(name, raw):
            return "noop"
        return "found"
    return "missing"


def assess_tool_split(record_raw):
    """Return (exit_code, canonical_json_bytes). 0 / 1 / 5."""
    try:
        document = load_json(record_raw, "tool split")
        if not isinstance(document, dict) or set(document) != KEYS:
            raise InputError("tool split fields mismatch")
        if document["schema_version"] != "tool-split/v2":
            raise InputError("unsupported tool split schema_version")
        if type(document["skill_claims_installed"]) is not bool or type(document["claimed_executable"]) is not bool:
            raise InputError("skill_claims_installed and claimed_executable must be boolean")
        if not text(document["capability"]):
            raise InputError("capability must be a non-empty string")
        presence = on_path(document["cli_name"])
        findings = []
        if presence == "missing":
            findings.append({"finding": "cli_missing", "detail": document["cli_name"]})
        elif presence == "empty":
            findings.append({"finding": "cli_empty", "detail": document["cli_name"]})
        elif presence == "noop":
            findings.append({"finding": "cli_noop", "detail": document["cli_name"]})
        if document["skill_claims_installed"]:
            findings.append({
                "finding": "skill_claim_is_not_path",
                "detail": document["capability"],
            })
        if document["claimed_executable"]:
            findings.append({
                "finding": "skill_text_is_not_executable",
                "detail": document["capability"],
            })
        findings.sort(key=lambda item: (item["finding"], item["detail"]))
        body = {
            "schema_version": "tool-split-check/v2",
            "findings": findings,
            "result": "NO_REGRESSION" if not findings else "REGRESSION",
            "observed_on_path": presence == "found",
            "side_effect_probe": "NOT_TESTED",
            "capability_executable": "NOT_TESTED" if presence == "found" and not findings else False,
            "scope": SCOPE,
        }
        return (0 if not findings else 1), canonical(body)
    except InputError as error:
        return 5, canonical({
            "result": "INPUT_ERROR",
            "reason": str(error),
            "capability_executable": "NOT_TESTED",
            "side_effect_probe": "NOT_TESTED",
        })


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capability", required=True)
    parser.add_argument("--cli-name", required=True)
    parser.add_argument("--skill-claims-installed", action="store_true")
    parser.add_argument("--claimed-executable", action="store_true")
    args = parser.parse_args(argv)
    raw = json.dumps({
        "schema_version": "tool-split/v2",
        "capability": args.capability,
        "skill_claims_installed": args.skill_claims_installed,
        "cli_name": args.cli_name,
        "claimed_executable": args.claimed_executable,
    }).encode()
    code, body = assess_tool_split(raw)
    sys.stdout.buffer.write(body)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
