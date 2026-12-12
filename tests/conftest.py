"""Shared fixtures: a database with the real schema and the original btstore data."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from pirate_king_server.battle import rebuilt
from pirate_king_server.battle.data import BattleData
from pirate_king_server.content import army_names, legacy_stats, starter_heroes
from pirate_king_server.content.btstore import Btstore
from pirate_king_server.content.wordfilter import WordFilter
from pirate_king_server.modules import switch, task
from pirate_king_server.persistence import Database
from pirate_king_server.persistence.setup import initialise
from pirate_king_server.world import World

GAME_ROOT = Path(__file__).resolve().parents[1] / "work" / "rootfs" / "home" / "pirate"

_btstore: Btstore | None = None
_battle_data: BattleData | None = None


@pytest.fixture(scope="session")
def template_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("db") / "template.db"
    db = Database(path)
    initialise(db, GAME_ROOT, seeds=("user/doc/init_user.sql",))
    db.conn.executemany(
        "INSERT INTO t_random_name (name, status, gender) VALUES (?, 0, ?)",
        [(f"name{i}", i % 2) for i in range(1, 41)],
    )
    db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.close()
    return path


@pytest.fixture
def world(template_db: Path, tmp_path: Path) -> Iterator[World]:
    global _btstore, _battle_data
    path = tmp_path / "pirate.db"
    shutil.copy(template_db, path)
    cache = Path(__file__).resolve().parents[1] / "data" / "btstore-cache"
    data = GAME_ROOT / "rpcfw" / "data"
    # no legacy_stats: the 2022 creature stats
    monster_hp = legacy_stats.monster_hp_patch(data, cache)

    def creatures(table: object) -> None:
        if monster_hp is not None:  # the 2013 monster hp, as the server runs (config.legacy_monster_hp)
            monster_hp(table)
        starter_heroes.patch_creatures(table)

    client = Path(__file__).resolve().parents[1] / "client"
    patches = {"SWITCH": switch.patch_table, "TASKS": task.patch_table, "CREATURES": creatures,
               **army_names.patcher(client)}
    _btstore = _btstore or Btstore(data / "btstore", cache_dir=cache, patches=patches)
    words = WordFilter.load(GAME_ROOT / "rpcfw" / "data" / "trie_filter" / "dict_file")
    _battle_data = _battle_data or rebuilt.load_with_fruits(GAME_ROOT, _btstore["ITEMS"])
    w = World(db=Database(path), btstore=_btstore, word_filter=words, battle_data=_battle_data,
              client_root=Path(__file__).resolve().parents[1] / "client")
    yield w
    w.database.close()


