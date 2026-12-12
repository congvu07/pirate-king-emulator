"""Find a method's body index in a swf's ActionScript bytecode (ABC), for ``ffdec-cli -replace`` with P-code.

Reads only: the swf header, its DoABC tags, and the ABC tables up to the method bodies (constant pool, methods,
metadata, instances, classes, scripts). Used by ``tools/patch_client.py``.
"""

from __future__ import annotations

import lzma
import zlib
from pathlib import Path


def _swf_body(data: bytes) -> bytes:
    if data[:3] == b"CWS":
        return zlib.decompress(data[8:])
    if data[:3] == b"ZWS":
        lzma_filter = lzma._decode_filter_properties(lzma.FILTER_LZMA1, data[12:17])  # type: ignore[attr-defined]
        return lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=[lzma_filter]).decompress(data[17:])
    return data[8:]


def _abc_blocks(body: bytes) -> list[bytes]:
    bits = body[0] >> 3
    p = (5 + 4 * bits + 7) // 8 + 4
    blocks = []
    while p < len(body):
        head = int.from_bytes(body[p:p + 2], "little")
        p += 2
        code, length = head >> 6, head & 63
        if length == 63:
            length = int.from_bytes(body[p:p + 4], "little")
            p += 4
        if code == 82:  # DoABC: flags, name, ABC
            tag = body[p:p + length]
            q = 4
            while tag[q] != 0:
                q += 1
            blocks.append(tag[q + 1:])
        elif code == 72:  # DoABC without name
            blocks.append(body[p:p + length])
        p += length
    return blocks


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.b, self.p = data, 0

    def u8(self) -> int:
        v = self.b[self.p]
        self.p += 1
        return v

    def u16(self) -> int:
        v = int.from_bytes(self.b[self.p:self.p + 2], "little")
        self.p += 2
        return v

    def u30(self) -> int:
        v = shift = 0
        while True:
            c = self.u8()
            v |= (c & 127) << shift
            shift += 7
            if not c & 128:
                return v

    def skip(self, n: int) -> None:
        self.p += n


#: the method name that stands for a class's constructor (``<Class>.constructor.pcode``)
CONSTRUCTOR = "constructor"


def method_body_index(swf: Path, class_name: str, method: str) -> int:
    """The index of the body of method ``method`` (instance or static) of class ``class_name`` (short name).

    ``constructor`` names the class's constructor."""
    for abc in _abc_blocks(_swf_body(swf.read_bytes())):
        found = _find(abc, class_name, method)
        if found is not None:
            return found
    raise LookupError(f"{class_name}.{method} not found in {swf}")


def _find(abc: bytes, class_name: str, method: str) -> int | None:  # noqa: C901 - one pass over the ABC tables
    r = _Reader(abc)
    r.u16()
    r.u16()
    for _ in range(max(r.u30() - 1, 0)):
        r.u30()
    for _ in range(max(r.u30() - 1, 0)):
        r.u30()
    for _ in range(max(r.u30() - 1, 0)):
        r.skip(8)
    strings = [""]
    for _ in range(max(r.u30() - 1, 0)):
        n = r.u30()
        strings.append(abc[r.p:r.p + n].decode("utf-8", "replace"))
        r.skip(n)
    for _ in range(max(r.u30() - 1, 0)):
        r.u8()
        r.u30()
    for _ in range(max(r.u30() - 1, 0)):
        for _ in range(r.u30()):
            r.u30()
    names: list[str | None] = [None]
    for _ in range(max(r.u30() - 1, 0)):
        kind = r.u8()
        if kind in (7, 13):
            r.u30()
            names.append(strings[r.u30()])
        elif kind in (15, 16):
            names.append(strings[r.u30()])
        elif kind in (17, 18):
            names.append(None)
        elif kind in (9, 14):
            names.append(strings[r.u30()])
            r.u30()
        elif kind in (27, 28):
            r.u30()
            names.append(None)
        elif kind == 29:
            r.u30()
            for _ in range(r.u30()):
                r.u30()
            names.append(None)
        else:
            raise ValueError(f"unknown multiname kind {kind}")
    for _ in range(r.u30()):
        params = r.u30()
        r.u30()
        for _ in range(params):
            r.u30()
        r.u30()
        flags = r.u8()
        if flags & 8:
            for _ in range(r.u30()):
                r.u30()
                r.u8()
        if flags & 128:
            for _ in range(params):
                r.u30()
    for _ in range(r.u30()):
        r.u30()
        for _ in range(r.u30()):
            r.u30()
            r.u30()

    def traits() -> list[tuple[str | None, int, int | None]]:
        out = []
        for _ in range(r.u30()):
            name = names[r.u30()]
            kind = r.u8()
            k = kind & 15
            target: int | None = None
            if k in (0, 6):
                r.u30()
                r.u30()
                if r.u30():
                    r.u8()
            elif k == 4:
                r.u30()
                r.u30()
            else:
                r.u30()
                target = r.u30()
            if kind & 0x40:
                for _ in range(r.u30()):
                    r.u30()
            out.append((name, k, target))
        return out

    count = r.u30()
    wanted: set[int] = set()
    class_names: list[str | None] = []
    for _ in range(count):
        name = names[r.u30()]
        class_names.append(name)
        r.u30()
        if r.u8() & 8:
            r.u30()
        for _ in range(r.u30()):
            r.u30()
        iinit = r.u30()
        if name == class_name and method == CONSTRUCTOR:
            wanted.add(iinit)
        for trait, kind, target in traits():
            if name == class_name and trait == method and kind in (1, 2, 3) and target is not None:
                wanted.add(target)
    for name in class_names:  # static methods
        r.u30()
        for trait, kind, target in traits():
            if name == class_name and trait == method and kind in (1, 2, 3) and target is not None:
                wanted.add(target)
    for _ in range(r.u30()):
        r.u30()
        traits()
    for index in range(r.u30()):
        method_index = r.u30()
        for _ in range(4):
            r.u30()
        r.skip(r.u30())
        for _ in range(r.u30()):
            for _ in range(5):
                r.u30()
        traits()
        if method_index in wanted:
            return index
    return None
