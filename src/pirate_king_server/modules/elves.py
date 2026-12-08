"""Elves (``rpcfw/module/elves``): helper sprites rented for gold, 10 days at a time.

Each rented elf adds its ``exp`` to the elves' experience for every game day it was rented (counted when the
character next looks, ``computeExp``); experience raises the elves' level (``ELVES_EXP``), which lets more kinds be
rented (``ELVES.level``) and sets the shown model (``setModelLevel``).
"""

from __future__ import annotations

import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import days_between, is_same_day
from ..world import World
from . import user

TABLE = "t_elves"
FIELDS = ["uid", "model_level", "exp", "exp_compute_time", "va_elves"]
DAY = 86400


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def load(world: World, uid: int, now: int | None = None) -> dict[str, Any]:
    """``ElvesObj::init``: the row (made on first use), with the experience of the days since last counted."""
    now = int(time.time()) if now is None else now
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        row = {"uid": uid, "model_level": 1, "exp": 0, "exp_compute_time": now, "va_elves": {}}
        world.database.insert(TABLE, row)
    row["va_elves"] = {int(k): int(v) for k, v in (row["va_elves"] or {}).items()}
    if not is_same_day(int(row["exp_compute_time"]), now=now):
        elves = world.table("ELVES")
        for elf, end in list(row["va_elves"].items()):
            if int(row["exp_compute_time"]) >= end:
                continue
            row["exp"] = int(row["exp"]) + days_between(int(row["exp_compute_time"]), now=now) * int(
                elves[elf]["exp"])
            if end <= now:
                del row["va_elves"][elf]
        row["exp_compute_time"] = now
    return row


def save(world: World, row: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: row[k] for k in FIELDS if k != "uid"}, [("uid", "=", row["uid"])])


def level(world: World, row: dict[str, Any]) -> int:
    current = 1
    for lv, exp in sorted(world.table("ELVES_EXP").items()):
        if int(row["exp"]) < int(exp):
            break
        current = int(lv)
    return current


def _rent(world: World, row: dict[str, Any], elf: int, price_field: str, now: int) -> int:
    """``icsTime_``: ten more days of an elf; returns its price."""
    config = world.table("ELVES").get(elf)
    if config is None or level(world, row) < int(config["level"]):
        raise RpcError("fake", f"elf {elf} cannot be rented")
    start = max(row["va_elves"].get(elf, now), now)
    row["va_elves"][elf] = start + int(config["day"]) * DAY
    return int(config[price_field])


@rpc("elves.get")
def get(session: Session) -> dict[str, Any]:
    world = session.world
    row = load(world, _uid(session))
    save(world, row)
    return row


@rpc("elves.icsTime")
def ics_time(session: Session, elf_id: Any) -> str:
    world, uid, now = session.world, _uid(session), int(time.time())
    row = load(world, uid, now)
    gold = _rent(world, row, int(elf_id), "price", now)
    if not user.add_resource(world, uid, "gold_num", -gold):
        raise RpcError("fake", "not enough gold")
    save(world, row)
    return "ok"


@rpc("elves.icsAll")
def ics_all(session: Session, elf_ids: Any) -> str:
    """Rent every kind at once, at the ``discount`` price."""
    world, uid, now = session.world, _uid(session), int(time.time())
    ids = [int(i) for i in (elf_ids.values() if isinstance(elf_ids, dict) else elf_ids or [])]
    if len(ids) != len(world.table("ELVES")):
        raise RpcError("fake", "every elf must be rented")
    row = load(world, uid, now)
    gold = sum(_rent(world, row, elf, "discount", now) for elf in ids)
    if not user.add_resource(world, uid, "gold_num", -gold):
        raise RpcError("fake", "not enough gold")
    save(world, row)
    return "ok"


@rpc("elves.setModelLevel")
def set_model_level(session: Session, model_level: Any) -> str:
    world = session.world
    row = load(world, _uid(session))
    if int(model_level) > level(world, row):
        raise RpcError("fake", "model level above the elves' level")
    row["model_level"] = int(model_level)
    save(world, row)
    return "ok"
