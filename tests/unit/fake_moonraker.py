"""An HTTP server on loopback that answers like Moonraker, for tests with the real client."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class RefusedError(Exception):
    """An error response."""

    def __init__(self, status: int, message: str, traceback: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.traceback = traceback


class FakeMoonraker:
    """Serves ``results``, keyed by "METHOD /path", and records the requests.

    A result is wrapped as Moonraker does it. A callable is called for each request, bytes
    are sent as they are, and a :class:`RefusedError` becomes an error response.
    """

    def __init__(self) -> None:
        self.results: dict[str, Any] = {}
        self.requests: list[tuple[str, Any]] = []
        self.headers: list[Any] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                fake.headers.append(self.headers)
                is_json = "json" in self.headers.get("Content-Type", "")
                fake.requests.append(
                    (f"{self.command} {self.path}", json.loads(body) if is_json else None)
                )
                key = f"{self.command} {self.path.split('?')[0]}"
                result = fake.results.get(key, RefusedError(404, f"Not Found: {key}"))
                if callable(result):
                    result = result()
                status = 200
                if isinstance(result, RefusedError):
                    status = result.status
                    error = {"code": status, "message": str(result)}
                    if result.traceback is not None:
                        error["traceback"] = result.traceback
                    content = json.dumps({"error": error}).encode()
                elif isinstance(result, bytes):
                    content = result
                else:
                    content = json.dumps({"result": result}).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            do_GET = do_POST = do_DELETE = _answer  # noqa: N815

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
