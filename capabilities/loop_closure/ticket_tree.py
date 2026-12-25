#!/usr/bin/env python3
"""S2-04: a closed correction's test registration must exist in a real tree.

The registration is ``relative/path.py::function_name``. This tool opens that
path under the given root and looks for a function definition in the AST.
A ``def`` written inside a string, a comment, or another function does not
count. A body that is only ``pass``, ``...``, a docstring, ``return``, ``return None``,
or an assert of constants is not a test. ``return 1`` and ``assert result == 1``
still count.
The file is not executed. ``executed_red_green`` and ``s2_04`` stay NOT_TESTED.

A soft fix marked closed is exit 1 even when the function is in the tree.
The recorded status and fix kind are not rewritten. A closed ticket whose
registration file is missing, a symlink, or not a regular file is exit 5.
Exit codes: 0 found, or the ticket is not closed; 1 a closed ticket's
function is not in that file, or a soft fix is marked closed; 5 the ticket
or the path cannot be read.
"""
import argparse
import ast
import json
import os
from pathlib import Path
import stat
import sys

MAX_FILE = 1024 * 1024
STATUSES = {"open", "fixed-soft", "closed"}


class InputError(ValueError):
    """The ticket or the tree path cannot be read. Exit 5."""


MAX_JSON_DEPTH = 64


def _json_depth_exceeds(value, limit=MAX_JSON_DEPTH):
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


def _loads(raw):
    def unique(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise InputError("duplicate JSON key")
            out[key] = value
        return out

    try:
        value = json.loads(raw, object_pairs_hook=unique)
    except InputError:
        raise
    except (ValueError, RecursionError, TypeError) as error:
        raise InputError(f"invalid JSON: {type(error).__name__}") from None
    if _json_depth_exceeds(value):
        raise InputError("JSON nested too deeply")
    return value


def _identifier(name):
    return name.isidentifier() and name.isascii()


def _system_directory_link(parent_fd, name):
    info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    parent = os.fstat(parent_fd)
    return (
        stat.S_ISLNK(info.st_mode)
        and info.st_uid == 0
        and parent.st_uid == 0
        and parent.st_mode & 0o022 == 0
    )


def _open_walk(path, directory):
    text = os.fspath(path)
    if not text or "\x00" in text:
        raise InputError("path is not readable")
    pending = [part for part in text.split(os.sep) if part not in ("", ".")]
    if not pending or pending[-1] == "..":
        raise InputError(f"not a readable path: {path}")
    try:
        fd = os.open("/" if os.path.isabs(text) else ".", os.O_RDONLY | os.O_DIRECTORY)
    except OSError as error:
        raise InputError(f"unreadable {path}: {error.strerror}") from None
    opened = -1
    follows = 0
    try:
        while pending:
            part = pending.pop(0)
            last = not pending
            if part == "..":
                if last:
                    raise InputError(f"not a readable path: {path}")
                child = os.open("..", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = child
                continue
            info = os.stat(part, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode):
                if last or not _system_directory_link(fd, part):
                    raise InputError(f"unreadable {path}: symbolic link")
                follows += 1
                if follows > 40:
                    raise InputError("path has too many symbolic links")
                target = os.readlink(part, dir_fd=fd)
                pending = [item for item in target.split(os.sep) if item not in ("", ".")] + pending
                if os.path.isabs(target):
                    os.close(fd)
                    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
                continue
            if last:
                if directory and not stat.S_ISDIR(info.st_mode):
                    raise InputError(f"not a directory: {path}")
                if not directory and not stat.S_ISREG(info.st_mode):
                    raise InputError(f"not a regular file: {path}")
                flags = os.O_RDONLY | os.O_NOFOLLOW | (os.O_DIRECTORY if directory else os.O_NONBLOCK)
                opened = os.open(part, flags, dir_fd=fd)
                break
            if not stat.S_ISDIR(info.st_mode):
                raise InputError(f"not a directory: {path}")
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
    except InputError:
        if opened >= 0:
            os.close(opened)
        raise
    except OSError as error:
        if opened >= 0:
            os.close(opened)
        raise InputError(f"unreadable {path}: {error.strerror}") from None
    finally:
        os.close(fd)
    return opened


def read_regular(path):
    fd = _open_walk(path, False)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise InputError(f"not a regular file: {path}")
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            raw = stream.read(MAX_FILE + 1)
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) > MAX_FILE:
        raise InputError("file exceeds size limit")
    return raw


def read_registration_file(root, relative):
    if not isinstance(relative, str) or not relative or "\\" in relative or "\x00" in relative:
        raise InputError("registration path is not a relative file")
    parts = relative.split("/")
    if relative.startswith("/") or any(part in ("", ".", "..") for part in parts):
        raise InputError("registration path must stay inside the root")
    try:
        root_fd = _open_walk(root, True)
    except InputError as error:
        raise InputError(f"root is not a directory: {error}") from None
    parent = root_fd
    try:
        for part in parts[:-1]:
            try:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            except OSError as error:
                raise InputError(f"unreadable directory: {error.strerror}") from None
            if parent != root_fd:
                os.close(parent)
            parent = child
        try:
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        except OSError as error:
            raise InputError(f"unreadable registration file: {error.strerror}") from None
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            os.close(fd)
            raise InputError("registration path is not a regular file")
        with os.fdopen(fd, "rb") as stream:
            raw = stream.read(MAX_FILE + 1)
    finally:
        if parent != root_fd:
            os.close(parent)
        os.close(root_fd)
    if len(raw) > MAX_FILE:
        raise InputError("registration file exceeds size limit")
    return raw


def collected_nodes(tree):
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


def function_node(source, name):
    try:
        tree = ast.parse(source.decode("utf-8"))
    except (SyntaxError, UnicodeDecodeError, ValueError):
        return None
    for node in collected_nodes(tree):
        if node.name == name:
            return node
    return None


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


def body_is_placeholder(node):
    """True when the function body does not contain a check. The file is not run."""
    return all(_stmt_is_placeholder(stmt) for stmt in node.body)


def assess(root, ticket_raw):
    document = _loads(ticket_raw)
    if not isinstance(document, dict):
        raise InputError("ticket must be an object")
    if document.get("schema_version") != "correction-ticket/v1":
        raise InputError("unsupported ticket schema_version")
    status = document.get("status")
    if not isinstance(status, str) or status not in STATUSES:
        raise InputError("status must be open, fixed-soft, or closed")
    registration = document.get("test_registration")
    if registration is not None and not isinstance(registration, str):
        raise InputError("invalid test_registration")
    fix_kind = document.get("fix_kind")
    if fix_kind is not None and (not isinstance(fix_kind, str) or fix_kind not in {"hard", "soft"}):
        raise InputError("fix_kind must be hard or soft")
    found = False
    findings = []
    if status == "closed" and fix_kind == "soft":
        findings.append("soft_marked_closed")
    if status == "closed":
        text = registration.strip() if isinstance(registration, str) else ""
        path, sep, name = text.partition("::")
        if not sep or not path or not _identifier(name):
            findings.append("registration_not_in_tree")
        else:
            source = read_registration_file(root, path)
            node = function_node(source, name)
            found = node is not None
            if not found:
                findings.append("registration_not_in_tree")
            elif body_is_placeholder(node):
                findings.append("registration_empty")
    finding = findings[0] if findings else None
    report = {
        "schema_version": "ticket-tree/v1",
        "status": status,
        "fix_kind": fix_kind,
        "found": found,
        "finding": finding,
        "findings": findings,
        "executed": False,
        "executed_red_green": "NOT_TESTED",
        "s2_04": "NOT_TESTED",
    }
    return (0 if finding is None else 1), report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--ticket", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        raw = read_regular(args.ticket)
        code, report = assess(args.root, raw)
    except InputError as error:
        report, code = {
            "schema_version": "ticket-tree/v1",
            "result": "INPUT_ERROR",
            "reason": str(error),
            "s2_04": "NOT_TESTED",
        }, 5
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
