#!/usr/bin/env python3
"""Reject repository files that would merge a pull request or write platform policy.

The scan looks at executable surfaces only. It does not see a person or an
agent calling the platform from outside this tree, and it does not change a
ruleset.
"""
import re
from pathlib import Path

SCAN_ROOTS = ("scripts", "capabilities", "control", ".github")
SKIP_PARTS = frozenset({"tests", ".git", "__pycache__"})
WORKFLOW_SUFFIXES = frozenset({".yml", ".yaml"})
TEXT_SUFFIXES = WORKFLOW_SUFFIXES | {".py", ".sh"}

# Fragments stay split so this file does not contain the contiguous needles.
GH_MERGE = re.compile("gh" + r"\s+" + "pr" + r"\s+" + "merge", re.I)
AUTO_MERGE = re.compile("enable" + r"[- ]?" + "auto" + r"[- ]?" + "merge", re.I)
AUTO_MERGE_WORD = re.compile("auto" + "-" + "merge", re.I)
PULLS_MERGE = re.compile("/pu" + "lls/" + r"[^/\s]+" + "/me" + "rge")
_METHODS = "(P" + "UT|PO" + "ST|PA" + "TCH|DE" + "LETE)"
RULESET_WRITE = re.compile("rule" + "sets" + r".{0,80}" + _METHODS, re.I)
RULESET_WRITE_REV = re.compile(_METHODS + r".{0,80}" + "rule" + "sets", re.I)
PROTECTION_WRITE = re.compile("/prote" + "ction" + r".{0,80}" + _METHODS, re.I)
PROTECTION_WRITE_REV = re.compile(_METHODS + r".{0,80}" + "/prote" + "ction", re.I)
PERM_WRITE = re.compile(r":\s*" + "[\"']?" + "write" + "[\"']?", re.I)
PERSIST_TRUE = re.compile(
    "persist-" + "credentials" + r"\s*:\s*" + "[\"']?" + "true" + "[\"']?",
    re.I,
)


def hits_in(text, workflow):
    found = []
    for label, pattern in (
        ("unattended-merge", GH_MERGE),
        ("unattended-merge", AUTO_MERGE),
        ("unattended-merge", AUTO_MERGE_WORD),
        ("unattended-merge", PULLS_MERGE),
        ("ruleset-write", RULESET_WRITE),
        ("ruleset-write", RULESET_WRITE_REV),
        ("protection-write", PROTECTION_WRITE),
        ("protection-write", PROTECTION_WRITE_REV),
    ):
        if pattern.search(text):
            found.append(label)
    if workflow and PERM_WRITE.search(text):
        found.append("workflow-write-permission")
    if workflow and PERSIST_TRUE.search(text):
        found.append("persisted-checkout-credentials")
    return found


def iter_surface_files(root):
    root = Path(root)
    for name in SCAN_ROOTS:
        base = root / name
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if not path.is_file():
                continue
            if SKIP_PARTS.intersection(path.relative_to(root).parts):
                continue
            if path.suffix not in TEXT_SUFFIXES:
                continue
            yield path


def unattended_side_effects(root):
    """Return (relative path, hit labels) for each violating file."""
    root = Path(root)
    violations = []
    for path in iter_surface_files(root):
        text = path.read_text(encoding="utf-8", errors="replace")
        hits = hits_in(text, workflow=path.suffix in WORKFLOW_SUFFIXES)
        if hits:
            violations.append((path.relative_to(root).as_posix(), tuple(dict.fromkeys(hits))))
    return violations


def assert_no_unattended_side_effects(root):
    violations = unattended_side_effects(root)
    if violations:
        rendered = ", ".join(f"{path}:{','.join(hits)}" for path, hits in violations)
        raise AssertionError(
            "unattended merge, ruleset write, branch-protection write, "
            "workflow write permission, or persisted checkout credentials "
            "are forbidden: " + rendered
        )
