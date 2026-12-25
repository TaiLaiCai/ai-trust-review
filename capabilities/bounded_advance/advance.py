#!/usr/bin/env python3
"""Run one finite, pre-authorized plan. No shell, no timer, no network.

A delivery executes remaining units in order. Completed units are not run
again. A mismatch or rejected input stops the plan. A later process can
continue the same delivery only when the ledger shows a successful prefix
and no stop. This does not call an independent reviewer or an external quota.
"""
import argparse
import fcntl
import hashlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

SCHEMA = "bounded-advance/v1"
ZERO = "0" * 64
MAX_UNITS = 16
MAX_PLAN_BYTES = 256 * 1024
MAX_OUTPUT_BYTES = 1024 * 1024
MAX_JSON_DEPTH = 64


class ContractError(ValueError):
    pass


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


def checked_cwd(path):
    """Refuse a symlink --cwd. Ancestors of --cwd stay caller-selected.

    A trailing slash or '.' makes lstat follow a symlink root, so those
    suffixes are stripped first. '..' stays, so link/.. is the parent of
    the link target.
    """
    text = strip_trailing_dot(os.fspath(path))
    try:
        mode = os.lstat(text).st_mode
    except OSError:
        raise ContractError("cwd is not a directory") from None
    if stat.S_ISLNK(mode):
        raise ContractError("cwd must not be a symbolic link")
    if not stat.S_ISDIR(mode):
        raise ContractError("cwd is not a directory")
    return Path(text)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ContractError("duplicate JSON key")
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


def load_json(raw):
    if len(raw) > MAX_PLAN_BYTES:
        raise ContractError("plan exceeds byte limit")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_pairs)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise ContractError("plan is not UTF-8 JSON") from None
    if json_depth_exceeds(value):
        raise ContractError("plan JSON nested too deeply")
    return value


def hex_sha(value, label):
    if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise ContractError(f"invalid {label}")
    return value


def load_plan(raw):
    plan = load_json(raw)
    if not isinstance(plan, dict) or set(plan) != {"schema", "plan_id", "input_sha256", "units"}:
        raise ContractError("plan fields mismatch")
    if plan["schema"] != SCHEMA:
        raise ContractError("unsupported schema")
    plan_id = plan["plan_id"]
    if not isinstance(plan_id, str) or not plan_id or len(plan_id) > 64:
        raise ContractError("invalid plan_id")
    units = plan["units"]
    if not isinstance(units, list) or not units or len(units) > MAX_UNITS:
        raise ContractError("plan needs 1..16 units")
    seen = set()
    normalized = []
    for unit in units:
        if not isinstance(unit, dict) or set(unit) != {"id", "argv", "stdin_sha256", "expected_exit"}:
            raise ContractError("unit fields mismatch")
        unit_id = unit["id"]
        if not isinstance(unit_id, str) or not unit_id or len(unit_id) > 64 or unit_id in seen:
            raise ContractError("invalid or duplicate unit id")
        seen.add(unit_id)
        argv = unit["argv"]
        if not isinstance(argv, list) or not argv or len(argv) > 16:
            raise ContractError("invalid argv")
        if any(not isinstance(part, str) or not part or len(part.encode()) > 4096 for part in argv):
            raise ContractError("invalid argv item")
        expect = unit["expected_exit"]
        if type(expect) is not int or not 0 <= expect <= 255:
            raise ContractError("invalid expected_exit")
        stdin_sha = unit["stdin_sha256"]
        if stdin_sha is not None:
            hex_sha(stdin_sha, "stdin_sha256")
        normalized.append(unit)
    hex_sha(plan["input_sha256"], "input_sha256")
    plan["units"] = normalized
    return plan


def require_regular_or_absent(path, label):
    """Refuse a symlink or other non-regular path. A missing path is allowed."""
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return
    if stat.S_ISLNK(mode):
        raise ContractError(f"{label} must not be a symbolic link")
    if not stat.S_ISREG(mode):
        raise ContractError(f"{label} must be a regular file")


def read_regular_bytes(path, label):
    """Read one caller-named file. The last component must be a regular file.

    Parent directories stay caller-selected: on some hosts /tmp and /var are
    symlinks, so refusing every ancestor would reject ordinary paths.
    """
    path = os.fspath(path)
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        raise ContractError(f"{label} not found") from None
    except OSError as error:
        raise ContractError(f"cannot read {label}: {error.strerror}") from None
    if stat.S_ISLNK(mode):
        raise ContractError(f"{label} must not be a symbolic link")
    if not stat.S_ISREG(mode):
        raise ContractError(f"{label} must be a regular file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError as error:
        raise ContractError(f"cannot read {label}: {error.strerror}") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ContractError(f"{label} must be a regular file")
        chunks = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def read_ledger(path):
    require_regular_or_absent(path, "ledger")
    if not path.exists():
        return []
    raw = path.read_bytes()
    if not raw:
        return []
    if not raw.endswith(b"\n") or b"\r" in raw:
        raise ContractError("ledger must be LF-terminated lines")
    rows = []
    previous = ZERO
    for line in raw[:-1].split(b"\n"):
        if not line:
            raise ContractError("blank ledger line")
        try:
            row = json.loads(line.decode("utf-8"), object_pairs_hook=unique_pairs)
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            raise ContractError("corrupt ledger") from None
        if json_depth_exceeds(row):
            raise ContractError("ledger JSON nested too deeply")
        if not isinstance(row, dict):
            raise ContractError("corrupt ledger")
        if row.get("prev_sha256") != previous:
            raise ContractError("ledger chain broken")
        previous = sha256(line + b"\n")
        rows.append(row)
    return rows


def append_row(path, row):
    path.parent.mkdir(parents=True, exist_ok=True)
    require_regular_or_absent(path, "ledger")
    existing = path.read_bytes() if path.exists() else b""
    previous = sha256(existing[:-1].split(b"\n")[-1] + b"\n") if existing else ZERO
    if existing and not existing.endswith(b"\n"):
        raise ContractError("ledger must be LF-terminated lines")
    row = dict(row)
    row["seq"] = existing.count(b"\n") + 1 if existing else 1
    row["prev_sha256"] = previous
    blob = canonical(row)
    with path.open("ab") as handle:
        handle.write(blob)
    return row


def plan_rows(rows, plan_id, plan_sha):
    return [row for row in rows if row.get("plan_id") == plan_id and row.get("plan_sha256") == plan_sha]


def advance(plan_raw, input_bytes, stdin_by_unit, ledger_path, delivery_id, cwd, max_steps=None):
    if not isinstance(delivery_id, str) or not delivery_id or len(delivery_id) > 64:
        raise ContractError("invalid delivery_id")
    if not isinstance(input_bytes, bytes):
        raise ContractError("input must be bytes")
    plan = load_plan(plan_raw)
    # 账本绑定整份计划的规范化指纹：argv/stdin/期望值任一变化即不同计划，拒绝复用进度。
    plan_sha = sha256(canonical(plan))
    cwd = checked_cwd(cwd)
    ledger_path = Path(ledger_path)
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    # 锁文件按账本路径字符串创建。账本若是符号链接，别名会拿到另一把锁，
    # 同一份账本就能被并发跑两次。账本和锁都必须是普通文件或尚不存在。
    require_regular_or_absent(ledger_path, "ledger")
    lock_path = Path(str(ledger_path) + ".lock")
    require_regular_or_absent(lock_path, "ledger lock")
    # 同一账本上的并发投递用排它锁串行化：同一单元不会被两个进程同时执行。
    with open(lock_path, "a+b") as lock_handle:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
        try:
            return _advance_locked(plan, plan_sha, input_bytes, stdin_by_unit,
                                   ledger_path, delivery_id, cwd, max_steps)
        finally:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)


def _advance_locked(plan, plan_sha, input_bytes, stdin_by_unit, ledger_path, delivery_id, cwd, max_steps):
    rows = read_ledger(ledger_path)
    matched = plan_rows(rows, plan["plan_id"], plan_sha)
    if any(row.get("status") in {"mismatch", "rejected"} for row in matched):
        return {"status": "stopped", "executed": [], "reason": "plan already stopped"}
    same_id_other_plan = [row for row in rows
                          if row.get("plan_id") == plan["plan_id"]
                          and row.get("plan_sha256") != plan_sha
                          and row.get("status") == "ok"]
    if same_id_other_plan:
        return {"status": "stopped", "executed": [],
                "reason": "plan changed: existing progress is bound to a different plan fingerprint"}
    done = {row["unit_id"] for row in matched if row.get("status") == "ok"}
    if sha256(input_bytes) != plan["input_sha256"]:
        # 拒绝记录按计划声明的 sha 归档，实际输入 sha 另记；同计划随后任何投递都停。
        append_row(ledger_path, {
            "delivery_id": delivery_id, "plan_id": plan["plan_id"], "plan_sha256": plan_sha,
            "input_sha256": plan["input_sha256"],
            "actual_input_sha256": sha256(input_bytes),
            "unit_id": "-", "status": "rejected", "exit_code": None, "expected_exit": None,
            "stdout_sha256": None, "stderr_sha256": None,
            "detail": "input bytes do not match plan input_sha256",
        })
        return {"status": "rejected", "executed": [], "reason": "input_sha256 mismatch"}
    executed = []
    for unit in plan["units"]:
        if unit["id"] in done:
            continue
        if max_steps is not None and len(executed) >= max_steps:
            return {"status": "partial", "executed": executed, "reason": "invocation budget reached"}
        stdin = stdin_by_unit.get(unit["id"], b"")
        if not isinstance(stdin, bytes):
            raise ContractError("stdin must be bytes")
        expected_stdin = unit["stdin_sha256"]
        if expected_stdin is None:
            stdin_ok = stdin == b""
        else:
            # 显式声明的空 stdin（sha256(b"")）也是合法绑定。
            stdin_ok = sha256(stdin) == expected_stdin
        if not stdin_ok:
            append_row(ledger_path, {
                "delivery_id": delivery_id, "plan_id": plan["plan_id"], "plan_sha256": plan_sha,
                "input_sha256": plan["input_sha256"], "unit_id": unit["id"], "status": "rejected",
                "exit_code": None, "expected_exit": unit["expected_exit"],
                "stdout_sha256": None, "stderr_sha256": None, "detail": "stdin sha mismatch",
            })
            return {"status": "rejected", "executed": executed, "reason": "stdin_sha256 mismatch"}
        proc = subprocess.run(unit["argv"], cwd=cwd, input=stdin, capture_output=True, shell=False)
        too_large = len(proc.stdout) > MAX_OUTPUT_BYTES or len(proc.stderr) > MAX_OUTPUT_BYTES
        if too_large:
            status, detail = "rejected", "output exceeds byte limit"
        elif proc.returncode == unit["expected_exit"]:
            status, detail = "ok", None
        else:
            status, detail = "mismatch", "exit mismatch"
        append_row(ledger_path, {
            "delivery_id": delivery_id, "plan_id": plan["plan_id"], "plan_sha256": plan_sha,
            "input_sha256": plan["input_sha256"],
            "unit_id": unit["id"], "status": status, "exit_code": proc.returncode,
            "expected_exit": unit["expected_exit"], "stdout_sha256": sha256(proc.stdout),
            "stderr_sha256": sha256(proc.stderr), "detail": detail,
        })
        executed.append(unit["id"])
        if status != "ok":
            return {"status": "stopped", "executed": executed, "reason": "exit mismatch"}
    return {"status": "complete", "executed": executed, "reason": None}


def main(argv):
    parser = argparse.ArgumentParser(description="advance one finite pre-authorized plan")
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--delivery", required=True)
    parser.add_argument("--cwd", required=True, type=Path)
    parser.add_argument("--max-steps", type=int)
    parser.add_argument("--stdin", action="append", default=[], metavar="UNIT=PATH")
    args = parser.parse_args(argv)
    stdin_by_unit = {}
    for item in args.stdin:
        unit_id, separator, path = item.partition("=")
        if not separator:
            raise ContractError("stdin must be UNIT=PATH")
        stdin_by_unit[unit_id] = read_regular_bytes(path, "stdin")
    result = advance(
        read_regular_bytes(args.plan, "plan"),
        read_regular_bytes(args.input, "input"),
        stdin_by_unit,
        args.ledger, args.delivery, args.cwd, args.max_steps,
    )
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["status"] in {"complete", "partial"} else 1


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except ContractError as error:
        print(json.dumps({"status": "contract_error", "reason": str(error)}, ensure_ascii=False))
        sys.exit(2)
