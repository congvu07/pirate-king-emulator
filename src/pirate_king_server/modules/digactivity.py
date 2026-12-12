"""Treasure digging (``rpcfw/module/digactivity``; ``t_dig_activity``, ``DIG_ACTIVE``, ``DIG_DROP``).

While a ``DIG_ACTIVE`` event runs (the data's only one is the gold kind, from level 60, until 2099), each dig rolls
the master hero's ``DIG_DROP`` table into the bag (the temporary bag when full). The day's ``freeNum`` digs roll the
free table; the others cost ``goldCost`` gold each, up to the VIP level's ``gold_dig_day_max`` a day (1000 or more:
no limit). Every ``dropChange``-th paid dig of the event rolls table B instead of A, ``dropBNum`` times at most;
drops listed in ``disposableDtopArr`` come once per event.

Not ported: the event kind 1 (digs earned by gold spent or topped up; not in the data), the chat announcement.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import bag, item, user
from .status import SERVER_OPEN_YMD

TABLE = "t_dig_activity"
FIELDS = ["free_num", "accum_num", "last_dig_time", "today_accum_dig", "today_gold_dig", "all_dig_num",
          "used_spend_gold", "used_pay_gold", "drop_b_num", "va_dig"]
#: ``DigActivity::$TYPE``
TYPE_ACCUM, TYPE_GOLD = 1, 2
#: ``DigActivity::INFINITE_NUM`` / ``BATCH_NUM``
INFINITE_NUM, BATCH_NUM = 1000, 100


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _time(text: Any) -> float:
    return datetime.strptime(str(text), "%Y%m%d%H%M%S").timestamp()


def event(world: World, now: float | None = None) -> dict[str, Any] | None:
    """``getConf``: the running event (rpcfw compares the open date with ``needOpenTime`` as text)."""
    now = time.time() if now is None else now
    for conf in world.table("DIG_ACTIVE").values():
        if _time(conf["opentime"]) <= now <= _time(conf["endtime"]) and str(conf["needOpenTime"]) > SERVER_OPEN_YMD:
            return dict(conf)
    return None


def _load(world: World, uid: int) -> tuple[dict[str, Any], dict[str, Any]]:
    """The row after ``init`` and the event (with the VIP's ``goldDayMax``)."""
    conf = event(world)
    if conf is None:
        raise RpcError("fake", "no dig event running")
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        row = dict.fromkeys(FIELDS[:-1], 0) | {"va_dig": {"black_list": []}}
        world.database.insert(TABLE, {"uid": uid, **row})
    row = {k: (v if k == "va_dig" else int(v)) for k, v in dict(row).items()}
    row["va_dig"] = {"black_list": [int(d) for d in (dict(row["va_dig"] or {}).get("black_list") or [])]}
    if not is_same_day(row["last_dig_time"]):
        row.update(free_num=int(conf["freeNum"]), today_accum_dig=0, today_gold_dig=0)
    if row["last_dig_time"] < _time(conf["opentime"]):  # first dig of this event
        row.update(all_dig_num=0, drop_b_num=0, used_pay_gold=0, used_spend_gold=0, va_dig={"black_list": []})
    if int(conf["type"]) != TYPE_GOLD:
        raise RpcError("fake", f"dig event kind {conf['type']} is not ported")
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    conf["goldDayMax"] = int(world.table("VIP")[vip]["gold_dig_day_max"])
    return row, conf


def _save(world: World, uid: int, row: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: row[k] for k in FIELDS}, [("uid", "=", uid)])


def _pairs(table: Any, black_list: list[int]) -> dict[int, dict[str, int]]:
    """``filterDropList``: ``{index: {dropId, weight}}`` without the black-listed drops."""
    entries = [table[k] for k in sorted(table)] if isinstance(table, dict) else list(table or [])
    pairs = [(int(e[0]), int(e[1])) for e in entries]
    return {i: {"dropId": d, "weight": w} for i, (d, w) in enumerate(p for p in pairs if p[0] not in black_list)}


@rpc("digactivity.getInfo")
def get_info(session: Session) -> dict[str, Any]:
    """``DigActivity::getInfo``: free digs left and paid digs left today (-1: no limit)."""
    world, uid = session.world, _uid(session)
    row, conf = _load(world, uid)
    _save(world, uid, row)
    left = -1 if conf["goldDayMax"] >= INFINITE_NUM else conf["goldDayMax"] - row["today_gold_dig"]
    return {"accumSpendGold": 0, "freeNum": row["free_num"], "leftNum": left}


@rpc("digactivity.dig")
def dig(session: Session, kind: Any, batch: Any = 1) -> dict[str, Any]:
    """``DigActivity::dig``: ``{grid, needGold, drop: {template id: number}}``"""
    world, uid = session.world, _uid(session)
    batch = int(batch)
    if not 0 < batch <= BATCH_NUM:
        raise RpcError("fake", f"bad dig count {batch}")
    row, conf = _load(world, uid)
    if user.master_level(world, uid) < int(conf["minLevel"]) or int(conf["type"]) != int(kind):
        raise RpcError("fake", "cannot dig")
    with world.database.transaction():
        free = min(batch, row["free_num"])
        row["free_num"] -= free
        paid = batch - free
        need_gold = 0
        if paid:  # digByGold
            if conf["goldDayMax"] < INFINITE_NUM and paid > conf["goldDayMax"] - row["today_gold_dig"]:
                raise RpcError("fake", "no gold digs left today")
            row["today_gold_dig"] += paid
            need_gold = int(conf["goldCost"]) * paid
            if not user.add_resource(world, uid, "gold_num", -need_gold):
                raise RpcError("fake", "not enough gold")
        grid, drop = _drop(world, uid, row, conf, batch, free)
        _save(world, uid, row)
    return {"grid": grid, "needGold": need_gold, "drop": drop}


def _drop(world: World, uid: int, row: dict[str, Any], conf: dict[str, Any], batch: int,
          free: int) -> tuple[Any, dict[int, int]]:
    """``dropItem``"""
    utid = int(user.get_fields(world, uid, ["utid"])["utid"])
    tables = world.table("DIG_DROP").get(user.USER_INFO[utid][1])
    if tables is None:
        raise RpcError("config", f"no dig drops for character type {utid}")
    black = row["va_dig"]["black_list"]
    once = {int(v) for v in dict(tables["disposableDtopArr"]).values()}
    drop_ids: list[int] = []
    for _ in range(batch):
        if free > 0:
            choices = _pairs(tables["freeDropArr"], black)
            free -= 1
        else:
            choices = {}
            if (row["all_dig_num"] > 0 and row["all_dig_num"] % int(conf["dropChange"]) == 0
                    and row["drop_b_num"] < int(tables["dropBNum"])):
                choices = _pairs(tables["dropBArr"], black)
            if choices:
                row["drop_b_num"] += 1
            else:
                choices = _pairs(tables["dropAArr"], black)
            row["all_dig_num"] += 1
        if not choices:  # every drop black-listed
            continue
        drop_id = choices[item.weighted_sample(choices, 1, replace=True)[0]]["dropId"]
        drop_ids.append(drop_id)
        if drop_id in once and drop_id not in black:
            black.append(drop_id)
    ids = [i for d in drop_ids for i in bag.drop_items(world, d)]
    drop: dict[int, int] = {}
    for item_id in ids:
        it = item.get(world, item_id)
        if it is not None:
            drop[int(it["item_template_id"])] = drop.get(int(it["item_template_id"]), 0) + int(it["item_num"])
    grid: Any = []
    if ids:
        the_bag = bag.Bag(world, uid)
        the_bag.add_items(ids, in_tmp_bag=True)
        grid = the_bag.update()
    row["last_dig_time"] = int(time.time())
    return grid, drop
