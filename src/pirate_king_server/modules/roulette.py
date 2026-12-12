"""Experience plate (``rpcfw/module/roulette``, ``t_roulette``).

A wheel of 8 areas paying the main character ``(level + 130) × 2 × (50 … 120)`` experience, times 1-4 for 0 / 900 /
1,800 / 2,400 gold. 10 free spins, then 100 spins at 500 gold each; rpcfw never gives them back. 🧪 Changed from rpcfw,
which took gold it did not check: a spin or a reward without enough gold is refused, as are a batch beyond the spins
left, a reward without a spin, and unknown multipliers. rpcfw's batch with fewer spins than the free ones left charged
a negative price and dropped the rest; here free spins are used first and the rest are kept."""

from __future__ import annotations

import random
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import hero, user

TABLE = "t_roulette"
FIELDS = ["freecount", "count", "areaid"]
FREE_COUNT, COUNT, SPIN_GOLD = 10, 100, 500
EXP_ADD, EXP_BASE = 130, 2
ADD_TIME = [50, 60, 70, 80, 90, 100, 110, 120]
TIMES_GOLD = {10000: 0, 20000: 900, 30000: 1800, 40000: 2400}


def _roll() -> int:
    return random.randint(1, 8)


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def load(world: World, uid: int) -> dict[str, Any]:
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        row = {"freecount": FREE_COUNT, "count": COUNT, "areaid": 0}
        world.database.insert(TABLE, {"uid": uid, **row})
    return {k: int(row[k]) for k in FIELDS}


def _save(world: World, uid: int, info: dict[str, Any]) -> None:
    world.database.update(TABLE, info, [("uid", "=", uid)])


def _pay(world: World, uid: int, gold: int) -> None:
    if gold and not user.add_resource(world, uid, "gold_num", -gold):
        raise RpcError("fake", "not enough gold")


def _multiplier(kind: Any) -> int:
    value = int(kind)
    if value not in TIMES_GOLD:
        raise RpcError("fake", f"unknown multiplier {value}")
    return value


def _give_exp(world: World, uid: int, exp: int) -> dict[str, int]:
    master = hero.master_row(world, uid)
    hero.add_exp(world, master, exp, int(master["level"]))
    master = hero.master_row(world, uid)
    return {"cur_exp": int(master["exp"]), "curuserlevel": int(master["level"])}


@rpc("roulette.getInitInfo")
def get_init_info(session: Session) -> dict[str, Any]:
    return load(session.world, _uid(session))


@rpc("roulette.start")
def start(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    cost = 0
    if info["freecount"]:
        info["freecount"] -= 1
    elif info["count"] > 0:
        cost = SPIN_GOLD
        _pay(world, uid, cost)
        info["count"] -= 1
    else:
        raise RpcError("fake", "no spins left")
    info["areaid"] = _roll()
    _save(world, uid, info)
    return {**info, "costgold": cost}


@rpc("roulette.recieveExp")
def recieve_exp(session: Session, kind: Any) -> dict[str, Any]:
    world, uid, kind = session.world, _uid(session), _multiplier(kind)
    info = load(world, uid)
    if not info["areaid"]:
        raise RpcError("fake", "no spin to collect")
    _pay(world, uid, TIMES_GOLD[kind])
    level = user.master_level(world, uid)
    exp = (level + EXP_ADD) * EXP_BASE * ADD_TIME[info["areaid"] - 1] * kind // 10000
    info["areaid"] = 0
    _save(world, uid, info)
    return {**info, "exp": exp, "costgold": TIMES_GOLD[kind], **_give_exp(world, uid, exp)}


@rpc("roulette.batch")
def batch(session: Session, kind: Any, num: Any) -> dict[str, Any]:
    """Several spins collected at once with the same multiplier."""
    world, uid, kind, num = session.world, _uid(session), _multiplier(kind), int(num)
    info = load(world, uid)
    if num <= 0:
        raise RpcError("fake", "bad number of spins")
    if info["freecount"] == 0 and info["count"] == 0:  # rpcfw: nothing happens
        return {**info, "prestige": 0, "costgold": 0}
    free = min(num, info["freecount"])
    paid = num - free
    if paid > info["count"]:
        raise RpcError("fake", "not enough spins left")
    cost = SPIN_GOLD * paid + TIMES_GOLD[kind] * num
    _pay(world, uid, cost)
    info["freecount"] -= free
    info["count"] -= paid
    level = user.master_level(world, uid)
    exp = sum((level + EXP_ADD) * EXP_BASE * ADD_TIME[_roll() - 1] for _ in range(num)) * (kind // 10000)
    _save(world, uid, info)
    return {**info, "exp": exp, "costgold": cost, **_give_exp(world, uid, exp)}
