#!/usr/bin/env python3
"""APO-271 R7: minimal fake OpenAI *Responses API* model server (loopback).

Deterministic synthetic behavior, NO model logic, NO real model service:
  - request WITHOUT any function_call_output in input -> return one
    function_call item: skill_view (namespace s1_evidence),
    arguments {"path": "contract.md"}, call_id call-apo271-001;
  - request WITH a function_call_output -> return a final assistant message
    quoting the tool output text verbatim.

Wire details required by the installed Codex CLI (0.171.0), all discovered
by the R7 spike and asserted by run_e2e_apo271_r7.py:
  1. POST /v1/responses answered as SSE (text/event-stream), each event's
     data JSON carrying its own "type": <event name> field;
  2. events: response.created, response.output_item.added,
     response.output_item.done, response.completed;
  3. function_call items carry namespace+name so Codex's router can pair
     ToolName(namespace, name) - without namespace the call is refused as
     "unsupported call".

Every request body's sha256/length and the observed tool-name list are
appended to the JSONL log, giving the acceptance chain: request digest ->
function_call -> tool result -> second request digest -> final message.

Loopback only: binds 127.0.0.1 on an ephemeral port, prints
{"port": N} on stdout. Standard library only; Python >= 3.9.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG = sys.argv[1]


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):  # noqa: A002 - stdlib signature
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(n)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"path": self.path,
                                "sha256": hashlib.sha256(body).hexdigest(),
                                "len": len(body)}) + "\n")
        try:
            req = json.loads(body)
            names = [t.get("name") for t in req.get("tools", [])]
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps({"tool_names": names}) + "\n")
        except Exception:
            pass
        has_tool_output = b"function_call_output" in body
        if has_tool_output:
            # Quote the tool output verbatim so the acceptance chain can
            # assert the tool result arrived in the second request: the
            # harness checks the receipt's request_id/body_sha256 appear
            # in the final message.
            out_text = "APO271-FINAL: tool output: "
            try:
                req = json.loads(body)
                outs = [i.get("output") for i in req.get("input", [])
                        if isinstance(i, dict)
                        and i.get("type") == "function_call_output"]
                tail = outs[-1] if outs else ""
                if isinstance(tail, list):
                    tail = json.dumps(tail, ensure_ascii=False)
                out_text += str(tail)[:4000]
            except Exception:
                out_text += "APO271-TOOL-OUTPUT-UNPARSEABLE"
            item = {"type": "message", "id": "msg-apo271-1",
                    "role": "assistant",
                    "content": [{"type": "output_text",
                                 "text": out_text,
                                 "annotations": []}]}
        else:
            item = {"type": "function_call", "id": "fc-apo271-1",
                    "call_id": "call-apo271-001",
                    "name": "skill_view",
                    "namespace": "s1_evidence",
                    "arguments": json.dumps({"path": "contract.md"})}
        resp = {"id": "resp-apo271-1", "object": "response",
                "created_at": 0, "status": "completed", "model": "apo271-synth",
                "output": [item],
                "usage": {"input_tokens": 1, "output_tokens": 1,
                          "total_tokens": 2},
                "incomplete_details": None, "error": None}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

        def sse(event, payload):
            data = dict(payload)
            data["type"] = event
            self.wfile.write(("event: %s\ndata: %s\n\n"
                              % (event, json.dumps(data))).encode())
            self.wfile.flush()

        sse("response.created", {"response": resp})
        sse("response.output_item.added", {"output_index": 0, "item": item})
        sse("response.output_item.done", {"output_index": 0, "item": item})
        sse("response.completed", {"response": resp})
        time.sleep(1.0)  # let the client drain before FIN


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps({"listen": "127.0.0.1", "port": port}) + "\n")
    print(json.dumps({"listen": "127.0.0.1", "port": port}), flush=True)
    srv.serve_forever()
