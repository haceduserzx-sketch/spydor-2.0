"""Локальный HTTPS-стенд. Нет публичной привязки и открытия произвольных путей."""

import hashlib
import json
import os
import re
import secrets
import sqlite3
import ssl
import threading
import time
from contextlib import contextmanager
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from socketserver import ThreadingMixIn
from threading import Thread

from .config import DiskReserveError
from .errors import UNFINISHED, ApiError
from .history import ProtectedChat, SponsoredChannel
from .td import TelegramError


def _file_tag(info):
    # Метка для If-Range без выдачи идентификаторов файловой системы клиенту.
    identity = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    return '"' + hashlib.sha256(repr(identity).encode("ascii")).hexdigest() + '"'


class Delivery:
    def __init__(self, owner, folder):
        self.owner = owner
        self.folder = Path(folder).resolve()
        self.tickets = {}
        self.vault = None
        self.media = None
        self.access = secrets.token_urlsafe(32)
        self.origin = None

    def issue(self, owner, path, ttl=600):
        path = Path(path)
        if (
            type(owner) is not int
            or owner != self.owner
            or path.is_symlink()
            or path.resolve().parent not in (self.folder, self.vault, self.media)
        ):
            raise PermissionError("Источник не принадлежит текущей выдаче")
        if not re.fullmatch(r"[a-zA-Z0-9_-]+\.[a-zA-Z0-9]+", path.name) or not path.is_file():
            raise ValueError("Недопустимое имя выдачи")
        if not 0 < ttl <= 1800:
            raise ValueError("Недопустимый срок ссылки")
        token = "/d/" + secrets.token_urlsafe(32)
        stat = path.stat()
        self.tickets[token] = (path, time.monotonic() + ttl, _file_tag(stat))
        return {"url": self.origin + token, "file_name": path.name}

    def find(self, target):
        entry = self.tickets.get(target)
        if not entry:
            return
        path, until, tag = entry
        try:
            stat = path.stat()
        except OSError:
            return
        if time.monotonic() < until and not path.is_symlink() and _file_tag(stat) == tag:
            return path, stat.st_size, tag


@contextmanager
def serve(delivery, cert, key, selector=None, *, messenger=None, portal=None, port=0, origin=None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # Не журналировать токен ссылки.

        def reply(self, code, data=b"", mime="text/plain; charset=utf-8", cookie=None):
            self.send_response(code)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                (
                    "default-src 'self'; script-src 'self' https://telegram.org; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self' blob:; frame-ancestors https://web.telegram.org; base-uri 'none'"
                    if portal
                    else "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'"
                ),
            )
            if cookie is not None:
                self.send_header(
                    "Set-Cookie",
                    f"__Host-spydor={cookie}; Path=/; Max-Age={1800 if cookie else 0}; "
                    "Secure; HttpOnly; SameSite=Strict",
                )
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def session(self):
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get("__Host-spydor")
            return cookie.value if cookie else ""

        def beta_post(self):
            def reject(status, code, message):
                payload = ApiError(code, message, status).payload()
                return self.reply(status, json.dumps(payload).encode(), "application/json")

            if self.headers.get("Origin") != delivery.origin or self.path not in (
                "/session",
                "/select",
                "/upload",
            ):
                return reject(403, "invalid_origin", "Проверьте адрес Mini App.")
            if (
                self.headers.get("Transfer-Encoding")
                or len(self.headers.get_all("Content-Length", [])) != 1
            ):
                return reject(400, "invalid_length", "Требуется размер запроса.")
            try:
                size = int(self.headers["Content-Length"])
                cookie = None
                if self.path == "/upload":
                    result = portal.upload(
                        self.session(),
                        self.rfile,
                        size,
                        self.headers.get("X-Extension", ""),
                        self.headers.get("X-Live-Upload"),
                    )
                else:
                    if not 0 < size <= 65536:
                        return reject(413, "request_size", "Недопустимый размер запроса.")
                    data = json.loads(self.rfile.read(size))
                    if not isinstance(data, dict):
                        return reject(400, "invalid_request", "Ожидается объект JSON.")
                    if self.path == "/session":
                        cookie = portal.login(data["initData"])
                        result = {"ok": True}
                    else:
                        result = portal.request(self.session(), data)
                    if data.get("action") == "logout":
                        cookie = ""
                return self.reply(200, json.dumps(result).encode(), "application/json", cookie)
            except ApiError as exc:
                return reject(exc.status, exc.code, exc.message)
            except SponsoredChannel:
                return reject(501, "sponsored_channel", UNFINISHED["sponsored_channel"])
            except ProtectedChat:
                return reject(
                    403, "protected_chat", "Защита чата или условия доступа исключают это действие."
                )
            except PermissionError:
                try:
                    portal.current(self.session())
                except PermissionError:
                    return reject(401, "session_expired", "Откройте Mini App заново.")
                return reject(403, "access_denied", "Для текущего аккаунта действие недоступно.")
            except TelegramError as exc:
                if exc.code == 429 or exc.delay:
                    return reject(
                        429, "telegram_rate_limit", "Подождите перед повторным запросом в Telegram."
                    )
                if exc.code in (400, 403, 404):
                    return reject(
                        403,
                        "telegram_denied",
                        "Telegram не разрешил действие или материал недоступен.",
                    )
                return reject(502, "telegram_failed", "Не удалось получить подтверждение Telegram.")
            except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
                return reject(
                    400, "invalid_request", "Проверьте параметры, формат и срок операции."
                )
            except TimeoutError:
                return reject(
                    504, "timeout", "Время ожидания истекло. Проверьте результат перед повтором."
                )
            except FileNotFoundError:
                return reject(404, "missing_file", "Файл уже недоступен.")
            except DiskReserveError:
                return reject(
                    507, "disk_reserve", "Для операции недостаточно места сверх резерва диска."
                )
            except (sqlite3.Error, RuntimeError, OSError):
                return reject(
                    503, "service_unavailable", "Хранилище или сессия временно недоступны."
                )

        def do_POST(self):
            if portal:
                return self.beta_post()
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
            if portal or messenger:
                styles = {
                    "/glass.css": ("web/glass.css", "text/css; charset=utf-8"),
                    "/app.css": ("web/app.css", "text/css; charset=utf-8"),
                    "/glass.js": ("web/glass.js", "text/javascript; charset=utf-8"),
                    "/dark.jpg": ("assets/dark.jpg", "image/jpeg"),
                    "/light.jpg": ("assets/light.jpg", "image/jpeg"),
                }
                if self.path in styles:
                    name, mime = styles[self.path]
                    return self.reply(200, (Path(__file__).parent / name).read_bytes(), mime)
            if portal and self.path in ("/", "/beta.js", "/messenger.js", "/download.js"):
                web = Path(__file__).parent / "web"
                if self.path == "/":
                    page = (
                        (web / "messenger.html")
                        .read_text("utf8")
                        .replace(
                            "<head>",
                            '<head><script src="https://telegram.org/js/telegram-web-app.js?65"></script><script defer src="/beta.js"></script>',
                        )
                    )
                    return self.reply(200, page.encode(), "text/html; charset=utf-8")
                return self.reply(
                    200, (web / self.path[1:]).read_bytes(), "text/javascript; charset=utf-8"
                )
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
            item = portal.find(self.session(), self.path) if portal else delivery.find(self.path)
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
                    self.send_header("Cache-Control", "private, no-store")
                    self.send_header("Referrer-Policy", "no-referrer")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            try:
                source = path.open("rb")
            except OSError:
                return self.reply(404)
            try:
                with source:
                    # Между проверкой билета и открытием файл мог быть пересоздан.
                    if _file_tag(os.fstat(source.fileno())) != etag:
                        return self.reply(404)
                    source.seek(first)
                    length = last - first + 1
                    self.send_response(206 if partial else 200)
                    mime = (
                        {
                            ".jpg": "image/jpeg",
                            ".gif": "image/gif",
                            ".webp": "image/webp",
                            ".webm": "video/webm",
                            ".mp4": "video/mp4",
                            ".mov": "video/quicktime",
                            ".mp3": "audio/mpeg",
                            ".ogg": "audio/ogg",
                            ".m4a": "audio/mp4",
                        }.get(path.suffix)
                        if portal and not path.name.startswith("original-")
                        else None
                    )
                    self.send_header("Content-Type", mime or "application/octet-stream")
                    disposition = "inline" if mime else "attachment"
                    self.send_header(
                        "Content-Disposition", f'{disposition}; filename="{path.name}"'
                    )
                    self.send_header("Access-Control-Allow-Origin", "https://web.telegram.org")
                    self.send_header("Cache-Control", "private, no-store")
                    self.send_header("Referrer-Policy", "no-referrer")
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
                        if portal and not portal.streaming(self.session(), self.path):
                            return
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

    class Limited(ThreadingMixIn, Local):
        slots = threading.BoundedSemaphore(8)

        def process_request(self, request, address):
            if not self.slots.acquire(False):
                self.shutdown_request(request)
                return
            super().process_request(request, address)

        def process_request_thread(self, request, address):
            try:
                super().process_request_thread(request, address)
            finally:
                self.slots.release()

        def handle_error(self, request, client_address):
            pass

    with (Limited if portal else Local)(("127.0.0.1", port), Handler) as server:
        delivery.origin = origin or f"https://127.0.0.1:{server.server_port}"
        if portal:
            portal.origin = delivery.origin
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield delivery
        finally:
            server.shutdown()
            thread.join()
            delivery.tickets.clear()
