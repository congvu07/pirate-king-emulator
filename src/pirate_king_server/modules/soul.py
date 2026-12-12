"""Shadow souls (``rpcfw/module/soul``): gather souls in ten slots, grow them, harvest them into blue / purple /
green soul counts.

* ``create`` fills the ten slots: some purple (and, after ``levelUpSoul``, green) souls by ``SOUL_CREATE`` rates,
  the rest blue, each worth 1–8. It costs 100000 belly (``5 + (level - 70) / 5`` times a day, at most 12, unused
  ones carried over to the ``TOP_LIMIT``) or gold (``VIP.free_create_soul`` free, then 5, 10, 15… gold). New souls
  can only be gathered once every slot is harvested or burst.
* ``grow`` (``SOUL_GROW``) adds to every slot for belly or gold; past the maximum a slot bursts (-1) or stops.
* ``harvest`` adds the slots to the counts; ``convert`` turns blue into purple one for one; 100 green buy item
  129305; ``automatic`` repeats create / grow / harvest for every belly gathering left today.
"""

from __future__ import annotations

import random
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import active, bag, switch, task, user

TABLE = "t_soul"
FIELDS = ["uid", "blue", "purple", "green", "level", "belly_time", "belly_num", "belly_accum", "gold_time",
          "vip_gold_num", "gold_num", "va_soul"]
#: ``SoulConf``
CONVERT_RATE = 1
BELLY_CREATE_BASE, BELLY_CREATE_LEVEL, BELLY_CREATE_LEVEL_RATE, BELLY_CREATE_MAX_NUM = 5, 70, 5, 12
GOLD_CREATE_BASE = 5
#: ``SoulCreateType``; ``SoulDef::LENGTH``
CREATE_BELLY, CREATE_GOLD = 0, 1
LENGTH = 10
#: ``TopLimitDef::SOUL_MAX_TIME``; ``SwitchDef::SOUL``; ``TaskOperateType::SOUL_HARVEST``
LIMIT_SOUL = 8
SWITCH_SOUL = 42
OPERATE_SOUL_HARVEST = 45
GREEN_ITEM, GREEN_PER_ITEM = 129305, 100


def get(world: World, uid: int) -> dict[str, Any]:
    """The ``t_soul`` row, created by ``SoulObj::insertDefault`` on first use (counters as stored)."""
    db = world.database
    row = db.select_one(TABLE, None, [("uid", "=", uid)])
    if row is None:
        now = int(time.time())
        db.insert(TABLE, {
            "uid": uid, "blue": 0, "purple": 0, "green": 0, "level": 0, "belly_num": 0, "belly_time": now,
            "belly_accum": 0, "vip_gold_num": 0, "gold_num": 0, "gold_time": now, "va_soul": [],
        }, ignore=True)
        row = db.select_one(TABLE, None, [("uid", "=", uid)])
        assert row is not None
    return row


def belly_creates(world: World, uid: int) -> int:
    """``getCreateNumByBelly``"""
    level = user.master_level(world, uid)
    return min(BELLY_CREATE_BASE + (level - BELLY_CREATE_LEVEL) // BELLY_CREATE_LEVEL_RATE, BELLY_CREATE_MAX_NUM)


def load(world: World, uid: int) -> dict[str, Any]:
    """``SoulObj::init``: the record with the day's counters rolled over (unused belly gatherings carried)."""
    row = {k: get(world, uid)[k] for k in FIELDS}
    for key in FIELDS[1:-1]:
        row[key] = int(row[key])
    slots = row["va_soul"] or []
    row["va_soul"] = [{"type": str(s["type"]), "num": int(s["num"])}
                      for s in (slots.values() if isinstance(slots, dict) else slots)]
    now = int(time.time())
    if not is_same_day(row["gold_time"], now=now):
        row.update(gold_time=now, gold_num=0, vip_gold_num=0)
    if not is_same_day(row["belly_time"], now=now):
        days = (now - row["belly_time"]) // 86400
        if not is_same_day(row["belly_time"] + days * 86400, now=now):
            days += 1
        per_day = belly_creates(world, uid)
        row["belly_accum"] += (days - 1) * per_day + max(per_day - row["belly_num"], 0)
        row["belly_accum"] = min(row["belly_accum"], int(world.table("TOP_LIMIT")[LIMIT_SOUL]) - per_day)
        row.update(belly_time=now, belly_num=0)
    return row


def save(world: World, row: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: row[k] for k in FIELDS[1:]}, [("uid", "=", row["uid"])])


def _session_row(session: Session) -> dict[str, Any]:
    assert session.uid is not None
    if not switch.is_open(session.world, session.uid, SWITCH_SOUL):
        raise RpcError("fake", "shadow souls are not open")
    return load(session.world, session.uid)


def _pick_count(rates: Any) -> int:
    """The PHP draw of ``genCreatePurple`` / ``genCreateGreen``."""
    entries = sorted((int(k), int(v)) for k, v in rates.items())
    roll = random.randint(0, sum(v for _, v in entries))
    for num, rate in entries:
        if roll <= rate:
            return num
        roll -= rate
    return 0


def _create(world: World, uid: int, row: dict[str, Any], kind: int) -> None:
    config = world.table("SOUL_CREATE")
    if kind == CREATE_BELLY:
        if row["belly_accum"] == 0 and belly_creates(world, uid) <= row["belly_num"]:
            raise RpcError("fake", "no belly gathering left today")
        if not user.add_resource(world, uid, "belly_num", -int(config["belly"])):
            raise RpcError("fake", "not enough belly")
        if row["belly_accum"]:
            row["belly_accum"] -= 1
        else:
            row["belly_num"] += 1
        row["belly_time"] = int(time.time())
        active.add_times(world, uid, active.SOUL_GOLD)
    elif kind == CREATE_GOLD:
        vip = int(user.get_fields(world, uid, ["vip"])["vip"])
        if int(world.table("VIP")[vip].get("free_create_soul") or 0) > row["vip_gold_num"]:
            row["vip_gold_num"] += 1
        else:
            row["gold_num"] += 1
            row["gold_time"] = int(time.time())
            if not user.add_resource(world, uid, "gold_num", -row["gold_num"] * GOLD_CREATE_BASE):
                raise RpcError("fake", "not enough gold")
    else:
        raise RpcError("fake", f"no gathering type {kind}")
    if any(s["num"] != -1 for s in row["va_soul"]):
        raise RpcError("fake", "harvest the souls first")

    def worth() -> int:
        return random.randint(int(config["rate_min"]), int(config["rate_max"]))

    slots = []
    if row["level"] == 1:
        slots += [{"type": "green", "num": worth()} for _ in range(_pick_count(config["green_rate"]))]
    slots += [{"type": "purple", "num": worth()} for _ in range(_pick_count(config["purple_rate"]))]
    slots += [{"type": "blue", "num": worth()} for _ in range(LENGTH - len(slots))]
    random.shuffle(slots)
    row["va_soul"] = slots


def _grow(world: World, uid: int, row: dict[str, Any], grow_id: int) -> None:
    config = world.table("SOUL_GROW").get(grow_id)
    if config is None:
        raise RpcError("fake", f"no growth {grow_id}")
    for slot in row["va_soul"]:
        if slot["num"] == -1:
            continue
        low, high = (int(v) for v in config[slot["type"]].values())
        slot["num"] += random.randint(low, high)
        if slot["num"] > int(config["max"]):
            slot["num"] = -1 if int(config["over"]) else int(config["max"])
    if int(config["belly"]) > 0 and not user.add_resource(world, uid, "belly_num", -int(config["belly"])):
        raise RpcError("fake", "not enough belly")
    if int(config["gold"]) > 0 and not user.add_resource(world, uid, "gold_num", -int(config["gold"])):
        raise RpcError("fake", "not enough gold")


def _harvest(row: dict[str, Any]) -> None:
    for slot in row["va_soul"]:
        if slot["num"] != -1:
            row[slot["type"]] += slot["num"]
    row["va_soul"] = []


# -- RPC methods ----------------------------------------------------------------------------------------------------
@rpc("soul.get")
def get_soul(session: Session) -> dict[str, Any]:
    row = _session_row(session)
    save(session.world, row)
    result = {k: v for k, v in row.items() if k not in ("uid", "gold_time")}
    return {"res": result, "ret": "ok", "convert_rate": CONVERT_RATE,
            "belly_cfg": int(session.world.table("SOUL_CREATE")["belly"])}


@rpc("soul.create")
def create(session: Session, kind: Any = 0) -> dict[str, Any]:
    row = _session_row(session)
    _create(session.world, row["uid"], row, int(kind))
    save(session.world, row)
    return {"ret": "ok", "va_soul": row["va_soul"]}


@rpc("soul.grow")
def grow(session: Session, grow_id: Any) -> dict[str, Any]:
    row = _session_row(session)
    _grow(session.world, row["uid"], row, int(grow_id))
    save(session.world, row)
    return {"ret": "ok", "va_soul": row["va_soul"]}


@rpc("soul.harvest")
def harvest(session: Session) -> dict[str, Any]:
    row = _session_row(session)
    _harvest(row)
    save(session.world, row)
    task.notify_operate(session.world, row["uid"], OPERATE_SOUL_HARVEST)
    return {"blue": row["blue"], "purple": row["purple"], "green": row["green"], "ret": "ok"}


@rpc("soul.convert")
def convert(session: Session, purple: Any) -> str:
    purple = int(purple)
    if purple <= 0:
        raise RpcError("fake", "a positive number is needed")
    row = _session_row(session)
    if row["blue"] < purple * CONVERT_RATE:
        raise RpcError("fake", "not enough blue souls")
    row["blue"] -= purple * CONVERT_RATE
    row["purple"] += purple
    save(session.world, row)
    return "ok"


@rpc("soul.levelUpSoul")
def level_up_soul(session: Session) -> dict[str, bool]:
    """Green souls appear from now on (rpcfw: free and unconditional)."""
    row = _session_row(session)
    row["level"] = 1
    save(session.world, row)
    return {"issunccess": True}


@rpc("soul.exchangeItemByGreen")
def exchange_item_by_green(session: Session, num: Any) -> dict[str, Any]:
    num = int(num)
    row = _session_row(session)
    if num <= 0 or row["green"] < num * GREEN_PER_ITEM:
        raise RpcError("fake", "not enough green souls")
    the_bag = bag.Bag(session.world, row["uid"])
    if not the_bag.add_by_template(GREEN_ITEM, num):
        raise RpcError("fake", "bag full")
    row["green"] -= num * GREEN_PER_ITEM
    save(session.world, row)
    return {"baginfo": the_bag.update()}


@rpc("soul.automatic")
def automatic(session: Session, grow_id: Any, num: Any) -> dict[str, Any]:
    """Gather, grow ``num`` times and harvest, for every belly gathering left today."""
    world = session.world
    row = _session_row(session)
    uid = row["uid"]
    before = {k: row[k] for k in ("blue", "purple", "green")}
    money = user.get_fields(world, uid, ["belly_num", "gold_num"])
    count, rounds = 0, belly_creates(world, uid) - row["belly_num"] + row["belly_accum"]
    while count < rounds:
        _create(world, uid, row, CREATE_BELLY)
        for _ in range(int(num)):
            _grow(world, uid, row, int(grow_id))
        _harvest(row)
        count += 1
    save(world, row)
    after = user.get_fields(world, uid, ["belly_num", "gold_num"])
    return {"ret": "ok", "count": count, **{k: row[k] - v for k, v in before.items()},
            "costbelly": int(money["belly_num"]) - int(after["belly_num"]),
            "costgold": int(money["gold_num"]) - int(after["gold_num"])}
