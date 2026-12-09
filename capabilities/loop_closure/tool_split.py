#!/usr/bin/env python3
"""S1-04 / T0-C: skill text and the external CLI are separate checks.

The CLI is observed by looking it up on PATH. The lookup does not run the
file. A caller's claim that the tool is installed is not that observation.
Finding the file does not make the capability executable. Exit 0 is not a
stage.
"""
import argparse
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
SCOPE = (
    "PATH lookup only; the file is read and not executed; whitespace is empty; "
    "a no-op script is not a mounted tool; "
    "a skill sentence that claims "
    "the tool is installed is not that lookup; exit 0 is not a stage change "
    "and does not make the capability executable"
)


def _load_map():
    path = Path(__file__).resolve().with_name("map_coverage.py")
    spec = importlib.util.spec_from_file_location("loop_closure_map_for_tool", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_MAP = _load_map()
InputError = _MAP.InputError
load_json = _MAP.load_json
canonical = _MAP.canonical


def text(value):
    return isinstance(value, str) and bool(value.strip())


_DIM = None


def _dimensions():
    global _DIM
    if _DIM is None:
        path = Path(__file__).resolve().with_name("business_dimensions.py")
        spec = importlib.util.spec_from_file_location("loop_closure_dimensions_for_tool", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _DIM = module
    return _DIM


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


def script_noop(name, raw):
    """True when a PATH file is only a no-op script. A binary is not judged."""
    if not raw or b"\0" in raw[:4096]:
        return False
    checker = _dimensions()
    if checker.file_is_noop(name, raw):
        return True
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return False
    lines = text.splitlines()
    first = lines[0] if lines else ""
    if not first.startswith("#!"):
        return False
    if "python" in first:
        return checker.file_is_noop("tool.py", raw)
    if "sh" in first or "bash" in first:
        return checker._shell_noop(raw)
    return False


def content_blank(path):
    """True when the regular file has no bytes besides whitespace. Not executed."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None
        total = 0
        while total <= MAX_CLI:
            chunk = os.read(fd, 65536)
            if not chunk:
                return True
            total += len(chunk)
            if chunk.strip():
                return False
        return True
    finally:
        os.close(fd)


def on_path(name):
    """Return found, empty, or missing for one PATH segment.

    A symlink is followed only to see the target. An empty executable, or one
    whose bytes are only whitespace, is not a mounted tool. The file is not
    executed.
    """
    if not isinstance(name, str) or NAME.fullmatch(name) is None:
        raise InputError("cli_name must be one PATH segment")
    saw_empty = False
    saw_noop = False
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if not directory:
            continue
        candidate = os.path.join(directory, name)
        try:
            info = os.stat(candidate, follow_symlinks=True)
        except OSError:
            continue
        if stat.S_ISREG(info.st_mode) and info.st_mode & 0o111:
            if info.st_size == 0:
                saw_empty = True
                continue
            raw = content_bytes(candidate)
            if raw is None:
                continue
            if not raw.strip():
                saw_empty = True
                continue
            if script_noop(name, raw):
                saw_noop = True
                continue
            return "found"
    if saw_noop:
        return "noop"
    return "empty" if saw_empty else "missing"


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
    except Exception as error:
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
    sys.stdout.buffer.write(b"\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
