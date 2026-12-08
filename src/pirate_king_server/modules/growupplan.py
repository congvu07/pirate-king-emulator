"""Growth plan (``rpcfw/module/growupplan``): bought once for 1000 gold, then pays the ``GROW_REWARD`` gold amounts.

The client offers reward n once enough days have passed since buying (its own table); rpcfw checked nothing at all.
🧪 Here the plan must be bought, cost its gold, and each reward is paid once; the days are left to the client.
"""

from __future__ import annotations

import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import user

TABLE = "t_grow_up_plan"
PRICE = 1000


def load(world: World, uid: int) -> dict[str, Any]:
    row = world.database.select_one(TABLE, ["activation_time", "va_grow_up"], [("uid", "=", uid)])
    if row is None:
        row = {"activation_time": 0, "va_grow_up": {}}
        world.database.insert(TABLE, {"uid": uid, **row})
    prized = row["va_grow_up"] or {}
    return {"activation_time": int(row["activation_time"]),
            "va_grow_up": {int(k): int(v) for k, v in (prized.items() if isinstance(prized, dict)
                                                         else enumerate(prized))}}


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


@rpc("growupplan.getInfo")
def get_info(session: Session) -> int | dict[str, Any]:
    """-1 until bought; else the purchase time (``days``) and the rewards taken."""
    row = load(session.world, _uid(session))
    if row["activation_time"] == 0:
        return -1
    return {"days": row["activation_time"], "prized": row["va_grow_up"]}


@rpc("growupplan.activation")
def activation(session: Session) -> int:
    world, uid = session.world, _uid(session)
    row = load(world, uid)
    if row["activation_time"]:
        raise RpcError("fake", "the growth plan is already bought")
    if not user.add_resource(world, uid, "gold_num", -PRICE):
        raise RpcError("fake", "not enough gold")
    now = int(time.time())
    world.database.update(TABLE, {"activation_time": now}, [("uid", "=", uid)])
    return now


@rpc("growupplan.fetchPrize")
def fetch_prize(session: Session, pos: Any) -> str:
    world, uid, pos = session.world, _uid(session), int(pos)
    row = load(world, uid)
    rewards = world.table("GROW_REWARD")
    if not row["activation_time"] or pos not in rewards or row["va_grow_up"].get(pos):
        raise RpcError("fake", f"growth plan reward {pos} is not available")
    row["va_grow_up"][pos] = 1
    world.database.update(TABLE, {"va_grow_up": row["va_grow_up"]}, [("uid", "=", uid)])
    user.add_resource(world, uid, "gold_num", int(rewards[pos]))
    return "ok"
