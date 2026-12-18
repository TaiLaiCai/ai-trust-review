"""Synthetic fake upstream (standard library http.server).

Serves two approved fixed targets:
  /slow-sse  : streams N chunks, one per DELAY seconds, then ends.
  /instant   : single-shot JSON body.

Only used with synthetic credentials. Binds 127.0.0.1 only.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeUpstream:
    def __init__(self, chunk_delay: float = 1.0, chunk_count: int = 30) -> None:
        self.chunk_delay = chunk_delay
        self.chunk_count = chunk_count
        self.requests_seen: list = []
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> "FakeUpstream":
        upstream = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                upstream.requests_seen.append(
                    {"path": self.path, "auth": dict(self.headers.items())}
                )
                if self.path == "/slow-sse":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    try:
                        for i in range(upstream.chunk_count):
                            time.sleep(upstream.chunk_delay)
                            piece = ("data: chunk-%d\n\n" % i).encode("utf-8")
                            self.wfile.write(("%x\r\n" % len(piece)).encode() + piece + b"\r\n")
                            self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        pass  # client cancelled mid-stream
                    finally:
                        try:
                            self.wfile.write(b"0\r\n\r\n")
                            self.wfile.flush()
                        except (BrokenPipeError, ConnectionResetError):
                            pass
                    self.close_connection = True
                elif self.path == "/instant":
                    body = json.dumps({"ok": True}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, *args):  # silence stderr noise
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address[:2]
        return "http://127.0.0.1:%d" % port

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._thread.join(timeout=5)
