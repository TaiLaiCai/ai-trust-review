"""C6 loop-closure detector v1: verify closure evidence, never the summary.

Cited files are read from a directory. A caller map of file bytes is refused.
Commands are not run, and the supplied output bytes are not a live run.
The expected head must be a commit object in the citation root. No network
and no clock. A report status of "closed" is recorded but never trusted
(it is echoed as status_ignored). Every failure mode found is listed once.
"""
import base64
import hashlib
import html
import json
import os
import re
import stat
import subprocess
import sys
import unicodedata
import urllib.parse
from pathlib import Path

VERSION = "v1"
SCHEMA = "loop-closure/v1"
MAX_BYTES = 1024 * 1024
MAX_STEPS = 64
MAX_JSON_DEPTH = 64
MAX_CITATIONS = 256
MAX_SCAN_BYTES = 64 * 1024 * 1024
SHA = re.compile(r"[0-9a-f]{64}")
ID = re.compile(r"[^\s]{1,128}")


class InputError(ValueError):
    pass


def canonical(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputError("duplicate JSON key")
        result[key] = value
    return result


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


def load(raw, what):
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_BYTES:
        raise InputError(f"expected bounded non-empty {what} bytes")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise InputError(f"invalid {what} JSON bytes") from None
    if json_depth_exceeds(value):
        raise InputError(f"{what} JSON nested too deeply")
    return value


def nonempty(value):
    return isinstance(value, str) and bool(value) and value == value.strip()


# Deleted after NFKC. Other format characters are not removed.
ZERO_WIDTH = frozenset("\u200b\u200c\u200d\u2060\ufeff")


def normalize_name(value):
    """Normalize an agent name for the independence comparison.

    Order: NFKC, delete U+200B/U+200C/U+200D/U+2060/U+FEFF, collapse every
    whitespace run to one ASCII space, strip, casefold. A name that
    normalizes to empty counts as missing. A remaining non-whitespace
    control character (Unicode category Cc) is an input error.
    """
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKC", value)
    text = "".join(ch for ch in text if ch not in ZERO_WIDTH)
    collapsed = []
    pending_space = False
    for ch in text:
        if ch.isspace():
            pending_space = True
            continue
        if pending_space and collapsed:
            collapsed.append(" ")
        pending_space = False
        collapsed.append(ch)
    folded = "".join(collapsed).casefold()
    if any(unicodedata.category(ch) == "Cc" for ch in folded):
        raise InputError("name contains a control character")
    return folded


def _utf8_name(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return None
    if not text.strip():
        return None
    if any(not (ch.isprintable() or ch in "\n\t\r") for ch in text):
        return None
    return text


def _decoded_names(value):
    """Encodings of a whole name. The text is not stored by this function."""
    found = []

    def add(text):
        if isinstance(text, str) and text and text != value and text not in found:
            found.append(text)

    add(html.unescape(value))
    add(urllib.parse.unquote(urllib.parse.unquote(value)))
    stripped = value.strip()
    compact = "".join(stripped.split()).replace("-", "+").replace("_", "/")
    pad = (-len(compact)) % 4
    if (
        re.fullmatch(r"[A-Za-z0-9+/_=-]+", compact)
        and len(compact) >= 4
        and pad != 3
    ):
        try:
            add(_utf8_name(base64.b64decode(compact + ("=" * pad), validate=True)))
        except (ValueError, TypeError):
            pass
    if re.fullmatch(r"[0-9a-fA-F\s]+", stripped) and len(compact) >= 8 and len(compact) % 2 == 0:
        try:
            add(_utf8_name(bytes.fromhex(compact)))
        except ValueError:
            pass
    return found


def name_forms(value):
    """Normalized spellings of a name, including an encoding of the whole name."""
    forms = set()

    def add(text):
        if not isinstance(text, str):
            return
        try:
            key = normalize_name(text)
        except InputError:
            return
        if key:
            forms.add(key)

    add(value)
    if isinstance(value, str):
        for decoded in _decoded_names(value):
            add(decoded)
    return forms


def same_person(left, right):
    """True when two names are the same identity, including an encoded spelling."""
    return bool(name_forms(left) & name_forms(right))


def parse_report(raw):
    report = load(raw, "report")
    if not isinstance(report, dict) or set(report) != {
            "schema_version", "head_sha", "producer", "verifier", "status",
            "loops", "steps"}:
        raise InputError("report fields mismatch")
    if report["schema_version"] != SCHEMA:
        raise InputError("unsupported schema_version")
    for key in ("head_sha",):
        if not isinstance(report[key], str) or not re.fullmatch(r"[0-9a-f]{40}", report[key]):
            raise InputError(f"invalid {key}")
    for key in ("producer", "status"):
        if not nonempty(report[key]):
            raise InputError(f"invalid {key}")
    if not isinstance(report["verifier"], str):
        raise InputError("invalid verifier")
    if not isinstance(report["loops"], list) or not report["loops"] or \
            any(not nonempty(x) for x in report["loops"]) or \
            len({x for x in report["loops"]}) != len(report["loops"]):
        raise InputError("invalid loops")
    steps = report["steps"]
    if not isinstance(steps, list):
        raise InputError("steps must be a list")
    if len(steps) > MAX_STEPS:
        raise InputError("too many steps")
    citations = 0
    for step in steps:
        if not isinstance(step, dict) or set(step) != {
                "id", "command", "exit_code", "output_sha256", "citations"}:
            raise InputError("step fields mismatch")
        if not nonempty(step["id"]) or not ID.fullmatch(step["id"]):
            raise InputError("invalid step id")
        command = step["command"]
        if not isinstance(command, list) or not command or \
                any(not isinstance(a, str) or not a for a in command):
            raise InputError("invalid step command")
        if type(step["exit_code"]) is not int:
            raise InputError("invalid step exit code")
        if not isinstance(step["output_sha256"], str) or not SHA.fullmatch(step["output_sha256"]):
            raise InputError("invalid step output digest")
        if not isinstance(step["citations"], list):
            raise InputError("citations must be a list")
        citations += len(step["citations"])
        if citations > MAX_CITATIONS:
            raise InputError("too many citations")
        for cite in step["citations"]:
            if not isinstance(cite, dict) or set(cite) != {"path", "line", "excerpt"}:
                raise InputError("citation fields mismatch")
            if not nonempty(cite["path"]) or not isinstance(cite["excerpt"], str):
                raise InputError("invalid citation")
            if type(cite["line"]) is not int:
                raise InputError("invalid citation line")
    if len({s["id"] for s in steps}) != len(steps):
        raise InputError("duplicate step id")
    return report


def file_lines(raw, path):
    if not isinstance(raw, bytes):
        raise InputError("file bytes required")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError(f"cited file not utf-8: {path}") from None
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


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


def citation_root(value):
    """Return the citation directory. A symlink root is refused, including a trailing slash or a dot segment."""
    if isinstance(value, dict) or isinstance(value, (bytes, bytearray)):
        raise InputError("caller file bytes are not the cited file")
    try:
        text = os.fspath(value)
    except TypeError:
        raise InputError("citation root is not a directory") from None
    if not isinstance(text, str) or not text:
        raise InputError("citation root is not a directory")
    # lstat("link/") and lstat("link/.") follow the symlink. Strip only a
    # trailing slash or a trailing "." segment. Do not collapse ".." across
    # an ancestor symlink: "link/.." is the parent of the link target.
    stripped = strip_trailing_dot(text)
    try:
        info = os.lstat(stripped)
    except (OSError, TypeError, ValueError):
        raise InputError("citation root is not a directory") from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise InputError("citation root is not a directory")
    return stripped


def read_cited(root, relative):
    """Return file bytes, or None. Symlinks are not followed. The file is not executed."""
    root = citation_root(root)
    if not isinstance(relative, str) or not relative or relative.startswith(("/", "\\")) or "\\" in relative:
        return None
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    current = Path(root)
    for part in parts[:-1]:
        current = current / part
        try:
            info = current.lstat()
        except OSError:
            return None
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            return None
    try:
        fd = os.open(current / parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            return None
        return os.read(fd, info.st_size)
    finally:
        os.close(fd)


def read_own_bytes():
    """Hash only this file. A symlink, FIFO, or other non-regular path is refused."""
    path = __file__
    try:
        info = os.lstat(path)
    except OSError as error:
        raise InputError(f"unreadable detect.py: {error.strerror}") from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise InputError("detect.py must be a regular file")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as error:
        raise InputError(f"unreadable detect.py: {error.strerror}") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise InputError("detect.py must be a regular file")
        chunks = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError as error:
        raise InputError(f"unreadable detect.py: {error.strerror}") from None
    finally:
        os.close(fd)


def commit_object(root, sha):
    """True when git cat-file reports a commit. The object is not checked out."""
    try:
        proc = subprocess.run(
            ["git", "-C", os.fspath(root), "cat-file", "-t", sha],
            capture_output=True, text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0 and proc.stdout.strip() == "commit"


def assess(report_raw, root, outputs, expected_head_sha, previous_loop_ids):
    """Return (exit_code, canonical_json_bytes). 1 findings, 5 input error. This check does not return 0."""
    try:
        report = parse_report(report_raw)
        root = citation_root(root)
        if not isinstance(outputs, dict) or any(not isinstance(k, str) or not isinstance(v, bytes)
                                                for k, v in outputs.items()):
            raise InputError("outputs must map step id to bytes")
        if not isinstance(expected_head_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", expected_head_sha):
            raise InputError("trusted expected head sha (40-hex git commit sha) required")
        if not isinstance(previous_loop_ids, list) or \
                any(not nonempty(x) for x in previous_loop_ids) or \
                len(set(previous_loop_ids)) != len(previous_loop_ids):
            raise InputError("invalid previous loop ids")
        findings = []
        if not report["steps"]:
            findings.append({"finding": "empty_steps",
                             "detail": "closure claim has no steps; a summary status is not evidence"})
        verifier, producer = normalize_name(report["verifier"]), normalize_name(report["producer"])
        if not verifier:
            findings.append({"finding": "verifier_not_independent",
                             "detail": "missing verifier"})
        elif same_person(report["verifier"], report["producer"]):
            shared = sorted(name_forms(report["verifier"]) & name_forms(report["producer"]))
            findings.append({"finding": "verifier_not_independent",
                             "detail": f"verifier {shared[0]!r} equals producer {shared[0]!r}"})
        if report["head_sha"] != expected_head_sha:
            findings.append({"finding": "stale_head_sha",
                             "detail": f"report head {report['head_sha']} != expected {expected_head_sha}"})
        if not commit_object(root, expected_head_sha):
            findings.append({"finding": "head_not_in_repo", "detail": expected_head_sha})
        for loop_id in sorted(set(previous_loop_ids) - set(report["loops"])):
            findings.append({"finding": "history_deleted",
                             "detail": f"previously reported loop absent from current report: {loop_id}"})
        cited = {}
        scanned = 0

        def cited_lines(path):
            nonlocal scanned
            if path in cited:
                return cited[path]
            blob = read_cited(root, path)
            if blob is None:
                cited[path] = None
                return None
            scanned += len(blob)
            if scanned > MAX_SCAN_BYTES:
                raise InputError("cited files exceed scan limit")
            lines = file_lines(blob, path)
            cited[path] = lines
            return lines

        for step in report["steps"]:
            sid = step["id"]
            if step["exit_code"] != 0:
                findings.append({"finding": "step_failed", "detail": f"{sid} exit_code {step['exit_code']}"})
            raw = outputs.get(sid)
            if raw is None:
                findings.append({"finding": "missing_output", "detail": f"no output bytes for {sid}"})
            elif hashlib.sha256(raw).hexdigest() != step["output_sha256"]:
                findings.append({"finding": "output_digest_mismatch", "detail": sid})
            findings.append({
                "finding": "output_not_observed",
                "detail": f"{sid} output bytes were not produced by running the command",
            })
            for cite in step["citations"]:
                path, line, excerpt = cite["path"], cite["line"], cite["excerpt"]
                lines = cited_lines(path)
                if lines is None:
                    findings.append({"finding": "missing_cited_file", "detail": f"{sid} cites absent file {path}"})
                    continue
                if not 1 <= line <= len(lines):
                    findings.append({"finding": "line_out_of_range",
                                     "detail": f"{sid} cites {path}:{line}, file has {len(lines)} lines"})
                elif lines[line - 1] != excerpt:
                    findings.append({"finding": "misquoted_line",
                                     "detail": f"{sid} cites {path}:{line} but the excerpt does not match"})
        code = 0 if not findings else 1
        result = {"schema_version": SCHEMA, "head_sha": report["head_sha"],
                  "loops": sorted(report["loops"]),
                  "status_ignored": report["status"],
                  "findings": findings,
                  "result": "CLOSED_VERIFIED" if code == 0 else "NOT_CLOSED",
                  "command_executed": False,
                  "scope": "report evidence only; cited files are read and commands are not run; no identity authentication or stage changes"}
        return code, canonical(result)
    except Exception as error:
        return 5, canonical({"result": "INPUT_ERROR", "reason": str(error)})


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    if argv == ["--version"]:
        try:
            digest = hashlib.sha256(read_own_bytes()).hexdigest()
        except InputError as error:
            print(str(error), file=sys.stderr)
            return 5
        print(f"{VERSION} {digest}")
        return 0
    print("usage: detect.py --version  (assessment is a library function)", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
