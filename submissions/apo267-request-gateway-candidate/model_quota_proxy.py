#!/usr/bin/env python3
"""APO-271 R9: loopback hard-cap proxy between a real Codex CLI and the
independent fake Responses-API model server (the model-side HTTP exit).

Directive: user comment f17c0a03-0ba3-46f9-8cc7-b0168f09fb50 (2026-12-01).
R8 already caps the TOOL-forward side (per-generation-request ledger through
the reviewed gateway). This proxy adds the missing MODEL-side cap: every
generation POST /v1/* forwarded to the model endpoint debits an INDEPENDENT
model budget (host-provisioned via the frozen frozen_quota.reserve) BEFORE
the bytes leave; on refusal the proxy answers 429 and the model endpoint
receives NOTHING.

Accepted request bodies and refusals are appended (JSONL) to a log so the
harness can reconcile, per generation attempt:
  entry_observed (proxy) vs model_received (independent fake model server).

Per directive the budget entry is model-only: the tool-forward side keeps
its own R8 ledger and is not re-counted here (no double-counting).

Wire: transparent relative-path forwarding (the client hits
http://127.0.0.1:<proxy>/v1 exactly like the R7/R8 base_url; the proxy
prepends the model endpoint). Binds 127.0.0.1 on an ephemeral port and
prints {"port": N} on stdout. Responses pass through UNMODIFIED (SSE and
all). The only observable change is 429 + refusal log entry when the model
budget is exhausted.

Standard library only; Python >= 3.9.
"""
from __future__ import annotations

import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib import request as urlreq

if len(sys.argv) != 4:
    print("usage: model_quota_proxy.py <model_base_url> <budget.sqlite3> "
          "<log.jsonl>", file=sys.stderr)
    raise SystemExit(2)

MODEL_BASE = sys.argv[1].rstrip("/")
BUDGET = sys.argv[2]
LOG = sys.argv[3]

sys.path.insert(0, __import__("os").path.dirname(
    __import__("os").path.abspath(__file__)))
from frozen_quota import reserve  # frozen reviewed budget primitive


def log_event(**kw) -> None:
    kw["ts"] = time.time()
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(kw, ensure_ascii=False) + "\n")


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):  # noqa: A002 - stdlib signature
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(n)
        auth = self.headers.get("Authorization", "")
        log_event(side="entry", method="POST", path=self.path,
                  sha256=__import__("hashlib").sha256(body).hexdigest(),
                  len=len(body))
        # hard cap BEFORE forwarding: debit the model budget; on refusal the
        # model endpoint must receive nothing.
        if not reserve(BUDGET):
            log_event(side="entry", decision="refused",
                      reason="model_budget_exhausted")
            payload = json.dumps({
                "error": {
                    "type": "quota_exceeded",
                    "code": "model_budget_exhausted",
                    "message": "APO271-R9 model-side generation hard cap "
                               "reached; request not forwarded to the model "
                               "endpoint.",
                }}).encode("utf-8")
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        url = MODEL_BASE + self.path
        req = urlreq.Request(url, data=body, method="POST")
        req.add_header("Content-Type",
                       self.headers.get("Content-Type", "application/json"))
        if auth:
            req.add_header("Authorization", auth)
        try:
            with urlreq.urlopen(req, timeout=120) as r:
                status = r.status
                ctype = r.headers.get("Content-Type", "application/json")
                resp_body = r.read()
        except Exception as exc:  # model endpoint unreachable
            log_event(side="entry", decision="model_error",
                      error=repr(exc)[:300])
            payload = json.dumps({"error": {"type": "upstream_unreachable",
                                            "message": repr(exc)[:300]}}
                                 ).encode("utf-8")
            self.send_response(502)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        log_event(side="entry", decision="forwarded",
                  model_status=status)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(resp_body)))
        self.end_headers()
        self.wfile.write(resp_body)


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    log_event(side="entry", listen="127.0.0.1", port=port,
              model_base=MODEL_BASE, note="proxy ready")
    print(json.dumps({"listen": "127.0.0.1", "port": port}), flush=True)
    srv.serve_forever()
