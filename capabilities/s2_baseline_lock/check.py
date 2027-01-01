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
HTML_TEMPLATE = re.compile(
    r"<template\b[^>]*>.*?</template\s*>", re.DOTALL | re.IGNORECASE
)
HTML_TEMPLATE_OPEN = re.compile(r"<template\b", re.IGNORECASE)
HTML_NOSCRIPT = re.compile(
    r"<noscript\b[^>]*>.*?</noscript\s*>", re.DOTALL | re.IGNORECASE
)
HTML_NOSCRIPT_OPEN = re.compile(r"<noscript\b", re.IGNORECASE)
HTML_TAG_NAME = re.compile(r"[A-Za-z][A-Za-z0-9:-]*")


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


# Elements whose bodies are not rendered as normal flow text; a ruling
# line inside one is not visible evidence.
NON_RENDERED_ELEMENTS = {
    "script", "style", "template", "noscript", "details", "dialog", "datalist",
    "iframe", "object", "title", "head", "textarea", "select",
    "svg", "math", "canvas", "video", "audio", "map", "picture",
    "frameset", "noframes", "noembed", "embed", "applet", "slot", "rp", "frame", "portal",
    "fencedframe", "colgroup",
}

_CSS_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_CSS_ESCAPE = re.compile(r"\\([0-9a-fA-F]{1,6})\s?|\\(.)", re.DOTALL)


def _css_unescape(value):
    def repl(m):
        if m.group(1):
            try:
                return chr(int(m.group(1), 16))
            except (ValueError, OverflowError):
                return ""
        return m.group(2) or ""
    return _CSS_ESCAPE.sub(repl, value)


def _inset_percent(token):
    """Return a percentage inset, or 0 for a zero length; otherwise None."""
    if token in ("0", "0px", "0%", "0.0", "0.0%"):
        return 0.0
    if token.endswith("%"):
        try:
            return float(token[:-1])
        except ValueError:
            return None
    return None


def _clip_path_fully_inset(value):
    """True when clip-path:inset(...) collapses the visible box to nothing."""
    if not value.startswith("inset("):
        return False
    inner = value[6:]
    if inner.endswith(")"):
        inner = inner[:-1]
    inner = inner.split("round", 1)[0]
    parts = [part for part in inner.replace(",", " ").split() if part]
    if not parts or len(parts) > 4:
        return value.startswith("inset(100%")
    nums = [_inset_percent(part) for part in parts]
    if any(num is None for num in nums):
        return value.startswith("inset(100%")
    if len(nums) == 1:
        top = right = bottom = left = nums[0]
    elif len(nums) == 2:
        top = bottom = nums[0]
        right = left = nums[1]
    elif len(nums) == 3:
        top, right, bottom = nums
        left = right
    else:
        top, right, bottom, left = nums
    return (top + bottom) >= 100 or (right + left) >= 100


_ZERO_CLIP_RADIUS = {
    "0", "0px", "0%", "0.0", "0.0%", "0em", "0rem", "0vw", "0vh",
}


def _clip_path_zero_circle(value):
    """True when clip-path:circle(0) collapses the visible box to nothing."""
    if not value.startswith("circle("):
        return False
    inner = value[7:]
    if inner.endswith(")"):
        inner = inner[:-1]
    radius = inner.split("at", 1)[0]
    return radius in _ZERO_CLIP_RADIUS


def _clip_path_declaration(style):
    """Return the clip-path value with internal spaces kept."""
    css = _css_unescape(_CSS_COMMENT.sub("", style)).lower().replace("!important", "")
    for part in css.split(";"):
        if ":" not in part:
            continue
        key, _, val = part.partition(":")
        if re.sub(r"\s+", "", key) == "clip-path":
            return re.sub(r"\s+", " ", val.strip())
    return ""


def _clip_path_zero_ellipse(value):
    """True when clip-path:ellipse(...) collapses the visible box to nothing."""
    if not value.startswith("ellipse("):
        return False
    inner = value[8:]
    if inner.endswith(")"):
        inner = inner[:-1]
    radii = inner.split(" at ", 1)[0].strip()
    parts = [part for part in radii.replace(",", " ").split() if part]
    if len(parts) < 2:
        return False
    return parts[0] in _ZERO_CLIP_RADIUS or parts[1] in _ZERO_CLIP_RADIUS


def _clip_path_zero_polygon(value):
    """True when clip-path:polygon(...) collapses every vertex onto one point."""
    if not value.startswith("polygon("):
        return False
    inner = value[8:]
    if inner.endswith(")"):
        inner = inner[:-1]
    inner = inner.strip()
    if inner.startswith("evenodd,") or inner.startswith("nonzero,"):
        inner = inner.split(",", 1)[1]
    elif inner.startswith("evenodd ") or inner.startswith("nonzero "):
        inner = inner.split(" ", 1)[1]
    points = []
    for raw in inner.split(","):
        coords = [part for part in raw.split() if part]
        if len(coords) != 2:
            return False
        x = "0" if coords[0] in _ZERO_CLIP_RADIUS else coords[0]
        y = "0" if coords[1] in _ZERO_CLIP_RADIUS else coords[1]
        points.append((x, y))
    return bool(points) and len(set(points)) == 1


def _clip_path_zero_xywh(value):
    """True when clip-path:xywh(...) collapses width or height to nothing."""
    if not value.startswith("xywh("):
        return False
    inner = value[5:]
    if inner.endswith(")"):
        inner = inner[:-1]
    inner = inner.split(" round ", 1)[0]
    parts = [part for part in inner.replace(",", " ").split() if part]
    if len(parts) < 4:
        return False
    return parts[2] in _ZERO_CLIP_RADIUS or parts[3] in _ZERO_CLIP_RADIUS


def _clip_rect_edge(token):
    """Normalize a clip rect edge; zeros compare equal across units."""
    if token in _ZERO_CLIP_RADIUS:
        return "0"
    return token


_PATH_COMMANDS = set("MmZzLlHhVvCcSsQqTtAa")
_PATH_TOKEN = re.compile(
    r"[MmZzLlHhVvCcSsQqTtAa]|[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?"
)


def _svg_path_collapses_to_point(data):
    """True when path data never leaves a single point."""
    tokens = _PATH_TOKEN.findall(data)
    if not tokens:
        return False
    index = 0
    current_x = current_y = None
    start_x = start_y = None
    points = []
    saw_geometry = False

    def read_number():
        nonlocal index
        if index >= len(tokens) or tokens[index] in _PATH_COMMANDS:
            raise ValueError("missing path number")
        number = float(tokens[index])
        index += 1
        return number

    try:
        while index < len(tokens):
            command = tokens[index]
            if command not in _PATH_COMMANDS:
                return False
            index += 1
            relative = command.islower()
            kind = command.lower()
            if kind == "z":
                if start_x is None:
                    return False
                current_x, current_y = start_x, start_y
                points.append((current_x, current_y))
                continue
            first = True
            while index < len(tokens) and tokens[index] not in _PATH_COMMANDS:
                if kind == "m":
                    x, y = read_number(), read_number()
                    if relative and current_x is not None:
                        x += current_x
                        y += current_y
                    current_x, current_y = x, y
                    if first:
                        start_x, start_y = current_x, current_y
                        first = False
                        kind = "l"
                    points.append((current_x, current_y))
                    saw_geometry = True
                elif kind == "l":
                    x, y = read_number(), read_number()
                    if relative and current_x is not None:
                        x += current_x
                        y += current_y
                    current_x, current_y = x, y
                    points.append((current_x, current_y))
                    saw_geometry = True
                    first = False
                elif kind == "h":
                    x = read_number()
                    if relative and current_x is not None:
                        x += current_x
                    current_x = x
                    if current_y is None:
                        return False
                    points.append((current_x, current_y))
                    saw_geometry = True
                    first = False
                elif kind == "v":
                    y = read_number()
                    if relative and current_y is not None:
                        y += current_y
                    current_y = y
                    if current_x is None:
                        return False
                    points.append((current_x, current_y))
                    saw_geometry = True
                    first = False
                elif kind in ("c", "s", "q", "t"):
                    counts = {"c": 6, "s": 4, "q": 4, "t": 2}
                    coords = [read_number() for _ in range(counts[kind])]
                    if current_x is None or current_y is None:
                        return False
                    pairs = list(zip(coords[0::2], coords[1::2]))
                    for x, y in pairs:
                        if relative:
                            x += current_x
                            y += current_y
                        points.append((x, y))
                    current_x, current_y = points[-1]
                    saw_geometry = True
                    first = False
                elif kind == "a":
                    for _ in range(5):
                        read_number()
                    x, y = read_number(), read_number()
                    if relative and current_x is not None:
                        x += current_x
                        y += current_y
                    current_x, current_y = x, y
                    points.append((current_x, current_y))
                    saw_geometry = True
                    first = False
                else:
                    return False
            if first:
                return False
    except ValueError:
        return False
    if not saw_geometry or not points:
        return False
    origin_x, origin_y = points[0]
    return all(x == origin_x and y == origin_y for x, y in points)


def _clip_path_zero_path(value):
    """True when clip-path:path(...) collapses the visible box to a point."""
    value = re.sub(r"\s+", " ", value.strip())
    if not (value.startswith("path(") and value.endswith(")")):
        return False
    inner = value[5:-1].strip()
    for rule in ("evenodd", "nonzero"):
        if inner.startswith(rule):
            rest = inner[len(rule):].lstrip()
            if rest.startswith(","):
                rest = rest[1:].lstrip()
            inner = rest
            break
    if len(inner) < 2 or inner[0] not in "'\"" or inner[-1] != inner[0]:
        return False
    data = inner[1:-1].strip()
    if not data:
        return False
    return _svg_path_collapses_to_point(data)


def _clip_path_zero_rect(value):
    """True when clip-path:rect(...) collapses width or height to nothing."""
    if not value.startswith("rect("):
        return False
    inner = value[5:]
    if inner.endswith(")"):
        inner = inner[:-1]
    inner = inner.split(" round ", 1)[0]
    parts = [part for part in inner.replace(",", " ").split() if part]
    if len(parts) < 4:
        return False
    top, right, bottom, left = (_clip_rect_edge(part) for part in parts[:4])
    return top == bottom or left == right


_ZERO_SCALE = {"0", "0.0", "0%"}


def _angle_is_odd_multiple(token, unit_degrees):
    """True when a CSS angle is an odd multiple of unit_degrees."""
    token = token.strip().lower()
    if token.endswith("deg"):
        token = token[:-3]
    elif token.endswith("turn"):
        try:
            units = float(token[:-4]) * (360.0 / unit_degrees)
        except ValueError:
            return False
        nearest = round(units)
        return abs(units - nearest) < 1e-9 and int(nearest) % 2 == 1
    else:
        return False
    try:
        degrees = float(token)
    except ValueError:
        return False
    units = degrees / unit_degrees
    nearest = round(units)
    return abs(units - nearest) < 1e-9 and int(nearest) % 2 == 1


def _angle_is_odd_half_turn(token):
    """True when a CSS angle is an odd multiple of 180 degrees."""
    return _angle_is_odd_multiple(token, 180.0)


def _angle_is_odd_quarter_turn(token):
    """True when a CSS angle is an odd multiple of 90 degrees."""
    return _angle_is_odd_multiple(token, 90.0)


def _single_axis_xy_rotation_angle(value):
    """Return the angle token when transform is a single X/Y-axis rotation."""
    value = value.strip().lower()
    matched = re.fullmatch(r"rotate([xy])\(([^)]+)\)", value)
    if matched:
        return matched.group(2)
    if not (value.startswith("rotate3d(") and value.endswith(")")):
        return None
    parts = [part.strip() for part in value[9:-1].split(",")]
    if len(parts) != 4:
        return None
    try:
        axis_x = float(parts[0])
        axis_y = float(parts[1])
        axis_z = float(parts[2])
    except ValueError:
        return None
    if axis_z != 0 or (axis_x == 0 and axis_y == 0):
        return None
    if axis_x != 0 and axis_y != 0:
        return None
    return parts[3]


def _transform_shows_backface(value):
    """True when a single rotateX/rotateY/rotate3d turns the back face forward."""
    angle = _single_axis_xy_rotation_angle(value)
    return angle is not None and _angle_is_odd_half_turn(angle)


def _transform_is_edge_on(value):
    """True when a single rotateX/rotateY/rotate3d turns the element edge-on."""
    angle = _single_axis_xy_rotation_angle(value)
    return angle is not None and _angle_is_odd_quarter_turn(angle)


def _scale3d_collapses(value):
    """True when scale3d zeros the visible width or height."""
    if not value.startswith("scale3d(") or not value.endswith(")"):
        return False
    parts = value[8:-1].split(",")
    if len(parts) != 3:
        return False
    return parts[0] in _ZERO_SCALE or parts[1] in _ZERO_SCALE


def _matrix_collapses(value):
    """True when matrix() zeros the visible width or height."""
    if not value.startswith("matrix(") or not value.endswith(")"):
        return False
    parts = value[7:-1].split(",")
    if len(parts) != 6:
        return False
    return parts[0] in _ZERO_SCALE or parts[3] in _ZERO_SCALE


def _matrix3d_collapses(value):
    """True when matrix3d() zeros the visible width or height."""
    if not value.startswith("matrix3d(") or not value.endswith(")"):
        return False
    parts = value[9:-1].split(",")
    if len(parts) != 16:
        return False
    return parts[0] in _ZERO_SCALE or parts[5] in _ZERO_SCALE


def _hex_color_fully_transparent(value):
    """True when a #rgba or #rrggbbaa color has alpha 0."""
    if not value.startswith("#"):
        return False
    hexpart = value[1:]
    if len(hexpart) == 4 and all(ch in "0123456789abcdef" for ch in hexpart):
        return hexpart[3] == "0"
    if len(hexpart) == 8 and all(ch in "0123456789abcdef" for ch in hexpart):
        return hexpart[6:] == "00"
    return False


def _rgb_channel_is_full(token):
    """True when an rgb channel is 255 or 100%."""
    token = token.strip()
    if token.endswith("%"):
        try:
            return float(token[:-1]) == 100.0
        except ValueError:
            return False
    try:
        return float(token) == 255.0
    except ValueError:
        return False


def _alpha_number(token):
    """Return a CSS alpha token as a 0-1 number, or None."""
    token = token.strip()
    percent = token.endswith("%")
    if percent:
        token = token[:-1]
    try:
        value = float(token)
    except ValueError:
        return None
    if percent:
        value = value / 100.0
    return value


def _alpha_is_positive(token):
    """True when a CSS alpha token is greater than 0."""
    value = _alpha_number(token)
    return value is not None and value > 0.0


def _hex_is_white(value):
    """True when a hex color is white with alpha greater than 0."""
    value = value.strip().lower()
    if not value.startswith("#"):
        return False
    hexpart = value[1:]
    if any(ch not in "0123456789abcdef" for ch in hexpart):
        return False
    if len(hexpart) in (3, 6):
        return hexpart in ("fff", "ffffff")
    if len(hexpart) == 4:
        return hexpart[:3] == "fff" and hexpart[3] != "0"
    if len(hexpart) == 8:
        return hexpart[:6] == "ffffff" and hexpart[6:] != "00"
    return False


def _functional_rgb_opaque_white(value):
    """True when rgb()/rgba() is white with alpha greater than 0."""
    value = value.strip().lower()
    for name in ("rgba(", "rgb("):
        if not (value.startswith(name) and value.endswith(")")):
            continue
        inner = value[len(name):-1].strip()
        alpha = None
        if "/" in inner:
            inner, alpha = (part.strip() for part in inner.rsplit("/", 1))
        if "," in inner:
            parts = [part.strip() for part in inner.split(",")]
        else:
            parts = inner.split()
        if alpha is None and len(parts) == 4:
            alpha = parts[3]
            parts = parts[:3]
        if len(parts) != 3 or not all(_rgb_channel_is_full(part) for part in parts):
            return False
        if alpha is None:
            return True
        return _alpha_is_positive(alpha)
    return False


def _hsl_hue_token(token):
    """True when an hsl hue token is a number, optionally with an angle unit."""
    token = token.strip().lower()
    for unit in ("deg", "grad", "rad", "turn"):
        if token.endswith(unit):
            token = token[:-len(unit)]
            break
    try:
        float(token)
        return True
    except ValueError:
        return False


def _hsl_percent_token(token):
    """True when an hsl saturation or lightness token is a percentage."""
    token = token.strip()
    if not token.endswith("%"):
        return False
    try:
        float(token[:-1])
        return True
    except ValueError:
        return False


def _hsl_lightness_is_full(token):
    """True when hsl lightness is 100%."""
    token = token.strip()
    if not token.endswith("%"):
        return False
    try:
        return float(token[:-1]) == 100.0
    except ValueError:
        return False


def _functional_hsl_opaque_white(value):
    """True when hsl()/hsla() has lightness 100% and alpha greater than 0."""
    value = value.strip().lower()
    for name in ("hsla(", "hsl("):
        if not (value.startswith(name) and value.endswith(")")):
            continue
        inner = value[len(name):-1].strip()
        alpha = None
        if "/" in inner:
            inner, alpha = (part.strip() for part in inner.rsplit("/", 1))
        if "," in inner:
            parts = [part.strip() for part in inner.split(",")]
        else:
            parts = inner.split()
        if alpha is None and len(parts) == 4:
            alpha = parts[3]
            parts = parts[:3]
        if len(parts) != 3:
            return False
        if not (
            _hsl_hue_token(parts[0])
            and _hsl_percent_token(parts[1])
            and _hsl_lightness_is_full(parts[2])
        ):
            return False
        if alpha is None:
            return True
        return _alpha_is_positive(alpha)
    return False


def _css_fn_inner(value, name):
    """Return the inside of name(...) or None."""
    value = value.strip().lower()
    prefix = name + "("
    if not (value.startswith(prefix) and value.endswith(")")):
        return None
    return value[len(prefix):-1].strip()


def _split_css_alpha(inner):
    """Split a CSS color body into components text and optional alpha."""
    if "/" not in inner:
        return inner, None
    body, alpha = (part.strip() for part in inner.rsplit("/", 1))
    return body, alpha


def _css_color_parts(inner):
    """Split CSS color components on commas or spaces."""
    if "," in inner:
        return [part.strip() for part in inner.split(",") if part.strip()]
    return inner.split()


def _css_token_is_zero(token):
    """True when a CSS number or percentage is numerically 0."""
    token = token.strip()
    if token.endswith("%"):
        token = token[:-1]
    try:
        return float(token) == 0.0
    except ValueError:
        return False


def _lightness_is_one(token):
    """True when a 0-1 lightness token is 1 or 100%."""
    token = token.strip()
    if token.endswith("%"):
        try:
            return float(token[:-1]) == 100.0
        except ValueError:
            return False
    try:
        return float(token) == 1.0
    except ValueError:
        return False


def _lightness_is_hundred(token):
    """True when a 0-100 lightness token is 100 or 100%."""
    token = token.strip()
    if token.endswith("%"):
        token = token[:-1]
    try:
        return float(token) == 100.0
    except ValueError:
        return False


def _percent_is(token, expected):
    """True when a percentage token equals expected."""
    token = token.strip()
    if not token.endswith("%"):
        return False
    try:
        return float(token[:-1]) == expected
    except ValueError:
        return False


def _unit_channel_is_full(token):
    """True when a 0-1 color channel is 1 or 100%."""
    return _lightness_is_one(token)


def _alpha_allows_white(alpha):
    """True when alpha is omitted or greater than 0."""
    return alpha is None or _alpha_is_positive(alpha)


def _oklch_white(value):
    """True when oklch() is white with alpha greater than 0."""
    inner = _css_fn_inner(value, "oklch")
    if inner is None:
        return False
    body, alpha = _split_css_alpha(inner)
    parts = _css_color_parts(body)
    if len(parts) != 3:
        return False
    return (
        _lightness_is_one(parts[0])
        and _css_token_is_zero(parts[1])
        and _hsl_hue_token(parts[2])
        and _alpha_allows_white(alpha)
    )


def _oklab_white(value):
    """True when oklab() is white with alpha greater than 0."""
    inner = _css_fn_inner(value, "oklab")
    if inner is None:
        return False
    body, alpha = _split_css_alpha(inner)
    parts = _css_color_parts(body)
    if len(parts) != 3:
        return False
    return (
        _lightness_is_one(parts[0])
        and _css_token_is_zero(parts[1])
        and _css_token_is_zero(parts[2])
        and _alpha_allows_white(alpha)
    )


def _lab_white(value):
    """True when lab() is white with alpha greater than 0."""
    inner = _css_fn_inner(value, "lab")
    if inner is None:
        return False
    body, alpha = _split_css_alpha(inner)
    parts = _css_color_parts(body)
    if len(parts) != 3:
        return False
    return (
        _lightness_is_hundred(parts[0])
        and _css_token_is_zero(parts[1])
        and _css_token_is_zero(parts[2])
        and _alpha_allows_white(alpha)
    )


def _lch_white(value):
    """True when lch() is white with alpha greater than 0."""
    inner = _css_fn_inner(value, "lch")
    if inner is None:
        return False
    body, alpha = _split_css_alpha(inner)
    parts = _css_color_parts(body)
    if len(parts) != 3:
        return False
    return (
        _lightness_is_hundred(parts[0])
        and _css_token_is_zero(parts[1])
        and _hsl_hue_token(parts[2])
        and _alpha_allows_white(alpha)
    )


def _hwb_white(value):
    """True when hwb() is white with alpha greater than 0."""
    inner = _css_fn_inner(value, "hwb")
    if inner is None:
        return False
    body, alpha = _split_css_alpha(inner)
    parts = _css_color_parts(body)
    if len(parts) == 4 and alpha is None:
        alpha = parts[3]
        parts = parts[:3]
    if len(parts) != 3:
        return False
    return (
        _hsl_hue_token(parts[0])
        and _percent_is(parts[1], 100.0)
        and _percent_is(parts[2], 0.0)
        and _alpha_allows_white(alpha)
    )


def _color_fn_white(value):
    """True when color() has three full channels and alpha greater than 0."""
    inner = _css_fn_inner(value, "color")
    if inner is None:
        return False
    body, alpha = _split_css_alpha(inner)
    parts = _css_color_parts(body)
    if len(parts) != 4:
        return False
    return all(_unit_channel_is_full(part) for part in parts[1:]) and _alpha_allows_white(alpha)


def _split_top_level_commas(value):
    """Split a CSS argument list on commas that are not inside parentheses."""
    parts = []
    current = []
    depth = 0
    for ch in value:
        if ch == "(":
            depth += 1
            current.append(ch)
        elif ch == ")":
            depth = max(depth - 1, 0)
            current.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(ch)
    if current:
        parts.append("".join(current).strip())
    return parts


def _color_mix_component(token):
    """Drop an optional color-mix percentage from one mixed color."""
    token = token.strip()
    if token.endswith("%"):
        head, _, tail = token.rpartition(" ")
        if head and tail.endswith("%"):
            return head.strip()
    return token


def _color_mix_white(value):
    """True when color-mix() blends two white colors."""
    inner = _css_fn_inner(value, "color-mix")
    if inner is None:
        return False
    parts = _split_top_level_commas(inner)
    if len(parts) != 3 or not parts[0].startswith("in "):
        return False
    left = _color_mix_component(parts[1])
    right = _color_mix_component(parts[2])
    return _color_is_opaque_white(left) and _color_is_opaque_white(right)


def _color_is_opaque_white(value):
    """True when color is white with alpha greater than 0 on a white page."""
    value = value.strip().lower()
    if value in ("white", "canvas", "field") or _hex_is_white(value):
        return True
    return (
        _functional_rgb_opaque_white(value)
        or _functional_hsl_opaque_white(value)
        or _oklch_white(value)
        or _oklab_white(value)
        or _lab_white(value)
        or _lch_white(value)
        or _hwb_white(value)
        or _color_fn_white(value)
        or _color_mix_white(value)
    )


def _scale_declaration(style):
    """Return the scale property value with internal spaces kept."""
    css = _css_unescape(_CSS_COMMENT.sub("", style)).lower().replace("!important", "")
    for part in css.split(";"):
        if ":" not in part:
            continue
        key, _, val = part.partition(":")
        if re.sub(r"\s+", "", key) == "scale":
            return re.sub(r"\s+", " ", val.strip())
    return ""


def _scale_token_is_zero(token):
    """True when a CSS scale token is numerically 0."""
    token = token.strip()
    if token.endswith("%"):
        token = token[:-1]
    try:
        return float(token) == 0.0
    except ValueError:
        return False


def _scale_property_collapses(value):
    """True when the scale property collapses the visible width or height."""
    if not value or value == "none":
        return False
    parts = value.split()
    if not parts:
        return False
    if _scale_token_is_zero(parts[0]):
        return True
    if len(parts) >= 2 and _scale_token_is_zero(parts[1]):
        return True
    return False


def _color_declaration(style):
    """Return the color value with internal spaces kept."""
    css = _css_unescape(_CSS_COMMENT.sub("", style)).lower().replace("!important", "")
    for part in css.split(";"):
        if ":" not in part:
            continue
        key, _, val = part.partition(":")
        if re.sub(r"\s+", "", key) == "color":
            return re.sub(r"\s+", " ", val.strip())
    return ""


def _webkit_text_fill_declaration(style):
    """Return -webkit-text-fill-color with internal spaces kept."""
    css = _css_unescape(_CSS_COMMENT.sub("", style)).lower().replace("!important", "")
    for part in css.split(";"):
        if ":" not in part:
            continue
        key, _, val = part.partition(":")
        if re.sub(r"\s+", "", key) == "-webkit-text-fill-color":
            return re.sub(r"\s+", " ", val.strip())
    return ""


def _fill_overrides_color(fill):
    """True when a webkit fill color paints the text and is not white."""
    if not fill:
        return False
    stripped = re.sub(r"\s+", "", fill)
    if stripped in ("transparent", "rgba(0,0,0,0)"):
        return False
    if _hex_color_fully_transparent(stripped):
        return False
    if _functional_color_fully_transparent(fill):
        return False
    if _color_is_opaque_white(fill):
        return False
    return True


def _alpha_is_zero(token):
    """True when a CSS alpha token is numerically 0."""
    token = token.strip()
    if token.endswith("%"):
        token = token[:-1]
    try:
        return float(token) == 0.0
    except ValueError:
        return False


def _zoom_hides(token):
    """True when zoom is 0, or a positive value below 0.05 that Chrome does not paint."""
    if not token:
        return False
    raw = token.strip()
    percent = raw.endswith("%")
    if percent:
        raw = raw[:-1]
    try:
        value = float(raw)
    except ValueError:
        return False
    if percent:
        value = value / 100.0
    if value == 0.0:
        return True
    return 0.0 < value < 0.05


def _opacity_hides(token):
    """True when opacity is 0, or a positive value below 0.01 that Chrome does not paint."""
    if not token:
        return False
    if _alpha_is_zero(token):
        return True
    raw = token.strip()
    percent = raw.endswith("%")
    if percent:
        raw = raw[:-1]
    try:
        value = float(raw)
    except ValueError:
        return False
    if percent:
        value = value / 100.0
    return 0.0 < value < 0.01


def _css_length_number(value):
    """Return the numeric part of a CSS length, or None when it is not a length."""
    value = value.strip().lower()
    if not value:
        return None
    for unit in (
        "rem", "em", "ex", "ch", "vw", "vh", "vmin", "vmax",
        "px", "pt", "pc", "in", "cm", "mm", "q", "%",
    ):
        if value.endswith(unit):
            value = value[:-len(unit)]
            break
    try:
        return float(value)
    except ValueError:
        return None


def _css_length_is_zero(value):
    """True when a CSS length is numerically 0, with or without a unit."""
    number = _css_length_number(value)
    return number is not None and number == 0.0


def _css_px_height_unpainted(value):
    """True when height is 0, or a px length below 3 that Chrome does not paint."""
    if _css_length_is_zero(value):
        return True
    stripped = value.strip().lower()
    if not stripped.endswith("px"):
        return False
    number = _css_length_number(stripped)
    return number is not None and 0.0 < number < 3.0


def _css_length_is_positive(value):
    """True when a CSS length is numerically greater than 0."""
    number = _css_length_number(value)
    return number is not None and number > 0.0


def _contain_declaration(style):
    """Return the contain property value with internal spaces kept."""
    css = _css_unescape(_CSS_COMMENT.sub("", style)).lower().replace("!important", "")
    for part in css.split(";"):
        if ":" not in part:
            continue
        key, _, val = part.partition(":")
        if re.sub(r"\s+", "", key) == "contain":
            return re.sub(r"\s+", " ", val.strip())
    return ""


def _contain_has_size_and_paint(value):
    """True when contain includes both size and paint, including strict."""
    value = value.strip().lower()
    if value == "strict":
        return True
    parts = set(value.split())
    return "size" in parts and "paint" in parts


def _contain_has_paint(value):
    """True when contain includes paint, including content and strict."""
    value = value.strip().lower()
    if value in ("strict", "content"):
        return True
    return "paint" in set(value.split())


def _contain_paint_zero_box(style, declarations):
    """True when paint containment clips a box collapsed to zero size."""
    if not _contain_has_paint(_contain_declaration(style)):
        return False
    return any(
        _css_length_is_zero(declarations.get(key, ""))
        for key in ("height", "max-height", "width", "max-width", "line-height")
    )


def _filter_blur_hides(value):
    """True when filter blur radius is at least 4px, which Chrome leaves unreadable."""
    value = value.strip().lower()
    for matched in re.finditer(r"blur\(([^)]*)\)", value):
        arg = matched.group(1).strip()
        if not arg.endswith("px"):
            continue
        number = _css_length_number(arg)
        if number is not None and number >= 4.0:
            return True
    return False


def _split_css_commas(value):
    """Split a CSS value on commas that are not inside parentheses."""
    parts = []
    current = []
    depth = 0
    for ch in value:
        if ch == "(":
            depth += 1
            current.append(ch)
        elif ch == ")":
            depth = max(0, depth - 1)
            current.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(ch)
    if current:
        parts.append("".join(current).strip())
    return [part for part in parts if part]


def _mask_stop_fully_transparent(stop):
    """True when a mask gradient color stop is fully transparent."""
    token = stop.strip().lower()
    if not token:
        return False
    if token == "transparent" or token.startswith("transparent "):
        return True
    color = token.split()[0]
    if color.startswith(("rgba(", "rgb(", "hsla(", "hsl(")):
        # Keep the functional color, including commas, then drop a trailing position.
        matched = re.match(r"((?:rgba?|hsla?)\([^)]*\))", token)
        if not matched:
            return False
        color = matched.group(1)
    return (
        color == "transparent"
        or _hex_color_fully_transparent(color)
        or _functional_color_fully_transparent(color)
    )


def _linear_gradient_fully_transparent(value):
    """True when linear-gradient(...) uses only fully transparent color stops."""
    value = value.strip().lower()
    if not (value.startswith("linear-gradient(") and value.endswith(")")):
        return False
    parts = _split_css_commas(value[len("linear-gradient("):-1])
    if not parts:
        return False
    stops = []
    for index, part in enumerate(parts):
        if index == 0 and (
            part.startswith("to ")
            or part.endswith(("deg", "turn", "rad", "grad"))
        ):
            continue
        stops.append(part)
    return bool(stops) and all(_mask_stop_fully_transparent(stop) for stop in stops)


def _radial_gradient_prefix(part):
    """True when a radial-gradient first argument is shape, size, or position."""
    part = part.strip().lower()
    if not part:
        return False
    if part.startswith(("circle", "ellipse", "closest-", "farthest-", "at ")):
        return True
    if " at " in part:
        return True
    tokens = part.split()
    return bool(tokens) and all(
        token in ("circle", "ellipse") or _css_length_number(token) is not None
        for token in tokens
    )


def _radial_gradient_fully_transparent(value):
    """True when radial-gradient(...) uses only fully transparent color stops."""
    value = value.strip().lower()
    if not (value.startswith("radial-gradient(") and value.endswith(")")):
        return False
    parts = _split_css_commas(value[len("radial-gradient("):-1])
    if not parts:
        return False
    stops = []
    for index, part in enumerate(parts):
        if index == 0 and _radial_gradient_prefix(part):
            continue
        stops.append(part)
    return bool(stops) and all(_mask_stop_fully_transparent(stop) for stop in stops)


def _conic_gradient_prefix(part):
    """True when a conic-gradient first argument is from-angle or at-position."""
    part = part.strip().lower()
    return part.startswith(("from ", "at "))


def _conic_gradient_fully_transparent(value):
    """True when conic-gradient(...) uses only fully transparent color stops."""
    value = value.strip().lower()
    if not (value.startswith("conic-gradient(") and value.endswith(")")):
        return False
    parts = _split_css_commas(value[len("conic-gradient("):-1])
    if not parts:
        return False
    stops = []
    for index, part in enumerate(parts):
        if index == 0 and _conic_gradient_prefix(part):
            continue
        stops.append(part)
    return bool(stops) and all(_mask_stop_fully_transparent(stop) for stop in stops)


def _mask_hides(style):
    """True when mask / mask-image is a fully transparent gradient."""
    css = _css_unescape(_CSS_COMMENT.sub("", style)).lower().replace("!important", "")
    for part in css.split(";"):
        if ":" not in part:
            continue
        key, _, val = part.partition(":")
        key = re.sub(r"\s+", "", key)
        if key in ("mask-image", "-webkit-mask-image", "mask", "-webkit-mask"):
            normalized = re.sub(r"\s+", " ", val.strip())
            if (
                _linear_gradient_fully_transparent(normalized)
                or _radial_gradient_fully_transparent(normalized)
                or _conic_gradient_fully_transparent(normalized)
            ):
                return True
    return False


def _font_size_is_zero(value):
    """True when font-size is 0, or a px length below 1 that Chrome does not paint."""
    number = _css_length_number(value)
    if number is None:
        return False
    if number == 0.0:
        return True
    stripped = value.strip().lower()
    return stripped.endswith("px") and 0.0 < number < 1.0


def _text_indent_hides(value):
    """True when text-indent pushes the first line fully off the left edge."""
    value = value.strip().lower()
    if value.startswith("-999"):
        return True
    number = _css_length_number(value)
    if number is None:
        return False
    if value.endswith("vw") and number <= -100.0:
        return True
    if value.endswith("em") and number <= -100.0:
        return True
    return False


def _position_offset_hides(value):
    """True when a positioned offset reaches 999, or a viewport length of -100."""
    value = value.strip().lower()
    matched = re.match(r"-([0-9]+)", value)
    if matched and int(matched.group(1)) >= 999:
        return True
    number = _css_length_number(value)
    if number is None:
        return False
    return (value.endswith("vw") or value.endswith("vh")) and number <= -100.0


def _style_declaration(style, name):
    """Return one declaration value with internal spaces kept."""
    css = _css_unescape(_CSS_COMMENT.sub("", style)).lower().replace("!important", "")
    for part in css.split(";"):
        if ":" not in part:
            continue
        key, _, val = part.partition(":")
        if re.sub(r"\s+", "", key) == name:
            return re.sub(r"\s+", " ", val.strip())
    return ""


def _translate_axis_hides(token, axis):
    """True when a translate shift moves the ruling fully off that axis."""
    token = token.strip().lower()
    number = _css_length_number(token)
    if number is None or number > -100.0:
        return False
    if axis == "x":
        return token.endswith("vw")
    if axis == "y":
        return token.endswith("vh") or token.endswith("vw")
    return False


def _translate_components_hide(parts):
    """True when translate x or y components leave the viewport."""
    if not parts:
        return False
    if _translate_axis_hides(parts[0], "x"):
        return True
    if len(parts) >= 2 and _translate_axis_hides(parts[1], "y"):
        return True
    return False


def _split_translate_args(inner):
    """Split translate() arguments on commas or spaces."""
    inner = inner.strip()
    if "," in inner:
        return [part.strip() for part in inner.split(",") if part.strip()]
    return inner.split()


_TRANSLATE_FN = re.compile(
    r"translate(3d|x|y)?\(([^)]*)\)"
)


def _transform_translate_hides(transform):
    """True when transform translate functions move the ruling off-screen."""
    transform = transform.strip().lower()
    for match in _TRANSLATE_FN.finditer(transform):
        kind = match.group(1) or ""
        parts = _split_translate_args(match.group(2))
        if kind == "x" and parts and _translate_axis_hides(parts[0], "x"):
            return True
        if kind == "y" and parts and _translate_axis_hides(parts[0], "y"):
            return True
        if kind in ("", "3d") and _translate_components_hide(parts):
            return True
    return False


def _translate_property_hides(value):
    """True when the translate property moves the ruling off-screen."""
    value = value.strip().lower()
    if not value or value == "none":
        return False
    return _translate_components_hide(value.split())


def _functional_color_fully_transparent(value):
    """True when rgb()/rgba()/hsl()/hsla() has alpha 0."""
    value = value.strip()
    for name in ("rgba(", "rgb(", "hsla(", "hsl("):
        if not (value.startswith(name) and value.endswith(")")):
            continue
        inner = value[len(name):-1].strip()
        if "/" in inner:
            return _alpha_is_zero(inner.rsplit("/", 1)[1])
        parts = [part.strip() for part in inner.split(",")]
        if len(parts) == 4:
            return _alpha_is_zero(parts[3])
        return False
    return False


def _style_hides(style):
    """True when an inline style makes the element invisible."""
    css = _css_unescape(_CSS_COMMENT.sub("", style)).lower()
    css = re.sub(r"\s+", "", css).replace("!important", "")
    declarations = {}
    for part in css.split(";"):
        if ":" in part:
            key, _, val = part.partition(":")
            declarations[key] = val
    if declarations.get("display") == "none":
        return True
    if declarations.get("visibility") in ("hidden", "collapse"):
        return True
    if declarations.get("content-visibility") == "hidden":
        return True
    if _opacity_hides(declarations.get("opacity", "")):
        return True
    if _font_size_is_zero(declarations.get("font-size", "")):
        return True
    if declarations.get("color") in ("transparent", "rgba(0,0,0,0)"):
        return True
    fill = _webkit_text_fill_declaration(style)
    if _color_is_opaque_white(_color_declaration(style)) and not _fill_overrides_color(fill):
        return True
    if _hex_color_fully_transparent(declarations.get("color", "")):
        return True
    if _functional_color_fully_transparent(_color_declaration(style)):
        return True
    if declarations.get("-webkit-text-fill-color") in ("transparent", "rgba(0,0,0,0)"):
        return True
    if _color_is_opaque_white(_webkit_text_fill_declaration(style)):
        return True
    if declarations.get("text-fill-color") in ("transparent", "rgba(0,0,0,0)"):
        return True
    if _clip_path_fully_inset(declarations.get("clip-path", "")):
        return True
    if _clip_path_zero_circle(declarations.get("clip-path", "")):
        return True
    if _clip_path_zero_ellipse(_clip_path_declaration(style)):
        return True
    if _clip_path_zero_polygon(_clip_path_declaration(style)):
        return True
    if _clip_path_zero_xywh(_clip_path_declaration(style)):
        return True
    if _clip_path_zero_rect(_clip_path_declaration(style)):
        return True
    if _clip_path_zero_path(_clip_path_declaration(style)):
        return True
    if declarations.get("clip", "").startswith("rect(0"):
        return True
    if _text_indent_hides(declarations.get("text-indent", "")):
        return True
    if declarations.get("position") in ("absolute", "fixed", "relative"):
        for side in ("left", "top", "right", "bottom"):
            if _position_offset_hides(declarations.get(side, "")):
                return True
    for key, val in declarations.items():
        if key.startswith("margin") or key in ("translate", "transform"):
            matched = re.search(r"-([0-9]+)", val)
            if matched and int(matched.group(1)) >= 999:
                return True
    if _transform_translate_hides(_style_declaration(style, "transform")):
        return True
    if _translate_property_hides(_style_declaration(style, "translate")):
        return True
    if declarations.get("filter", "").startswith("opacity(0"):
        return True
    if declarations.get("-webkit-filter", "").startswith("opacity(0"):
        return True
    if declarations.get("transform", "").startswith("scale(0"):
        return True
    if _scale_property_collapses(_scale_declaration(style)):
        return True
    if declarations.get("transform", "").startswith("scaley(0"):
        return True
    if declarations.get("transform", "").startswith("scalex(0"):
        return True
    if _scale3d_collapses(declarations.get("transform", "")):
        return True
    if _matrix_collapses(declarations.get("transform", "")):
        return True
    if _matrix3d_collapses(declarations.get("transform", "")):
        return True
    if (
        declarations.get("backface-visibility") == "hidden"
        and _transform_shows_backface(declarations.get("transform", ""))
    ):
        return True
    if _transform_is_edge_on(declarations.get("transform", "")):
        return True
    if (
        _contain_has_size_and_paint(_contain_declaration(style))
        and not _css_length_is_positive(declarations.get("height", ""))
    ):
        return True
    if _mask_hides(style):
        return True
    if _contain_paint_zero_box(style, declarations):
        return True
    if _filter_blur_hides(declarations.get("filter", "")):
        return True
    if _filter_blur_hides(declarations.get("-webkit-filter", "")):
        return True
    if _zoom_hides(declarations.get("zoom", "")):
        return True
    if declarations.get("overflow") in ("hidden", "clip") and (
        _css_px_height_unpainted(declarations.get("max-height", ""))
        or _css_px_height_unpainted(declarations.get("height", ""))
        or _css_length_is_zero(declarations.get("max-width", ""))
        or _css_length_is_zero(declarations.get("width", ""))
        or _css_length_is_zero(declarations.get("line-height", ""))
    ):
        return True
    if (
        declarations.get("width") in ("0", "0px")
        and declarations.get("height") in ("0", "0px")
        and declarations.get("overflow") in ("hidden", "clip")
    ):
        return True
    if declarations.get("overflow-x") in ("hidden", "clip") and (
        _css_length_is_zero(declarations.get("width", ""))
        or _css_length_is_zero(declarations.get("max-width", ""))
    ):
        return True
    if declarations.get("overflow-x") == "hidden" and (
        _css_px_height_unpainted(declarations.get("height", ""))
        or _css_px_height_unpainted(declarations.get("max-height", ""))
        or _css_length_is_zero(declarations.get("line-height", ""))
    ):
        return True
    if declarations.get("overflow-y") in ("hidden", "clip") and (
        _css_px_height_unpainted(declarations.get("height", ""))
        or _css_px_height_unpainted(declarations.get("max-height", ""))
        or _css_length_is_zero(declarations.get("line-height", ""))
    ):
        return True
    if declarations.get("overflow-y") == "hidden" and (
        _css_length_is_zero(declarations.get("width", ""))
        or _css_length_is_zero(declarations.get("max-width", ""))
    ):
        return True
    return False


def _attrs_hide(name, attrs):
    """True when an opening tag's attributes make the element hidden."""
    if "hidden" in attrs or "popover" in attrs:
        return True
    if attrs.get("aria-hidden", "").strip().lower() == "true":
        return True
    if name.lower() in NON_RENDERED_ELEMENTS:
        return True
    if "style" in attrs and _style_hides(attrs["style"]):
        return True
    return False


def _parse_html_tag(text, start):
    """Parse one HTML tag at start, keeping quoted '>' inside the tag."""
    n = len(text)
    if start >= n or text[start] != "<":
        return None
    i = start + 1
    closing = False
    if i < n and text[i] == "/":
        closing = True
        i += 1
    matched = HTML_TAG_NAME.match(text, i)
    if not matched:
        return None
    name = matched.group(0)
    i = matched.end()
    attrs = {}
    while i < n:
        while i < n and (text[i].isspace() or text[i] == "/"):
            i += 1
        if i >= n:
            # Unclosed open tag at EOF: still apply hidden detection so
            # "<div hidden" drops the following ruling text.
            return {
                "start": start,
                "end": n,
                "name": name,
                "closing": closing,
                "hidden": (not closing) and _attrs_hide(name, attrs),
                "attrs": attrs,
            }
        if text[i] == ">":
            return {
                "start": start,
                "end": i + 1,
                "name": name,
                "closing": closing,
                "hidden": (not closing) and _attrs_hide(name, attrs),
                "attrs": attrs,
            }
        attr_match = re.match(r"[^\s=/>]+", text[i:])
        if not attr_match:
            i += 1
            continue
        attr_name = attr_match.group(0).lower()
        i += attr_match.end()
        while i < n and text[i].isspace():
            i += 1
        attr_value = ""
        if i < n and text[i] == "=":
            i += 1
            while i < n and text[i].isspace():
                i += 1
            if i < n and text[i] in "\"'":
                quote = text[i]
                i += 1
                value_start = i
                while i < n and text[i] != quote:
                    i += 1
                if i < n:
                    attr_value = text[value_start:i]
                    i += 1
                else:
                    # Unclosed quote: recover at '>' so a hiding style
                    # such as display:none is still recognized.
                    gt = text.find(">", value_start)
                    if gt == -1:
                        # No '>' either: recover the rest of this line so
                        # '<div style="display:none' still hides following text.
                        nl = text.find("\n", value_start)
                        if nl == -1:
                            attr_value = text[value_start:]
                            end = n
                        else:
                            attr_value = text[value_start:nl]
                            end = nl
                        attrs[attr_name] = attr_value
                        return {
                            "start": start,
                            "end": end,
                            "name": name,
                            "closing": closing,
                            "hidden": (not closing) and _attrs_hide(name, attrs),
                            "attrs": attrs,
                        }
                    attr_value = text[value_start:gt]
                    i = gt
            else:
                value_match = re.match(r"[^\s>]*", text[i:])
                attr_value = value_match.group(0)
                i += value_match.end()
        attrs[attr_name] = attr_value
    return None


def _next_html_tag(text, start=0):
    """Return the next parseable HTML tag at or after start."""
    i = start
    n = len(text)
    while i < n:
        lt = text.find("<", i)
        if lt == -1:
            return None
        parsed = _parse_html_tag(text, lt)
        if parsed is not None:
            return parsed
        i = lt + 1
    return None


def _hidden_element_end(text, tag, pos):
    """Return the index after the matching close tag, or None if unclosed."""
    depth = 1
    tag_lower = tag.lower()
    while depth:
        parsed = _next_html_tag(text, pos)
        if parsed is None:
            return None
        if parsed["name"].lower() == tag_lower:
            if parsed["closing"]:
                depth -= 1
            else:
                depth += 1
        pos = parsed["end"]
    return pos


def _hidden_css_selectors(text):
    """Class, id, tag, descendant, and child selectors that a <style> block hides."""
    selectors = set()
    for body in re.findall(r"<style\b[^>]*>(.*?)</style\s*>", text, re.DOTALL | re.IGNORECASE):
        css = _css_unescape(_CSS_COMMENT.sub("", body))
        for selector, declarations in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
            if _style_hides(declarations):
                for part in selector.split(","):
                    part = part.strip()
                    if part:
                        selectors.add(part)
    return selectors


_VOID_HTML_TAGS = frozenset((
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
))
_SIMPLE_SELECTOR = re.compile(
    r"^(?:(?P<tag>[A-Za-z][\w-]*))?(?P<rest>(?:[.#][\w-]+)*)$"
)


def _html_node(tag):
    attrs = tag.get("attrs", {})
    return {
        "name": tag["name"].lower(),
        "classes": attrs.get("class", "").split(),
        "id": attrs.get("id"),
    }


def _parse_simple_selector(part):
    part = part.strip()
    if not part or any(ch in part for ch in ":[]+~*()"):
        return None
    matched = _SIMPLE_SELECTOR.fullmatch(part)
    if matched is None:
        return None
    tag = matched.group("tag")
    rest = matched.group("rest") or ""
    if not tag and not rest:
        return None
    classes = []
    ident = None
    for token in re.findall(r"[.#][\w-]+", rest):
        if token[0] == ".":
            classes.append(token[1:])
        else:
            ident = token[1:]
    return {
        "tag": tag.lower() if tag else None,
        "classes": classes,
        "id": ident,
    }


def _simple_selector_matches(spec, node):
    if spec["tag"] and spec["tag"] != node["name"]:
        return False
    if spec["id"] and spec["id"] != node.get("id"):
        return False
    return all(cls in node["classes"] for cls in spec["classes"])


def _selector_tokens(selector):
    tokens = []
    buf = []
    i = 0
    text = selector.strip()
    while i < len(text):
        ch = text[i]
        if ch == ">":
            if buf:
                tokens.append(("sel", "".join(buf).strip()))
                buf = []
            tokens.append(("comb", ">"))
            i += 1
            continue
        if ch.isspace():
            if buf:
                tokens.append(("sel", "".join(buf).strip()))
                buf = []
            while i < len(text) and text[i].isspace():
                i += 1
            if i < len(text) and text[i] == ">":
                continue
            if tokens and tokens[-1][0] == "sel":
                tokens.append(("comb", " "))
            continue
        buf.append(ch)
        i += 1
    if buf:
        tokens.append(("sel", "".join(buf).strip()))
    return tokens


def _selector_matches(selector, node, ancestors):
    tokens = _selector_tokens(selector)
    if not tokens or tokens[0][0] != "sel" or tokens[-1][0] != "sel":
        return False
    parts = []
    combinators = []
    expect_sel = True
    for kind, value in tokens:
        if expect_sel:
            if kind != "sel":
                return False
            spec = _parse_simple_selector(value)
            if spec is None:
                return False
            parts.append(spec)
            expect_sel = False
            continue
        if kind != "comb":
            return False
        combinators.append(value)
        expect_sel = True
    if expect_sel or len(combinators) != len(parts) - 1:
        return False
    if not _simple_selector_matches(parts[-1], node):
        return False
    ancestor_index = len(ancestors) - 1
    for spec, combinator in zip(reversed(parts[:-1]), reversed(combinators)):
        if combinator == ">":
            if ancestor_index < 0 or not _simple_selector_matches(spec, ancestors[ancestor_index]):
                return False
            ancestor_index -= 1
            continue
        found = False
        while ancestor_index >= 0:
            if _simple_selector_matches(spec, ancestors[ancestor_index]):
                found = True
                ancestor_index -= 1
                break
            ancestor_index -= 1
        if not found:
            return False
    return True


def _selector_hides(tag, selectors, ancestors):
    node = _html_node(tag)
    return any(_selector_matches(selector, node, ancestors) for selector in selectors)


def _tag_is_void(text, tag):
    if tag["name"].lower() in _VOID_HTML_TAGS:
        return True
    raw = text[tag["start"]:tag["end"]].rstrip()
    return raw.endswith("/>")


def strip_html_hidden_elements(text):
    """Drop bodies of elements that carry a hidden attribute."""
    selectors = _hidden_css_selectors(text)
    while True:
        pos = 0
        matched = None
        ancestors = []
        while True:
            parsed = _next_html_tag(text, pos)
            if parsed is None:
                break
            if parsed["closing"]:
                name = parsed["name"].lower()
                for index in range(len(ancestors) - 1, -1, -1):
                    if ancestors[index]["name"] == name:
                        del ancestors[index:]
                        break
                pos = parsed["end"]
                continue
            if parsed["hidden"] or _selector_hides(parsed, selectors, ancestors):
                matched = parsed
                break
            if not _tag_is_void(text, parsed):
                ancestors.append(_html_node(parsed))
            pos = parsed["end"]
        if matched is None:
            return text
        start = matched["start"]
        end = _hidden_element_end(text, matched["name"], matched["end"])
        if end is None:
            return text[:start]
        text = text[:start] + text[end:]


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
    # Hidden-element stripping runs first so <style> rules are still
    # present for class/id selector matching; the element strippers
    # below remain as a second pass for anything left over.
    return strip_html_noscripts(
        strip_html_templates(
            strip_html_details(
                strip_html_styles(
                    strip_html_scripts(strip_html_hidden_elements(text))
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
    # Blocking markers count wherever they appear, including comments
    # and attributes, so decode entities without dropping anything.
    decoded = strip_invisible(text)
    for _ in range(4):
        nxt = strip_invisible(html.unescape(decoded))
        if nxt == decoded:
            break
        decoded = nxt
    cjk_only = "".join(ch for ch in decoded if _is_cjk(ch))
    latin_only = "".join(
        ch for ch in decoded if ch.isascii() and (ch.isalnum() or ch == "_")
    )
    haystacks = (visible, raw_visible, markup_kept, cjk_only, latin_only)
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
