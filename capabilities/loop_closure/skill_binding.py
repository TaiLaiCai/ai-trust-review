"""S1-01 / S1-03 skill binding (skill-binding/v2).

A file on disk or a global install is not this profile's skill_view.
A profile_session claim is checked by reading the named regular file.
A matching hash is still not a session. After a reset, the same profile
id cannot be reused. This function does not open a session and does not
execute the file. skill_view stays NOT_TESTED. Exit 0 is not a stage.
"""
import hashlib
import importlib.util
import os
import re
import stat
from pathlib import Path

DISCOVERY = frozenset({"profile_session", "global_install", "file_exists"})
KEYS = frozenset({
    "schema_version", "bot_id", "profile_id", "previous_profile_id", "reset",
    "skill_load_name", "skill_path", "skill_file_sha256", "discovery",
})
SHA = re.compile(r"[0-9a-f]{64}")
SCOPE = (
    "skill file bytes are read and not executed; a matching hash is not a "
    "session skill_view; skill_view is NOT_TESTED; exit 0 is not a stage change"
)


def _load_map():
    path = Path(__file__).resolve().with_name("map_coverage.py")
    spec = importlib.util.spec_from_file_location("loop_closure_map_for_skill", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_MAP = _load_map()
InputError = _MAP.InputError
load_json = _MAP.load_json
canonical = _MAP.canonical


def text(value):
    return isinstance(value, str) and bool(value.strip())


def observe_file(root, relative):
    """Return (kind, sha256 or None). kind is absent, not_regular, or file.

    The path must be relative. Symlinks are not followed. The file is not executed.
    """
    if not isinstance(relative, str) or not relative or relative.startswith(("/", "\\")) or "\\" in relative:
        raise InputError("skill_path must be a relative path")
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise InputError("skill_path must be a relative path")
    current = Path(root)
    for part in parts[:-1]:
        current = current / part
        try:
            info = current.lstat()
        except OSError:
            return "absent", None
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            return "not_regular", None
    try:
        fd = os.open(current / parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return "absent", None
    except OSError:
        return "not_regular", None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return "not_regular", None
        digest = hashlib.sha256()
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            digest.update(chunk)
        return "file", digest.hexdigest()
    finally:
        os.close(fd)


def assess_skill_binding(record_raw, root=None):
    """Return (exit_code, canonical_json_bytes). 0 / 1 / 5."""
    try:
        document = load_json(record_raw, "skill binding")
        if not isinstance(document, dict) or set(document) != KEYS:
            raise InputError("skill binding fields mismatch")
        if document["schema_version"] != "skill-binding/v2":
            raise InputError("unsupported skill binding schema_version")
        if document["discovery"] not in DISCOVERY:
            raise InputError("discovery must be profile_session, global_install, or file_exists")
        if type(document["reset"]) is not bool:
            raise InputError("reset must be boolean")
        previous = document["previous_profile_id"]
        if previous is not None and not text(previous):
            raise InputError("previous_profile_id must be null or a non-empty string")
        findings = []
        if document["discovery"] != "profile_session":
            findings.append({"finding": "not_this_profile", "detail": document["discovery"]})
        if not text(document["bot_id"]):
            findings.append({"finding": "missing_bot_id", "detail": "bot_id"})
        if not text(document["profile_id"]):
            findings.append({"finding": "missing_profile_id", "detail": "profile_id"})
        if document["reset"]:
            if previous is None:
                findings.append({"finding": "missing_previous_profile", "detail": "previous_profile_id"})
            elif previous == document["profile_id"]:
                findings.append({"finding": "reused_profile", "detail": document["profile_id"]})
        elif previous is not None:
            findings.append({"finding": "reset_not_recorded", "detail": "previous_profile_id"})
        observed = None
        if document["discovery"] == "profile_session":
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
    except Exception as error:
        return 5, canonical({
            "result": "INPUT_ERROR",
            "reason": str(error),
            "skill_view": "NOT_TESTED",
        })
