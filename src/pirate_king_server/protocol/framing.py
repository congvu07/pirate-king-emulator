"""Wire framing of the BabelTime socket (``game.net.BabelTimeSocket`` in Main.swf, ``lcserver`` on the server).

Every frame has an 8-byte big-endian header::

    client -> server   u32 body_length | u8 has_checksum | u8 0          | u16 0
    server -> client   u32 body_length | u8 has_checksum | u8 compressed | u8 batch | u8 0

followed by a 16-byte checksum when ``has_checksum`` is set, then ``body_length`` bytes of AMF3 (zlib-compressed
when ``compressed`` is set). In a server frame, ``batch == 0`` means the body is one response object; otherwise the
body is ``{"ret": [response, ...], "token": ..., "time": ...}`` and each element is a response object or a
ByteArray holding one.

The client turns the checksum on between ``user.login`` and a successful ``user.userLogin``. It is computed by
an Alchemy C module (``cmodule.encrypt``); the PHP side's own copy of the algorithm (``RPCProxy::encrypt``) is
``md5(mess_code + bytes(b[i] ^ b[i+1]) + bytes(b[-1] ^ len(b)))``. The server never has to send a checksum:
the client skips the 16 bytes without checking them.
"""

from __future__ import annotations

import hashlib
import struct
import zlib
from dataclasses import dataclass
from typing import Any, Final

from . import amf3

HEADER: Final = struct.Struct(">IBBBB")
HEADER_SIZE: Final = HEADER.size
CHECKSUM_SIZE: Final = 16

#: Scramble codes accepted by ``lcserver`` (``mess_codes`` in ``lcserver/conf/game20002.xml``).
MESS_CODES: Final = (b"BabelTime", b"4bd4ace59")

#: Flash's socket policy request, sent before any game frame when the client connects.
POLICY_REQUEST: Final = b"<policy-file-request/>\x00"
POLICY_FILE: Final = (
    b'<?xml version="1.0"?>\n<cross-domain-policy>\n'
    b'\t<allow-access-from domain="*" to-ports="*"/>\n</cross-domain-policy>\x00'
)

#: Bodies larger than this are zlib-compressed (``compress_threshold`` in the lcserver config).
COMPRESS_THRESHOLD: Final = 102400


class FrameError(ValueError):
    pass


@dataclass(slots=True)
class ClientFrame:
    body: bytes
    checksum: bytes | None
    compressed: bool

    def payload(self) -> Any:
        data = zlib.decompress(self.body) if self.compressed else self.body
        return amf3.decode(data)


def checksum(body: bytes, mess_code: bytes = MESS_CODES[0]) -> bytes:
    """The request checksum, as ``RPCProxy::encrypt`` computes it."""
    n = len(body)
    mixed = bytearray(n)
    for i in range(n):
        nxt = body[i + 1] if i + 1 < n else n & 0xFF
        mixed[i] = body[i] ^ nxt
    return hashlib.md5(mess_code + bytes(mixed)).digest()


def checksum_matches(frame: ClientFrame) -> bool:
    return frame.checksum is not None and any(checksum(frame.body, code) == frame.checksum for code in MESS_CODES)


def parse_client_header(header: bytes) -> tuple[int, bool, bool]:
    """Return ``(body_length, has_checksum, compressed)``."""
    length, has_checksum, compressed, _, _ = HEADER.unpack(header)
    return length, bool(has_checksum), bool(compressed)


def build_client_frame(request: Any, *, with_checksum: bool = False) -> bytes:
    """Build a frame exactly as ``BabelTimeSocket.sendMessage`` does (used by tests and tools)."""
    body = amf3.encode(request)
    header = HEADER.pack(len(body), 1 if with_checksum else 0, 0, 0, 0)
    return header + (checksum(body) if with_checksum else b"") + body


def build_server_frame(payload: Any, *, batch: bool) -> bytes:
    body = amf3.encode(payload, php=True)
    compressed = len(body) > COMPRESS_THRESHOLD
    if compressed:
        body = zlib.compress(body)
    return HEADER.pack(len(body), 0, 1 if compressed else 0, 1 if batch else 0, 0) + body


def parse_server_frame(data: bytes) -> tuple[Any, bool]:
    """Decode one server frame into ``(payload, batch)`` (used by tests and tools)."""
    length, has_checksum, compressed, batch, _ = HEADER.unpack(data[:HEADER_SIZE])
    offset = HEADER_SIZE + (CHECKSUM_SIZE if has_checksum else 0)
    body = data[offset : offset + length]
    if len(body) != length:
        raise FrameError("truncated server frame")
    return amf3.decode(zlib.decompress(body) if compressed else body), bool(batch)
