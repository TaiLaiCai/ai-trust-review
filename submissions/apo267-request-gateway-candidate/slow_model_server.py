#!/usr/bin/env python3
"""APO-271 R10: independent SLOW-STREAMING fake Responses-API model server.

Companion to the frozen fake_model_server.py (byte-identical delivery kept
untouched; this file is a SEPARATE deliverable). Purpose: give a REAL Codex
CLI session an in-flight generation stream long enough for the harness to
terminate the process group MID-STREAM via the deadline path (SIGTERM ->
grace -> SIGKILL escalation), then verify zero descendant leftovers.

Wire behavior (subset sufficient for codex-cli 0.171.0):
  - POST /v1/responses answered as SSE (text/event-stream);
  - emits response.created / response.output_item.added /
    response.output_item.done / response.completed, each data JSON carrying
    its own "type" field (same envelope the R7 spike established);
  - requests WITHOUT function_call_output get one function_call item
    (skill_view / s1_evidence / call-apo271-001) -- identical to frozen
    fake_model_server.py;
  - requests WITH function_call_output get the final assistant message
    quoting the tool output -- but delivered in SLOW_CHUNK_COUNT SSE
    keep-alive-comment chunks separated by SLOW_CHUNK_DELAY seconds, so the
    stream stays open long enough to be killed in flight.

Every request body sha256 is appended to the JSONL log before responding.

Loopback only: binds 127.0.0.1 on an ephemeral port, prints {"port": N}.
Standard library only; Python >= 3.9.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG = sys.argv[1]
SLOW_CHUNK_DELAY = float(sys.argv[2]) if len(sys.argv) > 2 else 1.0
SLOW_CHUNK_COUNT = int(sys.argv[3]) if len(sys.argv) > 3 else 30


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
        has_tool_output = b"function_call_output" in body
        if has_tool_output:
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
            item = {"type": "message", "id": "msg-apo271-slow",
                    "role": "assistant",
                    "content": [{"type": "output_text",
                                 "text": out_text,
                                 "annotations": []}]}
        else:
            item = {"type": "function_call", "id": "fc-apo271-slow",
                    "call_id": "call-apo271-001",
                    "name": "skill_view",
                    "namespace": "s1_evidence",
                    "arguments": json.dumps({"path": "contract.md"})}
        resp = {"id": "resp-apo271-slow", "object": "response",
                "created_at": 0, "status": "completed",
                "model": "apo271-synth",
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
        if has_tool_output:
            # Slow-drip keep-alive comments so the stream is OPEN when the
            # harness kills the session; the completion event is only sent
            # after all chunks.
            for i in range(SLOW_CHUNK_COUNT):
                self.wfile.write((": keep-alive %d\n\n" % i).encode())
                self.wfile.flush()
                time.sleep(SLOW_CHUNK_DELAY)
        sse("response.completed", {"response": resp})
        time.sleep(1.0)  # let the client drain before FIN


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps({"listen": "127.0.0.1", "port": port}) + "\n")
    print(json.dumps({"listen": "127.0.0.1", "port": port}), flush=True)
    srv.serve_forever()
