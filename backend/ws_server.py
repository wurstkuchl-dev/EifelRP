"""
EifelRP — Pure-Stdlib Async HTTP + RFC 6455 WebSocket Server
==============================================================
Lightweight local server built purely on Python's asyncio standard library
(zero external pip dependencies). Serves:
  - Static frontend assets from `frontend/`
  - JSON REST API endpoints registered by core & future plugins
  - Real-time RFC 6455 WebSocket stream at `/ws`
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
import errno
import gzip
import hashlib
import json
import mimetypes
from pathlib import Path
import struct
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs, urlsplit

from backend import pairing

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

STATUS_TEXT = {
    200: "OK",
    201: "Created",
    204: "No Content",
    400: "Bad Request",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    415: "Unsupported Media Type",
    500: "Internal Server Error",
}


@dataclass
class HttpRequest:
    method: str
    path: str
    query: dict[str, list[str]]
    headers: dict[str, str]
    body: bytes
    is_local: bool = False  # sent by this PC (loopback)

    def json(self) -> Any:
        if not self.body:
            return {}
        return json.loads(self.body.decode("utf-8"))


RouteHandler = Callable[[HttpRequest, dict[str, str]], Awaitable[tuple[int, Any]]]


class WebSocketClient:
    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        *,
        query: dict[str, list[str]] | None = None,
        peer: Any = None,
    ) -> None:
        self.reader = reader
        self.writer = writer
        self.query: dict[str, list[str]] = query or {}
        self.peer = peer
        self.closed = False
        self._send_lock = asyncio.Lock()

    async def send_text(self, text: str) -> None:
        if self.closed:
            return
        payload = text.encode("utf-8")
        frame = _encode_ws_frame(0x1, payload)
        async with self._send_lock:
            if self.closed:
                return
            try:
                self.writer.write(frame)
                await asyncio.wait_for(self.writer.drain(), timeout=3.0)
            except (asyncio.TimeoutError, ConnectionError, OSError):
                self._abort()

    def _abort(self) -> None:
        """Cut the connection, so the browser gets a close event and reconnects."""
        self.closed = True
        self.writer.transport.abort()

    async def send_json(self, obj: Any) -> None:
        await self.send_text(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))

    async def send_pong(self, payload: bytes) -> None:
        if self.closed:
            return
        frame = _encode_ws_frame(0xA, payload[:125])
        async with self._send_lock:
            if self.closed:
                return
            try:
                self.writer.write(frame)
                await asyncio.wait_for(self.writer.drain(), timeout=3.0)
            except (asyncio.TimeoutError, ConnectionError, OSError):
                self._abort()

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self.writer.write(_encode_ws_frame(0x8, b""))
            await self.writer.drain()
        except (ConnectionError, OSError):
            pass
        try:
            self.writer.close()
            await self.writer.wait_closed()
        except (ConnectionError, OSError):
            pass


def _encode_ws_frame(opcode: int, payload: bytes) -> bytes:
    header = bytearray()
    header.append(0x80 | (opcode & 0x0F))
    length = len(payload)
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", length))
    return bytes(header) + payload


async def _read_ws_frame(reader: asyncio.StreamReader) -> tuple[int, bytes] | None:
    try:
        hdr = await reader.readexactly(2)
    except (asyncio.IncompleteReadError, ConnectionError, OSError):
        return None

    b1, b2 = hdr[0], hdr[1]
    opcode = b1 & 0x0F
    masked = bool(b2 & 0x80)
    length = b2 & 0x7F

    try:
        if length == 126:
            length = struct.unpack("!H", await reader.readexactly(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", await reader.readexactly(8))[0]

        if length > 2 * 1024 * 1024:
            return None

        mask_key = await reader.readexactly(4) if masked else b""
        data = await reader.readexactly(length) if length else b""
    except (asyncio.IncompleteReadError, ConnectionError, OSError):
        return None

    if masked and data:
        unmasked = bytes(b ^ mask_key[i & 3] for i, b in enumerate(data))
        return opcode, unmasked
    return opcode, data


class LocalAppServer:
    """Extensible local HTTP + WebSocket server for EifelRP modules."""

    def __init__(
        self,
        host: str,
        port: int,
        static_dir: Path,
        on_ws_connect: Callable[[WebSocketClient], Awaitable[None]] | None = None,
        on_ws_message: Callable[[WebSocketClient, dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.static_dir = static_dir.resolve()
        self.on_ws_connect = on_ws_connect
        self.on_ws_message = on_ws_message
        self.clients: set[WebSocketClient] = set()
        self._connecting: set[WebSocketClient] = set()  # handshake or start package still on the way
        self.pair_token = ""  # empty = no other device gets in
        self._routes: list[tuple[str, list[str], RouteHandler]] = []
        self._server: asyncio.AbstractServer | None = None
        self._rebind_lock: asyncio.Lock | None = None

    def add_route(self, method: str, pattern: str, handler: RouteHandler) -> None:
        """Register a route such as ('PUT', '/api/pois/{id}', handler)."""
        parts = [p for p in pattern.strip("/").split("/") if p]
        self._routes.append((method.upper(), parts, handler))

    def _match_route(self, method: str, path: str) -> tuple[RouteHandler, dict[str, str]] | None:
        req_parts = [p for p in path.strip("/").split("/") if p]
        for r_method, r_parts, handler in self._routes:
            if r_method != method or len(r_parts) != len(req_parts):
                continue
            params: dict[str, str] = {}
            matched = True
            for rp, qp in zip(r_parts, req_parts):
                if rp.startswith("{") and rp.endswith("}"):
                    params[rp[1:-1]] = qp
                elif rp != qp:
                    matched = False
                    break
            if matched:
                return handler, params
        return None

    async def start(self, fallback_ports: tuple[int, ...] = ()) -> int:
        candidates: list[int] = [int(self.port)]
        for p in fallback_ports:
            pi = int(p)
            if pi not in candidates:
                candidates.append(pi)

        last_exc: OSError | None = None
        for idx, cand in enumerate(candidates):
            try:
                self._server = await asyncio.start_server(self._handle_client, self.host, cand)
                sock = self._server.sockets[0] if self._server.sockets else None
                self.port = int(sock.getsockname()[1]) if sock is not None else cand
                return self.port
            except OSError as exc:
                last_exc = exc
                winerr = getattr(exc, "winerror", None)
                retryable = (
                    exc.errno in (errno.EACCES, errno.EADDRINUSE)
                    or winerr in (10013, 10048)
                )
                if not retryable or idx == len(candidates) - 1:
                    raise
        assert last_exc is not None
        raise last_exc

    async def _bind_with_retry(self, host: str, port: int) -> asyncio.AbstractServer:
        """Bind a listening TCP socket, briefly retrying while Windows IOCP releases a closed listener."""
        delays = (0.02, 0.04, 0.06, 0.08, 0.12, 0.16)
        last_exc: OSError | None = None
        for attempt in range(len(delays) + 1):
            try:
                return await asyncio.start_server(self._handle_client, host, port)
            except OSError as exc:
                last_exc = exc
                winerr = getattr(exc, "winerror", None)
                retryable = exc.errno in (errno.EADDRINUSE, errno.EACCES) or winerr in (10048, 10013)
                if not retryable or attempt >= len(delays):
                    raise
                await asyncio.sleep(delays[attempt])
        assert last_exc is not None
        raise last_exc

    async def rebind_host(self, new_host: str) -> tuple[str, int]:
        """Switch listening interface live (e.g. 127.0.0.1 <-> 0.0.0.0) without dropping active clients.

        Important (Python 3.12+): `Server.wait_closed()` blocks until EVERY active client
        socket closes — which would self-deadlock when called from inside an HTTP route
        (POST /api/lan/toggle) or while live /ws overlay clients remain connected. Calling
        `close()` alone releases the listening socket immediately while letting the current
        HTTP response and live WebSocket streams keep running uninterrupted.
        """
        if self._rebind_lock is None:
            self._rebind_lock = asyncio.Lock()
        async with self._rebind_lock:
            target = str(new_host or "127.0.0.1").strip()
            if target == self.host and self._server is not None:
                return self.host, self.port
            prev_host = self.host
            prev_server = self._server
            if prev_server is not None:
                prev_server.close()
                self._server = None
                # Yield to let Windows ProactorEventLoop finish cancelling pending AcceptEx
                await asyncio.sleep(0.02)
            try:
                self._server = await self._bind_with_retry(target, self.port)
                sock = self._server.sockets[0] if self._server.sockets else None
                if sock is not None:
                    self.port = int(sock.getsockname()[1])
                self.host = target
                return self.host, self.port
            except OSError:
                # Roll back cleanly onto the previous host so EifelRP never loses its listener
                try:
                    self._server = await self._bind_with_retry(prev_host, self.port)
                    self.host = prev_host
                except OSError:
                    pass
                raise

    async def stop(self) -> None:
        for client in list(self.clients | self._connecting):
            await client.close()
        self.clients.clear()
        if self._server is not None:
            self._server.close()
            try:
                await asyncio.wait_for(self._server.wait_closed(), timeout=1.5)
            except (asyncio.TimeoutError, OSError):
                pass
            self._server = None

    async def drop_remote_clients(self) -> None:
        """Close the live streams of all other devices (rebinding alone keeps them open)."""
        # includes devices still connecting, otherwise they would join afterwards and keep receiving
        remote = [c for c in self.clients | self._connecting if not pairing.is_loopback(pairing.peer_ip(c.peer))]
        if remote:
            await asyncio.wait([asyncio.create_task(c.close()) for c in remote], timeout=2.0)

    def has_shell_client(self) -> bool:
        """Return True when a desktop PC overlay shell (?shell=1) is connected over WebSocket."""
        return any(
            not c.closed and "1" in (c.query.get("shell") or [])
            for c in list(self.clients)
        )

    async def broadcast_json(self, obj: Any) -> None:
        if not self.clients:
            return
        text = json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
        dead: list[WebSocketClient] = []
        await asyncio.gather(*(c.send_text(text) for c in list(self.clients)), return_exceptions=True)
        for c in list(self.clients):
            if c.closed:
                dead.append(c)
        for c in dead:
            self.clients.discard(c)

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            raw_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10.0)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError, OSError):
            writer.close()
            return

        head_text = raw_head.decode("iso-8859-1", errors="replace")
        lines = head_text.split("\r\n")
        if not lines or " " not in lines[0]:
            writer.close()
            return

        req_line = lines[0].split(" ")
        if len(req_line) < 2:
            writer.close()
            return
        method = req_line[0].upper()
        raw_target = req_line[1]

        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        parsed_url = urlsplit(raw_target)
        path = parsed_url.path or "/"
        query = parse_qs(parsed_url.query)

        is_local = pairing.is_loopback(pairing.peer_ip(writer.get_extra_info("peername")))
        is_upgrade = path == "/ws" and "websocket" in headers.get("upgrade", "").lower()
        denied = pairing.access_error(
            self.pair_token, method, query, headers, local=is_local, websocket=is_upgrade
        )

        # WebSocket upgrade on /ws
        if (
            denied is None
            and method == "GET"
            and path == "/ws"
            and "websocket" in headers.get("upgrade", "").lower()
            and "sec-websocket-key" in headers
        ):
            await self._handle_websocket(reader, writer, headers["sec-websocket-key"], query=query)
            return

        # Read HTTP request body if present
        content_len = int(headers.get("content-length", "0") or "0")
        body = b""
        if 0 < content_len <= 2 * 1024 * 1024:
            try:
                body = await asyncio.wait_for(reader.readexactly(content_len), timeout=10.0)
            except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError, OSError):
                writer.close()
                return

        if denied is not None:
            await self._send_denied(writer, path, denied)
            return
        # Browsers can only send JSON to another origin after a preflight, which gets no permission here
        ctype = headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if body and method in pairing.STATE_CHANGING and ctype != "application/json":
            await self._send_response(
                writer, 415, b'{"error":"Content-Type must be application/json"}', "application/json; charset=utf-8"
            )
            return

        req = HttpRequest(method=method, path=path, query=query, headers=headers, body=body, is_local=is_local)

        # Preflight: answered without any CORS permission, so other origins stay locked out
        if method == "OPTIONS":
            await self._send_response(writer, 204, b"", "text/plain")
            return

        accept_gzip = "gzip" in headers.get("accept-encoding", "").lower()

        # Dynamic API route
        match = self._match_route(method, path)
        if match is not None:
            handler, params = match
            try:
                status, payload = await handler(req, params)
                if isinstance(payload, tuple) and len(payload) == 2 and payload[0] == "__gzip__":
                    raw_gz = bytes(payload[1])
                    await self._send_response(
                        writer,
                        status,
                        raw_gz,
                        "application/json; charset=utf-8",
                        content_encoding="gzip",
                    )
                    return
                body_bytes = (
                    payload
                    if isinstance(payload, (bytes, bytearray))
                    else json.dumps(payload, ensure_ascii=False).encode("utf-8")
                )
                await self._send_response(
                    writer,
                    status,
                    bytes(body_bytes),
                    "application/json; charset=utf-8",
                    allow_gzip=accept_gzip,
                )
            except ValueError as exc:
                err_bytes = json.dumps({"error": str(exc)}).encode("utf-8")
                await self._send_response(writer, 400, err_bytes, "application/json; charset=utf-8")
            except Exception as exc:  # pragma: no cover
                err_bytes = json.dumps({"error": str(exc)}).encode("utf-8")
                await self._send_response(writer, 500, err_bytes, "application/json; charset=utf-8")
            return

        # Static frontend asset serving
        if method in ("GET", "HEAD"):
            pair_now = not is_local and pairing.query_token_ok(self.pair_token, query)
            await self._serve_static(
                writer,
                path,
                head_only=(method == "HEAD"),
                allow_gzip=accept_gzip,
                extra_headers=pairing.cookie_header(self.pair_token) if pair_now else "",
            )
            return

        await self._send_response(
            writer, 404, b'{"error":"Not found"}', "application/json; charset=utf-8"
        )

    async def _send_denied(self, writer: asyncio.StreamWriter, path: str, reason: str) -> None:
        if path.startswith("/api/") or path == "/ws":
            body = json.dumps({"error": reason}).encode("utf-8")
            await self._send_response(writer, 403, body, "application/json; charset=utf-8")
            return
        text = reason
        if reason == pairing.ERR_PAIRING:
            text += "\nDieses Gerät ist nicht gekoppelt. Scanne den QR-Code am PC neu."
        elif reason == pairing.ERR_HOST:
            text += "\nUnbekannter Rechnername. Öffne EifelRP mit 127.0.0.1."
        await self._send_response(writer, 403, text.encode("utf-8"), "text/plain; charset=utf-8")

    async def _handle_websocket(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        ws_key: str,
        *,
        query: dict[str, list[str]] | None = None,
    ) -> None:
        accept_raw = hashlib.sha1((ws_key + WS_GUID).encode("ascii")).digest()
        accept_b64 = base64.b64encode(accept_raw).decode("ascii")
        handshake = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept_b64}\r\n\r\n"
        )
        peer = writer.get_extra_info("peername")
        peer_ip = str(peer[0]) if isinstance(peer, (tuple, list)) and peer else ""
        is_remote = bool(peer_ip and peer_ip not in ("127.0.0.1", "::1"))
        is_shell_ws = "1" in ((query or {}).get("shell") or [])
        client = WebSocketClient(reader, writer, query=query, peer=peer)
        self._connecting.add(client)  # before the first await, so drop_remote_clients sees it
        try:
            writer.write(handshake.encode("ascii"))
            await writer.drain()
            if is_remote:
                print(f"[LAN] Phone WebSocket connected from {peer_ip}", flush=True)
            if self.on_ws_connect is not None:
                await self.on_ws_connect(client)
            self._connecting.discard(client)
            if not client.closed:
                self.clients.add(client)
                if is_shell_ws:
                    await self.broadcast_json({"type": "audio_host_state", "has_shell": True})

            while not client.closed:
                frame = await _read_ws_frame(reader)
                if frame is None:
                    break
                opcode, data = frame
                if opcode == 0x8:  # Close
                    break
                elif opcode == 0x9:  # Ping
                    await client.send_pong(data)
                elif opcode == 0x1 and self.on_ws_message is not None:
                    try:
                        msg = json.loads(data.decode("utf-8"))
                        if isinstance(msg, dict):
                            await self.on_ws_message(client, msg)
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        pass
        except Exception as exc:
            if is_remote:
                print(f"[LAN] Phone WebSocket error ({peer_ip}): {exc}", flush=True)
        finally:
            self._connecting.discard(client)
            self.clients.discard(client)
            await client.close()
            if is_shell_ws and self.clients:
                await self.broadcast_json(
                    {"type": "audio_host_state", "has_shell": self.has_shell_client()}
                )
            if is_remote:
                print(f"[LAN] Phone WebSocket disconnected ({peer_ip})", flush=True)

    async def _serve_static(
        self,
        writer: asyncio.StreamWriter,
        url_path: str,
        head_only: bool = False,
        allow_gzip: bool = False,
        extra_headers: str = "",
    ) -> None:
        rel = "index.html" if url_path in ("/", "") else url_path.lstrip("/")
        target = (self.static_dir / rel).resolve()
        if not target.is_relative_to(self.static_dir) or not target.is_file():
            await self._send_response(writer, 404, b"Not Found", "text/plain; charset=utf-8")
            return

        ctype, _ = mimetypes.guess_type(str(target))
        ext = target.suffix.lower()
        if ext == ".ogg":
            ctype = "audio/ogg"
        elif ext in (".js", ".mjs"):
            ctype = "application/javascript"
        elif ext == ".css":
            ctype = "text/css"
        if not ctype:
            ctype = "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"

        data = target.read_bytes()
        compressible = ext in (".html", ".css", ".js", ".mjs", ".json", ".svg")
        await self._send_response(
            writer,
            200,
            b"" if head_only else data,
            ctype,
            content_length=len(data),
            allow_gzip=(allow_gzip and compressible and not head_only),
            extra_headers=extra_headers,
        )

    async def _send_response(
        self,
        writer: asyncio.StreamWriter,
        status: int,
        body: bytes,
        content_type: str,
        content_length: int | None = None,
        allow_gzip: bool = False,
        content_encoding: str | None = None,
        extra_headers: str = "",
    ) -> None:
        reason = STATUS_TEXT.get(status, "OK")
        enc = content_encoding
        out_body = body
        if enc is None and allow_gzip and len(body) >= 16384:
            out_body = gzip.compress(body, compresslevel=5)
            enc = "gzip"
            content_length = len(out_body)
        clen = len(out_body) if content_length is None else content_length
        enc_line = f"Content-Encoding: {enc}\r\n" if enc else ""
        header = (
            f"HTTP/1.1 {status} {reason}\r\n"
            f"Content-Type: {content_type}\r\n"
            f"{enc_line}"
            f"Content-Length: {clen}\r\n"
            "Cache-Control: no-store\r\n"
            f"{extra_headers}"
            "Connection: close\r\n\r\n"
        )
        try:
            writer.write(header.encode("ascii") + out_body)
            await asyncio.wait_for(writer.drain(), timeout=12.0)
        except (asyncio.TimeoutError, ConnectionError, OSError):
            pass
        finally:
            try:
                writer.close()
                await asyncio.wait_for(writer.wait_closed(), timeout=2.0)
            except (asyncio.TimeoutError, ConnectionError, OSError):
                pass
