"""Reader for PHP's ``serialize()`` format (the btstore data files).

``a:N:{...}`` arrays become ``dict``s keyed by ``int``/``str``, exactly as PHP keys them; use ``as_list`` when the
keys are known to be ``0..N-1``. Strings are byte strings in PHP; they are decoded as UTF-8 (the files' encoding),
falling back to GBK.
"""

from __future__ import annotations

from typing import Any


class PhpSerializeError(ValueError):
    pass


class PhpObject(dict[str, Any]):
    def __init__(self, class_name: str, *args: Any) -> None:
        super().__init__(*args)
        self.class_name = class_name


def _decode_str(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gbk", "replace")


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def _until(self, stop: int) -> bytes:
        end = self.data.find(bytes((stop,)), self.pos)
        if end < 0:
            raise PhpSerializeError(f"expected {chr(stop)!r} after {self.pos}")
        chunk = self.data[self.pos : end]
        self.pos = end + 1
        return chunk

    def _expect(self, token: bytes) -> None:
        if self.data[self.pos : self.pos + len(token)] != token:
            raise PhpSerializeError(f"expected {token!r} at {self.pos}")
        self.pos += len(token)

    def _string_body(self) -> bytes:
        length = int(self._until(ord(":")))
        self._expect(b'"')
        raw = self.data[self.pos : self.pos + length]
        if len(raw) != length:
            raise PhpSerializeError("truncated string")
        self.pos += length
        self._expect(b'"')
        return raw

    def read(self) -> Any:
        if self.pos + 1 >= len(self.data):
            raise PhpSerializeError("unexpected end of data")
        kind = self.data[self.pos]
        self.pos += 1
        if kind == ord("N"):
            self._expect(b";")
            return None
        self._expect(b":")
        if kind == ord("b"):
            return self._until(ord(";")) == b"1"
        if kind == ord("i"):
            return int(self._until(ord(";")))
        if kind == ord("d"):
            text = self._until(ord(";")).decode()
            return {"INF": float("inf"), "-INF": float("-inf"), "NAN": float("nan")}.get(text) or float(text)
        if kind == ord("s"):
            raw = self._string_body()
            self._expect(b";")
            return _decode_str(raw)
        if kind == ord("a"):
            return self._members(dict())
        if kind == ord("O"):
            name = _decode_str(self._string_body())
            self._expect(b":")
            return self._members(PhpObject(name))
        raise PhpSerializeError(f"unsupported type {chr(kind)!r} at {self.pos - 1}")

    def _members(self, target: dict[Any, Any]) -> dict[Any, Any]:
        count = int(self._until(ord(":")))
        self._expect(b"{")
        for _ in range(count):
            key = self.read()
            if not isinstance(key, (int, str)):
                raise PhpSerializeError(f"bad array key {key!r}")
            target[key] = self.read()
        self._expect(b"}")
        return target


def loads(data: bytes) -> Any:
    reader = _Reader(data)
    value = reader.read()
    if reader.pos != len(data.rstrip()):
        raise PhpSerializeError(f"trailing data at {reader.pos}")
    return value


def as_list(value: dict[Any, Any]) -> list[Any]:
    """A PHP list (keys 0..N-1) as a Python list."""
    if list(value) != list(range(len(value))):
        raise PhpSerializeError("array is not a list")
    return list(value.values())
