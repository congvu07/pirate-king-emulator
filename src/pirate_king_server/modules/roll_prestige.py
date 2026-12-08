"""Prestige roll (``rpcfw/module/rollprestige``): roll a die for prestige, 10 free rolls then 100 at 500 gold.

A roll lands on one of 8 fields (150 to 400 prestige); collecting it may multiply it by 2, 3 or 4 for 900, 1800 or
2500 gold (``type`` 20000, 30000, 40000; 10000 is plain). ``batch`` rolls and collects several at once.

🧪 Changed from rpcfw: a roll or a multiplier without enough gold is refused (rpcfw ignored a failed payment), and
``batch`` refuses more rolls than are left; collecting needs a roll (``areaid`` 0 read prestige ``[-1]``).
"""

from __future__ import annotations

import random
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import user

TABLE = "t_roll_prestige"
FIELDS = ["freecount", "count", "areaid"]
ROLL_GOLD = 500
PRESTIGE = [150, 160, 180, 200, 230, 260, 300, 400]
TIMES_GOLD = {10000: 0, 20000: 900, 30000: 1800, 40000: 2500}


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def load(world: World, uid: int) -> dict[str, int]:
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        row = {"freecount": 10, "count": 100, "areaid": 0}
        world.database.insert(TABLE, {"uid": uid, **row})
    return {k: int(v) for k, v in row.items()}


def _save(world: World, uid: int, info: dict[str, int]) -> None:
    world.database.update(TABLE, info, [("uid", "=", uid)])


def _pay(world: World, uid: int, gold: int) -> None:
    if gold and not user.add_resource(world, uid, "gold_num", -gold):
        raise RpcError("fake", "not enough gold")


@rpc("rollprestige.getInitInfo")
def get_init_info(session: Session) -> dict[str, int]:
    return load(session.world, _uid(session))


@rpc("rollprestige.start")
def start(session: Session) -> dict[str, int]:
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    if info["freecount"] == 0:
        if info["count"] <= 0:
            raise RpcError("fake", "no rolls left")
        _pay(world, uid, ROLL_GOLD)
        info["count"] -= 1
        cost = ROLL_GOLD
    else:
        info["freecount"] -= 1
        cost = 0
    info["areaid"] = random.randint(1, 8)
    _save(world, uid, info)
    return {**info, "costgold": cost}


@rpc("rollprestige.batch")
def batch(session: Session, kind: Any, num: Any) -> dict[str, int]:
    world, uid = session.world, _uid(session)
    kind, num = int(kind), int(num)
    if kind not in TIMES_GOLD or num <= 0:
        raise RpcError("fake", "bad roll")
    info = load(world, uid)
    if info["freecount"] == 0 and info["count"] == 0:
        return {**info, "prestige": 0, "costgold": 0}
    paid = max(num - info["freecount"], 0)
    if paid > info["count"]:
        raise RpcError("fake", "not enough rolls left")
    prestige = sum(random.choice(PRESTIGE) for _ in range(num)) * (kind // 10000)
    gold = TIMES_GOLD[kind] * num + ROLL_GOLD * paid
    _pay(world, uid, gold)
    info["count"] -= paid
    info["freecount"] = max(info["freecount"] - num, 0)
    user.add_resource(world, uid, "prestige_num", prestige)
    _save(world, uid, info)
    return {**info, "prestige": prestige, "costgold": gold}


@rpc("rollprestige.recievePrestige")
def recieve_prestige(session: Session, kind: Any) -> dict[str, int]:
    world, uid = session.world, _uid(session)
    kind = int(kind)
    info = load(world, uid)
    if kind not in TIMES_GOLD or not 1 <= info["areaid"] <= len(PRESTIGE):
        raise RpcError("fake", "nothing rolled")
    prestige = PRESTIGE[info["areaid"] - 1] * kind // 10000
    _pay(world, uid, TIMES_GOLD[kind])
    user.add_resource(world, uid, "prestige_num", prestige)
    info["areaid"] = 0
    _save(world, uid, info)
    return {**info, "prestige": prestige, "costgold": TIMES_GOLD[kind]}
