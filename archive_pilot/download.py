"""Локальный HTTPS-стенд. Нет публичной привязки и открытия произвольных путей."""

import json
import re
import secrets
import ssl
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread


class Delivery:
    def __init__(self, owner, folder):
        self.owner = owner
        self.folder = Path(folder).resolve()
        self.tickets = {}
        self.access = secrets.token_urlsafe(32)
        self.origin = None

    def issue(self, owner, path, ttl=600):
        path = Path(path)
        if owner != self.owner or path.is_symlink() or path.resolve().parent != self.folder:
            raise PermissionError("Источник не принадлежит текущей выдаче")
        if not re.fullmatch(r"[a-zA-Z0-9_-]+\.[a-zA-Z0-9]+", path.name) or not path.is_file():
            raise ValueError("Недопустимое имя выдачи")
        if not 0 < ttl <= 1800:
            raise ValueError("Недопустимый срок ссылки")
        token = "/d/" + secrets.token_urlsafe(32)
        stat = path.stat()
        self.tickets[token] = (
            path,
            time.monotonic() + ttl,
            stat.st_ino,
            stat.st_size,
            stat.st_mtime_ns,
        )
        return {"url": self.origin + token, "file_name": path.name}

    def find(self, target):
        entry = self.tickets.get(target)
        if not entry:
            return
        path, until, inode, size, changed = entry
        try:
            stat = path.stat()
        except OSError:
            return
        if (
            time.monotonic() < until
            and not path.is_symlink()
            and (inode, size, changed) == (stat.st_ino, stat.st_size, stat.st_mtime_ns)
        ):
            return path, size, f'"{inode:x}-{size:x}-{changed:x}"'


@contextmanager
def serve(delivery, cert, key, selector=None, *, messenger=None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # Не журналировать токен ссылки.

        def reply(self, code, data=b"", mime="text/plain; charset=utf-8"):
            self.send_response(code)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
            )
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def do_POST(self):
            upload = messenger and self.path == "/upload"
            if not upload and (not selector or self.path != "/select"):
                return self.reply(404)
            if self.headers.get(
                "Origin", delivery.origin
            ) != delivery.origin or not secrets.compare_digest(
                self.headers.get("Authorization", "").encode(),
                ("Bearer " + delivery.access).encode(),
            ):
                return self.reply(403)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if (
                    self.headers.get("Transfer-Encoding")
                    or len(self.headers.get_all("Content-Length", [])) != 1
                ):
                    return self.reply(400)
                if upload:
                    result = messenger.upload(
                        self.rfile, length, self.headers.get("X-Extension", "")
                    )
                    return self.reply(200, json.dumps(result).encode(), "application/json")
                if not 0 < length <= (65536 if messenger else 8192):
                    return self.reply(413)
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    return self.reply(400)
                result = selector(payload)
                if isinstance(result, dict):
                    data = result
                else:
                    data = delivery.issue(delivery.owner, result)
            except (KeyError, ValueError, TypeError, PermissionError):
                return self.reply(400)
            except (OSError, RuntimeError):
                return self.reply(503)
            self.reply(200, json.dumps(data).encode(), "application/json")

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            if messenger and self.path in ("/", "/messenger.js"):
                name, mime = (
                    ("messenger.html", "text/html")
                    if self.path == "/"
                    else ("messenger.js", "text/javascript")
                )
                return self.reply(
                    200,
                    (Path(__file__).parent / "web" / name).read_bytes(),
                    mime + "; charset=utf-8",
                )
            if selector and self.path in ("/", "/download.js"):
                filename, mime = (
                    ("selector.html", "text/html")
                    if self.path == "/"
                    else ("download.js", "text/javascript")
                )
                return self.reply(
                    200,
                    (Path(__file__).parent / "web" / filename).read_bytes(),
                    mime + "; charset=utf-8",
                )
            item = delivery.find(self.path)
            if not item:
                return self.reply(404)
            path, size, etag = item
            first, last = 0, size - 1
            partial = (
                self.headers.get("Range") if self.headers.get("If-Range", etag) == etag else None
            )
            if partial:
                match = re.fullmatch(r"bytes=(\d{1,20})-(\d{0,20})", partial)
                if match:
                    first = int(match[1])
                    last = min(int(match[2] or last), last)
                if not match or first > last:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
            try:
                with path.open("rb") as source:
                    source.seek(first)
                    length = last - first + 1
                    self.send_response(206 if partial else 200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
                    self.send_header("Access-Control-Allow-Origin", "https://web.telegram.org")
                    self.send_header("Cache-Control", "private, no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("ETag", etag)
                    if partial:
                        self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
                    self.send_header("Content-Length", str(length))
                    self.end_headers()
                    if self.command == "HEAD":
                        return
                    while length:
                        block = source.read(min(length, 256 * 1024))
                        if not block:
                            break
                        self.wfile.write(block)
                        length -= len(block)
            except OSError:  # закрытие клиентом допускает возобновление
                return

    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(cert, key)

    class Local(HTTPServer):
        def get_request(self):
            sock, addr = super().get_request()
            sock.settimeout(15)
            return tls.wrap_socket(sock, server_side=True), addr

    with Local(("127.0.0.1", 0), Handler) as server:
        delivery.origin = f"https://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield delivery
        finally:
            server.shutdown()
            thread.join()
            delivery.tickets.clear()
