"""Honour shop (``rpcfw/module/honourshop``, ``t_honourshop``).

Honour points buy ``HONOURSHOP`` items (a prestige and level floor; some only so many times ever). Points are earned
in the camp wars (``groupwar``, ``worldwar``), which are not ported (``worldwar`` will not be: there is one
server), so they only come from ``add_points`` for now.

🧪 Changed from rpcfw: a lifetime limit counts the number bought this time (rpcfw only refused once it was reached,
so one purchase of several could pass it), and every item bought goes to the bag (rpcfw put only the first new item
there, losing the rest when they did not fit one stack); a full bag refuses the purchase (``noBag``) with nothing
spent."""

from __future__ import annotations

import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import bag, item, user

TABLE = "t_honourshop"
FIELDS = ["uid", "honour_point", "daily_honour_point", "add_honour_point_time", "exchange_item_time",
          "va_exchange_item_info"]


class _BagFull(Exception):
    pass


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def load(world: World, uid: int) -> dict[str, Any]:
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        row = {"uid": uid, "honour_point": 0, "daily_honour_point": 0, "add_honour_point_time": int(time.time()),
               "exchange_item_time": 0, "va_exchange_item_info": {"iteminfo": {}}, "status": 1}
        world.database.insert(TABLE, row)
    info = {k: row[k] for k in FIELDS}
    bought = dict((info["va_exchange_item_info"] or {}).get("iteminfo") or {})
    info["va_exchange_item_info"] = {"iteminfo": {int(k): int(v) for k, v in bought.items()}}
    return info


def _save(world: World, info: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: info[k] for k in FIELDS[1:]}, [("uid", "=", info["uid"])])


def add_points(world: World, uid: int, points: int) -> None:
    """``HonourShopLogic::modifyHonourPoint`` (with its daily count)."""
    info = load(world, uid)
    info["honour_point"] = int(info["honour_point"]) + int(points)
    now = int(time.time())
    same_day = is_same_day(int(info["add_honour_point_time"]))
    info["daily_honour_point"] = (int(info["daily_honour_point"]) if same_day else 0) + int(points)
    info["add_honour_point_time"] = now
    _save(world, info)


@rpc("honourshop.honourInfo")
def honour_info(session: Session) -> dict[str, Any]:
    info = load(session.world, _uid(session))
    return {"honourpoint": int(info["honour_point"]), "exiteminfo": info["va_exchange_item_info"]["iteminfo"]}


@rpc("honourshop.exItemByHonour")
def ex_item_by_honour(session: Session, ex_item_id: Any, num: Any) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    goods = world.table("HONOURSHOP").get(int(ex_item_id or 0))
    num = int(num)
    if goods is None or num <= 0:
        raise RpcError("fake", f"no honour shop item {ex_item_id}")
    ex_item_id = int(ex_item_id)
    info = load(world, uid)
    if int(info["honour_point"]) < int(goods["consumeHonour"]) * num:
        return {"ret": "noPoint"}
    if int(user.get_fields(world, uid, ["prestige_num"])["prestige_num"]) < int(goods["needPrestige"]) * num:
        return {"ret": "noPrestige"}
    if user.master_level(world, uid) < int(goods["needLevel"]):
        return {"ret": "noLevel"}
    bought = info["va_exchange_item_info"]["iteminfo"]
    limit = int(goods["exItemTimes"])
    if limit and bought.get(ex_item_id, 0) + num > limit:
        return {"ret": "noExTimes"}
    the_bag = bag.Bag(world, uid)
    try:
        with world.database.transaction():  # a full bag undoes the new items
            ids = item.add(world, int(goods["itemTempLateId"]), int(goods["itemTempLateNum"]) * num, uid)
            if not the_bag.add_items(ids):
                raise _BagFull
    except _BagFull:
        return {"ret": "noBag"}
    with world.database.transaction():
        info["honour_point"] = int(info["honour_point"]) - int(goods["consumeHonour"]) * num
        info["exchange_item_time"] = int(time.time())
        bought[ex_item_id] = bought.get(ex_item_id, 0) + num
        _save(world, info)
    if int(goods["itemTempLateId"]) != 60014 and ids:  # ChatTemplate::sendHonourExItem (red or better)
        from . import chat_template

        chat_template.ex_item(world, uid, ids[0], chat_template.MSG_HONOUR_EX_ITEM)
    return {"ret": "ok", "items": the_bag.update()}
