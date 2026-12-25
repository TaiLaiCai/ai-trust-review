#!/usr/bin/env python3
"""S1-01 / S1-03 skill binding (skill-binding/v2).

A file on disk or a global install is not this profile's skill_view.
A profile_session claim is checked by reading the named regular file.
A matching hash is still not a session. After a reset, the same profile
id cannot be reused. Profile ids are compared after the same normalization
as agent names. This function does not open a session and does not
execute the file. skill_view stays NOT_TESTED. Exit 0 is not a stage.

A matching file still records session_not_observed, so a profile_session
record does not exit 0. The record, the root, and the skill file are not
followed through a caller-placed symlink. A directory symlink is followed
only when the link and its parent are owned by root and the parent is not
writable by group or others. Exit codes: 0 no finding; 1 a finding; 5 the
record or the path cannot be read.
"""
import argparse
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import stat
import sys

DISCOVERY = frozenset({"profile_session", "global_install", "file_exists"})
KEYS = frozenset({
    "schema_version", "bot_id", "profile_id", "previous_profile_id", "reset",
    "skill_load_name", "skill_path", "skill_file_sha256", "discovery",
})
SHA = re.compile(r"[0-9a-f]{64}")
MAX_FILE = 1024 * 1024
SCOPE = (
    "skill file bytes are read and not executed; a matching hash is not a "
    "session skill_view; skill_view is NOT_TESTED; exit 0 is not a stage change"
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


def _load_map():
    path = Path(__file__).resolve().with_name("map_coverage.py")
    require_regular_loader_file(path, "map_coverage.py")
    spec = importlib.util.spec_from_file_location("loop_closure_map_for_skill", path)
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
normalize_name = _MAP.normalize_name


def text(value):
    return isinstance(value, str) and bool(value.strip())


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
        raise InputError("root is not a directory")
    pending = [part for part in text_path.split(os.sep) if part not in ("", ".")]
    if pending and pending[-1] == "..":
        raise InputError("root is not a directory")
    try:
        fd = os.open("/" if os.path.isabs(text_path) else ".", os.O_RDONLY | os.O_DIRECTORY)
    except OSError as error:
        raise InputError(f"root is not a directory: {error.strerror}") from None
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
                    raise InputError("root is not a directory: symbolic link")
                follows += 1
                if follows > 40:
                    raise InputError("root path has too many symbolic links")
                target = os.readlink(part, dir_fd=fd)
                pending = [item for item in target.split(os.sep) if item not in ("", ".")] + pending
                if os.path.isabs(target):
                    os.close(fd)
                    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
                    opened = fd
                continue
            if not stat.S_ISDIR(info.st_mode):
                raise InputError("root is not a directory")
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
            opened = fd
        opened = -1
        return fd
    except InputError:
        raise
    except (OSError, ValueError) as error:
        reason = error.strerror if isinstance(error, OSError) else "embedded null character"
        raise InputError(f"root is not a directory: {reason}") from None
    finally:
        if opened >= 0:
            os.close(opened)


def observe_file(root, relative):
    """Return (kind, sha256 or None). kind is absent, not_regular, or file.

    The path must be relative. Symlinks are not followed. The file is not executed.
    """
    if (
        not isinstance(relative, str)
        or not relative
        or "\x00" in relative
        or relative.startswith(("/", "\\"))
        or "\\" in relative
    ):
        raise InputError("skill_path must be a relative path")
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise InputError("skill_path must be a relative path")
    root_fd = _open_directory(root)
    parent = root_fd
    fd = -1
    try:
        for part in parts[:-1]:
            try:
                info = os.stat(part, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                return "absent", None
            except OSError:
                return "not_regular", None
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                return "not_regular", None
            try:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            except OSError:
                return "not_regular", None
            if parent != root_fd:
                os.close(parent)
            parent = child
        try:
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        except FileNotFoundError:
            return "absent", None
        except OSError:
            return "not_regular", None
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE:
            return "not_regular", None
        digest = hashlib.sha256()
        seen = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            seen += len(chunk)
            if seen > MAX_FILE:
                return "not_regular", None
            digest.update(chunk)
        return "file", digest.hexdigest()
    except InputError:
        raise
    except ValueError:
        raise InputError("skill_path must be a relative path") from None
    finally:
        if fd >= 0:
            os.close(fd)
        if parent != root_fd:
            os.close(parent)
        os.close(root_fd)


def assess_skill_binding(record_raw, root=None):
    """Return (exit_code, canonical_json_bytes). 0 / 1 / 5."""
    try:
        document = load_json(record_raw, "skill binding")
        if not isinstance(document, dict) or set(document) != KEYS:
            raise InputError("skill binding fields mismatch")
        if document["schema_version"] != "skill-binding/v2":
            raise InputError("unsupported skill binding schema_version")
        discovery = document["discovery"]
        if not isinstance(discovery, str) or discovery not in DISCOVERY:
            raise InputError("discovery must be profile_session, global_install, or file_exists")
        if type(document["reset"]) is not bool:
            raise InputError("reset must be boolean")
        previous = document["previous_profile_id"]
        if previous is not None and not text(previous):
            raise InputError("previous_profile_id must be null or a non-empty string")
        profile_key = normalize_name(document["profile_id"]) if isinstance(document["profile_id"], str) else ""
        previous_key = normalize_name(previous) if isinstance(previous, str) else ""
        if previous is not None and not previous_key:
            raise InputError("previous_profile_id must be null or a non-empty string")
        findings = []
        if discovery != "profile_session":
            findings.append({"finding": "not_this_profile", "detail": discovery})
        if not text(document["bot_id"]):
            findings.append({"finding": "missing_bot_id", "detail": "bot_id"})
        if not text(document["profile_id"]) or not profile_key:
            findings.append({"finding": "missing_profile_id", "detail": "profile_id"})
        if document["reset"]:
            if previous is None:
                findings.append({"finding": "missing_previous_profile", "detail": "previous_profile_id"})
            elif profile_key and previous_key == profile_key:
                findings.append({"finding": "reused_profile", "detail": document["profile_id"]})
        elif previous is not None:
            findings.append({"finding": "reset_not_recorded", "detail": "previous_profile_id"})
        observed = None
        if discovery == "profile_session":
            if not text(document["skill_load_name"]) or not text(document["skill_path"]):
                findings.append({"finding": "missing_skill_path", "detail": "skill_load_name"})
            sha = document["skill_file_sha256"]
            if not isinstance(sha, str) or not SHA.fullmatch(sha):
                findings.append({"finding": "missing_skill_sha256", "detail": "skill_file_sha256"})
            elif text(document["skill_path"]):
                kind, observed = observe_file(Path.cwd() if root is None else root, document["skill_path"])
                if kind == "absent":
                    findings.append({"finding": "skill_file_absent", "detail": "skill_path"})
                elif kind != "file":
                    findings.append({"finding": "skill_file_not_regular", "detail": "skill_path"})
                elif observed != sha:
                    findings.append({"finding": "skill_sha_mismatch", "detail": "skill_file_sha256"})
                else:
                    findings.append({
                        "finding": "session_not_observed",
                        "detail": "file hash matches; skill_view was not read",
                    })
        findings.sort(key=lambda item: (item["finding"], item["detail"]))
        code = 0 if not findings else 1
        body = {
            "schema_version": "skill-binding-check/v2",
            "findings": findings,
            "result": "NO_REGRESSION" if code == 0 else "REGRESSION",
            "observed_file_sha256": observed,
            "skill_view": "NOT_TESTED",
            "scope": SCOPE,
        }
        return code, canonical(body)
    except InputError as error:
        return 5, canonical({
            "result": "INPUT_ERROR",
            "reason": str(error),
            "skill_view": "NOT_TESTED",
        })


def read_record(path):
    fd = -1
    try:
        # Reuse the directory walk's no-follow rule by opening the parent, then the leaf.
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
            raw = stream.read(MAX_FILE + 1)
    except InputError:
        raise
    except (OSError, ValueError) as error:
        reason = error.strerror if isinstance(error, OSError) else "embedded null character"
        raise InputError(f"unreadable record: {reason}") from None
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) > MAX_FILE:
        raise InputError("record exceeds size limit")
    return raw


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", required=True, type=Path)
    parser.add_argument("--root", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        code, body = assess_skill_binding(read_record(args.record), root=args.root)
    except InputError as error:
        body, code = canonical({
            "result": "INPUT_ERROR",
            "reason": str(error),
            "skill_view": "NOT_TESTED",
        }), 5
    sys.stdout.buffer.write(body)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
