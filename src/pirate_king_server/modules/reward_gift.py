"""Online-time gift (``rpcfw/module/reward/RewardGiftLogic``; ``t_reward_gift``, ``REWARD_GIFT``).

While a ``REWARD_GIFT`` event runs, each step's gift is taken after ``time`` seconds online since the previous one
(``reward_id`` from ``REWARD_ONLINE_LIB``); after the last step the event is done for the character. Online time runs
from ``begin_time`` and is kept in ``accumulate_time`` at logoff. The data's only event ended in 2024; 🧪 its end is
moved to 2030 (``content/event_dates.py``).

🧪 rpcfw cached the rows in the session; here they are read from the database each time.
"""

from __future__ import annotations

import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World

TABLE = "t_reward_gift"
FIELDS = ["id", "step", "status", "begin_time", "end_time", "accumulate_time"]
#: ``RewardGiftStatus``
UNFINISH, FINISH = 1, 2


def running(world: World, now: float | None = None) -> list[int]:
    """``getValidGiftId``"""
    now = time.time() if now is None else now
    return [int(i) for i, g in world.table("REWARD_GIFT").items() if int(g["begin"]) < now < int(g["end"])]


def gifts(world: World, uid: int) -> dict[int, dict[str, Any]]:
    """``getArr``: the running events not finished yet, made on first use and timing from now."""
    now = int(time.time())
    result: dict[int, dict[str, Any]] = {}
    for gift_id in running(world, now):
        where = [("uid", "=", uid), ("id", "=", gift_id)]
        row = world.database.select_one(TABLE, FIELDS, where)
        if row is None:
            row = {"id": gift_id, "step": 1, "status": UNFINISH, "begin_time": now, "end_time": 0,
                   "accumulate_time": 0}
            world.database.insert(TABLE, {"uid": uid, **row})
        row = {k: int(v) for k, v in dict(row).items()}
        if row["status"] == FINISH:
            continue
        if row["begin_time"] and row["end_time"]:  # rpcfw's repair of a row left by a crash
            row["accumulate_time"] += row["end_time"] - row["begin_time"]
            row.update(begin_time=now, end_time=0)
            world.database.update(TABLE, {k: row[k] for k in FIELDS[1:]}, where)
        elif not row["begin_time"] and not row["end_time"]:  # back after a logoff
            row["begin_time"] = now
            world.database.update(TABLE, {"begin_time": now}, where)
        result[gift_id] = row
    return result


def login(world: World, uid: int) -> None:
    """``RewardGiftLogic::login``: start timing."""
    gifts(world, uid)


def logoff(world: World, uid: int) -> None:
    """``RewardGiftLogic::logoff``: keep the online time."""
    now = int(time.time())
    for gift_id, row in gifts(world, uid).items():
        world.database.update(TABLE, {"accumulate_time": row["accumulate_time"] + max(0, now - row["begin_time"]),
                                      "begin_time": 0, "end_time": 0},
                              [("uid", "=", uid), ("id", "=", gift_id)])


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


@rpc("reward.getGiftInfo")
def gift_info(session: Session) -> list[dict[str, Any]]:
    """``Reward::getGiftInfo``: ``[{id, step, begin_time, accumulate_time}]``"""
    return [{k: row[k] for k in ("id", "step", "begin_time", "accumulate_time")}
            for row in gifts(session.world, _uid(session)).values()]


@rpc("reward.getGift")
def get_gift(session: Session, gift_id: Any, step: Any) -> dict[str, Any]:
    """``RewardGiftLogic::getRewardGift``: ``ret`` ``ok``, ``id_err`` (no such running event) or ``step``."""
    from . import reward

    world, uid = session.world, _uid(session)
    gift_id, step = int(gift_id), int(step)
    row = gifts(world, uid).get(gift_id)
    if row is None:
        return {"ret": "id_err", "reward": []}
    if row["step"] != step:
        return {"ret": "step", "reward": []}
    now = int(time.time())
    steps = world.table("REWARD_GIFT")[gift_id]["gift"]
    config = steps.get(step)
    if config is None:
        raise RpcError("fake", f"gift {gift_id} has no step {step}")
    if row["accumulate_time"] + now - row["begin_time"] < int(config["time"]):
        raise RpcError("fake", f"gift {gift_id} step {step} needs {config['time']} s online")
    row.update(accumulate_time=0, end_time=0, begin_time=now)
    if step + 1 in steps:
        row["step"] = step + 1
    else:
        row["status"] = FINISH
    world.database.update(TABLE, {k: row[k] for k in FIELDS[1:]}, [("uid", "=", uid), ("id", "=", gift_id)])
    return {"ret": "ok", "reward": reward.reward_by_id(world, uid, int(config["reward_id"]))}
