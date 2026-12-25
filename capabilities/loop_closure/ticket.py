#!/usr/bin/env python3
"""Correction ticket shape for S2-04 (correction-ticket/v1).

The registration file is read from a directory. A closed ticket's acceptance
head must be a commit object in that directory. Declared red and green exit
codes are not a run: a closed ticket records samples_not_executed.
An open or fixed-soft ticket that still carries a red or green sample
records the same finding. Null samples on an unclosed ticket do not.
executed_red_green is always NOT_TESTED. Exit 0 is not loop closure, not a
closed correction, and not a stage change.

The ticket path is not followed through a caller-placed symlink. A directory
symlink is followed only when the link and its parent are owned by root and
the parent is not writable by group or others. A registration symlink is not
followed. The root itself is not followed, including a trailing slash or a
dot segment. A parent segment after a symlink is the parent of the link
target. Exit codes: 0 no finding; 1 a finding; 5 the ticket cannot be read.
"""
import argparse
import importlib.util
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

TICKET_KEYS = (
    "schema_version",
    "id",
    "phenomenon",
    "raw_evidence",
    "capability",
    "root_cause",
    "questions",
    "minimal_fix",
    "fix_kind",
    "red",
    "green",
    "test_registration",
    "independent_acceptance",
    "status",
)
QUESTION_KEYS = ("architecture", "lint", "ci")
TEXT_KEYS = ("phenomenon", "raw_evidence", "capability", "root_cause", "minimal_fix")
ACCEPT_KEYS = frozenset({"status", "verifier", "head_sha"})
STATUSES = ("open", "fixed-soft", "closed")
FIX_KINDS = frozenset({"hard", "soft"})
ZERO_WIDTH = frozenset("\u200b\u200c\u200d\u2060\ufeff")
SHA40 = re.compile(r"[0-9a-f]{40}")
MAX_BYTES = 1024 * 1024
SCOPE = (
    "correction ticket shape; a closed acceptance head is a commit object; "
    "declared red/green exits are not re-run; a closed ticket, or an unclosed "
    "ticket that still carries a sample, records samples_not_executed; "
    "a field that says the stage already applied is ticket_claims_applied; "
    "executed_red_green is NOT_TESTED; exit 0 is not "
    "loop closure, not a closed correction, and not a stage change"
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
    _MAP = _load("loop_closure_map_for_ticket", "map_coverage.py")
    _REG = _load("loop_closure_registry_for_ticket", "registry.py")
    _SOUL = _load("loop_closure_soul_for_ticket", "soul_readback.py")
    _TREE = _load("loop_closure_tree_for_ticket", "ticket_tree.py")
except RuntimeError as error:
    refuse_loader_error(error)
InputError = _MAP.InputError
load_json = _MAP.load_json
canonical = _MAP.canonical
HEX64 = _REG.HEX
ENTRY_ID = _REG.ENTRY_ID


def visible(value):
    """True when the text still has a character after dropping blank and zero-width marks."""
    if not isinstance(value, str):
        return False
    stripped = "".join(ch for ch in value if ch not in ZERO_WIDTH)
    return bool(stripped.strip())


def sample(value, name):
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"exit_code", "output_sha256"}:
        raise InputError(f"invalid {name} sample")
    code = value["exit_code"]
    digest = value["output_sha256"]
    if type(code) is not int or code < -128 or code > 255:
        raise InputError(f"invalid {name} exit_code")
    if not isinstance(digest, str) or not HEX64.fullmatch(digest):
        raise InputError(f"invalid {name} output_sha256")
    return value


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
        raise InputError(f"ticket root is not a directory: {type(error).__name__}") from None
    if not isinstance(text, str) or not text:
        raise InputError("ticket root is not a directory")
    # lstat("link/") and lstat("link/.") follow the symlink. Strip only a
    # trailing slash or a trailing "." segment. Do not collapse ".." across
    # an ancestor symlink: "link/.." is the parent of the link target.
    stripped = strip_trailing_dot(text)
    try:
        info = os.lstat(stripped)
    except (OSError, TypeError, ValueError) as error:
        reason = getattr(error, "strerror", None) or type(error).__name__
        raise InputError(f"ticket root is not a directory: {reason}") from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise InputError("ticket root is not a directory")
    return Path(stripped)


def read_registration(root, relative):
    """Return file bytes, or None when the path is not a regular file. Not executed."""
    if not isinstance(relative, str) or not relative or relative.startswith(("/", "\\")) or "\\" in relative:
        return None
    if "\x00" in relative:
        return None
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    current = Path(root)
    for part in parts[:-1]:
        current = current / part
        try:
            info = current.lstat()
        except (OSError, ValueError):
            return None
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            return None
    fd = -1
    try:
        fd = os.open(current / parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            return None
        raw = os.read(fd, info.st_size + 1)
    except (OSError, ValueError):
        return None
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) != info.st_size:
        return None
    return raw


def check_registration(value, root, findings, where):
    text = value.strip() if isinstance(value, str) else ""
    if "::" not in text or not visible(text):
        findings.append({"finding": "empty_test_name", "detail": where})
        return
    path, _, name = text.partition("::")
    if not path or not visible(name):
        findings.append({"finding": "empty_test_name", "detail": where})
        return
    blob = read_registration(root, path)
    if blob is None:
        findings.append({"finding": "missing_test_name", "detail": text})
        return
    node = _TREE.function_node(blob, name.strip())
    if node is None:
        findings.append({"finding": "missing_test_name", "detail": text})
        return
    if _TREE.body_is_placeholder(node):
        findings.append({"finding": "registration_empty", "detail": text})


def commit_object(root, sha):
    try:
        proc = subprocess.run(
            ["git", "-C", os.fspath(root), "cat-file", "-t", sha],
            capture_output=True, text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0 and proc.stdout.strip() == "commit"


def acceptance(value):
    if not isinstance(value, dict) or set(value) != ACCEPT_KEYS:
        raise InputError("independent_acceptance keys must be status, verifier, head_sha")
    status = value["status"]
    if not isinstance(status, str) or not status:
        raise InputError("invalid independent_acceptance status")
    return value


def _input_error(reason):
    return 5, canonical({
        "result": "INPUT_ERROR",
        "reason": reason,
        "executed_red_green": "NOT_TESTED",
    })


def assess_ticket(ticket_raw, root):
    """Return (exit_code, canonical_json_bytes). 0 / 1 / 5."""
    try:
        document = load_json(ticket_raw, "ticket")
        known = root_of(root)
        if not isinstance(document, dict) or set(document) != set(TICKET_KEYS):
            raise InputError("ticket fields mismatch")
        if document["schema_version"] != "correction-ticket/v1":
            raise InputError("unsupported ticket schema_version")
        if not isinstance(document["id"], str) or not ENTRY_ID.fullmatch(document["id"]):
            raise InputError("invalid correction id")
        status = document["status"]
        if not isinstance(status, str) or status not in STATUSES:
            raise InputError("status must be open, fixed-soft, or closed")
        fix_kind = document["fix_kind"]
        if not isinstance(fix_kind, str) or fix_kind not in FIX_KINDS:
            raise InputError("fix_kind must be hard or soft")
        questions = document["questions"]
        if not isinstance(questions, dict) or set(questions) != set(QUESTION_KEYS):
            raise InputError("questions must be architecture, lint, ci")
        for key in TEXT_KEYS:
            if not isinstance(document[key], str):
                raise InputError(f"invalid {key}")
        for key in QUESTION_KEYS:
            if not isinstance(questions[key], str):
                raise InputError(f"invalid question {key}")
        red = sample(document["red"], "red")
        green = sample(document["green"], "green")
        registration = document["test_registration"]
        if registration is not None and not isinstance(registration, str):
            raise InputError("invalid test_registration")
        review = acceptance(document["independent_acceptance"])
        findings = []
        if fix_kind == "soft" and status == "closed":
            findings.append({"finding": "soft_marked_closed", "detail": document["id"]})
        if status in {"fixed-soft", "closed"}:
            for key in TEXT_KEYS:
                if not visible(document[key]):
                    findings.append({"finding": "empty_field", "detail": key})
            for key in QUESTION_KEYS:
                if not visible(questions[key]):
                    findings.append({"finding": "empty_question", "detail": key})
        if status == "closed":
            if red is None:
                findings.append({"finding": "missing_red_sample", "detail": document["id"]})
            elif red["exit_code"] == 0:
                findings.append({"finding": "red_sample_not_red", "detail": document["id"]})
            if green is None:
                findings.append({"finding": "missing_green_sample", "detail": document["id"]})
            elif green["exit_code"] != 0:
                findings.append({"finding": "green_sample_not_green", "detail": document["id"]})
            if red is not None and green is not None and red["output_sha256"] == green["output_sha256"]:
                findings.append({"finding": "red_green_digest_not_distinct", "detail": document["id"]})
            if not isinstance(registration, str):
                findings.append({"finding": "empty_test_name", "detail": document["id"]})
            else:
                check_registration(registration, known, findings, document["id"])
            declared = review["status"].casefold()
            verifier = review["verifier"]
            head = review["head_sha"]
            if (
                declared != "reproduced"
                or not visible(verifier)
                or not isinstance(head, str)
                or not SHA40.fullmatch(head)
            ):
                findings.append({
                    "finding": "acceptance_not_reproduced",
                    "detail": document["id"],
                })
            elif not commit_object(known, head):
                findings.append({"finding": "head_not_in_repo", "detail": document["id"]})
            findings.append({"finding": "samples_not_executed", "detail": document["id"]})
        else:
            if review["status"] != "NOT_TESTED" or review["verifier"] is not None or review["head_sha"] is not None:
                findings.append({"finding": "acceptance_on_unclosed", "detail": document["id"]})
            if red is not None or green is not None:
                findings.append({"finding": "samples_not_executed", "detail": document["id"]})
        claimed = None
        for key in TEXT_KEYS:
            if _SOUL.claims_applied(document[key]):
                claimed = key
                break
        if claimed is None:
            for key in QUESTION_KEYS:
                if _SOUL.claims_applied(questions[key]):
                    claimed = key
                    break
        if claimed is not None:
            findings.append({"finding": "ticket_claims_applied", "detail": claimed})
        findings.sort(key=lambda item: (item["finding"], item["detail"]))
        code = 0 if not findings else 1
        body = {
            "schema_version": "correction-ticket-check/v1",
            "id": document["id"],
            "status": status,
            "fix_kind": fix_kind,
            "findings": findings,
            "result": "NO_REGRESSION" if code == 0 else "REGRESSION",
            "executed_red_green": "NOT_TESTED",
            "scope": SCOPE,
        }
        return code, canonical(body)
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
        raise InputError("ticket path is not a file")
    pending = [part for part in text_path.split(os.sep) if part not in ("", ".")]
    if pending and pending[-1] == "..":
        raise InputError("ticket path is not a file")
    try:
        fd = os.open("/" if os.path.isabs(text_path) else ".", os.O_RDONLY | os.O_DIRECTORY)
    except OSError as error:
        raise InputError(f"unreadable ticket: {error.strerror}") from None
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
                    raise InputError("ticket path is a symbolic link")
                follows += 1
                if follows > 40:
                    raise InputError("ticket path has too many symbolic links")
                target = os.readlink(part, dir_fd=fd)
                pending = [item for item in target.split(os.sep) if item not in ("", ".")] + pending
                if os.path.isabs(target):
                    os.close(fd)
                    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
                    opened = fd
                continue
            if not stat.S_ISDIR(info.st_mode):
                raise InputError("ticket path is not a file")
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
            opened = fd
        opened = -1
        return fd
    except InputError:
        raise
    except ValueError:
        raise InputError("ticket path is not a file") from None
    except OSError as error:
        raise InputError(f"unreadable ticket: {error.strerror}") from None
    finally:
        if opened >= 0:
            os.close(opened)


def read_ticket(path):
    fd = -1
    try:
        text_path = os.fspath(path)
        parent = os.path.dirname(text_path) or "."
        leaf = os.path.basename(text_path)
        if not leaf or leaf in (".", ".."):
            raise InputError("ticket path is not a file")
        parent_fd = _open_directory(parent)
        try:
            fd = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
        finally:
            os.close(parent_fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise InputError("ticket is not a regular file")
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            raw = stream.read(MAX_BYTES + 1)
    except InputError:
        raise
    except ValueError:
        raise InputError("ticket path is not a file") from None
    except OSError as error:
        raise InputError(f"unreadable ticket: {error.strerror}") from None
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) > MAX_BYTES:
        raise InputError("ticket exceeds size limit")
    return raw


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ticket", required=True)
    parser.add_argument("--root", default=".")
    args = parser.parse_args(argv)
    try:
        code, body = assess_ticket(read_ticket(args.ticket), args.root)
    except InputError as error:
        code, body = _input_error(str(error))
    sys.stdout.buffer.write(body)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
