#!/usr/bin/env python3
"""Bootstrap checks only: this does not authenticate receipts or grade Bots."""
import json
import os
import re
import stat
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAX_JSON_DEPTH = 64
MAX_BYTES = 256 * 1024

# Every capability map under capabilities/ must carry the independent_verification triple.
# The set is discovered by glob, not hardcoded, so merging other capability PRs stays green.
REVIEW_READONLY_SCOPE = (
    "two-observation declared file or tree bytes only; not OS enforcement or stage grading"
)

# Index tables are discovered from capabilities/*/, not a hardcoded list.
# A missing or stale row fails with the file and the row to add or remove.
CAPABILITY_INDEX_SPECS = (
    (
        "capabilities/README.md",
        re.compile(r"^\|\s*\[[^\]]+\]\(([a-z0-9_]+)/README\.md\)\s*\|", re.MULTILINE),
        "<name>/README.md",
    ),
    (
        "README.md",
        re.compile(r"^\|\s*\[[^\]]+\]\(capabilities/([a-z0-9_]+)/README\.md\)\s*\|", re.MULTILINE),
        "capabilities/<name>/README.md",
    ),
    (
        "README.en.md",
        re.compile(r"^\|\s*\[[^\]]+\]\(capabilities/([a-z0-9_]+)/README\.md\)\s*\|", re.MULTILINE),
        "capabilities/<name>/README.md",
    ),
)


def read_regular_text(path):
    """Read one repository file. The last component must be a regular file.

    Parent directories stay as found: on some hosts /tmp and /var are
    symlinks, so refusing every ancestor would reject ordinary checkouts.
    A FIFO or other non-regular file is refused without waiting for a writer.
    """
    path = Path(path)
    try:
        mode = os.lstat(path).st_mode
    except OSError as error:
        raise AssertionError(f"{path}: cannot read ({error.strerror})") from None
    if stat.S_ISLNK(mode):
        raise AssertionError(f"{path}: refusing symlink path")
    if not stat.S_ISREG(mode):
        raise AssertionError(f"{path}: path must be a regular file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError as error:
        raise AssertionError(f"{path}: cannot read ({error.strerror})") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise AssertionError(f"{path}: path must be a regular file")
        chunks = []
        remaining = MAX_BYTES + 1
        while remaining > 0:
            try:
                chunk = os.read(fd, min(65536, remaining))
            except BlockingIOError:
                break
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
        if len(raw) > MAX_BYTES:
            raise AssertionError(f"{path}: exceeds 256 KiB")
    except OSError as error:
        raise AssertionError(f"{path}: cannot read ({error.strerror})") from None
    finally:
        os.close(fd)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise AssertionError(f"{path}: not UTF-8") from None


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


def load_json(text, label):
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        raise AssertionError(f"{label}: invalid JSON") from None
    if json_depth_exceeds(value):
        raise AssertionError(f"{label}: JSON nested too deeply")
    return value


def require_valid_independent_verification(block, label):
    """Schema only. No receipt is invented and none is trusted.

    NOT_TESTED must keep verifier/head_sha null. A real status value (for
    example REPRODUCED) must carry a non-empty verifier and head_sha string;
    this script does not check the receipt itself.
    """
    assert isinstance(block, dict), f"{label}: independent_verification must be an object"
    assert list(block) == ["status", "verifier", "head_sha"], (
        f"{label}: independent_verification keys must be status, verifier, head_sha"
    )
    status = block["status"]
    if status == "NOT_TESTED":
        assert block["verifier"] is None and block["head_sha"] is None, (
            f"{label}: unverified verifier and head_sha must stay null"
        )
    else:
        assert isinstance(status, str) and status, (
            f"{label}: status must be a non-empty string"
        )
        assert isinstance(block["verifier"], str) and block["verifier"], (
            f"{label}: status {status!r} requires a non-empty verifier"
        )
        assert isinstance(block["head_sha"], str) and block["head_sha"], (
            f"{label}: status {status!r} requires a non-empty head_sha"
        )


def require_real_capabilities_root(root=ROOT):
    """Refuse a capabilities/ root whose last component is a symlink.

    Parent directories stay as found: on some hosts /tmp and /var are
    symlinks, so refusing every ancestor would reject ordinary checkouts.
    """
    caps_root = Path(root) / "capabilities"
    try:
        mode = os.lstat(caps_root).st_mode
    except OSError as error:
        raise AssertionError(f"{caps_root}: cannot stat ({error.strerror})") from None
    if stat.S_ISLNK(mode):
        raise AssertionError("capabilities: refusing symlink capabilities directory")
    if not stat.S_ISDIR(mode):
        raise AssertionError("capabilities: path must be a directory")
    return caps_root


def iter_capability_entries(root=ROOT):
    """Yield last-component capability entries. Directory symlinks fail closed.

    Parent directories stay as found. A capability folder whose last component
    is a symlink is not treated as a real directory.
    """
    caps_root = require_real_capabilities_root(root)
    try:
        names = sorted(os.listdir(caps_root))
    except OSError as error:
        raise AssertionError(f"{caps_root}: cannot list ({error.strerror})") from None
    for name in names:
        if name.startswith((".", "_")):
            continue
        path = caps_root / name
        try:
            mode = os.lstat(path).st_mode
        except OSError as error:
            raise AssertionError(f"capabilities/{name}: cannot stat ({error.strerror})") from None
        if stat.S_ISLNK(mode):
            raise AssertionError(f"capabilities/{name}: refusing symlink capability directory")
        yield name, path, mode


def glob_capability_maps(root=ROOT):
    found = []
    for name, path, mode in iter_capability_entries(root):
        if not stat.S_ISDIR(mode):
            continue
        feature_map = path / "feature-map.json"
        try:
            os.lstat(feature_map)
        except OSError:
            continue
        found.append(f"capabilities/{name}/feature-map.json")
    return found


def check_capability_feature_maps(root=ROOT):
    found = glob_capability_maps(root)
    assert found, "no capability feature maps found"
    for rel in found:
        data = load_json(read_regular_text(root / rel), rel)
        assert "independent_verification" in data, f"{rel}: missing independent_verification"
        require_valid_independent_verification(data["independent_verification"], rel)
    review = load_json(
        read_regular_text(root / "capabilities/review_readonly/feature-map.json"),
        "capabilities/review_readonly/feature-map.json",
    )
    assert review["runtime_bot_integration"] == "NOT_TESTED"
    assert review["independent_acceptance"] == "NOT_TESTED"
    assert review["scope"] == REVIEW_READONLY_SCOPE


def list_capability_dirs(root=ROOT):
    return sorted(
        name
        for name, _path, mode in iter_capability_entries(root)
        if stat.S_ISDIR(mode)
    )


def check_capability_index(root=ROOT):
    caps = list_capability_dirs(root)
    assert caps, "no capability directories found under capabilities/"
    for cap in caps:
        readme = root / "capabilities" / cap / "README.md"
        assert readme.is_file(), (
            f"capabilities/{cap}/README.md is missing; add a contract README for {cap}"
        )
    expected = set(caps)
    for rel, pattern, link_shape in CAPABILITY_INDEX_SPECS:
        text = read_regular_text(root / rel)
        listed = pattern.findall(text)
        duplicates = sorted({name for name in listed if listed.count(name) > 1})
        assert not duplicates, (
            f"{rel}: duplicate capability table rows for {duplicates}; keep one row per capability"
        )
        listed_set = set(listed)
        missing = sorted(expected - listed_set)
        assert not missing, (
            f"{rel}: missing capability table rows for {missing}; "
            f"add a row linking to {link_shape} for each"
        )
        extra = sorted(listed_set - expected)
        assert not extra, (
            f"{rel}: capability table lists nonexistent directories {extra}; "
            f"remove stale rows or restore capabilities/<name>/"
        )


def main():
    policy = load_json(
        read_regular_text(ROOT / "docs/standards/审查门槛.json"),
        "docs/standards/审查门槛.json",
    )
    assert policy["standard_version"] == "TRUST-REVIEW-1.0", "review standard-version changes explicitly"
    assert policy["automation"]["automatic_stage_upgrade_ceiling"] == 2
    assert policy["automation"]["automatic_enter_stage3_or_4_allowed"] is False
    assert policy["qualified_business_pass"]["producer_equals_verifier_allowed"] is False
    assert policy["counting"]["finalized_missing_evidence_breaks_streak"] is True
    assert policy["qualified_business_pass"]["outer_inner_verdict_must_match"] is True
    assert policy["automation"]["min_M2_healthy_ci_days"] == 7
    assert policy["stages"]["3"]["min_shadow_days"] == 14
    assert policy["stages"]["4"]["min_healthy_ci_days"] == 30
    standards = ROOT / "docs/standards"
    text06 = read_regular_text(standards / "06-Dune与CI上线门禁.md")
    text00 = read_regular_text(standards / "00-入口与统一判定.md")
    text02 = read_regular_text(standards / "02-阶段2-自证正确.md")
    text03 = read_regular_text(standards / "03-阶段3-接收信号.md")
    assert "M2要求连续7个自然日" in text06
    assert "M2要求连续14个自然日" not in text06
    assert "检测器审阅、7天CI、持久触发实测" in text06
    assert "flaky测试14天内翻转≥2次" in text06
    assert "阶段3另有14天/100真实信号的影子窗口" in text06
    assert "M2：CI 连续 7 天全绿" in text00
    assert "阶段 3：14 天、100 个真实影子信号" in text00
    assert "CI连续7天" in text02
    assert "连续14个自然日" in text03
    manifest = load_json(
        read_regular_text(standards / "source-manifest.json"),
        "docs/standards/source-manifest.json",
    )
    assert manifest["original_source_sha256"]["06-Dune与CI上线门禁.md"] == (
        "53c46caa23555f96f0cf3ca8c23ee290574c308c266d3503d4de6570c28772ec"
    )
    workflow = read_regular_text(ROOT / ".github/workflows/ci.yml")
    assert "M2 窗口：连续 7 个自然日" in workflow
    assert "cron: '0 3 * * *'" in workflow
    assert "连续 14 个自然日" not in workflow
    for stage, spec in policy["stages"].items():
        text = read_regular_text(ROOT / "docs/standards" / spec["file"])
        ids = re.findall(r"^\| (S\d-\d\d) \|", text, re.MULTILINE)
        assert ids == spec["gates"], f"stage {stage}: gate IDs differ"
        assert len(ids) == 8 and len(set(ids)) == 8
    require_real_capabilities_root()
    for path in ROOT.rglob("*.md"):
        if ".git" in path.parts:
            continue
        text = read_regular_text(path)
        assert not re.search(r"^\d+\|", text, re.MULTILINE), f"{path}: copied reader line numbers"
        for target in re.findall(r"\]\(([^)]+)\)", text):
            if "://" in target or target.startswith("#"):
                continue
            target = target.split("#")[0]
            linked = path.parent / target
            try:
                mode = os.lstat(linked).st_mode
            except OSError:
                raise AssertionError(f"{path}: missing {target}") from None
            if stat.S_ISLNK(mode):
                raise AssertionError(f"{path}: refusing symlink link target {target}")
            assert stat.S_ISREG(mode), f"{path}: missing {target}"
    check_capability_feature_maps()
    check_capability_index()
    print("PASS: repository structure and standard contracts; runtime trust review NOT_TESTED")


if __name__ == "__main__":
    main()
