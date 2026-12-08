"""Deposit plan (``rpcfw/module/depositplan``): pay gold now for a plan (``FOUNDATION``) that returns more over the
following 20 days (``return``: day → gold, per plan bought).

🧪 Changed from rpcfw: a plan's days count from its purchase (rpcfw counted from the event's close, 2017-10-25
10:00, so every return was due at once); each return is paid once (rpcfw paid all due returns again on every claim);
a purchase without enough gold, or below the plan's VIP level, is refused (rpcfw ignored both).
"""

from __future__ import annotations

import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import days_between
from ..world import World
from . import user

TABLE = "t_deposit_plan"


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def plans(world: World, uid: int) -> list[dict[str, int]]:
    row = world.database.select_one(TABLE, ["va_info"], [("uid", "=", uid)])
    if row is None:
        world.database.insert(TABLE, {"uid": uid, "va_info": []})
        return []
    info = row["va_info"] or []
    return [{k: int(v) for k, v in p.items()} for p in (info.values() if isinstance(info, dict) else info)]


def _save(world: World, uid: int, info: list[dict[str, int]]) -> None:
    world.database.update(TABLE, {"va_info": info}, [("uid", "=", uid)])


@rpc("depositPlan.getDepositPlanInfo")
def get_deposit_plan_info(session: Session) -> list[dict[str, int]]:
    return plans(session.world, _uid(session))


@rpc("depositPlan.buyDepositPlan")
def buy_deposit_plan(session: Session, plan_id: Any, num: Any) -> None:
    world, uid = session.world, _uid(session)
    plan, count = int(plan_id), int(num)
    config = world.table("FOUNDATION").get(plan)
    if config is None or count <= 0:
        raise RpcError("fake", f"no deposit plan {plan}")
    if int(user.get_fields(world, uid, ["vip"])["vip"]) < int(config.get("vip") or 0):
        raise RpcError("fake", "VIP level too low")
    info = plans(world, uid)
    if not user.add_resource(world, uid, "gold_num", -int(config["gold"]) * count):
        raise RpcError("fake", "not enough gold")
    info.append({"id": plan, "num": count, "reward": 0, "time": int(time.time())})
    _save(world, uid, info)


@rpc("depositPlan.receivePrize")
def receive_prize(session: Session, pos: Any) -> None:
    """Collect the returns now due on the plan at ``pos``; ``reward`` counts the returns paid."""
    world, uid = session.world, _uid(session)
    info = plans(world, uid)
    index = int(pos)
    if not 0 <= index < len(info):
        raise RpcError("fake", f"no deposit plan at {index}")
    plan = info[index]
    days = days_between(plan["time"])
    returns = sorted((int(d), int(g)) for d, g in world.table("FOUNDATION")[plan["id"]]["return"].items())
    due = [gold for day, gold in returns if days >= day]
    gold = sum(due[plan["reward"]:])
    plan["reward"] = len(due)
    user.add_resource(world, uid, "gold_num", gold * plan["num"])
    _save(world, uid, info)
