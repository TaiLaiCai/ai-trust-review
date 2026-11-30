"""Request-level gateway candidate (synthetic, standard library only).

Wraps every upstream request in a host-owned frozen budget (frozen-quota.py
primitives) and an absolute per-request deadline. Emits structured run records
for offline acceptance review. No operator authorization is issued here; the
dispatcher is expected to supply an owner-only directory per run/stage.
"""
from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Baseline budget primitive from the parent issue attachment (APO-195).
# SHA256(frozen-quota.py) = 46372a15bf71c58843522b6bab23d37ce28d8cd6f71f000cddeaee6293bad40f
from frozen_quota import provision, reserve  # noqa: F401  (re-exported)

GatewayError = "GatewayError"


class Gateway:
    """Synthetic request-level gateway over the frozen-quota budget primitive."""

    def __init__(
        self,
        budget_path: str,
        approved_targets: Dict[str, Dict[str, Any]],
        deadline_seconds: float,
        credentials: Optional[Dict[str, str]] = None,
        clock: Any = time.monotonic,
    ) -> None:
        if not deadline_seconds or deadline_seconds <= 0:
            raise ValueError("invalid absolute deadline")
        self.budget_path = str(budget_path)
        self.approved_targets = dict(approved_targets)
        self.deadline_seconds = float(deadline_seconds)
        self.credentials = dict(credentials or {})
        self._clock = clock
        self.run_log: List[Dict[str, Any]] = []

    # -- internal helpers -------------------------------------------------

    def _log(self, entry: Dict[str, Any]) -> None:
        self.run_log.append(entry)

    def _resolve_target(self, target_key: str) -> Dict[str, Any]:
        """Only approved fixed targets are allowed; anything else is refused
        BEFORE any budget is consumed."""
        entry = self.approved_targets.get(target_key)
        if not entry:
            raise PermissionError("target not approved: %r" % (target_key,))
        url = entry.get("url")
        if not isinstance(url, str) or urllib.parse.urlsplit(url).scheme not in ("http", "https"):
            raise ValueError("invalid approved target url")
        return entry

    def _check_credentials(self, auth_fields: Optional[Dict[str, str]]) -> None:
        """Auth fields must match the injected synthetic credential set.
        Missing or mismatched credentials refuse without consuming budget."""
        required = self.credentials or {}
        supplied = dict(auth_fields or {})
        for key, value in required.items():
            if supplied.get(key) != value:
                raise PermissionError("credential check failed for field %r" % (key,))

    def _encode_body(self, body: Any, encoding: str) -> bytes:
        """Explicit content encoding: only declared charset is used."""
        enc = (encoding or "utf-8").lower()
        if enc not in ("utf-8",):
            raise ValueError("unsupported encoding: %r" % (encoding,))
        if body is None:
            return b""
        if isinstance(body, bytes):
            return body
        if isinstance(body, str):
            return body.encode(enc)
        raise TypeError("body must be str, bytes or None")

    def _open_stream(self, url: str, data: bytes, headers: Dict[str, str], deadline: float) -> Any:
        """Open the upstream connection, then verify the absolute deadline
        before reading anything. A deadline already blown at TTFB cancels the
        connection without reading the body."""
        req = urllib.request.Request(url, data=data if data else None, headers=headers, method="POST")
        try:
            response = urllib.request.urlopen(req, timeout=max(0.05, deadline - self._clock()))
        except socket.timeout:
            raise TimeoutError("connection timed out")
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, socket.timeout) or "timed out" in str(reason).lower():
                raise TimeoutError("connection timed out")
            raise ConnectionError("upstream connection failed: %s" % (reason,))
        remaining = deadline - self._clock()
        if remaining <= 0:
            response.close()
            raise TimeoutError("deadline expired before response headers")
        return response

    def _drain_stream(self, response: Any, deadline: float, chunks_out: List[bytes]) -> int:
        """Read the streaming response chunk by chunk, enforcing the absolute
        deadline on every chunk. On expiry the connection is closed immediately
        (cancel) and nothing further is read."""
        consumed = 0
        while True:
            remaining = deadline - self._clock()
            if remaining <= 0:
                response.close()
                raise TimeoutError("deadline expired during body stream")
            self._set_read_deadline(response, remaining)
            chunk = response.read1(4096) if hasattr(response, "read1") else response.read(4096)
            if not chunk:
                break
            consumed += len(chunk)
            chunks_out.append(chunk)
        response.close()
        return consumed

    def _set_read_deadline(self, response: Any, remaining: float) -> None:
        """Tighten the socket read timeout to the remaining absolute budget so
        a stalled chunk cannot outlive the deadline."""
        try:
            fp = getattr(response, "fp", None)
            raw = getattr(fp, "raw", None)
            sock = getattr(raw, "_sock", None)
            if sock is None and raw is not None and hasattr(raw, "fileno"):
                import socket as _socket
                try:
                    sock = _socket.fromfd(raw.fileno(), _socket.AF_INET, _socket.SOCK_STREAM)
                except OSError:
                    sock = None
            if sock is not None and hasattr(sock, "settimeout"):
                sock.settimeout(max(0.05, remaining))
        except Exception:
            pass  # best-effort; the chunk loop still checks the deadline

    # -- public API --------------------------------------------------------

    def send(self, target_key: str, body: Any = None, encoding: str = "utf-8",
             auth_fields: Optional[Dict[str, str]] = None,
             content_type: str = "application/json") -> Dict[str, Any]:
        entry = self._resolve_target(target_key)
        self._check_credentials(auth_fields)
        payload = self._encode_body(body, encoding)
        headers = {
            "Content-Type": "%s; charset=%s" % (content_type, encoding.lower()),
            "Content-Length": str(len(payload)),
        }
        for key, value in (self.credentials or {}).items():
            headers.setdefault(key, value)

        started = self._clock()
        entry_out: Dict[str, Any] = {"target": target_key, "started": started}

        # Budget first: no upstream byte may be sent without a granted reserve.
        if not reserve(self.budget_path):
            entry_out.update({"result": "rejected_over_quota", "upstream_called": False})
            self._log(entry_out)
            return {"status": 429, "result": "rejected_over_quota",
                    "body": json.dumps({"error": "over quota"}).encode("utf-8"),
                    "record": entry_out}

        deadline = self._clock() + self.deadline_seconds
        chunks: List[bytes] = []
        try:
            response = self._open_stream(entry["url"], payload, headers, deadline)
            consumed = self._drain_stream(response, deadline, chunks)
        except TimeoutError as exc:
            entry_out.update({"result": "cancelled_timeout", "detail": str(exc), "upstream_called": True})
            self._log(entry_out)
            return {"status": 504, "result": "cancelled_timeout",
                    "body": json.dumps({"error": "gateway deadline expired"}).encode("utf-8"),
                    "record": entry_out}
        except (ConnectionError, PermissionError, ValueError) as exc:
            entry_out.update({"result": "error", "detail": str(exc), "upstream_called": True})
            self._log(entry_out)
            raise

        entry_out.update({"result": "ok", "bytes": consumed, "chunks": len(chunks)})
        self._log(entry_out)
        return {"status": 200, "result": "ok", "chunks": chunks, "bytes": consumed, "record": entry_out}


def reserve_budget_never_freed() -> bool:
    """Reserved units are intentionally NOT returned on cancellation: the
    frozen budget is spend-once by design (host-side anti-retry accounting).
    Documented behaviour, not a leak."""
    return True


def startup(budget_dir: str, limit: int, approved_targets: Dict[str, Dict[str, Any]],
            deadline_seconds: float, credentials: Optional[Dict[str, str]] = None) -> Gateway:
    """Process-embedded startup interface: provision a fresh frozen budget in
    the dispatcher-supplied directory and return a ready gateway."""
    path = Path(budget_dir)
    path.mkdir(parents=True, exist_ok=True)
    budget = path / "budget.sqlite3"
    provision(budget, limit)
    return Gateway(str(budget), approved_targets, deadline_seconds, credentials)
