"""SQLite storage with the original table layout (what rpcfw reached through ``CData`` and ``dataproxy``).

Columns named ``va_*`` hold structured values; they are stored as AMF3, like the original server did, and are
encoded/decoded here so callers deal with plain Python values.

SQLite calls are synchronous: they take microseconds on a local file, and running them on the event loop keeps
each RPC atomic the way a PHP request was.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..protocol import amf3

#: ``(column, operator, value)``, as in rpcfw's ``CData::where``. ``==`` is the case-sensitive ``=``.
Condition = tuple[str, str, Any]

_OPERATORS = {"=": "=", "==": "=", "!=": "!=", ">": ">", ">=": ">=", "<": "<", "<=": "<=", "IN": "IN",
              "NOT IN": "NOT IN", "LIKE": "LIKE"}


def _encode(column: str, value: Any) -> Any:
    if column.startswith("va_") and not isinstance(value, (bytes, bytearray, memoryview)):
        return amf3.encode(value)
    if isinstance(value, bool):
        return int(value)
    return value


def _decode_row(row: sqlite3.Row) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in row.keys():  # noqa: SIM118  (iterating a sqlite3.Row yields values, not keys)
        value = row[key]
        if key.startswith("va_") and isinstance(value, bytes):
            value = amf3.decode(value) if value else {}
        out[key] = value
    return out


def _ident(name: str) -> str:
    if not name.replace("_", "").isalnum():
        raise ValueError(f"bad identifier {name!r}")
    return name


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self.conn = sqlite3.connect(self.path, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self._depth = 0

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """A transaction. A nested call is a savepoint: an exception rolls back only what it did, and is re-raised."""
        if self._depth:
            name = f"sp{self._depth}"
            self.conn.execute(f"SAVEPOINT {name}")
            self._depth += 1
            try:
                yield
            except BaseException:
                self.conn.execute(f"ROLLBACK TO {name}")
                raise
            finally:
                self._depth -= 1
                self.conn.execute(f"RELEASE {name}")
            return
        self.conn.execute("BEGIN IMMEDIATE")
        self._depth = 1
        try:
            yield
        except BaseException:
            self._depth = 0
            self.conn.execute("ROLLBACK")
            raise
        self._depth = 0
        self.conn.execute("COMMIT")

    # -- generic helpers --------------------------------------------------------------------------------------
    @staticmethod
    def _where(conditions: Iterable[Condition]) -> tuple[str, list[Any]]:
        parts: list[str] = []
        params: list[Any] = []
        for column, op, value in conditions:
            sql_op = _OPERATORS[op.upper()]
            if sql_op in ("IN", "NOT IN"):
                values = list(value)
                if not values:
                    parts.append("0" if sql_op == "IN" else "1")
                    continue
                parts.append(f"{_ident(column)} {sql_op} ({', '.join('?' * len(values))})")
                params.extend(values)
            else:
                parts.append(f"{_ident(column)} {sql_op} ?")
                params.append(value)
        return (" WHERE " + " AND ".join(parts)) if parts else "", params

    def select(
        self,
        table: str,
        fields: Sequence[str] | None,
        where: Iterable[Condition] = (),
        *,
        order_by: Sequence[tuple[str, bool]] = (),
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        cols = ", ".join(_ident(f) for f in fields) if fields else "*"
        clause, params = self._where(where)
        sql = f"SELECT {cols} FROM {_ident(table)}{clause}"
        if order_by:
            sql += " ORDER BY " + ", ".join(f"{_ident(c)} {'ASC' if asc else 'DESC'}" for c, asc in order_by)
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params += [limit, offset]
        return [_decode_row(r) for r in self.conn.execute(sql, params)]

    def select_one(self, table: str, fields: Sequence[str] | None, where: Iterable[Condition]) -> dict[str, Any] | None:
        rows = self.select(table, fields, where, limit=1)
        return rows[0] if rows else None

    def count(self, table: str, where: Iterable[Condition] = ()) -> int:
        clause, params = self._where(where)
        value: int = self.conn.execute(f"SELECT COUNT(*) FROM {_ident(table)}{clause}", params).fetchone()[0]
        return value

    def insert(self, table: str, values: Mapping[str, Any], *, ignore: bool = False) -> int:
        """Insert one row; returns the number of rows inserted (0 when ``ignore`` skipped a duplicate)."""
        cols = list(values)
        verb = "INSERT OR IGNORE" if ignore else "INSERT"
        names = ", ".join(_ident(c) for c in cols)
        sql = f"{verb} INTO {_ident(table)} ({names}) VALUES ({', '.join('?' * len(cols))})"
        return self.conn.execute(sql, [_encode(c, values[c]) for c in cols]).rowcount

    def update(self, table: str, values: Mapping[str, Any], where: Iterable[Condition]) -> int:
        if not values:
            return 0
        sets = ", ".join(f"{_ident(c)} = ?" for c in values)
        clause, params = self._where(where)
        sql = f"UPDATE {_ident(table)} SET {sets}{clause}"
        return self.conn.execute(sql, [_encode(c, v) for c, v in values.items()] + params).rowcount

    def increment(self, table: str, deltas: Mapping[str, int], where: Iterable[Condition]) -> int:
        """``SET col = col + delta`` (rpcfw's ``IncOperator``/``DecOperator``)."""
        sets = ", ".join(f"{_ident(c)} = {_ident(c)} + ?" for c in deltas)
        clause, params = self._where(where)
        return self.conn.execute(f"UPDATE {_ident(table)} SET {sets}{clause}", list(deltas.values()) + params).rowcount

    # -- id generator (dataproxy's ``IdGenerator::nextId``) ----------------------------------------------------
    def next_id(self, name: str) -> int:
        with self.transaction():
            row = self.conn.execute("SELECT next_id, step FROM t_emu_id WHERE name = ?", (name,)).fetchone()
            if row is None:
                raise KeyError(f"unknown id generator {name!r}")
            self.conn.execute("UPDATE t_emu_id SET next_id = next_id + step WHERE name = ?", (name,))
            value: int = row["next_id"]
            return value
