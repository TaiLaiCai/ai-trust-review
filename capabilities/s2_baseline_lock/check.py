#!/usr/bin/env python3
"""S2-01 baseline lock check (stdlib only).

S2-01 requires a complete stage-1 baseline and a locked capability and
version, and forbids moving another capability's results in. This tool
reads a caller-trusted S1 ruling checklist and a lock file. It never
unlocks S2, never writes evidence_stage or effective_stage, and never
treats a limited S1 pass as a closed baseline.

Positive closure is a strict full-line or fenced-block match of
S1-RULING-V1. Natural-language closure phrases are not evidence.
The ruling `ruler` must equal the lock file `ruler`.

Exit codes: 0 structural lock matches a checklist that carries a
matching S1-RULING-V1 line (still not an S2 ruling), 1 blocked or
incomplete, 2 contract error.
"""
import argparse
import hashlib
import html
import json
import os
import re
import stat
import sys
import unicodedata

SCHEMA = "s2-01-lock/v1"
MAX_BYTES = 16 * 1024 * 1024
SHA_HEX = set("0123456789abcdef")
GATES = tuple(f"S1-0{i}" for i in range(1, 9))
CLOSED = "CLOSED"
OPEN_MARKERS = (
    "未闭合",
    "尚未闭合",
    "仍未闭合",
    "仍开放",
    "已撤回",
    "NOT_TESTED",
    "BLOCKED",
)
LIMITED_MARKERS = ("S1 限域通过", "限域通过")
RULING_LINE = re.compile(
    r"^S1-RULING-V1 \| ruler=([^|\s]+) \| gates=S1-01\.\.08=CLOSED"
    r" \| ref=(https://[^|\s]+) \| head=([0-9a-f]{40})$"
)


class ContractError(Exception):
    pass


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def is_sha(value):
    return isinstance(value, str) and len(value) == 64 and set(value) <= SHA_HEX


def unique_object(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ContractError(f"duplicate key {key!r}")
        out[key] = value
    return out


def load_json(raw, label):
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContractError(f"{label}: not valid UTF-8 JSON: {exc}") from None


def nonempty_str(value):
    return isinstance(value, str) and value.strip() != ""


def as_object(value):
    return value if isinstance(value, dict) else {}


def read_nofollow(path, label):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise ContractError(f"{label}: cannot open {path}: {exc.strerror}") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ContractError(f"{label}: not a regular file")
        data = b""
        while len(data) <= MAX_BYTES:
            try:
                chunk = os.read(fd, 65536)
            except BlockingIOError:
                break
            if not chunk:
                break
            data += chunk
    finally:
        os.close(fd)
    if len(data) > MAX_BYTES:
        raise ContractError(f"{label}: too large")
    return data


def read_trusted(path, expected_sha, label):
    if not is_sha(expected_sha):
        raise ContractError(f"{label}: trusted SHA-256 must be 64 lowercase hex")
    data = read_nofollow(path, label)
    if sha256(data) != expected_sha:
        raise ContractError(f"{label}: SHA-256 differs from the trusted digest")
    return data


MARKDOWN_MARKS = set("*_`[]")
HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
HTML_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9:-]*\b[^>]*>")
HTML_SCRIPT = re.compile(r"<script\b[^>]*>.*?</script\s*>", re.DOTALL | re.IGNORECASE)
HTML_SCRIPT_OPEN = re.compile(r"<script\b", re.IGNORECASE)
HTML_STYLE = re.compile(r"<style\b[^>]*>.*?</style\s*>", re.DOTALL | re.IGNORECASE)
HTML_STYLE_OPEN = re.compile(r"<style\b", re.IGNORECASE)
HTML_DETAILS = re.compile(r"<details\b[^>]*>.*?</details\s*>", re.DOTALL | re.IGNORECASE)
HTML_DETAILS_OPEN = re.compile(r"<details\b", re.IGNORECASE)
HTML_SPAN_HIDDEN = re.compile(
    r"<span\b[^>]*\bhidden\b[^>]*>.*?</span\s*>", re.DOTALL | re.IGNORECASE
)
HTML_SPAN_HIDDEN_OPEN = re.compile(r"<span\b[^>]*\bhidden\b", re.IGNORECASE)
HTML_TEMPLATE = re.compile(
    r"<template\b[^>]*>.*?</template\s*>", re.DOTALL | re.IGNORECASE
)
HTML_TEMPLATE_OPEN = re.compile(r"<template\b", re.IGNORECASE)
HTML_NOSCRIPT = re.compile(
    r"<noscript\b[^>]*>.*?</noscript\s*>", re.DOTALL | re.IGNORECASE
)
HTML_NOSCRIPT_OPEN = re.compile(r"<noscript\b", re.IGNORECASE)
HTML_DIV_HIDDEN = re.compile(
    r"<div\b[^>]*\bhidden\b[^>]*>.*?</div\s*>", re.DOTALL | re.IGNORECASE
)
HTML_DIV_HIDDEN_OPEN = re.compile(r"<div\b[^>]*\bhidden\b", re.IGNORECASE)
HTML_P_HIDDEN = re.compile(
    r"<p\b[^>]*\bhidden\b[^>]*>.*?</p\s*>", re.DOTALL | re.IGNORECASE
)
HTML_P_HIDDEN_OPEN = re.compile(r"<p\b[^>]*\bhidden\b", re.IGNORECASE)
HTML_SECTION_HIDDEN = re.compile(
    r"<section\b[^>]*\bhidden\b[^>]*>.*?</section\s*>", re.DOTALL | re.IGNORECASE
)
HTML_SECTION_HIDDEN_OPEN = re.compile(r"<section\b[^>]*\bhidden\b", re.IGNORECASE)
HTML_ARTICLE_HIDDEN = re.compile(
    r"<article\b[^>]*\bhidden\b[^>]*>.*?</article\s*>", re.DOTALL | re.IGNORECASE
)
HTML_ARTICLE_HIDDEN_OPEN = re.compile(r"<article\b[^>]*\bhidden\b", re.IGNORECASE)
HTML_ASIDE_HIDDEN = re.compile(
    r"<aside\b[^>]*\bhidden\b[^>]*>.*?</aside\s*>", re.DOTALL | re.IGNORECASE
)
HTML_ASIDE_HIDDEN_OPEN = re.compile(r"<aside\b[^>]*\bhidden\b", re.IGNORECASE)


def decode_html_markup(text):
    """Decode entities, then drop comments and tags, until the text is stable."""
    current = text
    while True:
        nxt = html.unescape(current)
        nxt = HTML_COMMENT.sub("", nxt)
        nxt = HTML_TAG.sub("", nxt)
        if nxt == current:
            return nxt
        current = nxt


def decode_html_keeping_tags(text):
    """Decode entities and drop comments, but keep tags so attribute text still matches."""
    current = text
    while True:
        nxt = html.unescape(current)
        nxt = HTML_COMMENT.sub("", nxt)
        if nxt == current:
            return nxt
        current = nxt


MD_IMAGE_INLINE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
MD_LINK_INLINE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
MD_LINK_REF = re.compile(r"\[([^\]]*)\]\[[^\]]*\]")


def normalize_checklist(text):
    """Match the text a reader sees: NFKC, then drop invisible Cf characters."""
    return "".join(
        ch for ch in unicodedata.normalize("NFKC", text)
        if unicodedata.category(ch) != "Cf"
    )


def _is_cjk(ch):
    return "\u4e00" <= ch <= "\u9fff"


def collapse_cjk_whitespace(text):
    """Join CJK characters split by spaces, tabs or newlines so markers still match."""
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isspace() and out and _is_cjk(out[-1]):
            j = i
            while j < n and text[j].isspace():
                j += 1
            if j < n and _is_cjk(text[j]):
                i = j
                continue
        out.append(ch)
        i += 1
    return "".join(out)


CJK_SPLIT_SEPS = set("、，,./／·・")


def collapse_cjk_separators(text):
    """Join CJK characters split by ideographic commas, slashes or middle dots."""
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in CJK_SPLIT_SEPS and out and _is_cjk(out[-1]):
            j = i
            while j < n and text[j] in CJK_SPLIT_SEPS:
                j += 1
            if j < n and _is_cjk(text[j]):
                i = j
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def unwrap_markdown_links(text):
    """Keep markdown link or image text so split phrases still match."""
    text = MD_IMAGE_INLINE.sub(r"\1", text)
    text = MD_LINK_INLINE.sub(r"\1", text)
    return MD_LINK_REF.sub(r"\1", text)


def strip_invisible(text):
    """NFKC, then drop Cf and Mn characters."""
    return "".join(
        ch for ch in normalize_checklist(text)
        if unicodedata.category(ch) != "Mn"
    )


def visible_checklist(text):
    """Drop markdown emphasis, HTML markup and combining marks so split phrases still match."""
    visible = strip_invisible(text)
    # Entity decoding can reintroduce invisible/combining characters
    # (e.g. &#8203; -> U+200B), so re-run the filter after decoding.
    visible = strip_invisible(decode_html_markup(visible))
    visible = unwrap_markdown_links(visible)
    visible = "".join(ch for ch in visible if ch not in MARKDOWN_MARKS)
    return collapse_cjk_separators(collapse_cjk_whitespace(visible))


def _normalized_markers(markers):
    return tuple(normalize_checklist(marker) for marker in markers)


def _strip_cr(line):
    return line[:-1] if line.endswith("\r") else line


def parse_ruling_line(line):
    """Return the ruling fields if `line` is an exact S1-RULING-V1 match."""
    matched = RULING_LINE.fullmatch(line)
    if not matched:
        return None
    return {
        "ruler": matched.group(1),
        "ref": matched.group(2),
        "head": matched.group(3),
    }


def _drop_unclosed_html_comment(text):
    start = text.find("<!--")
    if start != -1:
        return text[:start]
    return text


def _drop_unclosed_html_script(text):
    matched = HTML_SCRIPT_OPEN.search(text)
    if matched:
        return text[:matched.start()]
    return text


def strip_html_scripts(text):
    """Drop script element bodies so hidden ruling lines are not evidence."""
    return _drop_unclosed_html_script(HTML_SCRIPT.sub("", text))


def _drop_unclosed_html_style(text):
    matched = HTML_STYLE_OPEN.search(text)
    if matched:
        return text[:matched.start()]
    return text


def strip_html_styles(text):
    """Drop style element bodies so hidden ruling lines are not evidence."""
    return _drop_unclosed_html_style(HTML_STYLE.sub("", text))


def _drop_unclosed_html_details(text):
    matched = HTML_DETAILS_OPEN.search(text)
    if matched:
        return text[:matched.start()]
    return text


def strip_html_details(text):
    """Drop details element bodies so hidden ruling lines are not evidence."""
    return _drop_unclosed_html_details(HTML_DETAILS.sub("", text))


def _drop_unclosed_html_span_hidden(text):
    matched = HTML_SPAN_HIDDEN_OPEN.search(text)
    if matched:
        return text[:matched.start()]
    return text


def strip_html_span_hidden(text):
    """Drop hidden span bodies so hidden ruling lines are not evidence."""
    return _drop_unclosed_html_span_hidden(HTML_SPAN_HIDDEN.sub("", text))


def _drop_unclosed_html_template(text):
    matched = HTML_TEMPLATE_OPEN.search(text)
    if matched:
        return text[:matched.start()]
    return text


def strip_html_templates(text):
    """Drop template element bodies so hidden ruling lines are not evidence."""
    return _drop_unclosed_html_template(HTML_TEMPLATE.sub("", text))


def _drop_unclosed_html_noscript(text):
    matched = HTML_NOSCRIPT_OPEN.search(text)
    if matched:
        return text[:matched.start()]
    return text


def strip_html_noscripts(text):
    """Drop noscript element bodies so hidden ruling lines are not evidence."""
    return _drop_unclosed_html_noscript(HTML_NOSCRIPT.sub("", text))


def _drop_unclosed_html_div_hidden(text):
    matched = HTML_DIV_HIDDEN_OPEN.search(text)
    if matched:
        return text[:matched.start()]
    return text


def strip_html_div_hidden(text):
    """Drop hidden div bodies so hidden ruling lines are not evidence."""
    return _drop_unclosed_html_div_hidden(HTML_DIV_HIDDEN.sub("", text))


def _drop_unclosed_html_p_hidden(text):
    matched = HTML_P_HIDDEN_OPEN.search(text)
    if matched:
        return text[:matched.start()]
    return text


def strip_html_p_hidden(text):
    """Drop hidden p bodies so hidden ruling lines are not evidence."""
    return _drop_unclosed_html_p_hidden(HTML_P_HIDDEN.sub("", text))


def _drop_unclosed_html_section_hidden(text):
    matched = HTML_SECTION_HIDDEN_OPEN.search(text)
    if matched:
        return text[:matched.start()]
    return text


def strip_html_section_hidden(text):
    """Drop hidden section bodies so hidden ruling lines are not evidence."""
    return _drop_unclosed_html_section_hidden(HTML_SECTION_HIDDEN.sub("", text))


def _drop_unclosed_html_article_hidden(text):
    matched = HTML_ARTICLE_HIDDEN_OPEN.search(text)
    if matched:
        return text[:matched.start()]
    return text


def strip_html_article_hidden(text):
    """Drop hidden article bodies so hidden ruling lines are not evidence."""
    return _drop_unclosed_html_article_hidden(HTML_ARTICLE_HIDDEN.sub("", text))


def _drop_unclosed_html_aside_hidden(text):
    matched = HTML_ASIDE_HIDDEN_OPEN.search(text)
    if matched:
        return text[:matched.start()]
    return text


def strip_html_aside_hidden(text):
    """Drop hidden aside bodies so hidden ruling lines are not evidence."""
    return _drop_unclosed_html_aside_hidden(HTML_ASIDE_HIDDEN.sub("", text))


def strip_literal_html_comments(text):
    """Drop literal HTML comments without decoding entities."""
    return _drop_unclosed_html_comment(HTML_COMMENT.sub("", text))


def strip_html_comments_for_rulings(text):
    """Decode entities, then drop HTML comments until the text is stable."""
    current = text
    while True:
        nxt = html.unescape(current)
        nxt = HTML_COMMENT.sub("", nxt)
        nxt = _drop_unclosed_html_comment(nxt)
        if nxt == current:
            return nxt
        current = nxt


def strip_hidden_markup_for_rulings(text, decode_entities):
    """Remove comments, then hidden markup bodies, before ruling-line matching."""
    if decode_entities:
        text = strip_html_comments_for_rulings(text)
    else:
        text = strip_literal_html_comments(text)
    return strip_html_aside_hidden(
        strip_html_article_hidden(
            strip_html_section_hidden(
                strip_html_p_hidden(
                    strip_html_div_hidden(
                        strip_html_noscripts(
                            strip_html_templates(
                                strip_html_span_hidden(
                                    strip_html_details(strip_html_styles(strip_html_scripts(text)))
                                )
                            )
                        )
                    )
                )
            )
        )
    )


def _ruling_key(item):
    return (item["ruler"], item["ref"], item["head"])


def _collect_exact_rulings(text):
    """Return exact ruling lines that stand alone or fill a fenced block."""
    found = []
    lines = text.split("\n")
    i = 0
    n = len(lines)
    while i < n:
        line = _strip_cr(lines[i])
        if line.startswith("```"):
            i += 1
            body = []
            closed = False
            while i < n:
                inner = _strip_cr(lines[i])
                if inner.startswith("```"):
                    closed = True
                    i += 1
                    break
                body.append(inner)
                i += 1
            if closed and len(body) == 1:
                parsed = parse_ruling_line(body[0])
                if parsed is not None:
                    found.append(parsed)
            continue
        parsed = parse_ruling_line(line)
        if parsed is not None:
            found.append(parsed)
        i += 1
    return found


def iter_structured_rulings(text):
    """Yield exact raw ruling lines remaining after comments and hidden markup are removed."""
    if not isinstance(text, str):
        return
    raw_items = _collect_exact_rulings(
        strip_hidden_markup_for_rulings(text, decode_entities=False)
    )
    decoded_keys = {
        _ruling_key(item)
        for item in _collect_exact_rulings(
            strip_hidden_markup_for_rulings(text, decode_entities=True)
        )
    }
    for item in raw_items:
        if _ruling_key(item) in decoded_keys:
            yield item


def has_positive_closure(text, ruler=None):
    """True only when a strict S1-RULING-V1 match names the lock ruler."""
    if not nonempty_str(ruler):
        return False
    matched = list(iter_structured_rulings(text))
    if not matched:
        return False
    return all(item["ruler"] == ruler for item in matched)


def checklist_blocks(text, ruler=None):
    problems = []
    if not isinstance(text, str):
        problems.append("s1_checklist_empty")
        problems.append("s1_closure_evidence_absent")
        return problems
    visible = visible_checklist(text)
    raw_visible = collapse_cjk_separators(
        collapse_cjk_whitespace(
            strip_invisible(decode_html_markup(strip_invisible(text)))
        )
    )
    markup_kept = collapse_cjk_separators(
        collapse_cjk_whitespace(
            strip_invisible(decode_html_keeping_tags(strip_invisible(text)))
        )
    )
    if visible.strip() == "":
        problems.append("s1_checklist_empty")
        problems.append("s1_closure_evidence_absent")
        return problems
    haystacks = (visible, raw_visible, markup_kept)
    if any(marker in hay for hay in haystacks for marker in _normalized_markers(OPEN_MARKERS)):
        problems.append("s1_gates_still_open")
    if any(marker in hay for hay in haystacks for marker in _normalized_markers(LIMITED_MARKERS)):
        problems.append("s1_limited_pass_is_not_baseline")
    rulings = list(iter_structured_rulings(text))
    if not rulings or not nonempty_str(ruler):
        problems.append("s1_closure_evidence_absent")
    elif any(item["ruler"] != ruler for item in rulings):
        problems.append("s1_ruler_mismatch")
        problems.append("s1_closure_evidence_absent")
    return problems


def check(lock, checklist_text):
    findings = {
        "schema_version": SCHEMA,
        "problems": [],
        "gates": {},
    }
    top = findings["problems"]
    if not isinstance(lock, dict) or lock.get("schema_version") != SCHEMA:
        raise ContractError(f"lock: schema_version must be {SCHEMA}")

    capability = lock.get("capability")
    version = lock.get("capability_version")
    standard = lock.get("standard_version")
    if not nonempty_str(capability):
        top.append("capability_unlocked")
    if not nonempty_str(version):
        top.append("capability_version_unlocked")
    if standard != "TRUST-REVIEW-1.0":
        top.append("standard_version_mismatch")

    report = as_object(lock.get("s1_report"))
    ruler = None
    if not report:
        top.append("s1_report_absent")
    else:
        if report.get("capability") != capability:
            top.append("s1_capability_mismatch")
        if report.get("capability_version") != version:
            top.append("s1_version_mismatch")
        if not nonempty_str(report.get("ruler")):
            top.append("s1_ruler_absent")
        else:
            ruler = report.get("ruler")
        gates = report.get("gates")
        if not isinstance(gates, dict):
            top.append("s1_gates_absent")
            gates = {}
        for gate in GATES:
            value = gates.get(gate)
            findings["gates"][gate] = value if isinstance(value, str) else None
            if value != CLOSED:
                top.append(f"{gate}_not_closed")
        extra = sorted(set(gates) - set(GATES))
        if extra:
            top.append("s1_gates_extra:" + ",".join(extra))

    imported = lock.get("imported_from_capability")
    if imported not in (None, ""):
        if imported != capability:
            top.append("foreign_capability_imported")
        else:
            top.append("imported_from_capability_set")

    stage = lock.get("evidence_stage")
    if stage not in (None,):
        top.append("evidence_stage_must_stay_null")
    effective = lock.get("effective_stage")
    if effective not in (None,):
        top.append("effective_stage_must_stay_null")
    unlocked = lock.get("s2_unlocked")
    if unlocked not in (None, False):
        top.append("s2_unlocked_must_stay_false")
    claimed = lock.get("s2_01")
    if claimed not in (None, "NOT_TESTED"):
        top.append("s2_01_must_stay_not_tested")
    claimed_baseline = lock.get("baseline")
    if claimed_baseline not in (None,):
        top.append("baseline_must_stay_unset")
    claimed_identity = lock.get("identity_authenticated")
    if claimed_identity not in (None, False):
        top.append("identity_authenticated_must_stay_false")

    top.extend(checklist_blocks(checklist_text, ruler))

    blocked = bool(top)
    findings["baseline"] = "BLOCKED" if blocked else "LOCKED"
    findings["s2_01"] = "BLOCKED" if blocked else "NOT_TESTED"
    findings["s2_unlocked"] = False
    findings["evidence_stage"] = None
    findings["effective_stage"] = None
    findings["identity_authenticated"] = False
    findings["judgment_owner"] = "human reviewer; this tool does not rule"
    return findings


def main(argv=None):
    parser = argparse.ArgumentParser(description="S2-01 baseline lock check")
    parser.add_argument("--lock", required=True)
    parser.add_argument("--s1-checklist", required=True)
    parser.add_argument("--s1-checklist-sha256", required=True)
    args = parser.parse_args(argv)
    try:
        checklist = read_trusted(args.s1_checklist, args.s1_checklist_sha256, "s1-checklist")
        try:
            text = checklist.decode("utf-8")
        except UnicodeDecodeError:
            raise ContractError("s1-checklist: not valid UTF-8") from None
        raw = read_nofollow(args.lock, "lock")
        result = check(load_json(raw, "lock"), text)
        result["lock_sha256"] = sha256(raw)
        result["s1_checklist_sha256"] = sha256(checklist)
    except ContractError as exc:
        print(json.dumps({
            "schema_version": SCHEMA,
            "contract_error": str(exc),
            "s2_01": "NOT_TESTED",
            "s2_unlocked": False,
            "evidence_stage": None,
            "effective_stage": None,
        }, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["baseline"] == "LOCKED" else 1


if __name__ == "__main__":
    sys.exit(main())
