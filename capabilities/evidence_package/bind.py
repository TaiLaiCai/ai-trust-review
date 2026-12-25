#!/usr/bin/env python3
"""Bind a manifest's bytes to one git commit and the CI head that names it.

S2-06 says the candidate, the message, the manifest digest and CI refer to
the same artifact. This tool reads git objects. It does not read the worktree
copy, does not execute manifest bytes, and does not write a stage.

Exit codes:
  0  the commit, the CI head string and the manifest blobs agree.
     A missing message export or check-run file stays NOT_TESTED.
  1  those bytes do not name one artifact
  5  the invocation cannot be read
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify  # noqa: E402

HEX40 = re.compile(r"[0-9a-f]{40}")
HEX64 = re.compile(r"[0-9a-f]{64}")
MAX_BLOB = verify.MAX_FILE_BYTES
MAX_JSON_DEPTH = 64
REGULAR_MODES = {"100644", "100755"}
CHECK_KEYS = {"schema_version", "head_sha", "name", "conclusion"}
EXPORT_RESULT_KEYS = {"capability_scope", "artifact_manifest_sha256", "versions"}


class InputError(ValueError):
    """The commit, manifest or git invocation cannot be read. Exit 5."""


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


def _loads(raw):
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=verify.unique_object)
    except (ValueError, RecursionError) as error:
        raise InputError(f"invalid JSON: {type(error).__name__}") from None
    if json_depth_exceeds(value):
        raise InputError("JSON nested too deeply")
    return value


def _sha40(value, what):
    if not isinstance(value, str) or HEX40.fullmatch(value) is None:
        raise InputError(f"{what} must be 40 lowercase hex")
    return value


def _read_regular(path, limit):
    """Read one regular file. A symlink is an error, not a followed target."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        raise InputError(f"unreadable {path}: {error.strerror}") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise InputError(f"not a regular file: {path}")
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            raw = stream.read(limit + 1)
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) > limit:
        raise InputError(f"{path} exceeds size limit")
    return raw


def read_manifest_file(path):
    raw = _read_regular(path, verify.MAX_MANIFEST)
    obj = _loads(raw)
    if not isinstance(obj, dict) or set(obj) != {"schema_version", "artifacts"}:
        raise InputError("manifest fields mismatch")
    if obj["schema_version"] != "evidence-package/v1":
        raise InputError("unknown manifest schema")
    artifacts = obj["artifacts"]
    if not isinstance(artifacts, list) or not 1 <= len(artifacts) <= verify.MAX_FILES:
        raise InputError("expected 1..1024 artifacts")
    seen = set()
    entries = []
    for item in artifacts:
        if not isinstance(item, dict) or set(item) != {"path", "sha256"}:
            raise InputError("each artifact needs path and sha256 only")
        try:
            verify.relative_parts(item["path"])
        except verify.InvalidManifest as error:
            raise InputError(str(error)) from None
        if item["path"] in seen:
            raise InputError("duplicate artifact path")
        seen.add(item["path"])
        if not isinstance(item["sha256"], str) or HEX64.fullmatch(item["sha256"]) is None:
            raise InputError("sha256 must be 64 lowercase hex")
        entries.append({"path": item["path"], "sha256": item["sha256"]})
    return raw, entries


def _git(repo, args):
    try:
        proc = subprocess.run(
            ["git", "--no-replace-objects", "-C", str(repo), "--no-optional-locks", *args],
            capture_output=True, timeout=15,
            env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1",
                 "GIT_CONFIG_GLOBAL": os.devnull, "GIT_PAGER": "cat"},
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise InputError(f"git failed: {type(error).__name__}") from None
    return proc


def _commit_exists(repo, commit):
    proc = _git(repo, ["cat-file", "-t", commit])
    if proc.returncode != 0:
        return False
    return proc.stdout.strip() == b"commit"


def _blob(repo, commit, path, remaining):
    """Return (problem, sha256, size) for one path at commit."""
    listed = _git(repo, ["ls-tree", "-z", commit, "--", path])
    if listed.returncode != 0:
        raise InputError("git ls-tree failed")
    records = [row for row in listed.stdout.split(b"\0") if row]
    if not records:
        return "missing_at_commit", None, None
    if len(records) != 1:
        return "not_a_regular_blob", None, None
    try:
        meta, name = records[0].split(b"\t", 1)
        mode, kind, oid = meta.split(b" ")
    except ValueError:
        raise InputError("git ls-tree record is unreadable") from None
    if name.decode("utf-8", "replace") != path or kind != b"blob":
        return "not_a_regular_blob", None, None
    if mode.decode("ascii", "replace") not in REGULAR_MODES:
        return "not_a_regular_blob", None, None
    sized = _git(repo, ["cat-file", "-s", oid.decode("ascii")])
    if sized.returncode != 0:
        raise InputError("git cat-file blob failed")
    try:
        blob_size = int(sized.stdout.strip())
    except ValueError:
        raise InputError("git cat-file blob failed") from None
    if blob_size > MAX_BLOB:
        raise InputError("blob exceeds size limit")
    if blob_size > remaining:
        raise InputError("blob total exceeds size limit")
    blob = _git(repo, ["cat-file", "blob", oid.decode("ascii")])
    if blob.returncode != 0:
        raise InputError("git cat-file blob failed")
    if len(blob.stdout) > MAX_BLOB:
        raise InputError("blob exceeds size limit")
    return None, hashlib.sha256(blob.stdout).hexdigest(), len(blob.stdout)


def _check_run(path, commit):
    raw = _read_regular(path, verify.MAX_MANIFEST)
    obj = _loads(raw)
    if not isinstance(obj, dict) or set(obj) != CHECK_KEYS:
        raise InputError("check-run fields mismatch")
    if obj["schema_version"] != "ci-head-binding/v1":
        raise InputError("unknown check-run schema")
    _sha40(obj["head_sha"], "check-run head_sha")
    if not isinstance(obj["name"], str) or not obj["name"].strip():
        raise InputError("check-run name must be a non-empty string")
    if not isinstance(obj["conclusion"], str) or not obj["conclusion"].strip():
        raise InputError("check-run conclusion must be a non-empty string")
    if obj["head_sha"] != commit:
        return "MISMATCH"
    return "NOT_TESTED"


def _message(path, manifest_sha):
    """Compare the export's result digest. The body is not a binding."""
    raw = _read_regular(path, verify.MAX_MANIFEST)
    obj = _loads(raw)
    if not isinstance(obj, dict) or obj.get("schema_version") != "message-export/v1":
        raise InputError("message export schema mismatch")
    result = obj.get("result")
    if result is None:
        return "NOT_TESTED"
    if not isinstance(result, dict) or not EXPORT_RESULT_KEYS <= set(result):
        raise InputError("message export result fields mismatch")
    digest = result["artifact_manifest_sha256"]
    if not isinstance(digest, str) or HEX64.fullmatch(digest) is None:
        raise InputError("message artifact_manifest_sha256 must be 64 lowercase hex")
    if digest != manifest_sha:
        return "MISMATCH"
    return "NOT_TESTED"


def assess(repo, commit, ci_head, manifest_path, check_run_path=None, message_path=None):
    commit = _sha40(commit, "commit")
    ci_head = _sha40(ci_head, "ci_head")
    raw, entries = read_manifest_file(manifest_path)
    manifest_sha = hashlib.sha256(raw).hexdigest()
    findings = []
    if commit != ci_head:
        findings.append({"finding": "head_mismatch", "detail": "commit_sha != ci_head_sha"})
    if not _commit_exists(repo, commit):
        findings.append({"finding": "commit_not_in_repo", "detail": "absent"})
    else:
        total = 0
        for item in entries:
            problem, actual, size = _blob(
                repo, commit, item["path"], verify.MAX_TOTAL_BYTES - total)
            if size is not None:
                total += size
            if problem:
                findings.append({"finding": problem, "detail": item["path"]})
            elif actual != item["sha256"]:
                findings.append({"finding": "blob_mismatch", "detail": item["path"]})
    ci_run = "NOT_TESTED"
    if check_run_path is not None:
        ci_run = _check_run(check_run_path, commit)
        if ci_run == "MISMATCH":
            findings.append({"finding": "ci_run_mismatch", "detail": "head_sha"})
        findings.append({
            "finding": "ci_run_not_observed",
            "detail": "check-run file is not a GitHub check run",
        })
    message = "NOT_TESTED"
    if message_path is not None:
        message = _message(message_path, manifest_sha)
        if message == "MISMATCH":
            findings.append({"finding": "message_manifest_mismatch", "detail": "artifact_manifest_sha256"})
        findings.append({
            "finding": "message_not_observed",
            "detail": "message-export file is not a platform message",
        })
    report = {
        "schema_version": "same-artifact/v1",
        "commit_sha": commit,
        "ci_head_sha": ci_head,
        "manifest_sha256": manifest_sha,
        "same_bytes": not findings,
        "findings": findings,
        "ci_run_binding": ci_run,
        "message_binding": message,
        "s2_06": "NOT_TESTED",
        "executed_manifest_commands": False,
    }
    return (0 if not findings else 1), report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--ci-head", required=True)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--check-run", type=Path)
    parser.add_argument("--message-export", type=Path)
    args = parser.parse_args(argv)
    try:
        code, report = assess(
            args.repo, args.commit, args.ci_head, args.manifest,
            args.check_run, args.message_export)
    except InputError as error:
        report, code = {"schema_version": "same-artifact/v1", "result": "INPUT_ERROR",
                        "reason": str(error), "s2_06": "NOT_TESTED"}, 5
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
