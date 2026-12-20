"""Small same-origin HTTP adapter. Use a TLS reverse proxy for public deployment."""
import json
import logging
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, unquote, urlsplit

from . import api, config, db, security
from .errors import ApiError, missing

WEB = (config.ROOT / "web").resolve()
PAGES = {"/": "index.html", "/index.html": "index.html",
         "/admin": "admin.html", "/admin/": "admin.html", "/admin.html": "admin.html",
         "/docs": "docs.html", "/docs/": "docs.html", "/docs.html": "docs.html"}
MIME = {".webp": "image/webp", ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon",
        ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".avif": "image/avif", ".woff2": "font/woff2",
        ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
        ".json": "application/json; charset=utf-8", ".txt": "text/plain; charset=utf-8",
        ".html": "text/html; charset=utf-8"}
JSON = MIME[".json"]


class Throttle:
    """Global resource limits for a small public portfolio behind a proxy."""
    def __init__(self):
        self.lock = threading.Lock()
        self.recent = {"login": deque(), "experience": deque(), "other": deque()}

    def check(self, path):
        if not config.DEMO:
            return
        bucket, limit = {"/auth/login": ("login", 20), "/experience": ("experience", 120)}.get(path, ("other", 600))
        now = time.monotonic()
        with self.lock:
            attempts = self.recent[bucket]
            while attempts and attempts[0] < now - 60:
                attempts.popleft()
            if len(attempts) >= limit:
                raise ApiError(429, "RATE_LIMITED", "请求过于频繁，请稍后再试")
            attempts.append(now)


class Handler(BaseHTTPRequestHandler):
    server_version = "NailStudio"
    sys_version = ""
    timeout = 12

    def log_request(self, *args, **kwargs):
        # URLs may contain a phone search. Keep those out of stdout and logs.
        pass

    def send(self, status, data, content_type=JSON, cookie=None, cache="no-store"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self' data:; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; "
                         "form-action 'self'")
        if cookie is not None:
            self.send_header("Set-Cookie", security.cookie(cookie))
        self.end_headers()
        if self.command != "HEAD" and data:
            self.wfile.write(data)

    def page(self, path, sid):
        if self.command not in ("GET", "HEAD"):
            missing()
        name = PAGES.get(path)
        if name == "docs.html":
            with db.transaction() as con:
                user = security.current(con, sid)
                if not user or user["role"] not in ("owner", "staff"):
                    missing()
        if name is not None:
            file = WEB / name
        else:
            file = WEB / path.lstrip("/")
            if file.suffix not in MIME or file.suffix == ".html":
                missing()
        if not file.resolve().is_relative_to(WEB) or not file.is_file():
            missing()
        cache = "public, max-age=86400" if file.suffix in (".webp", ".woff2") else "no-cache"
        if name:
            cache = "no-store"
        self.send(200, file.read_bytes(), MIME[file.suffix], cache=cache)

    def body(self):
        origin = self.headers.get("Origin")
        scheme = "https" if config.SECURE else "http"
        host = self.headers.get("Host", "")
        if ((origin is not None and origin.lower() != f"{scheme}://{host}".lower())
                or self.headers.get("Sec-Fetch-Site") == "cross-site"):
            raise ApiError(403, "CROSS_ORIGIN_BLOCKED", "请从本站提交请求")
        try:
            length = int(self.headers.get("Content-Length", 0))
            if length > 65536:
                raise ApiError(413, "BODY_TOO_LARGE", "请求内容超过 64 KB")
            if length < 0 or self.headers.get("Transfer-Encoding"):
                raise ValueError
            if length == 0:
                return {}
            payload = json.loads(self.rfile.read(length).decode())
            if not isinstance(payload, dict):
                raise ValueError
            # Reject non-finite values and unpaired Unicode surrogates before SQLite.
            json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()
            return payload
        except (ValueError, RecursionError):
            raise ApiError(400, "BAD_JSON", "请提交有效的 JSON 对象") from None

    def dispatch(self):
        try:
            try:
                url = urlsplit(self.path)
                path = unquote(url.path, errors="strict")
                if "\0" in path or ".." in path.split("/"):
                    missing()
                query = dict(parse_qsl(url.query, keep_blank_values=True, max_num_fields=40))
            except ValueError:
                missing()
            sid = security.cookie_digest(self.headers.get("Cookie", ""))
            if not path.startswith("/api/"):
                return self.page(path, sid)
            path = path[4:]
            write = self.command in ("POST", "PATCH")
            body = self.body() if write else None
            if write:
                self.server.throttle.check(path)
            key = self.headers.get("Idempotency-Key", "")
            method = "GET" if self.command == "HEAD" else self.command
            with db.transaction(write=write) as con:
                status, result, *tokens = api.route(con, method, path, query, body, sid, key)
                payload = b"" if status == 204 else json.dumps({"data": result}, ensure_ascii=False).encode()
            self.send(status, payload, cookie=tokens[0] if tokens else None)
        except ApiError as exc:
            self.send(exc.status, json.dumps({"error": exc.error}, ensure_ascii=False).encode())
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Exception:
            logging.exception("Request processing failed")
            self.send(500, json.dumps({"error": {"code": "INTERNAL_ERROR", "message": "服务忙，请稍后重试",
                                                "details": []}}, ensure_ascii=False).encode())

    do_GET = do_HEAD = do_PATCH = do_POST = dispatch


def serve(host, port):
    server = ThreadingHTTPServer((host, port), Handler)
    server.throttle = Throttle()
    return server
