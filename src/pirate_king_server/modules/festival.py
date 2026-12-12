"""Festivals (``rpcfw/module/festival``; ``t_festival``).

Two systems, each switched on by its data:

* Card flipping (``JIERIHUODONG``): while a festival runs and its ``festival_flopcard_onoff`` is 1, activities earn
  points (``addRewardPoint``: sailing, campaign wins, team battles, auto-battles, resource points, cooking; at most
  ``festival_point_max`` a day, from 04:00). Every ``festival_flopcard_point`` points give a flip: five cards are
  dealt from ``JIERIHUODONG_JIANGLI`` (by weight, a card may repeat, each with one of its sub-cards), the one picked
  pays belly and experience per level, gold, stamina, prestige and one drop.
* The festival shop (``FESTIVALMALL``): for servers opened before its ``festival_server_opendate``. Exchange points
  come from activities (``FESTIVALEXPOINT``; only gold spent counts in the data: a point a gold) and buy its items.

Also ``getOverRide`` (``copy._festival_override``): the running festival's reward multipliers.

With this server's data neither runs: the running festival (132) has card flipping off, and the shop is for servers
opened before 2017-01-25 (this one: 2017-09-01). ``getFeedbackUserInfo``, ``getAreadyBuyInfo``, ``buyCard`` and
``sellCards`` answer an empty list, as rpcfw.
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

TABLE = "t_festival"
FIELDS = ["times", "point", "update_time", "exchange_point", "exchange_point_gold", "exchange_point_spend",
          "exchange_gold", "exchange_point_time"]
#: ``FestivalConf::REFRESH_TIME``: the day's points start again at 04:00
REFRESH_TIME = 14400
#: ``FestivalDef::FESTIVAL_CARD_NUM``
CARD_NUM = 5

#: ``FestivalConf::*_REWARD_POINT``: the card-flipping points of an activity
SAIL, ELITE_COPY_ATK, RESOURCE, COOK, COPY_TEAM, AUTO_ATK = "sail", "copy", "resource", "cook", "copyteam", "autoatk"
REWARD_POINTS = {SAIL: 1, ELITE_COPY_ATK: 1, RESOURCE: 1, COOK: 1, COPY_TEAM: 1, AUTO_ATK: 1}

#: ``FestivalDef::FESTIVAL_EXPOINT_*``: the shop's exchange point kinds
EX_GOLD, EX_SAIL, EX_COOK, EX_ORDER, EX_DAY_TASK, EX_SALARY, EX_SLAVE, EX_REINFORCE = 1, 2, 3, 4, 5, 6, 7, 8
EX_ELITE_COPY, EX_EXPLORE, EX_ARENA, EX_ROB, EX_PORT_ATK, EX_DONATE, EX_RESOURCE = 9, 10, 11, 12, 13, 14, 15
EX_TALKS, EX_TREASURE, EX_SMELTING, EX_RAPID, EX_GOOD_WILL, EX_GOLD_SOUL, EX_ASTRO = 16, 17, 18, 19, 20, 21, 22
#: the reward points' activities that also earn exchange points (``EnFestival::add*Point``)
_EX_OF_REWARD = {SAIL: EX_SAIL, COOK: EX_COOK, RESOURCE: EX_RESOURCE}


def _stamp(value: Any) -> float:
    """``strtotime`` of a ``YYYYmmddHHMMSS`` date."""
    return datetime.strptime(str(value), "%Y%m%d%H%M%S").timestamp()


def running(world: World, now: float | None = None) -> dict[str, Any] | None:
    """``checkFestivalDate``: the festival running now."""
    now = time.time() if now is None else now
    return next((dict(f) for f in world.table("JIERIHUODONG").values()
                 if _stamp(f["festival_begin_date"]) <= now <= _stamp(f["festival_end_date"])), None)


def mall(world: World, now: float | None = None) -> dict[str, Any] | None:
    """``checkFestivalMallDate``: the festival shop open now, for a server opened before its ``server_opendate``."""
    now = time.time() if now is None else now
    opened = datetime.strptime(SERVER_OPEN_YMD, "%Y%m%d").timestamp()
    return next((dict(m) for m in world.table("FESTIVALMALL").values()
                 if _stamp(m["festival_begin_date"]) <= now <= _stamp(m["festival_end_date"])
                 and opened < _stamp(m["festival_server_opendate"])), None)


def _row(world: World, uid: int) -> dict[str, Any]:
    """``creatFestivalRec`` on first use."""
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        now = int(time.time())
        row = {"times": 0, "point": 0, "update_time": now, "exchange_point": 0, "exchange_point_gold": 0,
               "exchange_point_spend": 0, "exchange_gold": 0, "exchange_point_time": now}
        world.database.insert(TABLE, {"uid": uid, **row, "status": 1})
    return {k: int(v or 0) for k, v in dict(row).items()}


def _update(world: World, uid: int, values: dict[str, Any]) -> None:
    world.database.update(TABLE, values, [("uid", "=", uid)])


# -- card flipping ----------------------------------------------------------------------------------------------------
def _flips(world: World, uid: int, festival: dict[str, Any]) -> dict[str, int]:
    """``getFestival``: flips left and the day's points (a new day starts again at 0)."""
    row = _row(world, uid)
    if not is_same_day(row["update_time"], REFRESH_TIME):
        _update(world, uid, {"times": 0, "point": 0, "update_time": int(time.time())})  # clearFlopCardsResult
        return {"times": 0, "point": 0}
    earned = row["point"] // max(1, int(festival["festival_flopcard_point"] or 0))
    return {"times": max(0, earned - row["times"]), "point": row["point"]}


def add_point(world: World, uid: int, activity: str) -> None:
    """``EnFestival::add*Point`` of the card-flipping activities: their points (``addRewardPoint``), and the
    exchange points of sailing, cooking and resource points."""
    if activity in _EX_OF_REWARD:
        add_ex_point(world, uid, _EX_OF_REWARD[activity])
    festival = running(world)
    if festival is None or int(festival["festival_flopcard_onoff"] or 0) == 0:
        return
    point, row = REWARD_POINTS[activity], _row(world, uid)
    if not is_same_day(row["update_time"], REFRESH_TIME):
        values: dict[str, Any] = {"point": point, "times": 0}
    else:
        values = {"point": min(row["point"] + point, int(festival["festival_point_max"] or 0))}
    _update(world, uid, {**values, "update_time": int(time.time())})


@rpc("festival.getFestivalUserInfo")
def get_festival_user_info(session: Session) -> Any:
    """Flips left and the day's points; False when no festival runs, zeros while its card flipping is off."""
    festival = running(session.world)
    if festival is None:
        return False
    if int(festival["festival_flopcard_onoff"] or 0) != 1:
        return {"times": 0, "point": 0}
    return _flips(session.world, _uid(session), festival)


def _deal(world: World) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``getRandCard``: five cards (their sub-card data) and what the client is shown of them."""
    cards = world.table("JIERIHUODONG_JIANGLI")
    picked = item.weighted_sample(cards, CARD_NUM, replace=True, weight="festival_card_weight")
    dealt, shown = [], []
    for card_id in picked:
        subs = cards[card_id]["festival_soncard"]
        sub = dict(subs[item.weighted_sample(subs, 1, replace=True, weight="festival_card_weight")[0]])
        entry: dict[str, Any] = {"cardId": sub["festival_card_id"], "item_template_id": "", "item_num": ""}
        if int(sub.get("festival_card_item") or 0):
            drops = bag.drop_templates(world, int(sub["festival_card_item"]))
            if len(drops) != 1:
                raise RpcError("config", f"festival card drop {sub['festival_card_item']} gives {len(drops)} items")
            entry.update(item_template_id=drops[0][0], item_num=drops[0][1])
        dealt.append(sub)
        shown.append(entry)
    return dealt, shown


@rpc("festival.flopCards")
def flop_cards(session: Session, card_id: Any = 0) -> dict[str, Any]:
    """``Festival::flopCards``: one flip spent on the card at ``card_id`` (0-4) of five dealt."""
    world, uid = session.world, _uid(session)
    festival = running(world)
    if festival is None or int(festival["festival_flopcard_onoff"] or 0) == 0:
        return {"ret": "noFestival"}
    if _flips(world, uid, festival)["times"] <= 0:  # checkFlopCardsTimes
        return {"ret": "noTimes"}
    index = int(card_id)
    if not 0 <= index < CARD_NUM:
        raise RpcError("fake", f"bad card {card_id}")
    dealt, shown = _deal(world)
    row = _row(world, uid)
    _update(world, uid, {"times": row["times"] + 1, "update_time": int(time.time())})  # updateFlopCardsResult
    card, level = dealt[index], user.master_level(world, uid)
    for key, column, per_level in (("festival_card_belly", "belly_num", True),
                                   ("festival_card_expe", "experience_num", True),
                                   ("festival_card_gold", "gold_num", False),
                                   ("festival_card_pres", "prestige_num", False)):
        if int(card.get(key) or 0):
            user.add_resource(world, uid, column, int(card[key]) * (level if per_level else 1))
    if int(card.get("festival_card_exec") or 0):
        user.add_execution(world, uid, int(card["festival_card_exec"]))
    grid: Any = []
    if shown[index]["item_template_id"]:  # into the bag or the temporary bag; the rest is lost
        the_bag = bag.Bag(world, uid)
        full = False
        for item_id in item.add(world, int(shown[index]["item_template_id"]), int(shown[index]["item_num"]), uid):
            if full or not the_bag.add_item(item_id, True):
                full = True
                item.delete(world, item_id)
        grid = the_bag.update()
    return {"ret": "ok", "cardsInfo": shown, "bag": grid}


# -- the festival shop ------------------------------------------------------------------------------------------------
def _gold_points(world: World, uid: int, shop: dict[str, Any]) -> tuple[int, int]:
    """``getSpendGold`` / ``getExGoldPoint``: (gold spent since the shop opened, its exchange points)."""
    gold = user.spent_gold_since(world, uid, str(shop["festival_begin_date"])[:8])
    config = world.table("FESTIVALEXPOINT").get(EX_GOLD) or {}
    base = int(config.get("festival_expoint_basegold") or 0)
    return gold, (gold // base * int(config.get("festival_expoint_point") or 0)) if gold > 0 and base else 0


def _ex_info(world: World, uid: int, shop: dict[str, Any], point: int) -> dict[str, int]:
    """``getUserExInfo``: the character's exchange points, started again for a new shop period."""
    gold, gold_point = _gold_points(world, uid, shop)
    row = _row(world, uid)
    if not _stamp(shop["festival_begin_date"]) <= row["exchange_point_time"] <= _stamp(shop["festival_end_date"]):
        values = {"exchange_point": point, "exchange_point_spend": 0}
    else:
        values = {"exchange_point": row["exchange_point"] + point, "exchange_point_spend": row["exchange_point_spend"]}
    values.update(exchange_point_gold=gold_point, exchange_gold=gold, exchange_point_time=int(time.time()))
    _update(world, uid, values)
    return values


def add_ex_point(world: World, uid: int, kind: int) -> None:
    """``EnFestival::add*Point`` of the shop's activities (``addExchangePoint``)."""
    shop = mall(world)
    if shop is None:
        return
    point = int((world.table("FESTIVALEXPOINT").get(kind) or {}).get("festival_expoint_point") or 0)
    _ex_info(world, uid, shop, point)


@rpc("festival.getExchangePoint")
def get_exchange_point(session: Session) -> Any:
    shop = mall(session.world)
    if shop is None:
        return "noFestival"
    info = _ex_info(session.world, _uid(session), shop, 0)
    total = info["exchange_point"] + info["exchange_point_gold"]
    return {"point": max(0, total - info["exchange_point_spend"])}


@rpc("festival.exchangeItem")
def exchange_item(session: Session, item_id: Any = 0) -> Any:
    """``Festival::exchangeItem``: one item of the shop for its points, into the bag or the temporary bag."""
    if not item_id:
        return "err"
    world, uid = session.world, _uid(session)
    shop = mall(world)
    if shop is None:
        return "noFestival"
    info = _ex_info(world, uid, shop, 0)
    prices = shop.get("festival_exchangeitems") or {}
    template_id = int(item_id)
    if template_id not in prices:  # subExPoint
        return {"ret": "err"}
    price = int(prices[template_id])
    if info["exchange_point"] + info["exchange_point_gold"] - info["exchange_point_spend"] < price:
        return {"ret": "noPoint"}
    _update(world, uid, {"exchange_point_spend": info["exchange_point_spend"] + price,
                         "exchange_point_time": int(time.time())})
    ids = item.add(world, template_id, 1, uid)  # exItem
    from . import chat_template

    chat_template.ex_item(world, uid, ids[0], chat_template.MSG_FESTIVAL_EX_ITEM)
    the_bag = bag.Bag(world, uid)
    the_bag.add_item(ids[0], True)
    return {"ret": "ok", "items": the_bag.update()}


# -- rpcfw's empty answers --------------------------------------------------------------------------------------------
@rpc("festival.getFeedbackUserInfo")
def get_feedback_user_info(session: Session) -> list[Any]:
    return []


@rpc("festival.getAreadyBuyInfo")
def get_already_buy_info(session: Session) -> list[Any]:
    return []


@rpc("festival.buyCard")
def buy_card(session: Session, *_: Any) -> list[Any]:
    return []


@rpc("festival.sellCards")
def sell_cards(session: Session, *_: Any) -> list[Any]:
    return []


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid
