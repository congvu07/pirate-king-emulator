"""Daily tasks (``rpcfw/module/daytask``): ten tasks a day, picked from five offered.

Five tasks are offered (``DAYTASK_LIB`` of the daily-task level, by weight); one may be taken at a time. A task asks
for a count of one kind of action (sailing, strengthening, arena fights, exploring, campaign wins, harbour attacks,
resource points, spending gold, cooking, training, refining); finishing it (or paying ``VIP.day_task_gold``) gives
experience and points, and offers five new tasks. Doing one of each of the day's target kinds gives bonus points
(10, 20, 30) and a longer target list. Points open the day's rewards (``DAYTASK_INT_REWARD``); the daily-task level
may be raised with the character's level. The offer may be renewed once a day for free, then for 5 gold.

A task belongs to the offer it was taken from (``refresh_time``): completing a task or renewing the offer starts a
new one, as in rpcfw.

Counted here: sailing, exploring, campaign wins, strengthening and refining equipment, spending gold. The other
kinds come with their modules (arena, harbour attacks, resource points, kitchen, training).
"""

from __future__ import annotations

import random
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import active, bag, item, task, user

INFO_TABLE, TASK_TABLE = "t_daytask_info", "t_daytask_task"
TASK_FIELDS = ["id", "taskId", "refresh_time", "pos", "status", "count"]
#: ``DaytaskStatus``
DELETE, CAN_SUBMIT, CAN_ACCEPT, ACCEPT, COMPLETE = 0, 1, 2, 3, 4
#: ``DaytaskType``
(SAIL, REINFORCE, ARENA_CHALLENGE, TREASURE, BEAT_SUCCESS, PORT_ATTACK, OCCUPY_RESOURCE, COST_GOLD, KITCHEN_PRODUCE,
 RAPID_HERO, REFRESH_EQUIP) = range(11)
#: ``DaytaskConf``
TARGET_REWARD_INTEGRAL = {1: 10, 2: 20, 3: 30}
MAX_TARGET_NUM = 3
REFRESH_TASK_NUM = 5
MAX_COMPLETE_NUM = 10
REFRESH_COST_GOLD = 5
FREE_REFRESH_NUM = 1
#: ``TaskOperateType::DAYTASK_COMPLETE``
OPERATE_DAYTASK_COMPLETE = 20
PUSH_UPDATE = "daytask.updatetask"


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def refresh_tasks(world: World, level: int, num: int = REFRESH_TASK_NUM) -> list[int]:
    """``refreshTask``: ``num`` tasks drawn by weight (repeats allowed)."""
    lib = world.table("DAYTASK_LIB")[level]
    weights = sorted((int(w), int(t)) for w, t in lib["weigth"].items())
    result = []
    for _ in range(num):
        roll = random.randint(1, int(lib["max_weigth"]))
        result.append(next((t for w, t in weights if roll <= w), weights[-1][1]))
    return result


def _targets(world: World, level: int, num: int) -> list[dict[str, int]]:
    return [{"type": int(world.table("DAYTASK")[t]["type"]), "complete": 0} for t in refresh_tasks(world, level, num)]


def _rewards(world: World, level: int) -> list[int]:
    return [0] * len(world.table("DAYTASK_INT_REWARD")[level]["int_reward"])


def _save(world: World, info: dict[str, Any]) -> None:
    world.database.update(INFO_TABLE, {k: info[k] for k in ("level", "integral", "complete_num", "refresh_time",
                                                            "va_daytask")}, [("uid", "=", info["uid"])])


def _list(value: Any) -> list[Any]:
    return list(value.values()) if isinstance(value, dict) else list(value or [])


def load(world: World, uid: int) -> dict[str, Any]:
    """``DaytaskLogic::getInfo``: the record (made on first use), renewed at the start of each game day."""
    db = world.database
    fields = ["uid", "level", "integral", "complete_num", "refresh_time", "va_daytask"]
    info = db.select_one(INFO_TABLE, fields, [("uid", "=", uid)])
    now = int(time.time())
    if info is None:
        info = {"uid": uid, "level": 1, "integral": 0, "complete_num": 0, "refresh_time": now,
                "va_daytask": {"target_type": _targets(world, 1, 1), "canAccept": refresh_tasks(world, 1),
                               "integral_reward": _rewards(world, 1), "free_refresh_num": 0}}
        db.insert(INFO_TABLE, info)
    va = dict(info["va_daytask"] or {})
    va["target_type"] = [{k: int(v) for k, v in t.items()} for t in _list(va.get("target_type"))]
    va["canAccept"] = [int(t) for t in _list(va.get("canAccept"))]
    va["integral_reward"] = [int(r) for r in _list(va.get("integral_reward"))]
    va.setdefault("free_refresh_num", 0)
    info["va_daytask"] = va
    for key in ("level", "integral", "complete_num", "refresh_time"):
        info[key] = int(info[key])
    if not is_same_day(info["refresh_time"], now=now):
        level = info["level"]
        info.update(refresh_time=now, integral=0, complete_num=0)
        va.update(target_type=_targets(world, level, 1), canAccept=refresh_tasks(world, level),
                  integral_reward=_rewards(world, level), free_refresh_num=0)
        _save(world, info)
    return info


def accepted(world: World, uid: int, refresh_time: int) -> dict[int, dict[str, Any]]:
    """``getArrUncomplete``: the tasks taken from the current offer and not finished, by task id."""
    rows = world.database.select(TASK_TABLE, TASK_FIELDS, [("uid", "=", uid), ("refresh_time", "=", refresh_time),
                                                           ("status", "in", [ACCEPT, CAN_SUBMIT])])
    result = {}
    for row in rows:
        row = {k: int(v) for k, v in row.items()}
        if _done(world, row):
            row["status"] = CAN_SUBMIT
        result[row["taskId"]] = row
    return result


def _done(world: World, row: dict[str, Any]) -> bool:
    return int(row["count"]) >= int(world.table("DAYTASK")[int(row["taskId"])]["count"])


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in row.items() if k not in ("id", "refresh_time")}


def _offer(task_ids: list[int], counts: dict[int, dict[str, Any]] | None = None) -> list[dict[str, int]]:
    result = []
    for pos, task_id in enumerate(task_ids):
        taken = (counts or {}).get(task_id)
        count = taken["count"] if taken and taken["pos"] == pos else 0
        result.append({"taskId": task_id, "count": count, "pos": pos})
    return result


def _abandon_all(world: World, uid: int, refresh_time: int) -> None:
    ids = [t["id"] for t in accepted(world, uid, refresh_time).values()]
    if ids:
        world.database.update(TASK_TABLE, {"status": DELETE}, [("id", "in", ids)])


def notify(world: World, uid: int, kind: int, num: int = 1) -> None:
    """``EnDaytask::checkDaytask``: count ``num`` actions of ``kind`` for the task taken, pushing the change."""
    info = world.database.select_one(INFO_TABLE, ["refresh_time"], [("uid", "=", uid)])
    if info is None:
        return
    changed = []
    for row in accepted(world, uid, int(info["refresh_time"])).values():
        if not is_same_day(row["refresh_time"]) or int(world.table("DAYTASK")[row["taskId"]]["type"]) != kind:
            continue
        row["count"] += num
        if _done(world, row):
            row["status"] = CAN_SUBMIT
        world.database.update(TASK_TABLE, {"count": row["count"], "status": row["status"]}, [("id", "=", row["id"])])
        changed.append(_public(row))
    session = world.session_of(uid)
    if changed and session is not None:
        session.values.setdefault("push.pending", []).append((PUSH_UPDATE, changed))


# -- RPC methods ----------------------------------------------------------------------------------------------------
@rpc("daytask.getInfo")
def get_info(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    va = info["va_daytask"]
    taken = accepted(world, uid, info["refresh_time"])
    return {"level": info["level"], "integral": info["integral"], "complete_num": info["complete_num"],
            "target_type": va["target_type"], "canAccept": _offer(va["canAccept"], taken),
            "integral_reward": va["integral_reward"],
            "left_free_refresh_num": FREE_REFRESH_NUM - int(va["free_refresh_num"]),
            "accept": [_public(t) for t in taken.values()]}


@rpc("daytask.accept")
def accept(session: Session, task_id: Any, pos: Any) -> dict[str, Any]:
    """Take an offered task (giving up the one taken)."""
    world, uid = session.world, _uid(session)
    task_id, pos = int(task_id), int(pos)
    info = load(world, uid)
    if info["complete_num"] >= MAX_COMPLETE_NUM:
        raise RpcError("fake", "ten daily tasks done today")
    if task_id not in info["va_daytask"]["canAccept"]:
        return {"ret": "not_exist", "res": []}
    _abandon_all(world, uid, info["refresh_time"])
    db = world.database
    where = [("uid", "=", uid), ("taskId", "=", task_id), ("refresh_time", "=", info["refresh_time"]),
             ("pos", "=", pos)]
    if db.select_one(TASK_TABLE, ["id"], where) is None:
        db.insert(TASK_TABLE, {"uid": uid, "taskId": task_id, "pos": pos, "refresh_time": info["refresh_time"],
                               "complete_time": 0, "status": ACCEPT, "count": 0})
    else:
        db.update(TASK_TABLE, {"complete_time": 0, "status": ACCEPT}, where)
    row = {k: int(v) for k, v in (db.select_one(TASK_TABLE, TASK_FIELDS, where) or {}).items()}
    if _done(world, row):
        row["status"] = CAN_SUBMIT
    return {"ret": "ok", "res": _public(row)}


def _complete(session: Session, task_id: Any, by_gold: bool) -> dict[str, Any]:
    world, uid, task_id = session.world, _uid(session), int(task_id)
    info = load(world, uid)
    taken = accepted(world, uid, info["refresh_time"])
    if task_id not in taken:
        return {"ret": "no_exist", "res": {"taskId": task_id, "target_type": []}}
    if by_gold:
        vip = int(user.get_fields(world, uid, ["vip"])["vip"])
        gold = int(world.table("VIP")[vip].get("day_task_gold") or 0)
        if gold == 0 or not user.add_resource(world, uid, "gold_num", -gold):
            raise RpcError("fake", "cannot finish with gold")
    elif not _done(world, taken[task_id]):
        raise RpcError("fake", "task not done")
    config = world.table("DAYTASK")[task_id]
    va = info["va_daytask"]
    info["complete_num"] += 1
    old_integral = info["integral"]
    user.add_resource(world, uid, "experience_num", int(config["experience"]))
    info["integral"] += int(config["integral"])
    info["refresh_time"] = int(time.time())
    va["canAccept"] = refresh_tasks(world, info["level"])
    result: dict[str, Any] = {"taskId": task_id, "target_type": [], "canAccept": _offer(va["canAccept"])}
    targets = va["target_type"]
    target = next((t for t in targets if t["type"] == int(config["type"]) and t["complete"] != 1), None)
    if target is not None:
        target["complete"] = 1
        if all(t["complete"] for t in targets):
            info["integral"] += TARGET_REWARD_INTEGRAL[len(targets)]
            targets = _targets(world, info["level"], min(len(targets) + 1, MAX_TARGET_NUM))
            result["target_type"] = targets
        va["target_type"] = targets
    world.database.update(TASK_TABLE, {"status": COMPLETE}, [("id", "=", taken[task_id]["id"])])
    _save(world, info)
    task.notify_operate(world, uid, OPERATE_DAYTASK_COMPLETE)
    active.add_times(world, uid, active.DAY_TASK)
    from . import festival

    festival.add_ex_point(world, uid, festival.EX_DAY_TASK)
    from . import achievements

    if int(config.get("quality") or 0) > 1:
        achievements.notify(world, uid, achievements.DAY_TASK_COUNT_HIGH, 1)
    achievements.notify(world, uid, achievements.DAY_TASK_COUNT_ALL, 1)
    if info["integral"] != old_integral:
        achievements.notify(world, uid, achievements.DAY_TASK_POINTS, info["integral"])
    return {"ret": "ok", "res": result}


@rpc("daytask.complete")
def complete(session: Session, task_id: Any, gold_complete: Any = False) -> dict[str, Any]:
    return _complete(session, task_id, bool(gold_complete))


@rpc("daytask.goldComplete")
def gold_complete(session: Session, task_id: Any) -> dict[str, Any]:
    return _complete(session, task_id, True)


def _renew(session: Session, free: bool) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    va = info["va_daytask"]
    if free:
        if int(va["free_refresh_num"]) >= FREE_REFRESH_NUM:
            raise RpcError("fake", "no free renewal left")
        va["free_refresh_num"] = int(va["free_refresh_num"]) + 1
    elif not user.add_resource(world, uid, "gold_num", -REFRESH_COST_GOLD):
        raise RpcError("fake", "not enough gold")
    info["refresh_time"] = int(time.time())
    va["canAccept"] = refresh_tasks(world, info["level"])
    _save(world, info)
    return {"ret": "ok", "res": {"canAccept": _offer(va["canAccept"])}}


@rpc("daytask.goldRefreshTask")
def gold_refresh_task(session: Session) -> dict[str, Any]:
    return _renew(session, free=False)


@rpc("daytask.freeRefreshTask")
def free_refresh_task(session: Session) -> dict[str, Any]:
    return _renew(session, free=True)


@rpc("daytask.itemRefreshTask")
def item_refresh_task(session: Session) -> dict[str, Any]:
    """rpcfw's answer: nothing happens."""
    return {"ret": "ok", "res": []}


@rpc("daytask.abandon")
def abandon(session: Session, task_id: Any = 0) -> str:
    world, uid, task_id = session.world, _uid(session), int(task_id)
    info = load(world, uid)
    taken = accepted(world, uid, info["refresh_time"])
    if not taken:
        return "not_exist"
    if task_id:
        if task_id not in taken:
            return "not_exist"
        world.database.update(TASK_TABLE, {"status": DELETE}, [("id", "=", taken[task_id]["id"])])
    else:
        _abandon_all(world, uid, info["refresh_time"])
    return "ok"


@rpc("daytask.getIntegralReward")
def get_integral_reward(session: Session) -> dict[str, Any]:
    """Take every reward the day's points have reached, in order."""
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    va = info["va_daytask"]
    config = world.table("DAYTASK_INT_REWARD")[info["level"]]["int_reward"]
    belly = gold = 0
    items: list[int] = []
    reward: dict[str, Any] = {}
    for pos in range(10):
        if pos >= len(va["integral_reward"]):
            raise RpcError("fake", f"no reward {pos}")
        if va["integral_reward"][pos] == 1:
            continue
        if int(config[pos]["integral"]) > info["integral"]:
            break
        reward = dict(config[pos]["reward"])  # rpcfw answered the last reward taken
        for kind, value in reward.items():
            if kind == "belly":
                belly += int(value)
            elif kind == "gold":
                gold += int(value)
            elif kind == "item":
                items.extend(item.add(world, int(value), 1))
            else:
                raise RpcError("sys", f"unknown reward {kind}")
        va["integral_reward"][pos] = 1
    user.add_resource(world, uid, "belly_num", belly)
    user.add_resource(world, uid, "gold_num", gold)
    reward.update(belly=belly, gold=gold, grid=[])
    if items:
        the_bag = bag.Bag(world, uid)
        if not the_bag.add_items(items, True):
            raise RpcError("fake", "bag full")
        reward["grid"] = the_bag.update()
        from . import chat_template

        chat_template.items_gained(world, uid, items, chat_template.MSG_DAYTASK_ITEM)
    _save(world, info)
    return {"ret": "ok", "reward": reward, "integral_reward": va["integral_reward"]}


@rpc("daytask.upgrade")
def upgrade(session: Session) -> dict[str, Any]:
    """Raise the daily-task level (better tasks and rewards) once the character's level allows."""
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    level = info["level"] + 1
    if level not in world.table("DAYTASK_INT_REWARD") or level not in world.table("DAYTASK_LIB"):
        raise RpcError("fake", "no higher level")
    if int(world.table("DAYTASK_INT_REWARD")[level]["level"]) > user.master_level(world, uid):
        raise RpcError("fake", "character level too low")
    info.update(level=level, integral=0, refresh_time=int(time.time()))
    info["va_daytask"].update(target_type=_targets(world, level, 1), canAccept=refresh_tasks(world, level),
                              integral_reward=_rewards(world, level))
    _save(world, info)
    result: dict[str, Any] = get_info(session)
    return result
