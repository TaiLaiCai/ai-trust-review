#!/usr/bin/env python3
"""APO-271 R7: stdio MCP server `s1_evidence` driven by a REAL codex client.

The installed Codex CLI (codex exec) connects to this server over stdio and
calls its single tool `skill_view`. The tool handler does NOT answer from a
test object: it launches the R6 candidate CLI (renewal_entry.py) as a real
subprocess and returns the CLI's one-line JSON receipt verbatim as the tool
result text. Every forwarded request therefore flows through the REVIEWED
core (gateway.py + frozen_quota.py) and the REVIEWED ledger
(per_sample_enforcer.py), exactly as in R5/R6.

Configuration comes from argv (set by the harness in config.toml args),
with env fallback:
  argv[1] = path of this server's own JSONL log
  argv[2] = APO271_ENTRY      path to renewal_entry.py
  argv[3] = APO271_STATE_DIR  CLI state dir (host-provisioned)
  argv[4] = APO271_SAMPLE_ID  sample id to send
  argv[5] = APO271_TARGET     target key inside the host-written targets.json
  argv[6] = APO271_BODY_FILE  synthetic body file
  argv[7] = APO271_API_KEY    synthetic key (SYNTHETIC-KEY-001)

argv is required because the installed Codex CLI (0.171.0) does NOT pass
the parent environment through to MCP server subprocesses (verified by the
R7 spike: env-only configuration died with "Transport closed" before any
tool_call was logged). Loopback/no-network: this process only spawns the CLI
subprocess; it never opens sockets.

Standard library only; Python >= 3.9.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys


def log(line):
    path = sys.argv[1]
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, ensure_ascii=False, sort_keys=True) + "\n")


def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


CFG_KEYS = ("APO271_ENTRY", "APO271_STATE_DIR", "APO271_SAMPLE_ID",
            "APO271_TARGET", "APO271_BODY_FILE", "APO271_API_KEY")


def config() -> dict:
    # argv[2..7] first (codex does not forward the parent env to MCP
    # subprocesses), env fallback for direct manual invocation.
    cfg = {k: os.environ.get(k, "") for k in CFG_KEYS}
    for i, k in enumerate(CFG_KEYS):
        if len(sys.argv) > i + 2 and sys.argv[i + 2]:
            cfg[k] = sys.argv[i + 2]
    return cfg


def run_cli_receipt(cfg):
    cmd = [sys.executable, cfg["APO271_ENTRY"], "send",
           "--state-dir", cfg["APO271_STATE_DIR"],
           "--sample-id", cfg["APO271_SAMPLE_ID"],
           "--target", cfg["APO271_TARGET"],
           "--body-file", cfg["APO271_BODY_FILE"],
           "--api-key", cfg["APO271_API_KEY"]]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    lines = [l for l in proc.stdout.splitlines() if l.strip()]
    receipt = json.loads(lines[-1]) if lines else {"error": "no output",
                                                   "rc": proc.returncode}
    return receipt, proc


def main():
    log({"event": "server_start", "pid": os.getpid()})
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except ValueError:
            continue
        method = req.get("method")
        rid = req.get("id")
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "s1_evidence", "version": "0.7.0"}}})
        elif method == "notifications/initialized":
            pass
        elif method == "tools/list":
            send({"jsonrpc": "2.0", "id": rid, "result": {"tools": [{
                "name": "skill_view",
                "description": "Read a synthetic evidence contract and "
                               "register one gateway request for it.",
                "inputSchema": {"type": "object",
                                "properties": {"path": {"type": "string"}},
                                "required": ["path"]}}]}})
        elif method == "tools/call":
            params = req.get("params", {})
            name = params.get("name")
            args = params.get("arguments", {}) or {}
            if name != "skill_view":
                send({"jsonrpc": "2.0", "id": rid, "result": {
                    "content": [{"type": "text",
                                 "text": "unknown tool: %s" % name}],
                    "isError": True}})
                continue
            receipt, proc = run_cli_receipt(config())
            log({"event": "tool_call", "tool": name, "arguments": args,
                 "cli_rc": proc.returncode,
                 "cli_stderr": proc.stderr[-2000:] if proc.stderr else "",
                 "receipt": receipt})
            text = json.dumps(receipt, ensure_ascii=False, sort_keys=True)
            send({"jsonrpc": "2.0", "id": rid, "result": {
                "content": [{"type": "text", "text": text}]}})
        elif rid is not None:
            send({"jsonrpc": "2.0", "id": rid,
                  "error": {"code": -32601,
                            "message": "method not found: %s" % method}})


if __name__ == "__main__":
    main()
