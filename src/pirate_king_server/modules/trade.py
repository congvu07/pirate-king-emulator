"""Trading with NPC shops (``rpcfw/module/trade``): buying from a town's shop, selling, buying back.

A shop (``SHOP``) lists items for belly, gold or another item (``item_req``); an item with ``item_num_limit`` may be
bought that many times by the whole server until the shop's next refresh (every ``shop_refresh_time_step``
seconds). Sold items stay for a day in the buy-back list (``t_repurchase``) at the price they sold for.
"""

from __future__ import annotations

import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import bag, item, user

REPURCHASE_TABLE, SELLER_TABLE = "t_repurchase", "t_seller"
#: ``TradeConfig::REPURCHASE_EXPIRE_TIME``
REPURCHASE_EXPIRE_TIME = 86400
#: ``TradeDef::TRADE_SELL_TYPE_BELLY``; ``ItemDef::ITEM_CAN_NOT_SELL``
SELL_TYPE_BELLY, CAN_NOT_SELL = 1, 0
#: ``BagDef::BAG_INVALID_BAG_ID``
INVALID_GID = 0
#: ``SellerDef`` payment kinds; experience, food, reward points and gift cash were never charged by rpcfw.
SHOP_BELLY, SHOP_EXPERIENCE, SHOP_FOOD, SHOP_GOLD, SHOP_REWARD_POINT, SHOP_GIFT_CASH, SHOP_ITEM = range(1, 8)


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def can_sell(world: World, template_id: int) -> bool:
    return int(item.attr(world, template_id, "sell_type") or 0) != CAN_NOT_SELL


def sell_no_update(world: World, uid: int, item_id: int, num: int) -> bool:
    """``Trade::sellNoUpdate``: credit the sale (the caller removes the item). False if it cannot be sold."""
    row = item.get(world, item_id)
    if row is None:
        return False
    tid = int(row["item_template_id"])
    if not can_sell(world, tid) or int(row["item_num"]) < num or num <= 0:
        return False
    if int(item.attr(world, tid, "sell_type")) != SELL_TYPE_BELLY:
        raise RpcError("config", f"item {tid} sells for something other than belly")
    return user.add_resource(world, uid, "belly_num", int(item.attr(world, tid, "sell_price") or 0) * num)


def _repurchases(world: World, uid: int) -> list[dict[str, Any]]:
    """``getRepurchase``: the buy-back list; items sold more than a day ago are destroyed."""
    db = world.database
    rows = db.select(REPURCHASE_TABLE, ["item_id", "sell_time"], [("uid", "=", uid), ("deleted", "=", 0)])
    limit = int(time.time()) - REPURCHASE_EXPIRE_TIME
    kept = []
    for row in rows:
        if int(row["sell_time"]) < limit:
            item.delete(world, int(row["item_id"]))
            db.update(REPURCHASE_TABLE, {"deleted": 1}, [("uid", "=", uid), ("item_id", "=", row["item_id"])])
        else:
            kept.append(row)
    return kept


def _add_repurchase(world: World, uid: int, item_id: int, sell_time: int) -> None:
    db = world.database
    where = [("uid", "=", uid), ("item_id", "=", item_id)]
    if db.select_one(REPURCHASE_TABLE, ["item_id"], where) is None:
        db.insert(REPURCHASE_TABLE, {"uid": uid, "item_id": item_id, "sell_time": sell_time, "deleted": 0})
    else:
        db.update(REPURCHASE_TABLE, {"sell_time": sell_time, "deleted": 0}, where)


# -- shops ----------------------------------------------------------------------------------------------------------
def _shop(world: World, seller_id: int) -> Any:
    shop = world.table("SHOP").get(seller_id)
    if shop is None:
        raise RpcError("fake", f"no shop {seller_id}")
    return shop


def _limits(world: World, seller_id: int) -> dict[int, dict[str, int]]:
    """``Seller::__construct``: the bought counts of the limited items, reset at each refresh. rpcfw's install
    script made a row per limited item (``init_shop.script.php``); here rows are made on first use."""
    shop = _shop(world, seller_id)
    db = world.database
    rows = {int(r["shop_place_id"]): {k: int(v) for k, v in r.items()}
            for r in db.select(SELLER_TABLE, ["shop_place_id", "bought_num", "refresh_time"],
                               [("sid", "=", seller_id)])}
    for place, entry in (shop.get("items") or {}).items():
        if int(entry["item_num_limit"]) > 0 and int(place) not in rows:
            row = {"shop_place_id": int(place), "bought_num": 0, "refresh_time": int(shop["shop_refresh_time"])}
            db.insert(SELLER_TABLE, {"sid": seller_id, **row})
            rows[int(place)] = row
    now, step = int(time.time()), int(shop["shop_refresh_time_step"])
    for place, row in rows.items():
        if row["refresh_time"] <= now and step > 0:
            row["refresh_time"] += ((now - row["refresh_time"]) // step + 1) * step
            row["bought_num"] = 0
            db.update(SELLER_TABLE, {"bought_num": 0, "refresh_time": row["refresh_time"]},
                      [("sid", "=", seller_id), ("shop_place_id", "=", place)])
    return rows


@rpc("trade.sellerInfo")
def seller_info(session: Session, seller_id: Any) -> dict[int, dict[str, int]]:
    return {place: {"bought_num": row["bought_num"], "refresh_time": row["refresh_time"]}
            for place, row in _limits(session.world, int(seller_id)).items()}


@rpc("trade.buy")
@bag._failing_returns(dict)
def buy(session: Session, seller_id: Any, shop_place_id: Any, item_num: Any) -> Any:
    """Buy ``item_num`` of a shop's item; answers the changed bag grids, or ``[]`` when refused."""
    world, uid = session.world, _uid(session)
    seller, place, num = int(seller_id), int(shop_place_id), int(item_num)
    if num <= 0:
        return []
    entries = _shop(world, seller).get("items") or {}
    if place not in entries:
        raise RpcError("fake", f"shop {seller} has no place {place}")
    entry = entries[place]
    limits = _limits(world, seller)
    limited = int(entry["item_num_limit"]) > 0
    if limited and limits[place]["bought_num"] >= int(entry["item_num_limit"]):
        return []
    req = entry["item_req"]
    kind, price = int(req["item_req_type"]), int(req["item_req_value"]) * num
    the_bag = bag.Bag(world, uid)
    if kind == SHOP_BELLY:
        if not user.add_resource(world, uid, "belly_num", -price):
            return []
    elif kind == SHOP_GOLD:
        if not user.add_resource(world, uid, "gold_num", -price):
            return []
    elif kind == SHOP_ITEM:
        if not the_bag.delete_by_template(int(req["item_req_item_template_id"]), num):
            return []
    elif kind not in (SHOP_EXPERIENCE, SHOP_FOOD, SHOP_REWARD_POINT, SHOP_GIFT_CASH):
        return []
    if not the_bag.add_items(item.add(world, int(entry["item_template_id"]), num, uid)):
        raise bag._Failed  # bag full: undo the payment
    if limited:
        world.database.update(SELLER_TABLE, {"bought_num": limits[place]["bought_num"] + 1},
                              [("sid", "=", seller), ("shop_place_id", "=", place)])
    return the_bag.update()


# -- selling and buying back ----------------------------------------------------------------------------------------
@rpc("trade.sell")
def sell(session: Session, gid: Any, item_id: Any, item_num: Any) -> Any:
    """Sell ``item_num`` of the item in grid ``gid``; it goes to the buy-back list. ``[]`` when refused."""
    world, uid = session.world, _uid(session)
    gid, item_id, num = int(gid), int(item_id), int(item_num)
    the_bag = bag.Bag(world, uid)
    if gid == INVALID_GID or the_bag.grid_id(item_id) != gid:
        return []
    _repurchases(world, uid)
    if not sell_no_update(world, uid, item_id, num):
        return []
    sold = item.split(world, item_id, num)
    if sold == item_id:
        the_bag.remove_item(item_id, True)
    the_bag.update()
    now = int(time.time())
    _add_repurchase(world, uid, sold, now)
    row = item.get(world, sold)
    assert row is not None
    return {"sell_time": now, "item_info": item.info(world, row)}


@rpc("trade.repurchaseInfo")
def repurchase_info(session: Session) -> dict[int, dict[str, Any]]:
    world = session.world
    result = {}
    for entry in _repurchases(world, _uid(session)):
        row = item.get(world, int(entry["item_id"]))
        if row is not None:
            result[int(entry["item_id"])] = {"sell_time": int(entry["sell_time"]), "item_info": item.info(world, row)}
    return result


@rpc("trade.repurchase")
def repurchase(session: Session, item_id: Any) -> Any:
    """Buy back a sold item at its selling price; answers the changed bag grids, or ``[]``."""
    world, uid, item_id = session.world, _uid(session), int(item_id)
    if item_id not in {int(e["item_id"]) for e in _repurchases(world, uid)}:
        return []
    row = item.get(world, item_id)
    if row is None or not can_sell(world, int(row["item_template_id"])):
        return []
    price = int(item.attr(world, int(row["item_template_id"]), "sell_price") or 0) * int(row["item_num"])
    if not user.add_resource(world, uid, "belly_num", -price):
        return []
    the_bag = bag.Bag(world, uid)
    if not the_bag.add_item(item_id):
        user.add_resource(world, uid, "belly_num", price)
        return []
    world.database.update(REPURCHASE_TABLE, {"deleted": 1}, [("uid", "=", uid), ("item_id", "=", item_id)])
    return the_bag.update()
