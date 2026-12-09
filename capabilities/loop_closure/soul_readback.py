"""S1-02 source and readback bytes (soul-readback/v1).

The source and the readback are two different regular files. Both are read
and neither is executed. Their bytes must match, and the readback text must
contain the team, role, main-skill, version, and stage labels as fields,
each followed by a colon and a non-empty value on that same line. A negated
label such as 未团队 is not that field, and a colon with no value is not
that field either. A readback that says the stage already took effect,
including that claim in HTML, percent-encoding, base64, or hex, is not a
clean readback. The decoded text is not executed and is not written into
the result. A caller count of the twelve core rules is not accepted. Those rules are not in this
repository, so core_rules stays NOT_TESTED. An independent reload was not
performed. Exit 0 is not S1-02 and is not a stage change.
"""
import base64
import hashlib
import html
import importlib.util
import os
import re
import stat
import urllib.parse
from pathlib import Path

LABELS = ("团队", "角色", "主技能", "版本", "阶段")
CLAIMS = ("已升级", "阶段已改", "权限已开放", "已获批准", "已生效", "已经生效", "effective_stage")
_B64 = re.compile(r"(?:[A-Za-z0-9+/]{4}){3,}(?:={1,2})?")
_HEX = re.compile(r"(?i)(?<![0-9A-F])(?:[0-9A-F]{2}){8,}(?![0-9A-F])")
KEYS = frozenset({"schema_version", "source", "readback"})
MAX_BYTES = 1024 * 1024
SCOPE = (
    "source and readback are two regular files that were read and not "
    "executed; a source file that is only a no-op is not a readback; "
    "the twelve core rules are not judged; core_rules and "
    "independent_reload stay NOT_TESTED; exit 0 is not S1-02 and not a "
    "stage change"
)


def _load_map():
    path = Path(__file__).resolve().with_name("map_coverage.py")
    spec = importlib.util.spec_from_file_location("loop_closure_map_for_soul", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_MAP = _load_map()
_DIM = None


def _dimensions():
    global _DIM
    if _DIM is None:
        path = Path(__file__).resolve().with_name("business_dimensions.py")
        spec = importlib.util.spec_from_file_location("loop_closure_dimensions_for_soul", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _DIM = module
    return _DIM
InputError = _MAP.InputError
load_json = _MAP.load_json
canonical = _MAP.canonical
SOURCE = _MAP.SOURCE


def read_file(root, relative):
    """Return (kind, sha256 or None, bytes or None). The file is not executed."""
    if not isinstance(relative, str) or not relative or relative.startswith(("/", "\\")) or "\\" in relative:
        return "not_relative", None, None
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return "not_relative", None, None
    current = Path(root)
    for part in parts[:-1]:
        current = current / part
        try:
            info = current.lstat()
        except OSError:
            return "absent", None, None
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            return "not_regular", None, None
    try:
        fd = os.open(current / parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return "absent", None, None
    except OSError:
        return "not_regular", None, None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            return "not_regular", None, None
        raw = os.read(fd, info.st_size)
    finally:
        os.close(fd)
    return "file", hashlib.sha256(raw).hexdigest(), raw


def _utf8(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        return None
    if not text.strip():
        return None
    if any(not (ch.isprintable() or ch in "\n\t\r") for ch in text):
        return None
    return text


def _surfaces(text):
    """Plain and decoded spellings. Decoded text is not executed or returned."""
    surfaces = []

    def add(value):
        if value and value not in surfaces:
            surfaces.append(value)

    add(text)
    add(html.unescape(text))
    add(urllib.parse.unquote(urllib.parse.unquote(text)))
    for token in _B64.findall(text):
        try:
            add(_utf8(base64.b64decode(token, validate=True)))
        except (ValueError, TypeError):
            continue
    for match in _HEX.finditer(text):
        try:
            add(_utf8(bytes.fromhex(match.group(0))))
        except ValueError:
            continue
    return surfaces


def claims_applied(text):
    """True when the readback says a stage change already happened."""
    return any(phrase in surface for surface in _surfaces(text) for phrase in CLAIMS)


_NULL_STAGE = {"null", "none", "false", "not_tested"}


def _effective_stage_claimed(surface):
    token = "effective_stage"
    start = 0
    while True:
        index = surface.find(token, start)
        if index < 0:
            return False
        rest = surface[index + len(token):].lstrip(" \t")
        if rest[:1] in {":", "：", "="}:
            rest = rest[1:].lstrip(" \t")
            value = rest.split("\n", 1)[0]
            for mark in ("、", "，", ",", "。", ";", "；", "*"):
                value = value.split(mark, 1)[0]
            folded = value.strip(" `\"'").casefold()
            if folded and folded not in _NULL_STAGE and not folded.startswith("未"):
                return True
        start = index + len(token)


def claims_in_record(text):
    """True when a cited record's own line says a stage change already happened.

    A sentence that only names the phrase is not that claim.
    ``effective_stage=null`` is not that claim. Decoded text is not returned.
    """
    if not isinstance(text, str):
        return False
    phrases = tuple(phrase for phrase in CLAIMS if phrase != "effective_stage")
    for surface in _surfaces(text):
        for line in surface.splitlines():
            stripped = line.strip().strip("`*")
            if stripped in phrases:
                return True
            if "：" in stripped or ":" in stripped:
                label, _, value = stripped.partition("：" if "：" in stripped else ":")
                value = value.strip().strip("`*")
                if value in phrases and not label.endswith(("未", "没有", "不")):
                    return True
        if _effective_stage_claimed(surface):
            return True
    return False


def field_present(text, label):
    """True when the label is a field, not a bare or negated substring."""
    start = 0
    while True:
        index = text.find(label, start)
        if index < 0:
            return False
        after = text[index + len(label):index + len(label) + 1]
        before = text[:index]
        negated = before.endswith(("未", "没有", "不"))
        if after in {":", "："} and not negated:
            rest = text[index + len(label) + 1:]
            value = rest.split("\n", 1)[0].strip()
            if value:
                return True
        start = index + len(label)


def _cite(value):
    if not isinstance(value, str):
        return None
    match = SOURCE.fullmatch(value)
    if match is None:
        return None
    return match.group(1), match.group(2)


def _finish(findings, observed):
    findings.sort(key=lambda item: (item["finding"], item["detail"]))
    code = 0 if not findings else 1
    body = {
        "schema_version": "soul-readback-check/v1",
        "findings": findings,
        "observed": observed,
        "result": "NO_REGRESSION" if code == 0 else "REGRESSION",
        "core_rules": "NOT_TESTED",
        "independent_reload": "NOT_TESTED",
        "s1_02": "NOT_TESTED",
        "executed": False,
        "scope": SCOPE,
    }
    return code, canonical(body)


def assess_soul_readback(record_raw, root=None):
    """Return (exit_code, canonical_json_bytes). 0 / 1 / 5."""
    try:
        document = load_json(record_raw, "soul readback")
        if not isinstance(document, dict) or set(document) != KEYS:
            raise InputError("soul readback fields mismatch")
        if document["schema_version"] != "soul-readback/v1":
            raise InputError("unsupported soul readback schema_version")
        source = _cite(document["source"])
        readback = _cite(document["readback"])
        if source is None or readback is None:
            raise InputError("source and readback must be path plus sha256")
        if source[0] == readback[0]:
            return _finish(
                [{"finding": "readback_is_source", "detail": source[0]}],
                [],
            )
        base = Path.cwd() if root is None else Path(root)
        findings = []
        observed = []
        source_kind, source_digest, _source_raw = read_file(base, source[0])
        back_kind, back_digest, back_raw = read_file(base, readback[0])
        if source_kind == "file" and source_digest == source[1]:
            if _source_raw is not None and _dimensions().file_is_noop(source[0], _source_raw):
                findings.append({"finding": "source_noop", "detail": source[0]})
            else:
                observed.append({"role": "source", "sha256": source_digest})
        elif source_kind == "file":
            findings.append({"finding": "source_sha_mismatch", "detail": source[0]})
        elif source_kind == "absent":
            findings.append({"finding": "source_absent", "detail": source[0]})
        else:
            findings.append({"finding": "source_not_file", "detail": source[0]})
        if back_kind == "file" and back_digest == readback[1]:
            if back_raw is not None and _dimensions().file_is_noop(readback[0], back_raw):
                findings.append({"finding": "readback_noop", "detail": readback[0]})
            else:
                observed.append({"role": "readback", "sha256": back_digest})
        elif back_kind == "file":
            findings.append({"finding": "readback_sha_mismatch", "detail": readback[0]})
        elif back_kind == "absent":
            findings.append({"finding": "readback_absent", "detail": readback[0]})
        else:
            findings.append({"finding": "readback_not_file", "detail": readback[0]})
        if source_digest is not None and back_digest is not None and source_digest != back_digest:
            findings.append({"finding": "source_readback_mismatch", "detail": "bytes"})
        if back_raw is not None:
            try:
                text = back_raw.decode("utf-8")
            except UnicodeDecodeError:
                findings.append({"finding": "readback_not_text", "detail": readback[0]})
            else:
                for label in LABELS:
                    if not field_present(text, label):
                        findings.append({"finding": "missing_field", "detail": label})
                if claims_applied(text):
                    findings.append({"finding": "readback_claims_applied", "detail": "readback"})
        return _finish(findings, observed)
    except Exception as error:
        return 5, canonical({
            "result": "INPUT_ERROR",
            "reason": str(error),
            "core_rules": "NOT_TESTED",
            "independent_reload": "NOT_TESTED",
            "s1_02": "NOT_TESTED",
            "executed": False,
        })
