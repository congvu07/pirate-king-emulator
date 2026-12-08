"""Create a fresh database from the original scripts.

* Tables: the definitions MySQL used (the ``.frm`` files of ``programs/mysql/var/pirate20002``), and for any table
  without one, the ``CREATE TABLE`` in ``rpcfw/module/*/doc/*.sql``, translated to SQLite.
* Id generators: ``dataproxy/conf/id.xml`` (name, step, start value).
* Seed data: the scripts listed in ``SEEDS``.
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from .db import Database
from .mysql_frm import read_frm_tables
from .mysql_sql import split_statements, translate_create, translate_insert

log = logging.getLogger(__name__)

SCHEMA_VERSION = 2

#: The original MySQL database directory, relative to the game root.
FRM_DIR = Path("programs/mysql/var/pirate20002")

#: Seed scripts, relative to ``rpcfw/module``, run in this order.
SEEDS = (
    # Arena NPC accounts (pid 1-5, uid 10001-10005) with their heroes and formations.
    "user/doc/init_user.sql",
    # Name pool for user.getRandomName.
    "user/doc/insert_random_name.sql",
)

_META = """
CREATE TABLE IF NOT EXISTS t_emu_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS t_emu_id (name TEXT PRIMARY KEY, next_id INTEGER NOT NULL, step INTEGER NOT NULL);
"""


def collect_tables(module_root: Path) -> dict[str, list[str]]:
    """Translated ``CREATE`` statements per table, first definition wins."""
    tables: dict[str, list[str]] = {}
    for path in sorted(module_root.rglob("*.sql")):
        if path.parent.name != "doc":
            continue
        text = path.read_text("utf-8", errors="replace")
        if not re.search(r"(?i)create\s+table", text):
            continue
        for stmt in split_statements(text):
            if not stmt.lower().startswith("create"):
                continue
            table = translate_create(stmt)
            if table is not None and table.name not in tables:
                tables[table.name] = table.statements()
    return tables


def read_id_generators(id_xml: Path) -> list[tuple[str, int, int]]:
    result = []
    for node in ET.parse(id_xml).getroot().iter("id"):
        name = (node.findtext("name") or "").strip()
        if name:
            result.append((name, int(node.findtext("default") or 1), int(node.findtext("step") or 1)))
    return result


def collect_all_tables(game_root: Path) -> dict[str, list[str]]:
    """``.frm`` definitions first, then the scripts for tables that have no ``.frm``."""
    tables = {name: t.create_sql() for name, t in read_frm_tables(game_root / FRM_DIR).items()}
    for name, statements in collect_tables(game_root / "rpcfw" / "module").items():
        tables.setdefault(name, statements)
    return tables


def schema_version(db: Database) -> int | None:
    if not is_initialised(db):
        return None
    row = db.conn.execute("SELECT value FROM t_emu_meta WHERE key = 'schema_version'").fetchone()
    return int(row[0])


def is_initialised(db: Database) -> bool:
    row = db.conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 't_emu_meta'"
    ).fetchone()
    return row is not None and db.conn.execute(
        "SELECT value FROM t_emu_meta WHERE key = 'schema_version'"
    ).fetchone() is not None


def initialise(db: Database, game_root: Path, seeds: tuple[str, ...] = SEEDS) -> None:
    """Create every table and load the seeds into an empty database."""
    module_root = game_root / "rpcfw" / "module"
    tables = collect_all_tables(game_root)
    ids = read_id_generators(game_root / "dataproxy" / "conf" / "id.xml")
    with db.transaction():
        for stmt in _META.split(";"):
            if stmt.strip():
                db.conn.execute(stmt)
        for statements in tables.values():
            for stmt in statements:
                db.conn.execute(stmt)
        db.conn.executemany("INSERT OR IGNORE INTO t_emu_id (name, next_id, step) VALUES (?, ?, ?)", ids)
        for seed in seeds:
            count = 0
            for stmt in split_statements((module_root / seed).read_text("utf-8", errors="replace")):
                if stmt.lower().startswith("insert"):
                    db.conn.execute(translate_insert(stmt))
                    count += 1
            log.info("seeded %s (%d statements)", seed, count)
        db.conn.execute(
            "INSERT OR REPLACE INTO t_emu_meta (key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),)
        )
    log.info("database initialised: %d tables, %d id generators", len(tables), len(ids))
