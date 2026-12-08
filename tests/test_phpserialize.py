import pytest

from pirate_king_server.content.btstore import Btstore
from pirate_king_server.content.phpserialize import PhpSerializeError, as_list, loads


def test_scalars() -> None:
    assert loads(b"N;") is None
    assert loads(b"b:1;") is True
    assert loads(b"i:-42;") == -42
    assert loads(b"d:0.5;") == 0.5
    assert loads(b'd:INF;') == float("inf")


def test_strings_are_byte_lengths() -> None:
    raw = "海贼".encode()
    assert loads(b's:%d:"%s";' % (len(raw), raw)) == "海贼"
    assert loads(b's:3:"a;b";') == "a;b"  # delimiter inside a string


def test_nested_arrays_keep_php_keys() -> None:
    data = b'a:2:{i:101;a:2:{s:4:"name";s:1:"x";s:5:"level";i:70;}s:1:"k";a:0:{}}'
    assert loads(data) == {101: {"name": "x", "level": 70}, "k": {}}


def test_object() -> None:
    obj = loads(b'O:3:"Foo":1:{s:1:"a";i:1;}')
    assert obj == {"a": 1}
    assert obj.class_name == "Foo"


def test_as_list() -> None:
    assert as_list(loads(b"a:2:{i:0;s:1:\"a\";i:1;s:1:\"b\";}")) == ["a", "b"]
    with pytest.raises(PhpSerializeError):
        as_list({1: "a"})


def test_errors() -> None:
    with pytest.raises(PhpSerializeError):
        loads(b's:5:"abc";')
    with pytest.raises(PhpSerializeError):
        loads(b"i:1;junk")


def test_btstore_lazy_tables(tmp_path) -> None:  # type: ignore[no-untyped-def]
    (tmp_path / "ARMY").write_bytes(b'a:1:{i:101;a:1:{s:2:"lv";i:10;}}')
    (tmp_path / "GROUP").mkdir()
    (tmp_path / "GROUP" / "A").write_bytes(b"i:7;")
    store = Btstore(tmp_path)
    assert store["ARMY"][101]["lv"] == 10
    assert store["GROUP"]["A"] == 7
    assert "ARMY" in store and "NOPE" not in store
    assert store.names() == ["ARMY", "GROUP"]
    with pytest.raises(KeyError):
        store["NOPE"]


def test_btstore_pickle_cache(tmp_path) -> None:  # type: ignore[no-untyped-def]
    src, cache = tmp_path / "src", tmp_path / "cache"
    src.mkdir()
    (src / "T").write_bytes(b"i:1;")
    assert Btstore(src, cache)["T"] == 1
    assert (cache / "T.pickle").is_file()
    assert Btstore(src, cache)["T"] == 1  # served from the cache
    (src / "T").write_bytes(b"i:22;")  # source changed (size differs): cache is refreshed
    assert Btstore(src, cache)["T"] == 22
