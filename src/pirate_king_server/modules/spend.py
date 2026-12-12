"""Gold-spending rewards (``rpcfw/module/spend``): while a ``SPEND_ACCUM`` event runs, the gold spent since it began
(``va_user.spend_gold``, counted by ``user.add_resource``) unlocks its rewards, each once (``va_user.spend_reward``, a
string of ``0`` / ``1`` by reward id). The data's events ended on 2024-09-25; 🧪 they now end in 2030
(``content/event_dates.py``).

🧪 The ``needOpentime`` check (the server opened before that date) is taken as passed: there is no opening date."""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import bag, item, jewelry, smelting, treasure, user


def _time(text: str) -> float:
    return datetime.strptime(str(text), "%Y-%m-%d %H:%M:%S").timestamp()


def running(world: World, now: float | None = None) -> dict[int, Any]:
    """``getConfig``: the events running now."""
    now = time.time() if now is None else now
    return {int(i): c for i, c in world.table("SPEND_ACCUM").items()
            if _time(c["begin_time"]) <= now <= _time(c["end_time"])}


def _start_day(config: Any) -> str:
    return datetime.fromtimestamp(_time(config["begin_time"])).strftime("%Y%m%d")


def _taken(world: World, uid: int) -> str:
    va = user.get_fields(world, uid, ["va_user"])["va_user"]
    return str((va.get("spend_reward") if isinstance(va, dict) else "") or "")


def _rewarded(world: World, uid: int, events: dict[int, Any]) -> list[int]:
    taken = _taken(world, uid)
    return [i for i in events if i < len(taken) and taken[i] == "1"]


@rpc("spend.getInfo")
def get_info(session: Session) -> dict[str, Any]:
    world, uid = session.world, session.uid
    assert uid is not None
    events = running(world)
    if not events:
        return {"ret": "over", "res": []}
    first = next(iter(events.values()))
    return {"ret": "ok", "res": {"gold_accum": user.spent_gold_since(world, uid, _start_day(first)),
                                 "reward": _rewarded(world, uid, events)}}


@rpc("spend.getReward")
def get_reward(session: Session, reward_id: Any) -> dict[str, Any]:
    world, uid, reward_id = session.world, session.uid, int(reward_id)
    assert uid is not None
    events = running(world)
    if not events:
        return {"ret": "over", "res": []}
    if reward_id not in events or reward_id in _rewarded(world, uid, events):
        raise RpcError("fake", f"reward {reward_id} is not available")
    config = events[reward_id]
    if user.spent_gold_since(world, uid, _start_day(config)) < int(config["cost"]):
        raise RpcError("fake", "not enough gold spent")
    va = user.get_fields(world, uid, ["va_user"])["va_user"]
    va = dict(va) if isinstance(va, dict) else {}
    taken = _taken(world, uid).ljust(reward_id + 1, "0")
    va["spend_reward"] = taken[:reward_id] + "1" + taken[reward_id + 1:]
    world.database.update(user.TABLE, {"va_user": va}, [("uid", "=", uid)])
    reward = config["reward"]
    user.add_resource(world, uid, "belly_num", int(reward["belly"]))
    user.add_execution(world, uid, int(reward["execution"]))
    user.add_resource(world, uid, "experience_num", int(reward["experiece"]))
    res: dict[str, Any] = {"belly": int(reward["belly"]), "execution": int(reward["execution"]),
                           "experiece": int(reward["experiece"]), "grid": []}
    items = {int(t): int(n) for t, n in dict(reward["item"] or {}).items()}
    the_bag = bag.Bag(world, uid)
    item_ids = item.add_many(world, items, uid) if items else []
    if items and not the_bag.add_items(item_ids):
        return {"ret": "full", "res": res}  # rpcfw kept the reward taken, and the belly given
    result: dict[str, Any] = {"ret": "ok", "res": res}
    treasure.add_score(world, uid, int(config["treasure"]["red_score"]), int(config["treasure"]["purple_score"]))
    result["treasure"] = dict(config["treasure"])
    smelting.add_integral(world, uid, int(config["arming_produce"]["red_score"]),
                          int(config["arming_produce"]["purple_score"]))
    result["arming_produce"] = dict(config["arming_produce"])
    if items:
        res["grid"] = the_bag.update()
        from . import chat_template

        chat_template.items_gained(world, uid, item_ids)  # sendCommonItem
    res["energy"], res["element"] = int(reward["energy"]), int(reward["element"])
    jewelry.add_stones(world, uid, energy=int(reward["energy"]), element=int(reward["element"]))
    return result
