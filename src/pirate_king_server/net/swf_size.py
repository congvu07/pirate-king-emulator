"""The stage size in a SWF header, for the Flash Player projector.

The projector opens its window at the size the SWF's header declares. ``loading.swf`` declares 600 x 600, while
the original launcher page embedded it at 1260 x 660 and the game lays itself out from the stage size, so in the
projector it opened small. The server sends ``loading.swf`` with the header's frame size set to 1260 x 660 (the
file in ``client/`` is left as it is).
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

#: The size the original launcher page gave the game (``T9NuoYa.html``).
GAME_WIDTH, GAME_HEIGHT = 1260, 660
FILE = "loading.swf"
_cache: dict[Path, tuple[tuple[int, int], bytes]] = {}


def _rect(width: int, height: int) -> bytes:
    """A SWF ``RECT`` (in twips) of ``0, width, 0, height``."""
    values = [0, width * 20, 0, height * 20]
    nbits = max(v.bit_length() for v in values) + 1  # signed
    bits = f"{nbits:05b}" + "".join(f"{v:0{nbits}b}" for v in values)
    bits += "0" * (-len(bits) % 8)
    return bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))


def _rect_length(body: bytes) -> int:
    nbits = body[0] >> 3
    return (5 + 4 * nbits + 7) // 8


def frame_size(data: bytes) -> tuple[int, int]:
    """The declared stage size in pixels."""
    body = zlib.decompress(data[8:]) if data[:3] == b"CWS" else data[8:]
    nbits = body[0] >> 3
    bits = "".join(f"{b:08b}" for b in body[: _rect_length(body)])[5:]
    x_min, x_max, y_min, y_max = (int(bits[i * nbits:(i + 1) * nbits], 2) for i in range(4))
    return (x_max - x_min) // 20, (y_max - y_min) // 20


def resize(data: bytes, width: int = GAME_WIDTH, height: int = GAME_HEIGHT) -> bytes:
    """``data`` (an uncompressed ``FWS`` or zlib ``CWS`` SWF) with its frame size replaced."""
    signature, version = data[:3], data[3]
    if signature not in (b"FWS", b"CWS"):
        return data  # LZMA ("ZWS") or not a SWF: left alone
    body = zlib.decompress(data[8:]) if signature == b"CWS" else data[8:]
    body = _rect(width, height) + body[_rect_length(body):]
    header = signature + bytes([version]) + struct.pack("<I", 8 + len(body))
    return header + (zlib.compress(body, 9) if signature == b"CWS" else body)


def served(path: Path) -> bytes:
    stat = path.stat()
    key = (stat.st_size, stat.st_mtime_ns)
    cached = _cache.get(path)
    if cached is None or cached[0] != key:
        cached = (key, resize(path.read_bytes()))
        _cache[path] = cached
    return cached[1]
