#!/usr/bin/env python3
"""S1-05 supervised-task binding check (stdlib only).

Binds each expected business item to a supervision record, an artifact whose
bytes are re-read here, an independent recount and a final SHA-256. The
binding file is data: recorded commands are never executed. Names are not
authenticated. A complete binding is a structural result only; S1-05 and
evidence_stage are never written as passed.

Exit codes: 0 every item bound, 1 binding incomplete or mismatched,
2 contract error (bad arguments, unreadable or untrusted inputs).
"""
import argparse
import datetime
import errno
import hashlib
import json
import os
import re
import stat
import sys
import unicodedata

SCHEMA = "s1-05-binding/v1"
MAX_BYTES = 16 * 1024 * 1024
MAX_DEPTH = 64
SHA_HEX = set("0123456789abcdef")
# Default-ignorable code points outside category Cf; they render as nothing.
INVISIBLE = {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x3164, 0xFFA0,
             *range(0x180B, 0x1810), *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0)}


class ContractError(Exception):
    pass


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def is_sha(value):
    return isinstance(value, str) and len(value) == 64 and set(value) <= SHA_HEX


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


def unique_object(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ContractError(f"duplicate key {key!r}")
        out[key] = value
    return out


def too_deep(data):
    level, depth = [data], 0
    while level:
        containers = [v for v in level if isinstance(v, (dict, list))]
        depth += bool(containers)
        if depth > MAX_DEPTH:
            return True
        level = [child for v in containers for child in (v.values() if isinstance(v, dict) else v)]
    return False


def load_json(raw, label):
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
        # The interpreter's own limits differ by version and between json and repr.
        if too_deep(data):
            raise ContractError(f"{label}: nested deeper than {MAX_DEPTH} levels")
        # An escaped lone surrogate parses but cannot be hashed, opened or printed.
        json.dumps(data, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError) as exc:
        raise ContractError(f"{label}: not usable UTF-8 JSON: {type(exc).__name__}") from None
    return data


def read_regular(root_fd, rel):
    """Read rel under root_fd without following symlinks at any level."""
    if not isinstance(rel, str) or not rel or rel.startswith("/") or "\\" in rel or "\x00" in rel:
        return None, "path_invalid"
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None, "path_invalid"
    fds = []
    try:
        cur = root_fd
        for part in parts[:-1]:
            cur = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur)
            fds.append(cur)
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=cur)
        fds.append(fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None, "not_regular"
        if info.st_size > MAX_BYTES:
            return None, "too_large"
        chunks, total = [], 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_BYTES:
                return None, "too_large"
            chunks.append(chunk)
        return b"".join(chunks), None
    except OSError as exc:
        if exc.errno == errno.ENOENT:
            return None, "missing"
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            return None, "symlink_or_not_dir"
        return None, "unreadable"
    finally:
        for fd in reversed(fds):
            os.close(fd)


def read_trusted(path, expected_sha, label):
    if not is_sha(expected_sha):
        raise ContractError(f"{label}: trusted SHA-256 must be 64 lowercase hex")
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
    if sha256(data) != expected_sha:
        raise ContractError(f"{label}: SHA-256 differs from the trusted digest")
    return load_json(data, label)


def parse_time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def nonempty_str(value):
    return isinstance(value, str) and value.strip() != ""


def name_key(value):
    """Comparison key for a name; "" when there is no visible name."""
    if not isinstance(value, str):
        return ""
    # Folding can undo normalisation, so normalise on both sides of it.
    folded = unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", value).casefold())
    return "".join(c for c in folded
                   if not c.isspace() and unicodedata.category(c) not in ("Cc", "Cf")
                   and ord(c) not in INVISIBLE)


def shared_material(items, binding):
    """Files, by declared SHA-256, that fill more than one role. Reported, never judged."""
    uses = {}
    refs = []
    for item in items:
        item_id = item.get("id") if isinstance(item, dict) else None
        if isinstance(item_id, str):
            refs.append((f"{item_id}:artifact", as_object(item.get("artifact")).get("sha256")))
            refs.append((f"{item_id}:supervision_record", as_object(item.get("supervision")).get("record_sha256")))
    refs.append(("recount_output", as_object(binding.get("recount")).get("output_sha256")))
    refs.append(("delivery", as_object(binding.get("delivery")).get("sha256")))
    for role, digest in refs:
        if is_sha(digest):
            uses.setdefault(digest, []).append(role)
    return [{"sha256": digest, "used_by": roles} for digest, roles in sorted(uses.items()) if len(roles) > 1]


def as_object(value):
    return value if isinstance(value, dict) else {}


def contains_id(data, item_id):
    """True only when item_id appears as a whole token, not as a substring of a longer id."""
    if not nonempty_str(item_id) or not isinstance(data, (bytes, bytearray)):
        return False
    pattern = re.compile(
        rb"(?<![A-Za-z0-9_-])" + re.escape(item_id.encode("utf-8")) + rb"(?![A-Za-z0-9_-])"
    )
    return pattern.search(data) is not None


def load_item_list(data, label):
    if not isinstance(data, dict) or not isinstance(data.get("items"), list) or not data["items"]:
        raise ContractError(f"{label}: needs a non-empty items list")
    ids, sources = [], set()
    for entry in data["items"]:
        if not isinstance(entry, dict) or not nonempty_str(entry.get("id")) or not nonempty_str(entry.get("source")):
            raise ContractError(f"{label}: each item needs id and source strings")
        if entry["id"] in ids or entry["source"] in sources:
            raise ContractError(f"{label}: duplicate id or source")
        ids.append(entry["id"])
        sources.add(entry["source"])
    return data["items"]


def canonical_items(items):
    """Digest input for final_sha256: every item's id, source and SHA fields."""
    rows = []
    for item in items:
        if not isinstance(item, dict):
            continue
        artifact = as_object(item.get("artifact"))
        supervision = as_object(item.get("supervision"))
        rows.append({
            "id": item.get("id"),
            "source": item.get("source"),
            "artifact_sha256": artifact.get("sha256"),
            "supervision_record_sha256": supervision.get("record_sha256"),
        })
    rows.sort(key=lambda r: str(r["id"]))
    return json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def check_file_ref(root_fd, ref, prefix, problems):
    if not isinstance(ref, dict):
        problems.append(f"{prefix}_absent")
        return None
    if not is_sha(ref.get("sha256")):
        problems.append(f"{prefix}_sha_invalid")
        return None
    data, why = read_regular(root_fd, ref.get("path"))
    if why:
        problems.append(f"{prefix}_{why}")
        return None
    if not data.strip():
        problems.append(f"{prefix}_empty")
        return None
    if sha256(data) != ref["sha256"]:
        problems.append(f"{prefix}_sha_mismatch")
        return None
    return data


def check_item(root_fd, item, expected_source, producer, not_before, window):
    problems = []
    if item.get("source") != expected_source:
        problems.append("source_mismatch")
    sup = item.get("supervision")
    if not isinstance(sup, dict):
        problems.append("supervision_absent")
    else:
        supervisor = sup.get("supervisor")
        if not name_key(supervisor):
            problems.append("supervisor_absent")
        elif name_key(supervisor) == name_key(producer):
            problems.append("supervisor_is_producer")
        steps = sup.get("step_ids")
        if not isinstance(steps, list) or not steps or not all(nonempty_str(s) for s in steps):
            problems.append("supervision_steps_absent")
        elif len(set(steps)) != len(steps):
            problems.append("supervision_steps_duplicate")
        observed = parse_time(sup.get("observed_at"))
        if observed is None:
            problems.append("supervision_time_invalid")
        else:
            if observed < not_before:
                problems.append("supervision_backfilled")
            if window and not (window[0] <= observed <= window[1]):
                problems.append("supervision_outside_window")
        record = check_file_ref(root_fd, {"path": sup.get("record_path"), "sha256": sup.get("record_sha256")},
                                "supervision_record", problems)
        if record is not None and nonempty_str(item.get("id")) and not contains_id(record, item["id"]):
            problems.append("supervision_record_unrelated")
    check_file_ref(root_fd, item.get("artifact"), "artifact", problems)
    return problems


def check(binding, expected_items, excluded_items, root_fd, not_before):
    findings = {"schema_version": SCHEMA, "items": {}, "problems": []}
    top = findings["problems"]
    if not isinstance(binding, dict) or binding.get("schema_version") != SCHEMA:
        raise ContractError(f"binding: schema_version must be {SCHEMA}")
    producer = binding.get("producer")
    if not name_key(producer):
        top.append("producer_absent")
    start = parse_time(as_object(binding.get("window")).get("start"))
    end = parse_time(as_object(binding.get("window")).get("end"))
    window = None
    if start is None or end is None or end <= start:
        top.append("window_invalid")
    else:
        window = (start, end)
        if start < not_before:
            top.append("window_before_approval")

    expected = {e["id"]: e["source"] for e in expected_items}
    excluded_sources = {e["source"] for e in excluded_items}
    overlap = sorted(set(expected.values()) & excluded_sources)
    if overlap:
        raise ContractError(f"expected list overlaps the excluded sample: {overlap}")

    items = binding.get("items")
    if not isinstance(items, list):
        top.append("items_absent")
        items = []
    seen = set()
    for item in items:
        item_id = item.get("id") if isinstance(item, dict) else None
        if not isinstance(item_id, str) or item_id not in expected:
            top.append(f"unexpected_item:{item_id!r}")
            continue
        if item_id in seen:
            top.append(f"duplicate_item:{item_id}")
            continue
        seen.add(item_id)
        source = item.get("source")
        if isinstance(source, str) and source in excluded_sources:
            findings["items"][item_id] = ["source_in_excluded_sample"]
            continue
        findings["items"][item_id] = check_item(root_fd, item, expected[item_id], producer, not_before, window)
    for item_id in expected:
        if item_id not in seen:
            findings["items"][item_id] = ["item_absent"]

    recount = binding.get("recount")
    if not isinstance(recount, dict):
        top.append("recount_absent")
    else:
        verifier = recount.get("verifier")
        supervisors = set()
        for entry in items:
            if not isinstance(entry, dict):
                continue
            supervisors.add(name_key(as_object(entry.get("supervision")).get("supervisor")))
        if not name_key(verifier):
            top.append("recount_verifier_absent")
        elif name_key(verifier) == name_key(producer):
            top.append("recount_verifier_is_producer")
        elif name_key(verifier) in supervisors:
            top.append("recount_verifier_is_supervisor")
        if not nonempty_str(recount.get("command")):
            top.append("recount_command_absent")
        exit_code = recount.get("exit_code")
        if not isinstance(exit_code, int) or isinstance(exit_code, bool) or exit_code != 0:
            top.append("recount_exit_nonzero")
        if type(recount.get("item_count")) is not int or recount["item_count"] != len(expected):
            top.append("recount_count_mismatch")
        observed = parse_time(recount.get("observed_at"))
        if observed is None or (window and not (window[0] <= observed <= window[1])):
            top.append("recount_time_invalid")
        recount_out = check_file_ref(
            root_fd,
            {"path": recount.get("output_path"), "sha256": recount.get("output_sha256")},
            "recount_output",
            top,
        )
        if recount_out is not None:
            missing = [i for i in expected if not contains_id(recount_out, i)]
            if missing:
                top.append("recount_output_missing_items:" + ",".join(missing))

    delivery = check_file_ref(root_fd, binding.get("delivery"), "delivery", top)
    if delivery is not None:
        missing = [i for i in expected if not contains_id(delivery, i)]
        if missing:
            top.append("delivery_missing_items:" + ",".join(missing))

    final = binding.get("final_sha256")
    if not is_sha(final):
        top.append("final_sha_invalid")
    elif final != sha256(canonical_items([i for i in items if isinstance(i, dict)])):
        top.append("final_sha_mismatch")

    bound = not top and all(not p for p in findings["items"].values())
    findings["binding"] = "BOUND" if bound else "INCOMPLETE"
    findings["shared_material"] = shared_material(items, binding)
    findings["recorded_commands_executed"] = False
    findings["identity_authenticated"] = False
    findings["s1_05"] = "NOT_TESTED"
    findings["evidence_stage"] = None
    findings["judgment_owner"] = "human reviewer; this tool does not rule"
    return findings


def main(argv=None):
    parser = argparse.ArgumentParser(description="S1-05 supervised-task binding check")
    parser.add_argument("--binding", required=True)
    parser.add_argument("--root", required=True, help="directory holding the referenced artifacts")
    parser.add_argument("--expected", required=True)
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument("--excluded", required=True)
    parser.add_argument("--excluded-sha256", required=True)
    parser.add_argument("--not-before", required=True, help="approval time of the new batch, ISO 8601 with offset")
    args = parser.parse_args(argv)
    root_fd = None
    try:
        not_before = parse_time(args.not_before)
        if not_before is None:
            raise ContractError("--not-before must be ISO 8601 with a UTC offset")
        expected = load_item_list(read_trusted(args.expected, args.expected_sha256, "expected"), "expected")
        excluded = load_item_list(read_trusted(args.excluded, args.excluded_sha256, "excluded"), "excluded")
        try:
            # Trailing slash or '.' makes O_NOFOLLOW follow a symlink root.
            # '..' stays, so link/.. still opens the parent of the link target.
            root_fd = os.open(strip_trailing_dot(args.root), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError as exc:
            raise ContractError(f"--root: {exc.strerror}") from None
        try:
            fd = os.open(args.binding, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError as exc:
            raise ContractError(f"binding: {exc.strerror}") from None
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ContractError("binding: not a regular file")
            raw = b""
            while len(raw) <= MAX_BYTES:
                try:
                    chunk = os.read(fd, 65536)
                except BlockingIOError:
                    break
                if not chunk:
                    break
                raw += chunk
        finally:
            os.close(fd)
        if len(raw) > MAX_BYTES:
            raise ContractError("binding: too large")
        result = check(load_json(raw, "binding"), expected, excluded, root_fd, not_before)
        result["binding_sha256"] = sha256(raw)
    except ContractError as exc:
        print(json.dumps({"schema_version": SCHEMA, "contract_error": str(exc),
                          "recorded_commands_executed": False, "identity_authenticated": False,
                          "s1_05": "NOT_TESTED", "evidence_stage": None}))
        return 2
    finally:
        if root_fd is not None:
            os.close(root_fd)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["binding"] == "BOUND" else 1


if __name__ == "__main__":
    sys.exit(main())
