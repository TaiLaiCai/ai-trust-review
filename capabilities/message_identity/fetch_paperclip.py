#!/usr/bin/env python3
"""Read-only Paperclip export for the C4 identity adapter.

Fetches one issue and one of its comments through the platform API and writes
the frozen `message-export/v1` document. Read-only: only GET requests, and the
API key is read from the environment and never written to disk or printed.

What the platform must prove, and what the caller may not assert:

  * `company_id` is taken from the platform's own objects (the issue and the
    comment each carry `companyId`). A caller-supplied `--company-id` is only
    a cross-check: if it disagrees with the platform, the export is refused.
  * `platform_build` is taken from the platform's own `/health` version.
  * `instance_id` is an operator-declared scope label. The platform API
    exposes no instance identifier, so this value is NOT platform-proven. It
    only separates scopes and must agree between config and export; no trust
    decision rests on it.

Exit codes:
  0 the export was written
  2 usage error
  5 platform error, missing comment, or a response that is not the expected shape
"""
import argparse
import hashlib
import json
import os
import stat
import sys
import urllib.error
import urllib.request

VERSION = "v1"
EXPORT_SCHEMA = "message-export/v1"
MAX_BODY_BYTES = 256 * 1024
MAX_RESULT_BYTES = 256 * 1024
MAX_PLATFORM_BYTES = 256 * 1024
MAX_JSON_DEPTH = 64
DEFAULT_BASE_URL = "http://127.0.0.1:3100/api"
TIMEOUT_SECONDS = 30

REQUIRED_MESSAGE_FIELDS = ("id", "authorType", "authorAgentId", "authorUserId",
                            "onBehalfOfUserId", "createdByRunId", "createdAt",
                            "deletedAt", "body")
REQUIRED_ISSUE_FIELDS = ("id", "identifier", "assigneeAgentId", "responsibleUserId")


class PlatformError(RuntimeError):
    pass


def json_depth_exceeds(value, limit=MAX_JSON_DEPTH):
    stack = [(value, 1)]
    while stack:
        current, depth = stack.pop()
        if depth > limit:
            return True
        if isinstance(current, dict):
            stack.extend((item, depth + 1) for item in current.values())
        elif isinstance(current, list):
            stack.extend((item, depth + 1) for item in current)
    return False


def read_own_bytes():
    """Hash only this file. A symlink, FIFO, or other non-regular path is refused."""
    path = __file__
    try:
        mode = os.lstat(path).st_mode
    except OSError as error:
        raise PlatformError(f"unreadable fetch_paperclip.py: {error.strerror}") from None
    if stat.S_ISLNK(mode):
        raise PlatformError("fetch_paperclip.py must not be a symbolic link")
    if not stat.S_ISREG(mode):
        raise PlatformError("fetch_paperclip.py must be a regular file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError as error:
        raise PlatformError(f"unreadable fetch_paperclip.py: {error.strerror}") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise PlatformError("fetch_paperclip.py must be a regular file")
        chunks = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError as error:
        raise PlatformError(f"unreadable fetch_paperclip.py: {error.strerror}") from None
    finally:
        os.close(fd)


def read_regular_bytes(path, label):
    """Read one caller-named file. The last component must be a regular file.

    Parent directories stay caller-selected: on some hosts /tmp and /var are
    symlinks, so refusing every ancestor would reject ordinary paths.
    """
    path = os.fspath(path)
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        raise PlatformError(f"{label} not found") from None
    except OSError as error:
        raise PlatformError(f"cannot read {label}: {error.strerror}") from None
    if stat.S_ISLNK(mode):
        raise PlatformError(f"refusing symlink {label} path")
    if not stat.S_ISREG(mode):
        raise PlatformError(f"{label} path must be a regular file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError as error:
        raise PlatformError(f"cannot read {label}: {error.strerror}") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise PlatformError(f"{label} path must be a regular file")
        chunks = []
        remaining = MAX_RESULT_BYTES + 1
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
    finally:
        os.close(fd)
    if len(raw) > MAX_RESULT_BYTES:
        raise PlatformError(f"{label} exceeds 256 KiB")
    return raw


def write_regular_bytes(path, payload):
    """Write one caller-named file. The last component must be absent or a regular file."""
    path = os.fspath(path)
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        mode = None
    except OSError as error:
        raise PlatformError(f"cannot write output: {error.strerror}") from None
    if mode is not None:
        if stat.S_ISLNK(mode):
            raise PlatformError("refusing symlink output path")
        if not stat.S_ISREG(mode):
            raise PlatformError("output path must be a regular file")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o644)
    except OSError as error:
        raise PlatformError(f"cannot write output: {error.strerror}") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise PlatformError("output path must be a regular file")
        view = memoryview(payload)
        while view:
            written = os.write(fd, view)
            view = view[written:]
    finally:
        os.close(fd)


def _get(url, api_key, timeout=TIMEOUT_SECONDS):
    request = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_PLATFORM_BYTES + 1)
    except urllib.error.HTTPError as error:
        raise PlatformError(f"platform returned HTTP {error.code} for {url}") from None
    except urllib.error.URLError as error:
        raise PlatformError(f"platform unreachable: {error.reason}") from None
    except TimeoutError:
        raise PlatformError("platform request timed out") from None
    if len(raw) > MAX_PLATFORM_BYTES:
        raise PlatformError("platform response exceeds 256 KiB")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except RecursionError:
        raise PlatformError("platform response is nested too deeply") from None
    except (UnicodeDecodeError, ValueError) as error:
        raise PlatformError(f"platform response is not JSON: {type(error).__name__}") from None
    if json_depth_exceeds(payload):
        raise PlatformError("platform response is nested too deeply")
    return payload


def fetch_platform_build(base_url, api_key):
    """The platform's own build id. Never taken from the caller."""
    payload = _get(f"{base_url}/health", api_key)
    if not isinstance(payload, dict):
        raise PlatformError("health response is not an object")
    build = payload.get("version")
    if not isinstance(build, str) or not build.strip():
        raise PlatformError("health response lacks a version")
    return build.strip()


def fetch_issue(base_url, api_key, issue_id):
    payload = _get(f"{base_url}/issues/{issue_id}", api_key)
    if not isinstance(payload, dict):
        raise PlatformError("issue response is not an object")
    for field in REQUIRED_ISSUE_FIELDS:
        if field not in payload:
            raise PlatformError(f"issue response lacks {field}")
    company_id = payload.get("companyId")
    if not isinstance(company_id, str) or not company_id.strip():
        raise PlatformError("issue response lacks companyId")
    return payload


def fetch_comment(base_url, api_key, issue_id, comment_id):
    payload = _get(f"{base_url}/issues/{issue_id}/comments", api_key)
    if not isinstance(payload, list):
        raise PlatformError("comments response is not a list")
    for comment in payload:
        if isinstance(comment, dict) and comment.get("id") == comment_id:
            for field in REQUIRED_MESSAGE_FIELDS:
                if field not in comment:
                    raise PlatformError(f"comment response lacks {field}")
            return comment
    raise PlatformError(f"comment {comment_id} not found on issue {issue_id}")


def build_export(issue, comment, adapter, instance_id, platform_build, company_id=None,
                 result=None):
    """Assemble the frozen export. `company_id` is platform-derived."""
    body = comment.get("body")
    if not isinstance(body, str):
        raise PlatformError("comment body is not a string")
    if len(body.encode("utf-8")) > MAX_BODY_BYTES:
        raise PlatformError("comment body exceeds size limit")

    issue_company = issue.get("companyId")
    comment_company = comment.get("companyId")
    if not isinstance(comment_company, str) or not comment_company.strip():
        raise PlatformError("comment response lacks companyId")
    if comment_company != issue_company:
        raise PlatformError(
            "issue and comment report different companies: "
            f"{issue_company!r} and {comment_company!r}")
    if company_id is not None and company_id != issue_company:
        raise PlatformError(
            f"requested company {company_id!r} differs from the platform's {issue_company!r}")

    export = {
        "schema_version": EXPORT_SCHEMA,
        "adapter": adapter,
        "instance_id": instance_id,
        "company_id": issue_company,
        "platform_build": platform_build,
        "issue": {
            "id": issue["id"],
            "identifier": issue["identifier"],
            "assignee_agent_id": issue.get("assigneeAgentId"),
            "responsible_user_id": issue.get("responsibleUserId"),
        },
        "message": {
            "id": comment["id"],
            "author_type": comment["authorType"],
            "author_agent_id": comment.get("authorAgentId"),
            "author_user_id": comment.get("authorUserId"),
            "on_behalf_of_user_id": comment.get("onBehalfOfUserId"),
            "created_by_run_id": comment.get("createdByRunId"),
            "created_at": comment["createdAt"],
            "deleted_at": comment.get("deletedAt"),
            "body": body,
        },
    }
    if result is not None:
        export["result"] = result
    return export


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="store_true",
                        help="print version and the sha256 of this file, then exit 0")
    parser.add_argument("--base-url", default=os.environ.get("PAPERCLIP_API_URL", DEFAULT_BASE_URL),
                        help="platform API base URL (default: $PAPERCLIP_API_URL)")
    parser.add_argument("--issue-id")
    parser.add_argument("--comment-id")
    parser.add_argument("--adapter", help="adapter name recorded in the export")
    parser.add_argument("--instance-id",
                        help="operator-declared scope label; the platform exposes no instance id")
    parser.add_argument("--company-id",
                        help="optional cross-check; the platform's own companyId always wins")
    parser.add_argument("--out", help="path of the export document to write")
    parser.add_argument("--result", help="optional JSON file with capability_scope, "
                                         "artifact_manifest_sha256 and versions")
    args = parser.parse_args(argv)
    # --version answers on its own, so it is handled before the required
    # arguments are checked.
    if args.version:
        try:
            digest = hashlib.sha256(read_own_bytes()).hexdigest()
        except PlatformError as error:
            print(json.dumps({"result": "INPUT_ERROR", "reason": str(error)},
                             ensure_ascii=False))
            return 5
        print(f"{VERSION} {digest}")
        return 0

    missing = [name for name, value in (("--issue-id", args.issue_id),
                                        ("--comment-id", args.comment_id),
                                        ("--adapter", args.adapter),
                                        ("--instance-id", args.instance_id),
                                        ("--out", args.out)) if not value]
    if missing:
        parser.error("the following arguments are required: " + ", ".join(missing))

    api_key = os.environ.get("PAPERCLIP_API_KEY")
    if not api_key:
        print(json.dumps({"result": "INPUT_ERROR", "reason": "PAPERCLIP_API_KEY is not set"}))
        return 5
    base_url = args.base_url.rstrip("/")
    if not base_url.endswith("/api"):
        base_url += "/api"
    try:
        platform_build = fetch_platform_build(base_url, api_key)
        issue = fetch_issue(base_url, api_key, args.issue_id)
        comment = fetch_comment(base_url, api_key, args.issue_id, args.comment_id)
        result = None
        if args.result:
            raw = read_regular_bytes(args.result, "result")
            try:
                result = json.loads(raw.decode("utf-8"))
            except RecursionError:
                raise PlatformError("result JSON is nested too deeply") from None
            if json_depth_exceeds(result):
                raise PlatformError("result JSON is nested too deeply")
        export = build_export(issue, comment, args.adapter, args.instance_id,
                              platform_build, args.company_id, result)
        payload = (json.dumps(export, ensure_ascii=False, sort_keys=True, indent=2)
                   + "\n").encode("utf-8")
        write_regular_bytes(args.out, payload)
    except PlatformError as error:
        print(json.dumps({"result": "INPUT_ERROR", "reason": str(error)}, ensure_ascii=False))
        return 5
    except (OSError, ValueError, UnicodeDecodeError, RecursionError) as error:
        print(json.dumps({"result": "INPUT_ERROR", "reason": f"{type(error).__name__}: {error}"},
                         ensure_ascii=False))
        return 5
    print(json.dumps({"result": "OK", "out": args.out,
                      "sha256": hashlib.sha256(payload).hexdigest(),
                      "message_id": export["message"]["id"],
                      "author_type": export["message"]["author_type"],
                      "company_id": export["company_id"],
                      "platform_build": export["platform_build"]},
                     ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
