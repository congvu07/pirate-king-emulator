"""A WebSocket bridge to the game socket, for Ruffle.

A Flash ``Socket`` opens a raw TCP connection, which a browser cannot do; Ruffle instead sends the socket's bytes
over a WebSocket named in its ``socketProxy`` setting (the launcher page sets it). The web server answers the
upgrade on ``/ws`` and pipes the binary messages to and from the game port, unchanged, so the game server sees an
ordinary connection. Ruffle does not ask for a socket policy file.

RFC 6455, server side: masked client frames, fragmented messages, ping/pong and close; no extensions.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import logging
import struct

log = logging.getLogger(__name__)

PATH = "/ws"
_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
OP_CONTINUATION, OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA
#: Largest message accepted from the browser (the game's own limit is 1,024,000 bytes per request).
MAX_MESSAGE = 2 * 1024 * 1024


class WebSocketError(Exception):
    pass


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1(key.encode("ascii") + _GUID).digest()).decode("ascii")


def is_upgrade(headers: dict[str, str]) -> bool:
    return (headers.get("upgrade", "").lower() == "websocket"
            and "upgrade" in headers.get("connection", "").lower()
            and bool(headers.get("sec-websocket-key")))


def handshake(headers: dict[str, str]) -> bytes:
    return (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept_key(headers['sec-websocket-key'])}\r\n\r\n"
    ).encode("latin-1")


def encode_frame(opcode: int, payload: bytes = b"") -> bytes:
    """A server frame (final, unmasked)."""
    head = bytes([0x80 | opcode])
    n = len(payload)
    if n < 126:
        head += bytes([n])
    elif n < 1 << 16:
        head += bytes([126]) + struct.pack(">H", n)
    else:
        head += bytes([127]) + struct.pack(">Q", n)
    return head + payload


async def read_frame(reader: asyncio.StreamReader) -> tuple[bool, int, bytes]:
    """One client frame: ``(final, opcode, unmasked payload)``."""
    b0, b1 = await reader.readexactly(2)
    final, opcode = bool(b0 & 0x80), b0 & 0x0F
    if b0 & 0x70:
        raise WebSocketError("extension bits set")
    if not b1 & 0x80:
        raise WebSocketError("client frames must be masked")
    n = b1 & 0x7F
    if n == 126:
        (n,) = struct.unpack(">H", await reader.readexactly(2))
    elif n == 127:
        (n,) = struct.unpack(">Q", await reader.readexactly(8))
    if n > MAX_MESSAGE:
        raise WebSocketError(f"frame of {n} bytes")
    mask = await reader.readexactly(4)
    data = await reader.readexactly(n)
    return final, opcode, bytes(b ^ mask[i % 4] for i, b in enumerate(data))


async def bridge(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, game_host: str, game_port: int) -> None:
    """Pipe an upgraded connection to the game port until either side closes."""
    peer = writer.get_extra_info("peername")
    try:
        game_reader, game_writer = await asyncio.open_connection(game_host, game_port)
    except OSError as e:
        log.warning("websocket: cannot reach the game port %s:%d: %s", game_host, game_port, e)
        writer.write(encode_frame(OP_CLOSE, struct.pack(">H", 1011)))
        return
    log.info("websocket bridge from %s", peer[0] if peer else "?")

    async def browser_to_game() -> None:
        message = b""
        while True:
            final, opcode, payload = await read_frame(reader)
            if opcode == OP_CLOSE:
                writer.write(encode_frame(OP_CLOSE, payload[:2]))
                return
            if opcode == OP_PING:
                writer.write(encode_frame(OP_PONG, payload))
                continue
            if opcode == OP_PONG:
                continue
            if opcode not in (OP_CONTINUATION, OP_TEXT, OP_BINARY):
                raise WebSocketError(f"opcode {opcode}")
            message += payload
            if len(message) > MAX_MESSAGE:
                raise WebSocketError("message too large")
            if final:
                game_writer.write(message)
                await game_writer.drain()
                message = b""

    async def game_to_browser() -> None:
        while True:
            data = await game_reader.read(65536)
            if not data:
                writer.write(encode_frame(OP_CLOSE, struct.pack(">H", 1000)))
                return
            writer.write(encode_frame(OP_BINARY, data))
            await writer.drain()

    tasks = [asyncio.create_task(browser_to_game()), asyncio.create_task(game_to_browser())]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            exc = task.exception()
            if exc is not None and not isinstance(exc, (asyncio.IncompleteReadError, ConnectionError)):
                log.info("websocket bridge closed: %s", exc)
    finally:
        for task in tasks:
            task.cancel()
        game_writer.close()
        with contextlib.suppress(Exception):
            await writer.drain()
