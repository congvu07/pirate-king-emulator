"""Exchange shop (``rpcfw/module/exchangeshop``): points from other systems bought into items.

The element shop (``ELEMENT_EXCHANGE``, paid with the element game's ``element_score``) is the only one rpcfw
charged for. 🧪 Its price is charged per item bought (rpcfw charged one price for any number).

The other six shops of the client (``ExchangeConfig``) were handed out for free by rpcfw. 🧪 Here they follow the
client's own price lists (``ShopExchangeXmlManager``, ``ShopExchangeMediator`` checks), read from its XML package:

=====================  =======================  ===========================================================
shop                   price list               paid with (``t_exchange_shop``)
=====================  =======================  ===========================================================
``starshop``           ``blood_exchange``       ``starpoint`` (``needStars``)
``cardshop``           ``card_exchange``        ``bindPoint``, then ``unbindPoint`` (``consumeChip``)
``worldtree``          ``donation_exchange``    ``contribute`` (``needDonation``), or ``heroPoint``
                                                (``needHerointegral``) when ``exchangeType`` is 1
``worldboatshop``      ``worldBoat_shop``       ``resource`` (``consumeHonour``); needs ``preId`` bought first
``bullfightarenashop`` ``arena_shop``           ``resource`` (``consumeHonour``)
``scratchcardshop``    ``guaguale_shop``        ``resource`` (``consumeHonour``)
=====================  =======================  ===========================================================

Each also asks the main hero's level (``neeLevel``) and prestige (``needPrestige``), and ``limitTime`` caps how many
of an item one character may ever buy (0: no cap); ``canBatch`` 0 sells one at a time. Purchases are counted per shop
in ``va_exchange_item_info`` (``{shop: {id: count}}``), sent as ``exiteminfo``. The three ``resource`` shops share one
balance, as the table has one column. Nothing in single player earns these points (blood battle, the card game, the
world tree, the cross-server boat battle and arena, the scratch card event): the GM tool adds them.
"""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import bag, elementsys, user

TABLE = "t_exchange_shop"
FIELDS = ["starpoint", "bindPoint", "unbindPoint", "contribute", "heroPoint", "resource", "va_exchange_item_info"]
PACKAGE = "assets/xmls/xmls.txt"

#: shop -> (price list, price attribute)
SHOPS = {
    "starshop": ("blood_exchange", "needStars"),
    "cardshop": ("card_exchange", "consumeChip"),
    "worldtree": ("donation_exchange", "needDonation"),
    "worldboatshop": ("worldBoat_shop", "consumeHonour"),
    "bullfightarenashop": ("arena_shop", "consumeHonour"),
    "scratchcardshop": ("guaguale_shop", "consumeHonour"),
}
#: The point columns the GM tool can add to, with their names.
POINTS = {"starpoint": "Star points", "unbindPoint": "Card chips", "contribute": "World tree donation",
          "heroPoint": "World tree hero points", "resource": "Boat / arena / scratch card points"}
_ROW = re.compile(rb"<(\w+)\b([^>]*)/?>")
_ATTR = re.compile(rb'(\w+)="([^"]*)"')


@dataclass(frozen=True)
class Goods:
    id: int
    template: int
    count: int  # ``getNum``
    price: int
    hero_price: int  # world tree ``needHerointegral``, paid from ``heroPoint`` when ``kind`` is 1
    kind: int  # world tree ``exchangeType``
    level: int
    prestige: int
    limit: int
    batch: bool
    pre_id: int


def _int(value: str) -> int:
    return int(value) if value.strip().lstrip("-").isdigit() else 0


@cache
def _load(root: Path) -> dict[str, dict[int, Goods]]:
    package = root / PACKAGE
    lists: dict[str, dict[int, Goods]] = {shop: {} for shop in SHOPS}
    if not package.is_file():
        return lists
    with zipfile.ZipFile(package) as z:
        names = set(z.namelist())
        for shop, (name, price) in SHOPS.items():
            if f"{name}.xml" not in names:
                continue
            for tag, attrs in _ROW.findall(z.read(f"{name}.xml")):
                if tag.decode() != name:
                    continue
                a = {k.decode(): v.decode("utf-8", "replace") for k, v in _ATTR.findall(attrs)}
                if not _int(a.get("id", "")):
                    continue
                goods = Goods(id=_int(a["id"]), template=_int(a.get("itemTempId", "")),
                              count=max(1, _int(a.get("getNum", ""))), price=_int(a.get(price, "")),
                              hero_price=_int(a.get("needHerointegral", "")), kind=_int(a.get("exchangeType", "")),
                              level=_int(a.get("neeLevel", "")), prestige=_int(a.get("needPrestige", "")),
                              limit=_int(a.get("limitTime", "")), batch=a.get("canBatch") == "1",
                              pre_id=_int(a.get("preId", "")))
                lists[shop][goods.id] = goods
    return lists


def price_lists(world: World) -> dict[str, dict[int, Goods]]:
    """The client's price lists ({} each when the client is not there)."""
    if world.client_root is None:
        return {shop: {} for shop in SHOPS}
    return _load(world.client_root)


def load(world: World, uid: int) -> dict[str, Any]:
    """``ExchangeShopDao::getInfo`` / ``addNewInfo``"""
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        row = {k: 0 for k in FIELDS[:-1]}
        row["va_exchange_item_info"] = {}
        world.database.insert(TABLE, {"uid": uid, "status": 1, **row})
    row = dict(row)
    if not isinstance(row["va_exchange_item_info"], dict):
        row["va_exchange_item_info"] = {}  # rpcfw's empty array
    return row


def _bought(row: dict[str, Any], shop: str) -> dict[str, int]:
    return {str(k): int(v) for k, v in dict(row["va_exchange_item_info"].get(shop) or {}).items()}


@rpc("exchangeshop.exchangShopInfo")
def exchange_shop_info(session: Session, shop: Any = "") -> dict[str, Any]:
    """The points and, for the shop named, how many of each item were bought."""
    assert session.uid is not None
    info = load(session.world, session.uid)
    va = info.pop("va_exchange_item_info")
    info["exiteminfo"] = _bought({"va_exchange_item_info": va}, str(shop)) if shop else {}
    info["uid"] = session.uid
    return info


@rpc("exchangeshop.exItem")
def ex_item(session: Session, kind: Any, ex_item_id: Any, num: Any) -> Any:
    world, uid, num, shop = session.world, session.uid, int(num or 0), str(kind)
    assert uid is not None
    if shop == "elementshop":
        return _element(world, uid, ex_item_id, num)
    goods = price_lists(world).get(shop, {}).get(int(ex_item_id or 0))
    if goods is None or num <= 0 or (num > 1 and not goods.batch):
        raise RpcError("fake", f"no goods {shop} {ex_item_id} x{num}")
    row = load(world, uid)
    bought = _bought(row, shop)
    times = bought.get(str(goods.id), 0)
    if goods.limit and times + num > goods.limit:
        return "limit"
    if shop == "worldboatshop" and goods.pre_id and goods.pre_id in price_lists(world)[shop] \
            and bought.get(str(goods.pre_id), 0) < 1:
        return "pre"
    if user.master_level(world, uid) < goods.level:
        return "level"
    if int(user.get_fields(world, uid, ["prestige_num"])["prestige_num"]) < goods.prestige:
        return "prestige"
    if not _pay(row, shop, goods, num):
        return "point"
    the_bag = bag.Bag(world, uid)
    if not the_bag.add_by_template(goods.template, goods.count * num):
        return "bag"
    bought[str(goods.id)] = times + num
    va = dict(row["va_exchange_item_info"])
    va[shop] = bought
    world.database.update(TABLE, {**{k: row[k] for k in FIELDS[:-1]}, "va_exchange_item_info": va},
                          [("uid", "=", uid)])
    return the_bag.update()  # the client reads the bag grids straight from the answer


def _pay(row: dict[str, Any], shop: str, goods: Goods, num: int) -> bool:
    """Takes the price from ``row`` (not saved); False when the points are short."""
    if shop == "worldtree" and goods.kind == 1:
        column, price = "heroPoint", goods.hero_price * num
    elif shop == "cardshop":
        price = goods.price * num
        if int(row["bindPoint"]) + int(row["unbindPoint"]) < price:
            return False
        bound = min(int(row["bindPoint"]), price)  # the bound chips go first (ShopExchangeProxy.exchangeResult)
        row["bindPoint"] = int(row["bindPoint"]) - bound
        row["unbindPoint"] = int(row["unbindPoint"]) - (price - bound)
        return True
    else:
        column = {"starshop": "starpoint", "worldtree": "contribute"}.get(shop, "resource")
        price = goods.price * num
    if int(row[column]) < price:
        return False
    row[column] = int(row[column]) - price
    return True


def _element(world: World, uid: int, ex_item_id: Any, num: int) -> dict[str, Any]:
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
