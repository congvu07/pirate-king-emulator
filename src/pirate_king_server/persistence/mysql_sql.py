"""Translate the original MySQL scripts (``rpcfw/module/*/doc/*.sql``) to SQLite.

Only what those scripts use is supported: ``CREATE TABLE`` with column comments, ``unsigned``, ``auto_increment``,
inline ``index``/``key``/``unique key`` clauses and ``engine``/``charset`` options, ``CREATE TABLE ... LIKE`` (the
shard copies ``t_bag_0``...; skipped, since dataproxy did the sharding and the PHP code only uses base names), and
``INSERT [IGNORE] [INTO] t SET a = b, ...`` / ``INSERT [IGNORE] INTO t (cols) VALUES (...)`` seeds with ``UNHEX()``
and ``unix_timestamp()``.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field


@dataclass
class Table:
    name: str
    create: str
    indexes: list[str] = field(default_factory=list)

    def statements(self) -> list[str]:
        return [self.create, *self.indexes]


# -- lexical helpers ------------------------------------------------------------------------------------------------

_LINE_COMMENT = re.compile(r"(--|#)[^\n]*")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)


def _strip_comments(sql: str) -> str:
    """Drop ``--``/``#``/``/* */`` comments that are outside string literals."""
    out: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch in "'\"`":
            j = _skip_quoted(sql, i)
            out.append(sql[i:j])
            i = j
        elif sql.startswith("/*", i):
            m = _BLOCK_COMMENT.match(sql, i)
            i = m.end() if m else n
        elif sql.startswith("--", i) or ch == "#":
            m = _LINE_COMMENT.match(sql, i)
            i = m.end() if m else n
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _skip_quoted(sql: str, start: int) -> int:
    quote = sql[start]
    i = start + 1
    while i < len(sql):
        ch = sql[i]
        if ch == "\\" and quote != "`":
            i += 2
            continue
        if ch == quote:
            if i + 1 < len(sql) and sql[i + 1] == quote:  # doubled quote
                i += 2
                continue
            return i + 1
        i += 1
    return len(sql)


def split_statements(sql: str) -> Iterator[str]:
    sql = _strip_comments(sql)
    start = i = 0
    while i < len(sql):
        ch = sql[i]
        if ch in "'\"`":
            i = _skip_quoted(sql, i)
            continue
        if ch == ";":
            stmt = sql[start:i].strip()
            if stmt:
                yield stmt
            start = i + 1
        i += 1
    tail = sql[start:].strip()
    if tail:
        yield tail


def _split_top_level(body: str, sep: str = ",") -> list[str]:
    parts: list[str] = []
    depth = 0
    start = i = 0
    while i < len(body):
        ch = body[i]
        if ch in "'\"`":
            i = _skip_quoted(body, i)
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append(body[start:i].strip())
            start = i + 1
        i += 1
    last = body[start:].strip()
    if last:
        parts.append(last)
    return parts


def _sql_string(raw: str) -> str:
    """A MySQL string literal (single or double quoted, backslash escapes) as an SQLite literal."""
    quote = raw[0]
    inner = raw[1:-1]
    value: list[str] = []
    i = 0
    escapes = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "\\": "\\", "'": "'", '"': '"'}
    while i < len(inner):
        ch = inner[i]
        if ch == "\\" and i + 1 < len(inner):
            value.append(escapes.get(inner[i + 1], inner[i + 1]))
            i += 2
        elif ch == quote and i + 1 < len(inner) and inner[i + 1] == quote:
            value.append(quote)
            i += 2
        else:
            value.append(ch)
            i += 1
    return "'" + "".join(value).replace("'", "''") + "'"


# -- CREATE TABLE -----------------------------------------------------------------------------------------------------

_CREATE = re.compile(r"(?is)^create\s+table\s+(?:if\s+not\s+exists\s+)?`?(\w+)`?\s*(.*)$")
_COMMENT_CLAUSE = re.compile(r"""(?is)\s+comment\s+('(?:[^'\\]|\\.|'')*'|"(?:[^"\\]|\\.|"")*")""")
_DROP_WORDS = re.compile(
    r"(?i)\s+(unsigned|zerofill|auto_increment|character\s+set\s+\w+|collate\s+\w+|on\s+update\s+\w+(\(\))?)\b"
)


def _columns(spec: str) -> str:
    """``(`a`(10), b)`` -> ``(a, b)`` (drops backticks and MySQL index prefix lengths)."""
    cols = [re.sub(r"\(\d+\)$", "", c.strip().strip("`")) for c in _split_top_level(spec.strip()[1:-1])]
    return "(" + ", ".join(cols) + ")"


def translate_create(stmt: str) -> Table | None:
    """Translate one ``CREATE TABLE``; returns None for ``CREATE TABLE ... LIKE`` shard copies."""
    m = _CREATE.match(stmt.strip())
    if not m:
        raise ValueError(f"not a CREATE TABLE: {stmt[:60]!r}")
    name, rest = m.group(1).lower(), m.group(2).strip()
    if re.match(r"(?i)like\b", rest):
        return None
    if not rest.startswith("("):
        raise ValueError(f"{name}: expected column list")
    depth = end = 0
    while end < len(rest):
        ch = rest[end]
        if ch in "'\"`":
            end = _skip_quoted(rest, end)
            continue
        depth += ch == "("
        depth -= ch == ")"
        if depth == 0:
            break
        end += 1
    body = rest[1:end]

    columns: list[str] = []
    constraints: list[str] = []
    indexes: list[str] = []
    autoinc: str | None = None
    primary: str | None = None
    for item in _split_top_level(body):
        item = _COMMENT_CLAUSE.sub("", item).strip()
        low = item.lower()
        if low.startswith("primary key"):
            primary = _columns(item[item.index("(") :])
        elif re.match(r"unique\b", low):
            constraints.append("UNIQUE " + _columns(item[item.index("(") :]))
        elif re.match(r"(key|index|fulltext)\b", low):
            cols = _columns(item[item.index("(") :])
            indexes.append(f"CREATE INDEX IF NOT EXISTS ix_{name}_{len(indexes)} ON {name} {cols}")
        else:
            col_name = item.split()[0].strip("`")
            if re.search(r"(?i)\bauto_increment\b", item):
                autoinc = col_name
            definition = _DROP_WORDS.sub("", item)
            definition = re.sub(r"`(\w+)`", r"\1", definition)
            definition = re.sub(r"(?i)\s+primary\s+key\b", "", definition)
            if re.search(r"(?i)\bprimary\s+key\b", item):
                primary = f"({col_name})"
            columns.append(definition)

    if autoinc and primary in (None, f"({autoinc})"):
        columns = [f"{autoinc} INTEGER PRIMARY KEY AUTOINCREMENT" if c.split()[0] == autoinc else c for c in columns]
        primary = None
    if primary:
        constraints.insert(0, "PRIMARY KEY " + primary)
    create = f"CREATE TABLE IF NOT EXISTS {name} (\n  " + ",\n  ".join(columns + constraints) + "\n)"
    return Table(name, create, indexes)


# -- INSERT -----------------------------------------------------------------------------------------------------------

_INSERT_SET = re.compile(r"(?is)^insert\s+(ignore\s+)?(?:into\s+)?`?(\w+)`?\s+set\s+(.*)$")
_INSERT_VALUES = re.compile(r"(?is)^insert\s+(ignore\s+)?(?:into\s+)?`?(\w+)`?\s*(\([^)]*\))\s*values\s*(.*)$")


def _value(expr: str, column: str) -> str:
    expr = expr.strip()
    m = re.fullmatch(r"(?i)unhex\(\s*'([0-9a-f]*)'\s*\)", expr)
    if m:
        blob = f"X'{m.group(1)}'"
        # UNHEX() is used both for AMF3 blobs (va_*) and for UTF-8 text such as user names.
        return blob if column.startswith("va_") else f"CAST({blob} AS TEXT)"
    if re.fullmatch(r"(?i)unix_timestamp\(\s*\)", expr):
        return "CAST(strftime('%s','now') AS INTEGER)"
    if expr[:1] in "'\"":
        return _sql_string(expr)
    if re.fullmatch(r"-?\d+(\.\d+)?|(?i:null)", expr):
        return expr
    raise ValueError(f"unsupported value expression {expr!r}")


def translate_insert(stmt: str) -> str:
    stmt = stmt.strip()
    m = _INSERT_SET.match(stmt)
    if m:
        ignore, table, assignments = m.groups()
        cols, vals = [], []
        for part in _split_top_level(assignments):
            col, _, expr = part.partition("=")
            cols.append(col.strip().strip("`"))
            vals.append(_value(expr, col.strip().strip("`")))
        verb = "INSERT OR IGNORE" if ignore else "INSERT"
        return f"{verb} INTO {table.lower()} ({', '.join(cols)}) VALUES ({', '.join(vals)})"
    m = _INSERT_VALUES.match(stmt)
    if m:
        ignore, table, cols_spec, rows = m.groups()
        names = _columns(cols_spec)[1:-1].split(", ")
        tuples = []
        for row in _split_top_level(rows):
            row = row.strip()
            if not (row.startswith("(") and row.endswith(")")):
                raise ValueError(f"bad VALUES row {row[:40]!r}")
            values = _split_top_level(row[1:-1])
            tuples.append("(" + ", ".join(_value(v, c) for v, c in zip(values, names, strict=True)) + ")")
        verb = "INSERT OR IGNORE" if ignore else "INSERT"
        return f"{verb} INTO {table.lower()} {_columns(cols_spec)} VALUES {', '.join(tuples)}"
    raise ValueError(f"unsupported INSERT: {stmt[:60]!r}")
