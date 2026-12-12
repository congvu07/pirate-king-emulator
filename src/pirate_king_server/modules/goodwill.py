"""Hero goodwill (``Hero::addGoodwillByGold``, ``addGoodwillByItem``, ``heritageGoodwill``).

* Gold gift: +1000 goodwill. ``VIP.goodwill_vip_num`` a day are free, then ``(n + 1) × 10`` gold.
* Item gift: ``good_will`` × number × (1 + gift box rate) × (1 ± the hero's liked / disliked item type rate); a gift
  box costs 1, 3 or 5 gold per item (+15 / 35 / 50 %).
* Levels follow ``GOODWILL_EXP`` up to ``GOODWILL``'s limit (main character: its level; crewmates: rebirths).
* Heritage (once a day, 150 gold or item 120010) gives a crewmate 10 % of another's goodwill, never above it.
"""

from __future__ import annotations

import math
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import active, bag, hero, item, user

#: ``HeroConf``, ``UserConf``
GOODWILL_BY_GOLD = 1000
GOODWILL_BY_GOLD_BASE = 10
GOODWILL_NUM_BY_GOLD = 99999
GIFT_RATE = {0: 0, 1: 1500, 3: 3500, 5: 5000}
HERITAGE_GOLD, HERITAGE_ITEM, HERITAGE_RATE, HERITAGE_PER_DAY = 150, {120010: 1}, 0.1, 1
#: ``CreatureInfoKey::good_will_like`` / ``good_will_mislike``
CREATURE_LIKE, CREATURE_MISLIKE = 128, 129


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _goodwill(row: dict[str, Any]) -> dict[str, Any]:
    gw = row["va_hero"].setdefault("goodwill", hero.initial_goodwill())
    for key in ("exp", "level", "upgrade_time"):
        gw[key] = int(gw.get(key) or 0)
    return dict(gw)


def max_level(world: World, row: dict[str, Any]) -> int:
    """``OtherHeroObj::getMaxGoodwillLevel``"""
    if hero.is_master_hero(int(row["htid"])):
        num, key = int(row["level"]), "master_need_level"
    else:
        num, key = int(row.get("rebirthNum") or 0), "need_rebirth"
    top = 0
    for level, cfg in sorted(world.table("GOODWILL").items()):
        if num < int(cfg[key]):
            break
        top = int(level)
    return top


CREATURE_MODEL_ID = 131  # CreatureInfoKey::modelId


def add_goodwill(world: World, row: dict[str, Any], amount: int) -> bool:
    """``HeroObj::addGoodwill``: False (rpcfw: fails the request) once the top level is reached."""
    gw = _goodwill(row)
    table = world.table("GOODWILL_EXP")
    top, old = max_level(world, row), gw["level"]
    ok = True
    gw["exp"] += amount
    while True:
        need = int(table.get(gw["level"] + 1) or 0)
        if not need or need > gw["exp"]:
            break
        gw["exp"] -= need
        gw["level"] += 1
        if gw["level"] > top:
            gw["level"] -= 1
            gw["exp"] = need - 1
            ok = False
            break
    row["va_hero"]["goodwill"] = gw
    if gw["level"] != old:
        gw["upgrade_time"] = int(time.time())
        from . import achievements

        model = int(world.table("CREATURES")[int(row["htid"])][CREATURE_MODEL_ID])  # converted forms share it
        achievements.notify(world, int(row["uid"]), achievements.HERO_GOOD_WILL_LV, model, gw["level"])
        achievements.notify(world, int(row["uid"]), achievements.GOOD_WILL_LEVEL, gw["level"])
    return ok


def all_exp(world: World, row: dict[str, Any]) -> int:
    """``getGoodwillAllExp``: the experience of the levels reached plus the current."""
    gw = _goodwill(row)
    return int(gw["exp"]) + sum(int(v) for k, v in world.table("GOODWILL_EXP").items() if int(k) <= gw["level"])


def _va_user(world: World, uid: int) -> dict[str, Any]:
    va = user._va_user(world, uid)
    user._init_va_user(va, int(time.time()))
    return va


@rpc("hero.addGoodwillByGold")
def add_goodwill_by_gold(session: Session, hid: Any) -> dict[str, str]:
    world, uid = session.world, _uid(session)
    row = hero.own_recruited(world, uid, int(hid))
    va = _va_user(world, uid)
    gw = va["goodwill"]
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    free = int(world.table("VIP")[vip].get("goodwill_vip_num") or 0)
    if int(gw["num_by_gold"]) >= free + GOODWILL_NUM_BY_GOLD:
        raise RpcError("fake", "no goodwill gift left today")
    if int(gw["num_free"]) < free:
        gw["num_free"] = int(gw["num_free"]) + 1
    else:
        if not user.add_resource(world, uid, "gold_num", -(1 + int(gw["num_by_gold"])) * GOODWILL_BY_GOLD_BASE):
            raise RpcError("fake", "not enough gold")
        gw["num_by_gold"] = int(gw["num_by_gold"]) + 1
    if not add_goodwill(world, row, GOODWILL_BY_GOLD):
        raise RpcError("fake", "goodwill is at its top level")
    world.database.update(user.TABLE, {"va_user": va}, [("uid", "=", uid)])
    hero.save(world, row)
    active.add_times(world, uid, active.GOOD_WILL)
    from . import festival

    festival.add_ex_point(world, uid, festival.EX_GOOD_WILL)
    return {"ret": "ok"}


@rpc("hero.addGoodwillByItem")
def add_goodwill_by_item(session: Session, hid: Any, gid: Any, item_id: Any, num: Any,
                         gold: Any = 0) -> dict[str, Any]:
    world, uid, item_id, num, gold = session.world, _uid(session), int(item_id), int(num), int(gold)
    row = hero.own_recruited(world, uid, int(hid))
    the_bag = bag.Bag(world, uid)
    gift = item.get(world, item_id)
    if the_bag.grid_id(item_id) != int(gid) or num <= 0 or gift is None:
        raise RpcError("fake", "no such gift")
    template_id = int(gift["item_template_id"])
    if item.item_type(world, template_id) != item.GOODWILL or not the_bag.decrease_item(item_id, num):
        raise RpcError("fake", "not a goodwill gift")
    kind = int(item.attr(world, template_id, "good_will_type") or 0)
    creature = world.table("CREATURES")[int(row["htid"])]
    rate = 0
    if int((creature.get(CREATURE_LIKE) or {}).get("item_type", -1)) == kind:
        rate = int(creature[CREATURE_LIKE]["goodwill_rate"])
    elif int((creature.get(CREATURE_MISLIKE) or {}).get("item_type", -1)) == kind:
        rate = -int(creature[CREATURE_MISLIKE]["goodwill_rate"])
    if gold % num or gold // num not in GIFT_RATE:
        raise RpcError("fake", "no such gift box")
    if gold and not user.add_resource(world, uid, "gold_num", -gold):
        raise RpcError("fake", "not enough gold")
    base = int(item.attr(world, template_id, "good_will") or 0)
    amount = math.floor(num * base * (1 + GIFT_RATE[gold // num] / 10000) * (1 + rate / 10000))
    if not add_goodwill(world, row, amount):
        raise RpcError("fake", "goodwill is at its top level")
    hero.save(world, row)
    return {"ret": "ok", "grid": the_bag.update()}


@rpc("hero.heritageGoodwill")
def heritage_goodwill(session: Session, src_hid: Any, des_hid: Any, kind: Any) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    if int(src_hid) == int(des_hid):
        raise RpcError("fake", "the same hero")
    va = _va_user(world, uid)
    heritage = va["goodwill"].get("heritage")
    if not isinstance(heritage, dict) or not is_same_day(int(heritage.get("time") or 0)):
        heritage = {"time": int(time.time()), "num": 0}
    if int(heritage["num"]) >= HERITAGE_PER_DAY:
        raise RpcError("fake", "heritage already done today")
    src, des = hero.own_recruited(world, uid, int(src_hid)), hero.own_recruited(world, uid, int(des_hid))
    if hero.is_master_hero(int(src["htid"])) or hero.is_master_hero(int(des["htid"])):
        raise RpcError("fake", "not for the main character")
    have, get = _goodwill(src), _goodwill(des)
    if (have["level"], have["exp"]) < (get["level"], get["exp"]):
        raise RpcError("fake", "the source has less goodwill")
    result: dict[str, Any] = {"ret": "ok", "res": {"grid": []}}
    if int(kind) == 0:
        if not user.add_resource(world, uid, "gold_num", -HERITAGE_GOLD):
            raise RpcError("fake", "not enough gold")
    else:
        the_bag = bag.Bag(world, uid)
        if not the_bag.delete_many_by_template(HERITAGE_ITEM):
            raise RpcError("fake", "no heritage item")
        result["res"]["grid"] = the_bag.update()
    add_goodwill(world, des, math.ceil(all_exp(world, src) * HERITAGE_RATE))  # overflow ignored
    got = des["va_hero"]["goodwill"]
    if (got["level"], got["exp"]) > (have["level"], have["exp"]):
        got["level"], got["exp"] = have["level"], have["exp"]
    hero.save(world, des)
    heritage.update(time=int(time.time()), num=int(heritage["num"]) + 1)
    va["goodwill"]["heritage"] = heritage
    world.database.update(user.TABLE, {"va_user": va}, [("uid", "=", uid)])
    return result
