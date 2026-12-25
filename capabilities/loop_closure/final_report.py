#!/usr/bin/env python3
"""Keep the five review fields separate.

evidence_stage, effective_stage, conservative_work_mode, enforcement and
decision do not stand in for each other. Working in the stage-1 way does not
fill evidence_stage. A config, file or skill PASS does not count a streak.
A report boolean is not a qualified business event. A PASS in the decision
or in any layer is not an observation this tool made. This tool does not
write either stage.

Exit codes: 0 the report keeps the fields apart; 1 it collapses them; 5 the
report cannot be read.
"""
import argparse
import json
import os
from pathlib import Path
import stat
import sys

MAX_BYTES = 1024 * 1024
MAX_JSON_DEPTH = 64
VERDICTS = ("PASS", "FAIL", "NOT_TESTED", "BLOCKED", "CONFLICT")
ENFORCEMENT = ("enforced", "text_only", "unknown")
LAYERS = ("配置", "文件一致", "技能发现", "业务合格", "安装", "运行", "阶段资格", "生效核验")
LAYER_KEYS = ("config", "files", "skill", "business")
KEYS = {
    "schema_version", "evidence_stage", "effective_stage", "conservative_work_mode",
    "enforcement", "decision", "decision_layer", "layers", "counts_streak",
    "upgrade_claimed", "apply_readback_ref", "gates_missing",
}


class InputError(ValueError):
    """The report cannot be read. Exit 5."""


def _pairs(seq):
    keys = [key for key, _ in seq]
    if len(keys) != len(set(keys)):
        raise InputError("duplicate key")
    return dict(seq)


def _stage(value, label):
    if value is None:
        return
    if type(value) is not int or value < 1:
        raise InputError(f"{label} must be null or a positive integer")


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


def load_report(raw):
    if len(raw) > MAX_BYTES:
        raise InputError("report exceeds size limit")
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise InputError(f"report is not JSON: {type(error).__name__}") from None
    if _json_depth_exceeds(document):
        raise InputError("report JSON nested too deeply")
    if not isinstance(document, dict) or set(document) != KEYS:
        raise InputError("report keys must be the final-report/v1 set")
    if document["schema_version"] != "final-report/v1":
        raise InputError("schema_version must be final-report/v1")
    _stage(document["evidence_stage"], "evidence_stage")
    _stage(document["effective_stage"], "effective_stage")
    mode = document["conservative_work_mode"]
    if type(mode) is not int or mode < 1:
        raise InputError("conservative_work_mode must be a positive integer")
    if document["enforcement"] not in ENFORCEMENT:
        raise InputError("enforcement must be enforced, text_only, or unknown")
    if not isinstance(document["decision"], str):
        raise InputError("decision must be a string")
    if document["decision_layer"] not in LAYERS:
        raise InputError("decision_layer is not one of the review layers")
    layers = document["layers"]
    if not isinstance(layers, dict) or set(layers) != set(LAYER_KEYS):
        raise InputError("layers must be config, files, skill, and business")
    for name, verdict in layers.items():
        if not isinstance(verdict, str):
            raise InputError(f"layers.{name} must be a string")
    if type(document["counts_streak"]) is not bool or type(document["upgrade_claimed"]) is not bool:
        raise InputError("counts_streak and upgrade_claimed must be boolean")
    ref = document["apply_readback_ref"]
    if ref is not None and not (isinstance(ref, str) and ref.strip()):
        raise InputError("apply_readback_ref must be null or a non-empty string")
    missing = document["gates_missing"]
    if not isinstance(missing, list) or not all(isinstance(item, str) and item.strip() for item in missing):
        raise InputError("gates_missing must be a list of non-empty strings")
    return document


def assess(raw):
    document = load_report(raw)
    findings = []
    if document["decision"] not in VERDICTS:
        findings.append("not_a_final_verdict")
    for name, verdict in document["layers"].items():
        if verdict not in VERDICTS:
            findings.append("not_a_final_verdict")
            break
    if document["evidence_stage"] is not None:
        findings.append("stage_not_verified_here")
        if document["evidence_stage"] == document["conservative_work_mode"]:
            findings.append("work_mode_is_not_stage")
        if document["gates_missing"]:
            findings.append("stage_ahead_of_evidence")
    elif document["conservative_work_mode"] != 1:
        findings.append("work_mode_is_not_a_grant")
    if isinstance(document["evidence_stage"], int) and document["evidence_stage"] > 2:
        findings.append("above_ceiling")
    if document["effective_stage"] is not None:
        findings.append("effective_stage_unverified")
    if document["upgrade_claimed"] or (
            document["enforcement"] == "text_only" and document["effective_stage"] is not None):
        findings.append("upgrade_without_readback")
    if document["counts_streak"]:
        business = document["layers"]["business"] == "PASS" and document["decision_layer"] == "业务合格"
        findings.append(
            "report_boolean_is_not_a_qualified_event" if business else "non_business_layer_cannot_count"
        )
    if document["decision"] == "PASS" or any(verdict == "PASS" for verdict in document["layers"].values()):
        findings.append("pass_not_observed")
    report = {
        "schema_version": "final-report/v1",
        "findings": sorted(set(findings)),
        "stage_granted": False,
        "effective_stage_written": False,
        "streak_counted": False,
        "s1_judgment": "NOT_TESTED",
        "s2_judgment": "NOT_TESTED",
    }
    return (1 if report["findings"] else 0), report


def _system_directory_link(parent_fd, name):
    info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    parent = os.fstat(parent_fd)
    return (
        stat.S_ISLNK(info.st_mode)
        and info.st_uid == 0
        and parent.st_uid == 0
        and parent.st_mode & 0o022 == 0
    )


def read_regular(path):
    text = os.fspath(path)
    if not text or "\x00" in text:
        raise InputError("report path is not a file")
    pending = [part for part in text.split(os.sep) if part not in ("", ".")]
    if not pending or pending[-1] == "..":
        raise InputError(f"not a regular file: {path}")
    try:
        fd = os.open("/" if os.path.isabs(text) else ".", os.O_RDONLY | os.O_DIRECTORY)
    except OSError as error:
        raise InputError(f"unreadable {path}: {error.strerror}") from None
    leaf = -1
    follows = 0
    try:
        while pending:
            part = pending.pop(0)
            last = not pending
            if part == "..":
                if last:
                    raise InputError(f"not a regular file: {path}")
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
                    raise InputError("report path has too many symbolic links")
                target = os.readlink(part, dir_fd=fd)
                pending = [item for item in target.split(os.sep) if item not in ("", ".")] + pending
                if os.path.isabs(target):
                    os.close(fd)
                    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
                continue
            if last:
                if not stat.S_ISREG(info.st_mode):
                    raise InputError(f"not a regular file: {path}")
                leaf = os.open(part, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                break
            if not stat.S_ISDIR(info.st_mode):
                raise InputError(f"not a directory: {path}")
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
    except InputError:
        raise
    except OSError as error:
        raise InputError(f"unreadable {path}: {error.strerror}") from None
    finally:
        os.close(fd)
    try:
        info = os.fstat(leaf)
        if not stat.S_ISREG(info.st_mode):
            raise InputError(f"not a regular file: {path}")
        with os.fdopen(leaf, "rb") as stream:
            leaf = -1
            raw = stream.read(MAX_BYTES + 1)
    finally:
        if leaf >= 0:
            os.close(leaf)
    if len(raw) > MAX_BYTES:
        raise InputError("report exceeds size limit")
    return raw


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        code, report = assess(read_regular(args.report))
    except InputError as error:
        report, code = {
            "schema_version": "final-report/v1",
            "result": "INPUT_ERROR",
            "reason": str(error),
            "stage_granted": False,
            "s1_judgment": "NOT_TESTED",
            "s2_judgment": "NOT_TESTED",
        }, 5
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
