"""AMF3 encoder/decoder.

The client writes requests with ``ByteArray.writeObject`` (objectEncoding = 3), so request bodies are a bare AMF3
value with no 0x11 AMF0-to-AMF3 switch marker. The original PHP side (``Util::amfEncode``) strips that marker too.

Python mapping
--------------
=================  =====================================================
AMF3               Python
=================  =====================================================
undefined / null   ``None`` (undefined decodes to ``UNDEFINED``)
false / true       ``bool``
integer / double   ``int`` / ``float``
string, XML        ``str``
date               ``datetime`` (UTC)
array              ``list`` (dense only) or ``dict`` (has string keys); written from ``list`` or ``PhpArray``
object             ``Amf3Object`` (a ``dict`` that remembers its class)
ByteArray          ``bytes``
vector             ``list``
dictionary         ``dict``
=================  =====================================================

The encoder writes ``dict`` as an anonymous dynamic object (with ``php=True``, as for everything sent to the client,
an empty one as an empty array, like PHP's ``array()``), which is what the client reads (``obj.callbackName``,
``obj[101]``), and ``list``/``tuple`` as a dense array. It uses the string reference table but never object
references, which keeps it simple and is always valid AMF3.
"""

from __future__ import annotations

import struct
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final

UNDEFINED_MARKER: Final = 0x00
NULL_MARKER: Final = 0x01
FALSE_MARKER: Final = 0x02
TRUE_MARKER: Final = 0x03
INTEGER_MARKER: Final = 0x04
DOUBLE_MARKER: Final = 0x05
STRING_MARKER: Final = 0x06
XML_DOC_MARKER: Final = 0x07
DATE_MARKER: Final = 0x08
ARRAY_MARKER: Final = 0x09
OBJECT_MARKER: Final = 0x0A
XML_MARKER: Final = 0x0B
BYTE_ARRAY_MARKER: Final = 0x0C
VECTOR_INT_MARKER: Final = 0x0D
VECTOR_UINT_MARKER: Final = 0x0E
VECTOR_DOUBLE_MARKER: Final = 0x0F
VECTOR_OBJECT_MARKER: Final = 0x10
DICTIONARY_MARKER: Final = 0x11

INT_MIN: Final = -(1 << 28)
INT_MAX: Final = (1 << 28) - 1


class Amf3Error(ValueError):
    pass


class _Undefined:
    __slots__ = ()

    def __repr__(self) -> str:
        return "UNDEFINED"

    def __bool__(self) -> bool:
        return False


UNDEFINED: Final = _Undefined()


class Amf3Object(dict[str, Any]):
    """A decoded AMF3 object. ``class_name`` is empty for anonymous ``Object``s."""

    def __init__(self, class_name: str = "", *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.class_name = class_name


class PhpArray(dict[Any, Any]):
    """A PHP array as rpcfw's AMF encoder wrote it: an AMF array, not an object. Keys 0..n-1 (in order) form the
    dense part, any others the associative part. The client needs this where it stores the value in an ``Array``
    (an AMF object there is a type error), even for an empty one."""


class _Traits:
    __slots__ = ("class_name", "dynamic", "externalizable", "members")

    def __init__(self, class_name: str, dynamic: bool, externalizable: bool, members: list[str]) -> None:
        self.class_name = class_name
        self.dynamic = dynamic
        self.externalizable = externalizable
        self.members = members


# Externalizable classes the Flex runtime may send: they wrap a single AMF3 value.
_WRAPPER_CLASSES: Final = frozenset(
    {"flex.messaging.io.ArrayCollection", "flex.messaging.io.ObjectProxy", "DSK"}
)


class Decoder:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0
        self._strings: list[str] = []
        self._objects: list[Any] = []
        self._traits: list[_Traits] = []

    # -- primitives -------------------------------------------------------------------------------------------
    def _byte(self) -> int:
        if self.pos >= len(self.data):
            raise Amf3Error("unexpected end of data")
        b = self.data[self.pos]
        self.pos += 1
        return b

    def _bytes(self, n: int) -> bytes:
        end = self.pos + n
        if end > len(self.data):
            raise Amf3Error("unexpected end of data")
        chunk = self.data[self.pos : end]
        self.pos = end
        return chunk

    def _u29(self) -> int:
        n = 0
        for i in range(4):
            b = self._byte()
            if i < 3:
                n = (n << 7) | (b & 0x7F)
                if not b & 0x80:
                    return n
            else:
                n = (n << 8) | b
        return n

    def _double(self) -> float:
        value: float = struct.unpack(">d", self._bytes(8))[0]
        return value

    def _string(self) -> str:
        ref = self._u29()
        if not ref & 1:
            return self._strings[ref >> 1]
        length = ref >> 1
        if length == 0:
            return ""
        s = self._bytes(length).decode("utf-8", "replace")
        self._strings.append(s)
        return s

    def _object_ref(self, ref: int) -> Any:
        try:
            return self._objects[ref >> 1]
        except IndexError as e:
            raise Amf3Error(f"bad object reference {ref >> 1}") from e

    # -- values -----------------------------------------------------------------------------------------------
    def read(self) -> Any:
        marker = self._byte()
        match marker:
            case 0x00:
                return UNDEFINED
            case 0x01:
                return None
            case 0x02:
                return False
            case 0x03:
                return True
            case 0x04:
                v = self._u29()
                return v - (1 << 29) if v & (1 << 28) else v
            case 0x05:
                return self._double()
            case 0x06:
                return self._string()
            case 0x07 | 0x0B:
                ref = self._u29()
                if not ref & 1:
                    return self._object_ref(ref)
                xml = self._bytes(ref >> 1).decode("utf-8", "replace")
                self._objects.append(xml)
                return xml
            case 0x08:
                ref = self._u29()
                if not ref & 1:
                    return self._object_ref(ref)
                date = datetime.fromtimestamp(self._double() / 1000, UTC)
                self._objects.append(date)
                return date
            case 0x09:
                return self._array()
            case 0x0A:
                return self._object()
            case 0x0C:
                ref = self._u29()
                if not ref & 1:
                    return self._object_ref(ref)
                raw = self._bytes(ref >> 1)
                self._objects.append(raw)
                return raw
            case 0x0D | 0x0E | 0x0F | 0x10:
                return self._vector(marker)
            case 0x11:
                return self._dictionary()
        raise Amf3Error(f"unknown AMF3 marker 0x{marker:02x} at {self.pos - 1}")

    def _array(self) -> Any:
        ref = self._u29()
        if not ref & 1:
            return self._object_ref(ref)
        count = ref >> 1
        assoc: dict[Any, Any] = {}
        slot = len(self._objects)
        self._objects.append(assoc)
        key = self._string()
        while key:
            assoc[key] = self.read()
            key = self._string()
        if not assoc:
            items: list[Any] = []
            self._objects[slot] = items
            items.extend(self.read() for _ in range(count))
            return items
        for i in range(count):
            assoc[i] = self.read()
        return assoc

    def _object(self) -> Any:
        ref = self._u29()
        if not ref & 1:
            return self._object_ref(ref)
        if not ref & 2:
            traits = self._traits[ref >> 2]
        else:
            externalizable = bool(ref & 4)
            dynamic = bool(ref & 8)
            count = ref >> 4
            class_name = self._string()
            members = [self._string() for _ in range(count)]
            traits = _Traits(class_name, dynamic, externalizable, members)
            self._traits.append(traits)
        if traits.externalizable:
            if traits.class_name in _WRAPPER_CLASSES:
                slot = len(self._objects)
                self._objects.append(None)
                inner = self.read()
                self._objects[slot] = inner
                return inner
            raise Amf3Error(f"cannot read externalizable class {traits.class_name!r}")
        obj = Amf3Object(traits.class_name)
        self._objects.append(obj)
        for name in traits.members:
            obj[name] = self.read()
        if traits.dynamic:
            key = self._string()
            while key:
                obj[key] = self.read()
                key = self._string()
        return obj

    def _vector(self, marker: int) -> Any:
        ref = self._u29()
        if not ref & 1:
            return self._object_ref(ref)
        count = ref >> 1
        self._byte()  # fixed-length flag
        items: list[Any] = []
        self._objects.append(items)
        if marker == VECTOR_INT_MARKER:
            items.extend(struct.unpack(f">{count}i", self._bytes(4 * count)))
        elif marker == VECTOR_UINT_MARKER:
            items.extend(struct.unpack(f">{count}I", self._bytes(4 * count)))
        elif marker == VECTOR_DOUBLE_MARKER:
            items.extend(struct.unpack(f">{count}d", self._bytes(8 * count)))
        else:
            self._string()  # element type name
            items.extend(self.read() for _ in range(count))
        return items

    def _dictionary(self) -> Any:
        ref = self._u29()
        if not ref & 1:
            return self._object_ref(ref)
        count = ref >> 1
        self._byte()  # weak-keys flag
        result: dict[Any, Any] = {}
        self._objects.append(result)
        for _ in range(count):
            key = self.read()
            result[key if isinstance(key, (str, int, float, bool)) else repr(key)] = self.read()
        return result


class Encoder:
    def __init__(self, *, php: bool = False) -> None:
        #: Write an empty plain ``dict`` as an empty array, as PHP's ``array()`` went out: the client types many such
        #: fields ``Array`` (``var grid:Array = data.grid``) and an empty object there throws a type coercion error.
        self._php = php
        self._buf = bytearray()
        self._strings: dict[str, int] = {}

    def getvalue(self) -> bytes:
        return bytes(self._buf)

    def _u29(self, n: int) -> None:
        n &= 0x1FFFFFFF
        if n < 0x80:
            self._buf.append(n)
        elif n < 0x4000:
            self._buf += bytes(((n >> 7) | 0x80, n & 0x7F))
        elif n < 0x200000:
            self._buf += bytes(((n >> 14) | 0x80, ((n >> 7) & 0x7F) | 0x80, n & 0x7F))
        else:
            self._buf += bytes(
                (((n >> 22) & 0x7F) | 0x80, ((n >> 15) & 0x7F) | 0x80, ((n >> 8) & 0x7F) | 0x80, n & 0xFF)
            )

    def _string(self, s: str) -> None:
        if not s:
            self._buf.append(0x01)
            return
        ref = self._strings.get(s)
        if ref is not None:
            self._u29(ref << 1)
            return
        self._strings[s] = len(self._strings)
        raw = s.encode("utf-8")
        self._u29((len(raw) << 1) | 1)
        self._buf += raw

    def write(self, value: Any) -> None:
        if value is None:
            self._buf.append(NULL_MARKER)
        elif value is UNDEFINED:
            self._buf.append(UNDEFINED_MARKER)
        elif value is True:
            self._buf.append(TRUE_MARKER)
        elif value is False:
            self._buf.append(FALSE_MARKER)
        elif isinstance(value, int):
            if INT_MIN <= value <= INT_MAX:
                self._buf.append(INTEGER_MARKER)
                self._u29(value)
            else:
                self._buf.append(DOUBLE_MARKER)
                self._buf += struct.pack(">d", float(value))
        elif isinstance(value, float):
            self._buf.append(DOUBLE_MARKER)
            self._buf += struct.pack(">d", value)
        elif isinstance(value, str):
            self._buf.append(STRING_MARKER)
            self._string(value)
        elif isinstance(value, (bytes, bytearray, memoryview)):
            raw = bytes(value)
            self._buf.append(BYTE_ARRAY_MARKER)
            self._u29((len(raw) << 1) | 1)
            self._buf += raw
        elif isinstance(value, datetime):
            self._buf.append(DATE_MARKER)
            self._u29(1)
            self._buf += struct.pack(">d", value.timestamp() * 1000)
        elif isinstance(value, PhpArray):
            self._php_array(value)
        elif isinstance(value, Mapping):
            if self._php and not value and not getattr(value, "class_name", ""):
                self._buf += bytes((ARRAY_MARKER, 0x01, 0x01))  # empty dense part, no associative part
            else:
                self._object(value)
        elif isinstance(value, (list, tuple, set, frozenset)):
            self._buf.append(ARRAY_MARKER)
            self._u29((len(value) << 1) | 1)
            self._buf.append(0x01)  # no associative part
            for item in value:
                self.write(item)
        else:
            raise Amf3Error(f"cannot encode {type(value).__name__}")

    def _php_array(self, value: PhpArray) -> None:
        dense = 0
        while dense in value:
            dense += 1
        keys = list(value)
        if keys[:dense] != list(range(dense)):
            dense = 0  # not in order: everything goes to the associative part
        self._buf.append(ARRAY_MARKER)
        self._u29((dense << 1) | 1)
        for key, item in value.items():
            if isinstance(key, int) and 0 <= key < dense:
                continue
            name = str(key)
            if not name:
                raise Amf3Error("AMF3 arrays cannot have an empty key")
            self._string(name)
            self.write(item)
        self._buf.append(0x01)  # end of the associative part
        for index in range(dense):
            self.write(value[index])

    def _object(self, value: Mapping[Any, Any]) -> None:
        self._buf.append(OBJECT_MARKER)
        self._u29(0x0B)  # inline object, inline traits, dynamic, 0 sealed members
        self._string(getattr(value, "class_name", ""))
        for key, item in value.items():
            name = key if isinstance(key, str) else str(key)
            if not name:
                raise Amf3Error("AMF3 dynamic objects cannot have an empty key")
            self._string(name)
            self.write(item)
        self._buf.append(0x01)  # end of dynamic members


def decode(data: bytes) -> Any:
    """Decode a single AMF3 value (the body of one request)."""
    return Decoder(data).read()


def encode(value: Any, *, php: bool = False) -> bytes:
    """``php``: for the client, empty ``dict`` as an empty array (see ``Encoder``); off for stored values."""
    enc = Encoder(php=php)
    enc.write(value)
    return enc.getvalue()
