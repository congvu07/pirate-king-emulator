"""Pirate King Emulator: a local game server for the 热血海贼王 (Vua Hải Tặc) Flash client."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import logging.handlers
from pathlib import Path

from . import modules  # noqa: F401  (registers the RPC methods)
from .battle.data import BattleData
from .config import Settings
from .content import legacy_stats
from .content.btstore import Btstore
from .content.wordfilter import WordFilter
from .modules import switch, task
from .net.http import HttpServer, LauncherConfig, start_http
from .net.server import start_servers
from .persistence import Database
from .persistence.setup import SCHEMA_VERSION, initialise, is_initialised, schema_version
from .world import World

log = logging.getLogger("pirate_king_server")


def open_database(settings: Settings, *, reset: bool = False) -> Database:
    path = settings.database
    path.parent.mkdir(parents=True, exist_ok=True)
    if reset:
        for f in path.parent.glob(path.name + "*"):
            f.unlink()
    db = Database(path)
    if not is_initialised(db):
        log.info("creating database %s from %s", path, settings.rpcfw)
        initialise(db, settings.game_root)
    elif (version := schema_version(db)) != SCHEMA_VERSION:
        db.close()
        raise SystemExit(
            f"{path} was made by an older version of the emulator (schema {version}, "
            f"now {SCHEMA_VERSION}): run `pirate-king-server db reset`"
        )
    return db


def build_world(settings: Settings) -> World:
    if not settings.rpcfw.is_dir():
        raise SystemExit(f"original server files not found at {settings.game_root} (set PK_GAME_ROOT)")
    data = settings.rpcfw / "data"
    cache = settings.database.parent / "btstore-cache"
    return World(
        db=open_database(settings),
        btstore=Btstore(data / "btstore", cache_dir=cache,
                        patches={**(legacy_stats.patcher(data, cache) if settings.legacy_stats else {}),
                                 "TASKS": task.patch_table, "SWITCH": switch.patch_table}),
        word_filter=WordFilter.load(data / "trie_filter" / "dict_file"),
        battle_data=BattleData.load(settings.game_root / "battle" / "data"),
    )


async def _run(settings: Settings) -> None:
    world = build_world(settings)
    servers = await start_servers(settings.host, settings.port, settings.policy_port or None, world)
    if settings.http_port:
        game_host = "127.0.0.1" if settings.host in ("", "0.0.0.0", "::") else settings.host
        from .net.portal import Accounts, Portal

        launcher = LauncherConfig(game_port=settings.port, game_host=game_host)
        web = HttpServer(settings.client_root, launcher)
        web.portal = Portal(Accounts(world.database), web.play_page)
        servers.append(await start_http(settings.host, settings.http_port, web))
        log.info("website at http://<this machine's address>:%d/ (log in, Start game, pick the server)",
                 settings.http_port)
    try:
        await asyncio.gather(*(s.serve_forever() for s in servers))
    finally:
        for s in servers:
            s.close()
        if world.db is not None:
            world.db.close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="pirate-king-server")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run", help="start the game server (creates the database on first start)")
    db_cmd = sub.add_parser("db", help="database maintenance")
    db_cmd.add_argument("action", choices=["init", "reset"], help="init: create if missing; reset: delete and recreate")
    args = parser.parse_args(argv)

    settings = Settings.from_env()
    log_format = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
    logging.basicConfig(level=settings.log_level, format=log_format)
    if args.command == "run":
        # A copy in logs/server.log (rotated at 5 MB), so problems can be read after the fact.
        Path("logs").mkdir(exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler("logs/server.log", maxBytes=5_000_000, backupCount=3,
                                                            encoding="utf-8")
        file_handler.setFormatter(logging.Formatter(log_format))
        logging.getLogger().addHandler(file_handler)
    if args.command == "run":
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(_run(settings))
    elif args.command == "db":
        open_database(settings, reset=args.action == "reset").close()
        log.info("database ready at %s", Path(settings.database).resolve())
