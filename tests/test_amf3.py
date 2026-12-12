from datetime import UTC, datetime

import pytest

from pirate_king_server.protocol import amf3


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, "01"),
        (False, "02"),
        (True, "03"),
        (1, "04 01"),
        (-1, "04 ff ff ff ff"),
        (0x80, "04 81 00"),
        (0x4000, "04 81 80 00"),
        (0x200000, "04 80 c0 80 00"),
        (1 << 28, "05 41 b0 00 00 00 00 00 00"),  # out of int29 range -> double
        (1.5, "05 3f f8 00 00 00 00 00 00"),
        ("", "06 01"),
        ("hi", "06 05 68 69"),
        ([1, 2], "09 05 01 04 01 04 02"),
        ({}, "0a 0b 01 01"),
        ({"a": 1}, "0a 0b 01 03 61 04 01 01"),
        (b"\x01\x02", "0c 05 01 02"),
    ],
)
def test_encode_matches_flash_bytes(value: object, expected: str) -> None:
    assert amf3.encode(value) == bytes.fromhex(expected)


def test_encoder_uses_string_references() -> None:
    assert amf3.encode(["hi", "hi"]) == bytes.fromhex("09 05 01 06 05 68 69 06 00")


@pytest.mark.parametrize(
    "value",
    [
        0,
        -(1 << 28),
        (1 << 28) - 1,
        123456789,
        "热血海贼王",
        [1, "a", None, True, 2.25, [], {}],
        {"method": "user.login", "args": ["20001"], "callback": {"callbackName": "re.user.login"}},
        {"101": {"name": "x", "level": 70}},
    ],
)
def test_round_trip(value: object) -> None:
    assert amf3.decode(amf3.encode(value)) == value


def test_int_keys_become_strings() -> None:
    assert amf3.decode(amf3.encode({101: "x"})) == {"101": "x"}


def test_decode_trait_and_string_references() -> None:
    # [{a: 1}, {a: 2}] as Flash writes it: the second object reuses the traits (0x01) and the key string (0x00).
    data = bytes.fromhex("09 05 01 0a 0b 01 03 61 04 01 01 0a 01 00 04 02 01")
    assert amf3.decode(data) == [{"a": 1}, {"a": 2}]


def test_decode_object_reference() -> None:
    # [o, o] where the second element is a reference to object #1 (the array itself is #0).
    data = bytes.fromhex("09 05 01 0a 0b 01 03 61 04 01 01 0a 02")
    first, second = amf3.decode(data)
    assert first is second


def test_decode_sealed_typed_object() -> None:
    # class "C" with one sealed member "x" = 5, not dynamic: 0x13 = 1 member, inline traits, inline object.
    obj = amf3.decode(bytes.fromhex("0a 13 03 43 03 78 04 05"))
    assert obj == {"x": 5}
    assert obj.class_name == "C"


def test_decode_mixed_array() -> None:
    # [7] with an associative key "k": "v"
    assert amf3.decode(bytes.fromhex("09 03 03 6b 06 03 76 01 04 07")) == {"k": "v", 0: 7}


def test_decode_date_and_vector() -> None:
    date = amf3.encode(datetime(2026, 1, 1, tzinfo=UTC))
    assert amf3.decode(date) == datetime(2026, 1, 1, tzinfo=UTC)
    assert amf3.decode(bytes.fromhex("0d 05 00 00 00 00 01 ff ff ff ff")) == [1, -1]


def test_decode_undefined() -> None:
    assert amf3.decode(b"\x00") is amf3.UNDEFINED


def test_truncated_data_raises() -> None:
    with pytest.raises(amf3.Amf3Error):
        amf3.decode(bytes.fromhex("06 05 68"))


def test_php_array() -> None:
    """``PhpArray`` is written as an AMF array (the client's ``Array`` fields reject objects)."""
    from pirate_king_server.protocol.amf3 import PhpArray

    assert amf3.encode(PhpArray()) == bytes([0x09, 0x01, 0x01])  # empty array, not an object
    assert amf3.decode(amf3.encode(PhpArray({0: "a", 1: "b"}))) == ["a", "b"]
    mixed = amf3.decode(amf3.encode(PhpArray({3: True, 5: True})))
    assert mixed == {"3": True, "5": True}
    assert amf3.encode(PhpArray({3: True}))[0] == 0x09


def test_php_empty_dict_is_an_empty_array() -> None:
    """For the client an empty ``dict`` goes out as PHP's empty ``array()``: ``var grid:Array = data.grid`` threw on
    an empty object (the job change did nothing). Stored values keep the object."""
    assert amf3.encode({}, php=True) == bytes((0x09, 0x01, 0x01))
    assert amf3.decode(amf3.encode({"ret": "ok", "grid": {}}, php=True)) == {"ret": "ok", "grid": []}
    assert amf3.decode(amf3.encode({})) == {}
    assert amf3.decode(amf3.encode({"a": {}}, php=True))["a"] == []
