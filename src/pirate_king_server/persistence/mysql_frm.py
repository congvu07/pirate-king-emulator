"""Read table definitions from MySQL 5.1 ``.frm`` files (``programs/mysql/var/pirate20002``).

The SQL scripts in ``rpcfw/module/*/doc`` are incomplete: some tables the PHP code uses have no script at all
(``t_user_ride``, ``t_user_dress``...) and some scripts are older than the live tables (``t_soul`` lacks ``level``
and ``green``). The ``.frm`` files hold the definitions MySQL actually used. Only what is needed for an SQLite
schema is read: column names, a type affinity, auto-increment, and the keys.

Layout (MySQL ``sql/table.cc``, ``open_binary_frm``): a 64-byte header; the key definitions at ``io_size``
(header offset 6); the "forminfo" block whose offset is the u32 right after the header's names section; the
column records (17 bytes each) after forminfo and its screens; then the 0xFF-separated column names.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

_INTEGER_TYPES = {1, 2, 3, 8, 9, 16}  # tiny, short, long, longlong, int24, bit
_REAL_TYPES = {4, 5, 0, 246}  # float, double, decimal, newdecimal
_TEXT_TYPES = {15, 253, 254, 247, 248, 7, 10, 11, 12, 13, 14}  # varchar, char, enum, set, dates
_BLOB_TYPES = {249, 250, 251, 252}
_INT_SIZES = {1: 1, 2: 2, 9: 3, 3: 4, 8: 8}
_NEXT_NUMBER = 15  # unireg_type of an auto_increment column
_HA_NOSAME = 1  # key flag: unique


@dataclass
class Column:
    name: str
    type_code: int
    auto_increment: bool = False
    #: The column's DEFAULT as an SQL literal (integer columns only; others use the implicit default).
    default: str | None = None

    @property
    def affinity(self) -> str:
        if self.type_code in _INTEGER_TYPES:
            return "INTEGER"
        if self.type_code in _REAL_TYPES:
            return "REAL"
        if self.type_code in _BLOB_TYPES:
            return "BLOB"
        return "TEXT"

    @property
    def implicit_default(self) -> str:
        """The value MySQL (non-strict mode) stored when an insert omitted a NOT NULL column."""
        if self.default is not None:
            return self.default
        return "0" if self.affinity in ("INTEGER", "REAL") else "''"


@dataclass
class Key:
    name: str
    unique: bool
    columns: list[str]


@dataclass
class FrmTable:
    name: str
    columns: list[Column]
    keys: list[Key] = field(default_factory=list)

    @property
    def primary(self) -> Key | None:
        return next((k for k in self.keys if k.name == "PRIMARY"), None)

    def column_sql(self, column: Column) -> str:
        return f"{column.name} {column.affinity} NOT NULL DEFAULT {column.implicit_default}"

    def create_sql(self) -> list[str]:
        """``CREATE TABLE`` and ``CREATE INDEX`` statements for SQLite."""
        primary = self.primary
        defs: list[str] = []
        for c in self.columns:
            if c.auto_increment and primary is not None and primary.columns == [c.name]:
                defs.append(f"{c.name} INTEGER PRIMARY KEY AUTOINCREMENT")
                primary = None
            else:
                defs.append(self.column_sql(c))
        if primary is not None:
            defs.append(f"PRIMARY KEY ({', '.join(primary.columns)})")
        indexes: list[str] = []
        for i, key in enumerate(k for k in self.keys if k.name != "PRIMARY"):
            cols = ", ".join(key.columns)
            if key.unique:
                defs.append(f"UNIQUE ({cols})")
            else:
                indexes.append(f"CREATE INDEX IF NOT EXISTS ix_{self.name}_f{i} ON {self.name} ({cols})")
        return [f"CREATE TABLE IF NOT EXISTS {self.name} (\n  " + ",\n  ".join(defs) + "\n)", *indexes]


def _names(blob: bytes) -> list[str]:
    """``\\xffa\\xffb\\xff\\0`` -> ``["a", "b"]``."""
    return [n.decode("utf-8", "replace") for n in blob.split(b"\xff") if n and n != b"\0"]


def parse_frm(data: bytes, name: str) -> FrmTable:
    if data[:2] != b"\xfe\x01":
        raise ValueError(f"{name}: not a .frm file")
    io_size, = struct.unpack_from("<H", data, 6)
    names_length, = struct.unpack_from("<H", data, 4)
    forminfo, = struct.unpack_from("<I", data, 64 + names_length)

    column_count, screens_length = struct.unpack_from("<HH", data, forminfo + 258)
    names_total, = struct.unpack_from("<H", data, forminfo + 268)
    meta = forminfo + 288 + screens_length
    names_at = meta + column_count * 17
    col_names = _names(data[names_at : names_at + names_total])
    if len(col_names) != column_count:
        raise ValueError(f"{name}: expected {column_count} column names, found {len(col_names)}")
    # The default values: one row in record format, after the key definitions.
    key_info_length, = struct.unpack_from("<H", data, 14)
    defaults_at = io_size + key_info_length
    columns = []
    for i in range(column_count):
        rec = data[meta + i * 17 : meta + (i + 1) * 17]
        type_code = rec[13]
        default = None
        size = _INT_SIZES.get(type_code)
        if size is not None:
            recpos = int.from_bytes(rec[5:8], "little")  # 1-based offset in the record
            at = defaults_at + recpos - 1
            default = str(int.from_bytes(data[at : at + size], "little"))
        columns.append(Column(col_names[i], type_code, auto_increment=rec[10] == _NEXT_NUMBER, default=default))

    # Key definitions.
    pos = io_size
    key_count = (data[pos + 1] << 7) | (data[pos] & 0x7F) if data[pos] & 0x80 else data[pos]
    p = pos + 6
    raw_keys: list[tuple[bool, list[str]]] = []
    for _ in range(key_count):
        flags = struct.unpack_from("<H", data, p)[0] ^ _HA_NOSAME  # stored inverted (table.cc)
        parts = data[p + 4]
        p += 8
        cols = []
        for _ in range(parts):
            fieldnr, = struct.unpack_from("<H", data, p)
            cols.append(columns[(fieldnr & 0x3FFF) - 1].name)
            p += 9
        raw_keys.append((bool(flags & _HA_NOSAME), cols))
    key_names = _names(data[p : pos + key_info_length])[:key_count]
    keys = [Key(kn, unique, cols) for kn, (unique, cols) in zip(key_names, raw_keys, strict=True)]
    return FrmTable(name, columns, keys)


def read_frm_tables(directory: Path) -> dict[str, FrmTable]:
    """Every table of a MySQL database directory, with dataproxy's shard copies (``t_bag_0``, ``t_bag_1``...)
    folded into their base table: the PHP code only ever names the base table."""
    names = {p.stem for p in directory.glob("*.frm") if "@" not in p.stem}
    result: dict[str, FrmTable] = {}
    for name in sorted(names):
        base, _, suffix = name.rpartition("_")
        if suffix.isdigit() and (base in names or f"{base}_0" in names or f"{base}_1" in names):
            if base in names or base in result:
                continue
            table = parse_frm((directory / f"{name}.frm").read_bytes(), base)
            result[base] = table
            continue
        result[name] = parse_frm((directory / f"{name}.frm").read_bytes(), name)
    return result
