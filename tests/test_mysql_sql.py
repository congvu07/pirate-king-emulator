import sqlite3

from pirate_king_server.persistence.mysql_sql import split_statements, translate_create, translate_insert

DDL = """
set names utf8;
-- a comment; with a semicolon
create table if not exists `t_x`(
    id int unsigned not null auto_increment comment 'id (primary)',
    name varchar(16) not null unique comment 'it''s a name; really',
    va_x blob not null comment 'array(array("a"=>1)))',
    uid int(10) unsigned not null default 0,
    primary key(id),
    index(uid, name),
    unique key k_name (`name`)
)engine = InnoDb default charset utf8;
CREATE TABLE IF NOT EXISTS `t_x_0` LIKE `t_x`;
"""


def test_split_ignores_semicolons_in_strings_and_comments() -> None:
    statements = list(split_statements(DDL))
    assert [s.split()[0].lower() for s in statements] == ["set", "create", "create"]


def test_translate_create() -> None:
    stmts = list(split_statements(DDL))
    table = translate_create(stmts[1])
    assert table is not None
    assert table.name == "t_x"
    assert "id INTEGER PRIMARY KEY AUTOINCREMENT" in table.create
    assert "comment" not in table.create.lower()
    assert "unsigned" not in table.create
    assert "UNIQUE (name)" in table.create
    assert table.indexes == ["CREATE INDEX IF NOT EXISTS ix_t_x_0 ON t_x (uid, name)"]
    assert translate_create(stmts[2]) is None  # shard copy

    db = sqlite3.connect(":memory:")
    for s in table.statements():
        db.execute(s)
    db.execute(translate_insert("INSERT t_x SET name = UNHEX('E6B5B7'), va_x = UNHEX('0A0B0101'), uid = 3"))
    db.execute(translate_insert("INSERT IGNORE INTO t_x (name, va_x) VALUES (\"a'b\", ''), ('c', 'd')"))
    rows = db.execute("SELECT id, name, va_x, uid FROM t_x ORDER BY id").fetchall()
    assert rows == [(1, "海", b"\x0a\x0b\x01\x01", 3), (2, "a'b", "", 0), (3, "c", "d", 0)]


def test_insert_unix_timestamp() -> None:
    sql = translate_insert("INSERT INTO t SET a = unix_timestamp(), b = -5")
    assert sql == "INSERT INTO t (a, b) VALUES (CAST(strftime('%s','now') AS INTEGER), -5)"
