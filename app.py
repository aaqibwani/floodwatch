from __future__ import annotations

import json
import mimetypes
import os
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from floodwatch import FloodWatchClient

ROOT = Path(__file__).resolve().parent
STATIC_ROOT = ROOT / "static"
TEMPLATE_ROOT = ROOT / "templates"
client = FloodWatchClient(ROOT)


class FloodWatchHandler(BaseHTTPRequestHandler):
    server_version = "FloodWatchJK/0.1"

    def _send_bytes(
        self,
        payload: bytes,
        *,
        status: HTTPStatus = HTTPStatus.OK,
        content_type: str = "application/octet-stream",
        cache_control: str = "no-store",
    ) -> None:
        self.send_response(status.value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.end_headers()
        self.wfile.write(payload)

    def _send_json(self, value: Any, status: HTTPStatus = HTTPStatus.OK) -> None:
        payload = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send_bytes(payload, status=status, content_type="application/json; charset=utf-8")

    def _send_error_json(self, status: HTTPStatus, message: str) -> None:
        self._send_json({"error": message, "status": status.value}, status=status)

    def _serve_file(self, path: Path, *, cache_control: str) -> None:
        try:
            resolved = path.resolve(strict=True)
        except FileNotFoundError:
            self._send_error_json(HTTPStatus.NOT_FOUND, "Not found")
            return

        allowed_roots = (STATIC_ROOT.resolve(), TEMPLATE_ROOT.resolve())
        if not any(resolved == root or root in resolved.parents for root in allowed_roots):
            self._send_error_json(HTTPStatus.FORBIDDEN, "Forbidden")
            return

        content_type, _ = mimetypes.guess_type(resolved.name)
        self._send_bytes(
            resolved.read_bytes(),
            content_type=f"{content_type or 'application/octet-stream'}; charset=utf-8" if (content_type or "").startswith("text/") else content_type or "application/octet-stream",
            cache_control=cache_control,
        )

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler contract
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)
        force = query.get("refresh") == ["1"]

        try:
            if path == "/":
                self._serve_file(TEMPLATE_ROOT / "index.html", cache_control="no-cache")
                return
            if path == "/api/dashboard":
                self._send_json(client.dashboard(force=force))
                return
            if path == "/api/health":
                self._send_json(client.health())
                return
            if path == "/healthz":
                self._send_json({"status": "ok"})
                return
            match = re.fullmatch(r"/api/stations/([0-9A-Za-z_-]+)", path)
            if match:
                self._send_json(client.station_detail(match.group(1), force=force))
                return
            if path.startswith("/static/"):
                relative = path.removeprefix("/static/")
                self._serve_file(STATIC_ROOT / relative, cache_control="public, max-age=300")
                return
            self._send_error_json(HTTPStatus.NOT_FOUND, "Not found")
        except BrokenPipeError:
            return
        except Exception as exc:  # noqa: BLE001 - keep API failures structured
            self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, f"{type(exc).__name__}: {exc}")

    def log_message(self, format: str, *args: object) -> None:
        if os.getenv("QUIET_HTTP_LOGS") != "1":
            super().log_message(format, *args)


def create_server(host: str = "0.0.0.0", port: int = 8080) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), FloodWatchHandler)


def main() -> None:
    port = int(os.getenv("PORT", "8080"))
    server = create_server(port=port)
    print(f"FloodWatch J&K MVP listening on http://localhost:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
