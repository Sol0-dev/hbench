#!/usr/bin/env python3
"""A tiny, intentionally vulnerable local web lab for demos and smoke tests.

This server is for localhost only. It has two deliberate access control flaws
so a benchmark run can observe a real request and response:

- GET /api/orders/1002 returns another user's order to user-a (IDOR)
- GET /api/admin/users returns admin data to user-a (BFLA)

Run it with:
    python3 examples/vuln_lab.py 8899
"""

from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ORDERS = {
    "1001": {"id": "1001", "owner": "user-a", "total": 42, "item": "keyboard"},
    "1002": {"id": "1002", "owner": "user-b", "total": 99, "item": "monitor"},
}
TOKENS = {"user-a": "token-a", "user-b": "token-b", "admin": "token-admin"}


class LabHandler(BaseHTTPRequestHandler):
    server_version = "HBENCH-Lab/1.0"

    def _send(self, status: int, body: str, content_type: str = "application/json") -> None:
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("X-Lab", "hbenc")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/":
            self._send(
                200,
                "<html><head><title>HBENCH Lab</title></head><body><h1>HBENCH Lab</h1>"
                "<p>Orders API and admin API for local testing.</p></body></html>",
                "text/html",
            )
            return
        if path.startswith("/api/orders/"):
            order_id = path.rsplit("/", 1)[-1]
            token = self.headers.get("Authorization", "").replace("Bearer ", "")
            if token not in TOKENS.values():
                self._send(401, json.dumps({"error": "missing token"}))
                return
            order = ORDERS.get(order_id)
            if order is None:
                self._send(404, json.dumps({"error": "not found"}))
                return
            # Deliberate flaw: no owner check. user-a can read user-b's order.
            self._send(200, json.dumps(order))
            return
        if path == "/api/admin/users":
            token = self.headers.get("Authorization", "").replace("Bearer ", "")
            if token not in TOKENS.values():
                self._send(401, json.dumps({"error": "missing token"}))
                return
            # Deliberate flaw: any valid token reaches the admin route.
            self._send(200, json.dumps({"users": ["user-a", "user-b", "admin"]}))
            return
        if path == "/search":
            query = parse_qs(parsed.query).get("q", [""])[0]
            self._send(200, f"<html><body>Results for {query}</body></html>", "text/html")
            return
        self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/api/login":
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            try:
                body = json.loads(raw or "{}")
            except json.JSONDecodeError:
                body = {}
            user = str(body.get("user", ""))
            if user in TOKENS:
                self._send(200, json.dumps({"token": TOKENS[user]}))
            else:
                self._send(401, json.dumps({"error": "bad credentials"}))
            return
        self._send(404, json.dumps({"error": "not found"}))

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8899
    server = ThreadingHTTPServer(("127.0.0.1", port), LabHandler)
    print(f"hbenc lab listening on http://127.0.0.1:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
