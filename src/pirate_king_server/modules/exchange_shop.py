"""Exchange shop (``rpcfw/module/exchangeshop``): points from other systems bought into items.

Only the element shop (``ELEMENT_EXCHANGE``, paid with the element game's ``element_score``) charged anything in
rpcfw. 🧪 Its price is charged per item bought (rpcfw charged one price for any number) and must be there; the other
shop types (star, card, world tree…) handed items out for free in rpcfw and are refused here until their point
sources are ported.
"""

from __future__ import annotations

from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import bag, elementsys

TABLE = "t_exchange_shop"
FIELDS = ["starpoint", "bindPoint", "unbindPoint", "contribute", "heroPoint", "resource", "va_exchange_item_info"]


def load(world: World, uid: int) -> dict[str, Any]:
    """``ExchangeShopDao::getInfo`` / ``addNewInfo``"""
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        row = {k: 0 for k in FIELDS[:-1]}
        row["va_exchange_item_info"] = []
        world.database.insert(TABLE, {"uid": uid, "status": 1, **row})
    return dict(row)


@rpc("exchangeshop.exchangShopInfo")
def exchange_shop_info(session: Session) -> dict[str, Any]:
    assert session.uid is not None
    info = load(session.world, session.uid)
    info["exiteminfo"] = info.pop("va_exchange_item_info")
    info["uid"] = session.uid
    return info


@rpc("exchangeshop.exItem")
def ex_item(session: Session, kind: Any, ex_item_id: Any, num: Any) -> dict[str, Any]:
    world, uid, num = session.world, session.uid, int(num)
    assert uid is not None
    if str(kind) != "elementshop":
        raise RpcError("fake", f"the {kind} exchange is not available")
    goods = world.table("ELEMENT_EXCHANGE").get(int(ex_item_id or 0))
    if goods is None or num <= 0:
        raise RpcError("fake", f"no goods {ex_item_id}")
    row = elementsys.game_info(world, uid)
    price = int(goods["needScore"]) * num
    if row["element_score"] < price:
        raise RpcError("fake", "not enough element score")
    the_bag = bag.Bag(world, uid)
    if not the_bag.add_by_template(int(goods["itemTempId"]), int(goods["getNum"]) * num):
        raise RpcError("fake", "bag full")
    row["element_score"] -= price
    elementsys._save_game(world, row)
    return {"bagInfo": the_bag.update(), "resource": row["element_score"]}


@rpc("exchangeshop.getIsReward")
def get_is_reward(session: Session) -> str:
    """rpcfw answered this constant."""
    return "err"
