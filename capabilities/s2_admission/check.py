#!/usr/bin/env python3
"""S2 admission inventory. Fail-closed. Exit 0 is not S2 admission.

Reads public repository records and reports S2-01..S2-08. Does not write
evidence_stage or effective_stage, does not authenticate a ruler, and does
not treat a scoped S1 pass, a fixture ledger, or a unit-test green as a
qualified business streak.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

VERSION = "v1"
SCHEMA = "s2-admission/v1"
HEAD = re.compile(r"[0-9a-f]{40}")
MAX_BYTES = 1024 * 1024
GATES = ("S2-01", "S2-02", "S2-03", "S2-04", "S2-05", "S2-06", "S2-07", "S2-08")
SCOPE = (
    "public-record inventory only; exit 0 is not S2 admission, not a stage "
    "change, and not an owner ruling"
)
OPEN_GATES_MARK = "S1-01～08 仍未闭合"
LIMITED_PASS_MARK = "限域通过"
FIXTURE_LEDGERS = (
    "control/gate/example/ledger.json",
    "control/gate/example/events.jsonl",
    "capabilities/event_gate/example/ledger.jsonl",
)
REAL_LEDGER_CANDIDATES = (
    "control/gate/ledger.json",
    "control/gate/events.jsonl",
    "watch/s2-qualified-tasks.jsonl",
)
S1_REPORT_CANDIDATES = (
    "submissions/s1-report-original.md",
    "watch/s1-report-original.md",
)
FROZEN_ZIP_CANDIDATES = (
    "authorized-only/s1-frozen.zip",
    "watch/s1-frozen.zip",
)
S1_CLOSURE_RECEIPT_CANDIDATES = (
    "watch/s1-closure-receipt.json",
    "docs/reviews/s1-closure-receipt.json",
)
CHALLENGE_DIR_NAMES = frozenset({
    "reserved-challenges",
    "hidden-challenges",
    "retention",
    "保留题库",
})
# 跟随目录符号链接后必须有上限，避免别名指向宿主大树时扫描停不下来。
MAX_CHALLENGE_SCAN_DIRS = 4096
MAX_CHALLENGE_SCAN_ENTRIES = 65536
GIT_TIMEOUT_SECONDS = 30
MAX_JSON_DEPTH = 64
# git -C does not override these. A caller GIT_DIR can make rev-parse and
# status describe another repository while inventory bytes still come from --root.
GIT_LOCATION_ENV = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_INDEX_FILE",
    "GIT_PREFIX",
)
# Caller config can hide untracked files or inject an excludes file, so a
# dirty --root would be reported clean. Repo-local .git/config and .gitignore stay.
GIT_CONFIG_ENV = (
    "GIT_CONFIG_COUNT",
    "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_GLOBAL",
    "GIT_CONFIG_SYSTEM",
)
# Default global excludes live under HOME and XDG_CONFIG_HOME. Pointing those
# at the caller can hide an untracked file even after GIT_CONFIG_* is stripped.
GIT_ISOLATED_HOME = "/nonexistent/s2-admission-git-home"


class InputError(ValueError):
    pass


def canonical(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def git_blob_sha(raw):
    return hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()


def sha256_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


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


def checked_root(text):
    """Refuse a symlink --root. Ancestors of --root stay caller-selected.

    A trailing slash or '.' makes lstat follow a symlink root, so those
    suffixes are stripped first. '..' stays, so link/.. is the parent of
    the link target.
    """
    text = strip_trailing_dot(os.fspath(text))
    try:
        mode = os.lstat(text).st_mode
    except OSError:
        raise InputError("root must be a directory") from None
    if stat.S_ISLNK(mode):
        raise InputError("refusing symlink root")
    if not stat.S_ISDIR(mode):
        raise InputError("root must be a directory")
    return Path(text).resolve()


def read_own_bytes():
    """Hash only this file. A symlink, FIFO, or other non-regular path is refused."""
    path = __file__
    try:
        info = os.lstat(path)
    except OSError as error:
        raise InputError(f"unreadable check.py: {error.strerror}") from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise InputError("check.py must be a regular file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError as error:
        raise InputError(f"unreadable check.py: {error.strerror}") from None
    try:
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise InputError("check.py must be a regular file")
            chunks = []
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                chunks.append(chunk)
            return b"".join(chunks)
        except OSError as error:
            raise InputError(f"unreadable check.py: {error.strerror}") from None
    finally:
        try:
            os.close(fd)
        except OSError as error:
            raise InputError(f"unreadable check.py: {error.strerror}") from None


def lstat_mode(path):
    try:
        return os.lstat(path).st_mode
    except OSError:
        return None


def symlink_under_root(root, path):
    """True if any component from root to path is a symlink.

    Only the inventory root's descendants are checked. Ancestors of --root,
    including /var on this host, stay trusted.
    """
    root = Path(root)
    path = Path(path)
    try:
        relative = path.relative_to(root)
    except ValueError:
        return True
    current = root
    for part in relative.parts:
        current = current / part
        mode = lstat_mode(current)
        if mode is None:
            return False
        if stat.S_ISLNK(mode):
            return True
    return False


def symlink_parent_under_root(root, path):
    """True if a parent directory from root to path is a symlink.

    The last component may itself be a tracked symlink. A parent symlink is
    not followed when deciding whether the worktree still matches HEAD.
    """
    root = Path(root)
    parent = Path(path).parent
    if parent == root:
        return False
    return symlink_under_root(root, parent)


def is_regular_public_file(root, path):
    if symlink_under_root(root, path):
        return False
    mode = lstat_mode(path)
    return mode is not None and stat.S_ISREG(mode)


def is_real_public_dir(root, path):
    if symlink_under_root(root, path):
        return False
    mode = lstat_mode(path)
    return mode is not None and stat.S_ISDIR(mode)


def read_bounded(path, root=None):
    if root is not None and symlink_under_root(root, path):
        raise InputError(f"refusing symlink public path: {path}")
    mode = lstat_mode(path)
    if mode is None or not stat.S_ISREG(mode):
        raise InputError(f"expected regular file bytes: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError as error:
        raise InputError(f"cannot read regular file: {path}") from error
    chunks = []
    total = 0
    try:
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise InputError(f"expected regular file bytes: {path}")
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > MAX_BYTES:
                    break
        except OSError as error:
            raise InputError(f"cannot read regular file: {path}") from error
    finally:
        try:
            os.close(fd)
        except OSError as error:
            raise InputError(f"cannot read regular file: {path}") from error
    raw = b"".join(chunks)
    if not raw or len(raw) > MAX_BYTES:
        raise InputError(f"expected bounded non-empty bytes: {path}")
    return raw


def require_regular_loader_file(path, label):
    """Refuse a non-regular map loader before importlib opens it.

    map_coverage.py imports detect.py while the module loads. Opening a FIFO
    there blocks the inventory. Only the last path component is checked;
    parent directories stay caller-selected.
    """
    path = os.fspath(path)
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        raise InputError(f"{label} not found") from None
    except OSError as error:
        raise InputError(f"cannot read {label}: {error.strerror}") from None
    if stat.S_ISLNK(mode):
        raise InputError(f"refusing symlink {label} path")
    if not stat.S_ISREG(mode):
        raise InputError(f"{label} path must be a regular file")


def load_map_coverage():
    path = Path(__file__).resolve().parents[1] / "loop_closure" / "map_coverage.py"
    detect = path.with_name("detect.py")
    require_regular_loader_file(path, "map_coverage.py")
    require_regular_loader_file(detect, "detect.py")
    spec = importlib.util.spec_from_file_location("s2_admission_map_coverage", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


def git_env():
    env = os.environ.copy()
    for key in GIT_LOCATION_ENV + GIT_CONFIG_ENV:
        env.pop(key, None)
    for key in list(env):
        if key.startswith("GIT_CONFIG_KEY_") or key.startswith("GIT_CONFIG_VALUE_"):
            env.pop(key, None)
    env["HOME"] = GIT_ISOLATED_HOME
    env.pop("XDG_CONFIG_HOME", None)
    return env


def git_head(root):
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
            env=git_env(),
        )
    except subprocess.TimeoutExpired:
        raise InputError("git rev-parse HEAD timed out") from None
    except OSError as error:
        raise InputError(f"git rev-parse failed: {error}") from error
    if completed.returncode != 0:
        raise InputError("git rev-parse HEAD failed")
    head = completed.stdout.strip()
    if not HEAD.fullmatch(head):
        raise InputError("git HEAD is not a 40-char lowercase sha")
    return head


def worktree_dirty(root):
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
            check=False,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
            env=git_env(),
        )
    except subprocess.TimeoutExpired:
        raise InputError("git status timed out") from None
    except OSError as error:
        raise InputError(f"git status failed: {error}") from error
    if completed.returncode != 0:
        # git status exits 128 when a gitlink path, including a nested one, is a
        # symlink. The index can still be listed, and that path is dirty, so
        # keep the full report.
        try:
            if gitlink_not_real_directory(root):
                return True
        except InputError:
            pass
        raise InputError("git status failed")
    if completed.stdout.strip():
        return True
    if index_flags_hide_change(root):
        return True
    if filter_hide_change(root):
        return True
    if raw_bytes_hide_change(root):
        return True
    return gitlink_hide_change(root)


def git_bytes(root, args, timeout_reason, fail_reason):
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), *args],
            check=False,
            capture_output=True,
            timeout=GIT_TIMEOUT_SECONDS,
            env=git_env(),
        )
    except subprocess.TimeoutExpired:
        raise InputError(timeout_reason) from None
    except OSError as error:
        raise InputError(f"{fail_reason}: {error}") from error
    if completed.returncode != 0:
        raise InputError(fail_reason)
    return completed.stdout


def core_filemode(root):
    """True when this repository records the executable bit.

    Unset core.filemode follows git's own probe. A false value keeps chmod
    out of the dirty check, matching git status.
    """
    raw = git_bytes(
        root,
        ["config", "--bool", "--default", "true", "core.filemode"],
        "git config timed out",
        "git config core.filemode failed",
    ).strip()
    if raw == b"true":
        return True
    if raw == b"false":
        return False
    raise InputError("git config core.filemode is malformed")


def head_file_mode(root, relative):
    """Return the index mode for one tracked path.

    git ls-files treats its arguments as pathspecs, so a name such as a?
    can match a different tracked file. Ask for a literal path and accept
    only the record whose path is the requested name.
    """
    listing = git_bytes(
        root,
        ["ls-files", "-s", "-z", "--", f":(literal){relative}"],
        "git ls-files timed out",
        "git ls-files failed",
    )
    wanted = os.fsencode(relative)
    for record in listing.split(b"\0"):
        if not record:
            continue
        try:
            meta, raw_path = record.split(b"\t", 1)
            mode = meta.split(b" ", 1)[0]
        except ValueError:
            raise InputError("git ls-files -s output is malformed") from None
        if raw_path == wanted:
            return mode
    raise InputError("git ls-files -s missed a tracked path")


def index_flags_hide_change(root):
    """True when assume-unchanged or skip-worktree hides a tracked byte change.

    git status --porcelain stays empty for those flags, so a modified tracked
    file would otherwise be reported clean.
    """
    listing = git_bytes(
        root,
        ["ls-files", "-v", "-z"],
        "git ls-files timed out",
        "git ls-files failed",
    )
    check_mode = core_filemode(root)
    for record in listing.split(b"\0"):
        if not record:
            continue
        if len(record) < 3 or record[1:2] != b" ":
            raise InputError("git ls-files -v output is malformed")
        tag = record[0:1]
        if not (tag.isalpha() and (tag.islower() or tag == b"S")):
            continue
        relative = os.fsdecode(record[2:])
        path = Path(root) / relative
        if symlink_parent_under_root(root, path):
            return True
        mode = lstat_mode(path)
        if mode is None:
            return True
        head_blob = git_bytes(
            root,
            ["rev-parse", f"HEAD:{relative}"],
            "git rev-parse timed out",
            "git rev-parse HEAD path failed",
        ).strip()
        worktree_blob = flagged_worktree_blob(root, path, relative, mode)
        if worktree_blob is None or worktree_blob != head_blob:
            return True
        if check_mode and stat.S_ISREG(mode):
            head_mode = head_file_mode(root, relative)
            work_exec = bool(mode & 0o100)
            head_exec = head_mode == b"100755"
            if head_mode not in (b"100644", b"100755") or work_exec != head_exec:
                return True
    return False


def flagged_worktree_blob(root, path, relative, mode):
    """Hash a flagged path without following a symlink.

    git hash-object follows a symlink and fails on a dangling target, which
    would turn a hidden retarget into INPUT_ERROR instead of dirty_worktree.
    """
    if stat.S_ISLNK(mode):
        try:
            return git_blob_sha(os.fsencode(os.readlink(path))).encode()
        except OSError:
            return None
    if stat.S_ISDIR(mode):
        return flagged_gitlink_blob(path)
    if not stat.S_ISREG(mode):
        return None
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), "hash-object", "--no-filters", "--", relative],
            check=False,
            capture_output=True,
            timeout=GIT_TIMEOUT_SECONDS,
            env=git_env(),
        )
    except subprocess.TimeoutExpired:
        raise InputError("git hash-object timed out") from None
    except OSError as error:
        raise InputError(f"git hash-object failed: {error}") from error
    if completed.returncode != 0:
        return None
    return completed.stdout.strip()


def flagged_gitlink_blob(path):
    """Return the gitlink commit when the submodule worktree still matches it.

    A flagged gitlink is a directory, so treating every non-regular path as
    unreadable would mark an unchanged submodule dirty. Compare the submodule
    HEAD, and treat a dirty or unreadable submodule as a hidden change.
    A symlink is not a gitlink checkout: git -C would follow it.
    """
    mode = lstat_mode(path)
    if mode is None or not stat.S_ISDIR(mode):
        return None
    try:
        completed = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "HEAD"],
            check=False,
            capture_output=True,
            timeout=GIT_TIMEOUT_SECONDS,
            env=git_env(),
        )
    except subprocess.TimeoutExpired:
        raise InputError("git rev-parse timed out") from None
    except OSError:
        return None
    if completed.returncode != 0:
        return None
    head = completed.stdout.strip()
    if not HEAD.fullmatch(head.decode("ascii", "replace")):
        return None
    try:
        status = subprocess.run(
            ["git", "-C", str(path), "status", "--porcelain", "--untracked-files=all"],
            check=False,
            capture_output=True,
            timeout=GIT_TIMEOUT_SECONDS,
            env=git_env(),
        )
    except subprocess.TimeoutExpired:
        raise InputError("git status timed out") from None
    except OSError:
        return None
    if status.returncode != 0 or status.stdout.strip():
        return None
    if index_flags_hide_change(path):
        return None
    if filter_hide_change(path):
        return None
    if gitlink_hide_change(path):
        return None
    if raw_bytes_hide_change(path):
        return None
    return head


def git_worktree_root(path):
    """Return the worktree root for path, or None when git cannot name one."""
    try:
        completed = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
            check=False,
            capture_output=True,
            timeout=GIT_TIMEOUT_SECONDS,
            env=git_env(),
        )
    except subprocess.TimeoutExpired:
        raise InputError("git rev-parse timed out") from None
    except OSError:
        return None
    if completed.returncode != 0:
        return None
    top = completed.stdout.strip()
    if not top:
        return None
    return Path(os.fsdecode(top))


def filter_hide_change(root):
    """True when a clean filter hides a tracked byte change.

    git status hashes the filtered bytes, so a worktree file can differ from
    HEAD while porcelain stays empty. Evidence bytes are the raw worktree
    bytes, so those paths are compared without filters. git check-attr writes
    the same words for a missing filter and for a driver named unset or
    unspecified, so --all is used: it lists filter only when the attribute is
    set. Submodule worktrees are checked the same way.
    """
    listing = git_bytes(
        root,
        ["ls-files", "-z"],
        "git ls-files timed out",
        "git ls-files failed",
    )
    paths = [record for record in listing.split(b"\0") if record]
    if paths:
        try:
            completed = subprocess.run(
                ["git", "-C", str(root), "check-attr", "-z", "--all", "--stdin"],
                check=False,
                capture_output=True,
                input=b"\0".join(paths) + b"\0",
                timeout=GIT_TIMEOUT_SECONDS,
                env=git_env(),
            )
        except subprocess.TimeoutExpired:
            raise InputError("git check-attr timed out") from None
        except OSError as error:
            raise InputError(f"git check-attr failed: {error}") from error
        if completed.returncode != 0:
            raise InputError("git check-attr failed")
        fields = completed.stdout.split(b"\0")
        if fields and fields[-1] == b"":
            fields = fields[:-1]
        if len(fields) % 3 != 0:
            raise InputError("git check-attr output is malformed")
        for index in range(0, len(fields), 3):
            relative = os.fsdecode(fields[index])
            attr = fields[index + 1]
            if attr != b"filter":
                continue
            path = Path(root) / relative
            if symlink_parent_under_root(root, path):
                return True
            mode = lstat_mode(path)
            if mode is None:
                return True
            head_blob = git_bytes(
                root,
                ["rev-parse", f"HEAD:{relative}"],
                "git rev-parse timed out",
                "git rev-parse HEAD path failed",
            ).strip()
            worktree_blob = flagged_worktree_blob(root, path, relative, mode)
            if worktree_blob is None or worktree_blob != head_blob:
                return True
    staged = git_bytes(
        root,
        ["ls-files", "-s", "-z"],
        "git ls-files timed out",
        "git ls-files failed",
    )
    for record in staged.split(b"\0"):
        if not record:
            continue
        try:
            meta, raw_path = record.split(b"\t", 1)
            mode, _recorded, stage = meta.split(b" ")
        except ValueError:
            raise InputError("git ls-files -s output is malformed") from None
        if mode != b"160000" or stage != b"0":
            continue
        path = Path(root) / os.fsdecode(raw_path)
        if symlink_parent_under_root(root, path):
            return True
        mode_now = lstat_mode(path)
        if mode_now is None or not stat.S_ISDIR(mode_now):
            return True
        top = git_worktree_root(path)
        if top is None or top.resolve() != path.resolve():
            continue
        if filter_hide_change(path):
            return True
    return False


def raw_bytes_hide_change(root):
    """True when a tracked path's raw worktree bytes differ from HEAD.

    git status hashes the bytes git would store after clean filters and
    end-of-line conversion, so core.autocrlf, eol, ident, and
    working-tree-encoding can leave porcelain empty while the worktree
    file differs from the committed blob. Evidence bytes are the raw
    worktree bytes, so those paths are compared without conversion.
    Submodule worktrees are checked the same way.
    """
    listing = git_bytes(
        root,
        ["ls-files", "-s", "-z"],
        "git ls-files timed out",
        "git ls-files failed",
    )
    for record in listing.split(b"\0"):
        if not record:
            continue
        try:
            meta, raw_path = record.split(b"\t", 1)
            mode, _recorded, stage = meta.split(b" ")
        except ValueError:
            raise InputError("git ls-files -s output is malformed") from None
        if stage != b"0":
            continue
        relative = os.fsdecode(raw_path)
        path = Path(root) / relative
        if symlink_parent_under_root(root, path):
            return True
        if mode == b"160000":
            file_mode = lstat_mode(path)
            if file_mode is None or not stat.S_ISDIR(file_mode):
                return True
            top = git_worktree_root(path)
            if top is None or top.resolve() != path.resolve():
                continue
            if raw_bytes_hide_change(path):
                return True
            continue
        file_mode = lstat_mode(path)
        if file_mode is None:
            return True
        head_blob = git_bytes(
            root,
            ["rev-parse", f"HEAD:{relative}"],
            "git rev-parse timed out",
            "git rev-parse HEAD path failed",
        ).strip()
        worktree_blob = flagged_worktree_blob(root, path, relative, file_mode)
        if worktree_blob is None or worktree_blob != head_blob:
            return True
    return False


def gitlink_not_real_directory(root):
    """True when a recorded gitlink path is missing or not a real directory."""
    listing = git_bytes(
        root,
        ["ls-files", "-s", "-z"],
        "git ls-files timed out",
        "git ls-files failed",
    )
    for record in listing.split(b"\0"):
        if not record:
            continue
        try:
            meta, raw_path = record.split(b"\t", 1)
            mode, _recorded, stage = meta.split(b" ")
        except ValueError:
            raise InputError("git ls-files -s output is malformed") from None
        if mode != b"160000" or stage != b"0":
            continue
        path = Path(root) / os.fsdecode(raw_path)
        if symlink_parent_under_root(root, path):
            return True
        mode_now = lstat_mode(path)
        if mode_now is None or not stat.S_ISDIR(mode_now):
            return True
        top = git_worktree_root(path)
        if top is None or top.resolve() != path.resolve():
            continue
        if gitlink_not_real_directory(path):
            return True
    return False


def gitlink_hide_change(root):
    """True when a gitlink's submodule differs from the recorded commit.

    submodule.<name>.ignore=all, .gitmodules ignore, and diff.ignoreSubmodules
    can keep porcelain empty while the submodule worktree or HEAD has changed.
    Nested gitlinks are checked the same way, because a submodule can hide its
    own submodule behind the same ignore settings.
    """
    listing = git_bytes(
        root,
        ["ls-files", "-s", "-z"],
        "git ls-files timed out",
        "git ls-files failed",
    )
    for record in listing.split(b"\0"):
        if not record:
            continue
        try:
            meta, raw_path = record.split(b"\t", 1)
            mode, recorded, stage = meta.split(b" ")
        except ValueError:
            raise InputError("git ls-files -s output is malformed") from None
        if mode != b"160000" or stage != b"0":
            continue
        relative = os.fsdecode(raw_path)
        path = Path(root) / relative
        if symlink_parent_under_root(root, path):
            return True
        mode_now = lstat_mode(path)
        if mode_now is None or not stat.S_ISDIR(mode_now):
            return True
        head_blob = git_bytes(
            root,
            ["rev-parse", f"HEAD:{relative}"],
            "git rev-parse timed out",
            "git rev-parse HEAD path failed",
        ).strip()
        if head_blob != recorded:
            return True
        worktree_blob = flagged_gitlink_blob(path)
        if worktree_blob is None or worktree_blob != head_blob:
            return True
    return False


def gate(status, reasons, evidence=None):
    body = {"status": status, "reasons": list(reasons)}
    if evidence:
        body["evidence"] = evidence
    return body


def inventory_s2_01(root):
    reasons = []
    evidence = {}
    checklist = root / "watch" / "s1-ruling-checklist.md"
    checklist_blocked = False
    if not is_regular_public_file(root, checklist):
        reasons.append("s1_checklist_absent")
        checklist_blocked = True
    else:
        try:
            raw = read_bounded(checklist, root)
        except InputError:
            reasons.append("s1_checklist_unreadable")
            checklist_blocked = True
        else:
            evidence["s1_checklist_sha256"] = sha256_bytes(raw)
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                reasons.append("s1_checklist_unreadable")
                checklist_blocked = True
            else:
                if OPEN_GATES_MARK in text:
                    reasons.append("s1_gates_still_open")
                if LIMITED_PASS_MARK in text:
                    reasons.append("s1_limited_pass_is_not_baseline")
    report_present = [rel for rel in S1_REPORT_CANDIDATES if is_regular_public_file(root, root / rel)]
    zip_present = [rel for rel in FROZEN_ZIP_CANDIDATES if is_regular_public_file(root, root / rel)]
    receipt_present = [rel for rel in S1_CLOSURE_RECEIPT_CANDIDATES if is_regular_public_file(root, root / rel)]
    evidence["s1_report_candidates_present"] = report_present
    evidence["frozen_zip_candidates_present"] = zip_present
    evidence["s1_closure_receipt_candidates_present"] = receipt_present
    if not report_present:
        reasons.append("s1_report_original_absent")
    else:
        reasons.append("s1_report_present_but_not_authenticated_here")
    if not zip_present:
        reasons.append("frozen_zip_rerun_not_tested")
    else:
        reasons.append("frozen_zip_present_but_rerun_not_tested")
    if not receipt_present:
        reasons.append("s1_closure_receipt_absent")
    else:
        reasons.append("s1_closure_receipt_present_but_not_authenticated_here")
    # Absence of the open-gate sentence is not closure. Presence of a public
    # file is not authentication. This version never marks S2-01 EVIDENCE_PRESENT.
    status = "BLOCKED" if checklist_blocked or "s1_gates_still_open" in reasons or "s1_limited_pass_is_not_baseline" in reasons else "NOT_TESTED"
    return gate(status, reasons, evidence)


def capability_maps_listable(root):
    """True when capabilities/ can be listed. Missing is distinct from unlistable.

    pathlib.glob returns no matches when the directory cannot be read, which
    would otherwise be reported as no_capability_maps.
    """
    caps = Path(root) / "capabilities"
    mode = lstat_mode(caps)
    if mode is None:
        return True
    if symlink_under_root(root, caps) or not stat.S_ISDIR(mode):
        return False
    try:
        iterator = os.scandir(caps)
    except OSError:
        return False
    try:
        iterator.close()
    except OSError:
        return False
    return True


def capability_map_paths(root):
    """List capabilities/*/feature-map.json without treating an unlistable child as absent.

    pathlib.glob skips a child directory it cannot read. A map that exists
    behind that directory would otherwise disappear, and if it is the only
    map the inventory would report no_capability_maps.
    """
    caps = Path(root) / "capabilities"
    paths = []
    incomplete = False
    if lstat_mode(caps) is None:
        return [], False
    try:
        iterator = os.scandir(caps)
    except OSError:
        return [], True
    try:
        for entry in iterator:
            try:
                is_dir = entry.is_dir(follow_symlinks=True)
            except OSError:
                incomplete = True
                continue
            if not is_dir:
                continue
            child = Path(entry.path)
            mapped = child / "feature-map.json"
            try:
                child_mode = os.lstat(child).st_mode
            except OSError:
                incomplete = True
                continue
            if stat.S_ISLNK(child_mode):
                try:
                    present = mapped.is_file()
                except OSError:
                    incomplete = True
                    continue
                if present:
                    paths.append(mapped)
                continue
            try:
                child_iter = os.scandir(child)
            except OSError:
                incomplete = True
                continue
            try:
                names = {item.name for item in child_iter}
            except OSError:
                incomplete = True
                continue
            finally:
                child_iter.close()
            if "feature-map.json" in names:
                paths.append(mapped)
    except OSError:
        incomplete = True
    finally:
        try:
            iterator.close()
        except OSError:
            incomplete = True
    return sorted(paths), incomplete


def inventory_s2_02(root, maps):
    reasons = []
    evidence = {"maps": []}
    if not capability_maps_listable(root):
        return gate("BLOCKED", ["capability_maps_unreadable"])
    paths, incomplete = capability_map_paths(root)
    if incomplete and not paths:
        return gate("BLOCKED", ["capability_maps_unreadable"])
    if not paths:
        return gate("BLOCKED", ["no_capability_maps"])
    blocked = False
    for path in paths:
        rel = path.relative_to(root).as_posix()
        try:
            raw = read_bounded(path, root)
        except InputError:
            evidence["maps"].append({
                "path": rel,
                "sha256": None,
                "exit_code": 5,
                "findings": ["map_unreadable"],
            })
            blocked = True
            continue
        try:
            parsed_map = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, RecursionError):
            parsed_map = None
        if parsed_map is not None and json_depth_exceeds(parsed_map):
            evidence["maps"].append({
                "path": rel,
                "sha256": sha256_bytes(raw),
                "exit_code": 5,
                "findings": ["map_unreadable"],
            })
            blocked = True
            continue
        code, out = maps.assess_capability_map(raw, None, None, None)
        parsed = json.loads(out)
        findings = sorted({item["finding"] for item in parsed.get("findings", [])})
        # map_coverage exit 5 returns INPUT_ERROR without a findings list.
        # An empty findings list would hide that the map was not assessed.
        if code == 5 and not findings:
            findings = ["map_input_error"]
        evidence["maps"].append({
            "path": rel,
            "sha256": sha256_bytes(raw),
            "exit_code": code,
            "findings": findings,
        })
        if code != 0:
            blocked = True
    if incomplete:
        reasons.append("capability_maps_unreadable")
        blocked = True
    if blocked:
        reasons.append("capability_maps_not_independently_rerun")
        reasons.append("measured_source_or_receipt_missing")
        return gate("BLOCKED", reasons, evidence)
    reasons.append("independent_full_rerun_not_tested")
    return gate("NOT_TESTED", reasons, evidence)


def inventory_s2_03(root):
    reasons = ["detector_independent_review_not_tested", "ls6_ls9_ls10_not_tested"]
    evidence = {}
    detect = root / "capabilities" / "loop_closure" / "detect.py"
    history = root / "control" / "loop_status" / "history.py"
    if not is_regular_public_file(root, detect) or not is_regular_public_file(root, history):
        return gate("BLOCKED", ["detector_component_absent"])
    try:
        detect_raw = read_bounded(detect, root)
        history_raw = read_bounded(history, root)
    except InputError:
        return gate("BLOCKED", ["detector_component_unreadable"])
    evidence["loop_closure_detect_sha256"] = sha256_bytes(detect_raw)
    evidence["loop_status_history_sha256"] = sha256_bytes(history_raw)
    readme = root / "capabilities" / "loop_closure" / "README.md"
    if is_regular_public_file(root, readme):
        try:
            raw = read_bounded(readme, root)
        except InputError:
            reasons.append("loop_closure_readme_unreadable")
        else:
            evidence["loop_closure_readme_sha256"] = sha256_bytes(raw)
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                reasons.append("loop_closure_readme_not_utf8")
            else:
                if "LS-6" in text and "仍未实现" in text:
                    reasons.append("loop_closure_records_ls6_unimplemented")
    return gate("NOT_TESTED", reasons, evidence)


def inventory_s2_04(root):
    reasons = ["real_correction_loop_not_tested", "closed_ticket_registry_absent"]
    proto = root / "capabilities" / "maintenance_prototype"
    evidence = {"maintenance_prototype_present": is_real_public_dir(root, proto)}
    if is_real_public_dir(root, proto):
        reasons.append("synthetic_prototype_is_not_real_c_loop")
    return gate("NOT_TESTED", reasons, evidence)


def inventory_s2_05(root):
    reasons = ["qualified_real_task_streak_not_tested", "fixture_ledger_does_not_count"]
    evidence = {"streak": 0, "fixture_ledgers_present": []}
    for rel in FIXTURE_LEDGERS:
        if is_regular_public_file(root, root / rel):
            evidence["fixture_ledgers_present"].append(rel)
    real = [rel for rel in REAL_LEDGER_CANDIDATES if is_regular_public_file(root, root / rel)]
    evidence["real_ledger_candidates_present"] = real
    if real:
        reasons.append("real_ledger_present_but_events_not_authenticated_here")
        return gate("NOT_TESTED", reasons, evidence)
    reasons.append("real_qualified_task_ledger_absent")
    return gate("NOT_TESTED", reasons, evidence)


def inventory_s2_06(root):
    reasons = [
        "authenticated_business_receipts_absent",
        "producer_verifier_separation_not_tested_on_real_tasks",
    ]
    identity = root / "capabilities" / "message_identity" / "check.py"
    evidence = {"message_identity_present": is_regular_public_file(root, identity)}
    if is_regular_public_file(root, identity):
        reasons.append("adapter_present_is_not_real_sender_evidence")
    return gate("NOT_TESTED", reasons, evidence)


def inventory_s2_07(root):
    """Find reserved directory names, including names reached through a directory symlink.

    Only directory names are read. Challenge file bytes are not opened.
    """
    reasons = ["hidden_challenges_held_outside_this_repo"]
    leaked = []
    incomplete = []
    seen = set()
    visited_dirs = 0
    visited_entries = 0
    stack = [(os.fspath(root), "")]
    while stack:
        directory, prefix = stack.pop()
        try:
            real = os.path.realpath(directory)
        except OSError:
            incomplete.append(prefix or ".")
            continue
        if real in seen:
            continue
        seen.add(real)
        visited_dirs += 1
        if visited_dirs > MAX_CHALLENGE_SCAN_DIRS:
            incomplete.append(prefix or ".")
            break
        try:
            iterator = os.scandir(directory)
        except OSError:
            incomplete.append(prefix or ".")
            continue
        stop = False
        try:
            # 按项消费 scandir，预算用尽即停，避免先把整目录装进内存。
            for entry in iterator:
                visited_entries += 1
                if visited_entries > MAX_CHALLENGE_SCAN_ENTRIES:
                    incomplete.append(prefix or ".")
                    stop = True
                    break
                if entry.name == ".git":
                    continue
                rel = entry.name if not prefix else prefix + "/" + entry.name
                try:
                    is_dir = entry.is_dir(follow_symlinks=True)
                except OSError:
                    incomplete.append(rel)
                    continue
                if not is_dir:
                    continue
                try:
                    target_name = os.path.basename(os.path.realpath(entry.path))
                except OSError:
                    incomplete.append(rel)
                    continue
                # 链接自己的名字可以不是保留名；解析后的目标目录名也要核对。
                if entry.name in CHALLENGE_DIR_NAMES or target_name in CHALLENGE_DIR_NAMES:
                    leaked.append(rel)
                    continue
                stack.append((entry.path, rel))
        except OSError:
            incomplete.append(prefix or ".")
        finally:
            iterator.close()
        if stop:
            break
    if leaked or incomplete:
        fail_reasons = []
        evidence = {}
        if leaked:
            fail_reasons.append("reserved_challenge_material_in_repo")
            evidence["paths"] = sorted(leaked)
        if incomplete:
            fail_reasons.append("challenge_scan_incomplete")
            evidence["unreadable"] = sorted(incomplete)
        return gate("FAIL", fail_reasons, evidence)
    reasons.append("three_challenge_rounds_not_tested")
    return gate("NOT_TESTED", reasons)


def inventory_s2_08(root):
    reasons = [
        "human_merge_still_required",
        "platform_apply_readback_not_tested",
        "rollback_path_not_tested_on_real_root",
    ]
    trigger = root / "capabilities" / "durable_trigger"
    evidence = {"durable_trigger_present": is_real_public_dir(root, trigger)}
    if is_real_public_dir(root, trigger):
        reasons.append("tool_present_is_not_verified_rollback")
    return gate("NOT_TESTED", reasons, evidence)


def assess(root, expected_head_sha):
    try:
        root = checked_root(root)
        if not isinstance(expected_head_sha, str) or not HEAD.fullmatch(expected_head_sha):
            raise InputError("expected head sha must be 40 lowercase hex chars")
        actual_head = git_head(root)
        dirty = worktree_dirty(root)
        maps = load_map_coverage()
        gates = {
            "S2-01": inventory_s2_01(root),
            "S2-02": inventory_s2_02(root, maps),
            "S2-03": inventory_s2_03(root),
            "S2-04": inventory_s2_04(root),
            "S2-05": inventory_s2_05(root),
            "S2-06": inventory_s2_06(root),
            "S2-07": inventory_s2_07(root),
            "S2-08": inventory_s2_08(root),
        }
        findings = []
        if actual_head != expected_head_sha:
            findings.append({
                "finding": "stale_head_sha",
                "detail": f"repo {actual_head} expected {expected_head_sha}",
            })
        if dirty:
            findings.append({
                "finding": "dirty_worktree",
                "detail": "working tree differs from HEAD; evidence bytes are worktree bytes",
            })
        for gate_id in GATES:
            status = gates[gate_id]["status"]
            if status != "EVIDENCE_PRESENT":
                findings.append({"finding": "gate_not_satisfied", "detail": f"{gate_id} {status}"})
        findings.sort(key=lambda item: (item["finding"], item["detail"]))
        # Even a complete inventory cannot admit S2. Owner ruling is separate.
        admitted = False
        evidence_complete = all(gates[gate_id]["status"] == "EVIDENCE_PRESENT" for gate_id in GATES)
        if findings:
            code = 1
            result = "NOT_ADMITTED"
        elif evidence_complete:
            code = 0
            result = "PENDING_OWNER_RULING"
        else:
            code = 1
            result = "NOT_ADMITTED"
        body = {
            "schema_version": SCHEMA,
            "head_sha": actual_head,
            "expected_head_sha": expected_head_sha,
            "worktree_dirty": dirty,
            "s2_admitted": admitted,
            "evidence_stage": None,
            "effective_stage": None,
            "gates": gates,
            "findings": findings,
            "result": result,
            "scope": SCOPE,
        }
        return code, canonical(body)
    except Exception as error:
        return 5, canonical({"result": "INPUT_ERROR", "reason": str(error), "s2_admitted": False,
                             "evidence_stage": None, "effective_stage": None})


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    if argv == ["--version"]:
        try:
            digest = sha256_bytes(read_own_bytes())
        except InputError as error:
            print(str(error), file=sys.stderr)
            return 5
        print(f"{VERSION} {digest}")
        return 0
    parser = argparse.ArgumentParser(prog="check.py")
    parser.add_argument("--root", required=True)
    parser.add_argument("--head-sha", required=True)
    try:
        args = parser.parse_args(argv)
    except SystemExit as error:
        return 2 if error.code else 0
    code, out = assess(args.root, args.head_sha)
    sys.stdout.buffer.write(out)
    return code


if __name__ == "__main__":
    sys.exit(main())
