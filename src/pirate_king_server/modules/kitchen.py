"""The kitchen (``rpcfw/module/kitchen``): cooking dishes to sell for belly, and orders at other players' kitchens.

* Cooking a dish (``DISH``) costs its ``base_value`` belly and makes 5–7 portions (6–7 with a 1-gold "critical"
  cook); 10 cooks a day, unused ones carried over up to the ``TOP_LIMIT``. Cooking earns cook experience
  (``COOK_LV``) while the cook's level is below the kitchen's level; better dishes need a higher cook level.
* Gold cooking ignores the daily count, up to ``VIP.cook_max_time`` a day, at a rising price (2, 4, … 20, 50…).
* Dishes are sold for ``(dish_belly_base + 60 × kitchen level + harbour bonus) × harbour modulus × (1 + trade room
  and harbour percent) × festival``; whatever is left is sold automatically when a new game day begins.
* Orders: a player of the same camp orders a dish at another's kitchen (10 a day each way, reset at 12:30 and 20:00);
  the owner gets 20 % and the orderer 40 % of the dish's price.

Cooking and orders count for activity and festival points.
"""

from __future__ import annotations

import datetime
import math
import random
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import days_between, is_same_day
from ..world import World
from . import active, daytask, port, sailboat, switch, task, user

TABLE = "t_kitchen"
FIELDS = ["uid", "cook_cd_time", "order_cd_time", "lv", "exp", "gold_cook_times", "gold_cook_date", "cook_times",
          "cook_date", "cook_accumulate", "be_order_times", "order_times", "order_date", "order_accumulate",
          "va_kitchen_info"]
#: ``KitchenConf``
COOK_COST = [(1, 2), (2, 4), (3, 6), (4, 8), (5, 10), (6, 12), (7, 14), (8, 16), (9, 18), (30, 20), (50, 50),
             (100, 100), (999999, 200)]
ORDER_RESET = ["12:30:00", "20:00:00"]
REFRESH_TIME = 14400
PERCENT = 10000
CRITICAL_GOLD = 1
#: ``TopLimitDef::KITCHEN_MAX_TIME`` / ``ORDER_MAX_TIME``
LIMIT_COOK, LIMIT_ORDER = 1, 11
#: ``SwitchDef``; ``TaskOperateType``
SWITCH_KITCHEN, SWITCH_ORDER_LIST = 36, 31
OPERATE_KITCHEN_PRODUCE, OPERATE_ORDER = 23, 24
PUSH_BE_ORDER = "kitchen.getBeorder"


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _conf(world: World) -> Any:
    return world.table("KITCHEN")


def _dish(world: World, dish_id: int) -> Any:
    dish = world.table("DISH").get(dish_id)
    if dish is None or dish_id <= 0:
        raise RpcError("fake", f"no dish {dish_id}")
    return dish


def _sample(weights: Any) -> int:
    """``Util::backSample`` of one: a ``num`` drawn by ``weight``."""
    entries = list(weights.values())
    return int(random.choices(entries, [int(e["weight"]) for e in entries])[0]["num"])


def _cap(world: World, limit: int, per_day: int) -> int:
    return max(int(world.table("TOP_LIMIT")[limit]) - per_day, 0)


def _order_resets(since: int, now: int) -> int:
    """``__checkOrderUpdateTime``: the number of order resets (12:30, 20:00 local time) between two times."""
    def day_start(ts: int) -> datetime.datetime:
        return datetime.datetime.combine(datetime.date.fromtimestamp(ts), datetime.time())

    times = (day_start(now) - day_start(since)).days * len(ORDER_RESET)
    for reset in ORDER_RESET:
        at = datetime.time.fromisoformat(reset)
        if since > datetime.datetime.combine(day_start(since).date(), at).timestamp():
            times -= 1
        if now > datetime.datetime.combine(day_start(now).date(), at).timestamp():
            times += 1
    return times


def _adjust_orders(world: World, row: dict[str, Any], now: int) -> None:
    times = _order_resets(row["order_date"], now)
    if times <= 0:
        return
    per_day = int(_conf(world)["orders_per_day"])
    row["order_accumulate"] += per_day * (times - 1) + max(per_day - row["order_times"], 0)
    row["order_accumulate"] = min(row["order_accumulate"], _cap(world, LIMIT_ORDER, per_day))
    row.update(order_date=now, be_order_times=0, order_times=0)


def _carry_cooks(world: World, row: dict[str, Any], now: int) -> None:
    per_day = int(_conf(world)["cook_times_per_day"])
    days = days_between(row["cook_date"], REFRESH_TIME, now) - 1
    row["cook_accumulate"] += per_day - row["cook_times"] + days * per_day
    row["cook_accumulate"] = min(row["cook_accumulate"], _cap(world, LIMIT_COOK, per_day))
    row.update(cook_date=now, cook_times=0)


def _new_day(world: World, uid: int, row: dict[str, Any], now: int) -> None:
    """``getTodayCookTimes``: a new game day carries unused cooks over and sells the dishes left."""
    if not is_same_day(row["cook_date"], now=now) and not is_same_day(row["gold_cook_date"], now=now):
        stock = row["va_kitchen_info"]["stock"]
        belly = sell_belly(world, uid, list(stock.values())) if stock else 0
        for dish in stock.values():
            dish["num"] = 0
        if belly:
            user.add_resource(world, uid, "belly_num", belly)
        from . import achievements

        achievements.notify(world, uid, achievements.SELL_DISH, belly)
        _carry_cooks(world, row, now)
        row.update(gold_cook_date=now, gold_cook_times=0)
        row["belly"] = belly
    elif not is_same_day(row["cook_date"], now=now):
        _carry_cooks(world, row, now)
    elif not is_same_day(row["gold_cook_date"], now=now):
        row.update(gold_cook_date=now, gold_cook_times=0)


def load(world: World, uid: int, own: bool = True) -> dict[str, Any] | None:
    """``getUserKitchenInfo``: the kitchen record (made for the character's own once the kitchen is open)."""
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    now = int(time.time())
    if row is None:
        if not own:
            return None
        if not switch.is_open(world, uid, SWITCH_KITCHEN):
            raise RpcError("fake", "the kitchen is not open")
        row = {"uid": uid, "cook_cd_time": 0, "order_cd_time": 0, "lv": 1, "exp": 0, "gold_cook_times": 0,
               "gold_cook_date": 0, "cook_times": 0, "cook_date": now, "cook_accumulate": 0, "be_order_times": 0,
               "order_times": 0, "order_date": now, "order_accumulate": 0, "va_kitchen_info": {"stock": {}}}
        world.database.insert(TABLE, {**row, "status": 1})
    for key in FIELDS[:-1]:
        row[key] = int(row[key])
    va = dict(row["va_kitchen_info"] or {})
    va["stock"] = {int(k): {"num": int(v["num"]), "id": int(v["id"])} for k, v in (va.get("stock") or {}).items()}
    row["va_kitchen_info"] = va
    _adjust_orders(world, row, now)
    if own:
        _new_day(world, uid, row, now)
    save(world, row)
    return row


def add_cook_times(world: World, uid: int, value: int) -> None:
    """``EnKitchen::subCookTimes``: cooks added to the saved-up ones (a character without a kitchen gets none)."""
    row = world.database.select_one(TABLE, ["cook_accumulate"], [("uid", "=", uid)])
    if row is not None:
        world.database.update(TABLE, {"cook_accumulate": int(row["cook_accumulate"]) + value}, [("uid", "=", uid)])


def save(world: World, row: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: row[k] for k in FIELDS[1:]}, [("uid", "=", row["uid"])])


def _own(world: World, uid: int) -> dict[str, Any]:
    row = load(world, uid)
    assert row is not None
    return row


def sell_belly(world: World, uid: int, dishes: list[dict[str, int]], owner: int | None = None) -> int:
    """``_sellBelly``: what ``dishes`` sell for in ``owner``'s kitchen (the harbour is the acting character's, as
    in rpcfw)."""
    owner = uid if owner is None else owner
    kitchen_lv = sailboat.cabin_level(world, owner, sailboat.KITCHEN)
    trade_lv = sailboat.cabin_level(world, owner, sailboat.TRADE_ROOM)
    port_id = port.port_of(world, uid)
    attrs = port.port_attrs(world, port_id) if port_id else {}
    modulus = port.port_modulus(world, port_id) if port_id else PERCENT
    from .copy import _festival_override

    festival = _festival_override(world, "festival_food_reward")
    total = 0.0
    for dish in dishes:
        if not dish["num"]:
            continue
        belly = ((int(_dish(world, dish["id"])["dish_belly_base"]) + int(_conf(world)["cook_belly_base"]) * kitchen_lv
                  + attrs.get(port.ATTR_VOYAGE_MODIFY, 0))
                 * (modulus / PERCENT)
                 * (1 + int(world.table("TRADE_ROOM")["dish_belly_percent"]) * trade_lv / PERCENT
                    + attrs.get(port.ATTR_SELL_BELLY_PERCENT, 0) / PERCENT)
                 * festival)
        total += belly * dish["num"]
    return math.floor(total)


def _cook(world: World, uid: int, row: dict[str, Any], dish_id: int, critical: bool, gold: bool) -> int:
    """``_cook``: one cooking; answers the portions made (the caller pays and stocks them)."""
    dish = _dish(world, dish_id)
    if row["lv"] < int(dish["need_lv"]):
        raise RpcError("fake", "cook level too low")
    fields = user.get_fields(world, uid, ["belly_num", "gold_num"])
    if not gold and int(fields["belly_num"]) < int(dish["base_value"]):
        raise RpcError("fake", "not enough belly")
    if critical and int(fields["gold_num"]) < 1:
        raise RpcError("fake", "not enough gold")
    num = _sample(dish["critical_cook_num_weights"] if critical else dish["cook_num_weights"])
    if row["lv"] < sailboat.cabin_level(world, uid, sailboat.KITCHEN):
        row["exp"] += int(dish["cook_exp_up"]) * num
        need = world.table("COOK_LV").get(row["lv"])
        if need is not None and row["exp"] >= int(need):
            row["exp"] -= int(need)
            row["lv"] += 1
            from . import achievements

            achievements.notify(world, uid, achievements.COOK_LEVEL, row["lv"])
    now = int(time.time())
    _new_day(world, uid, row, now)
    if gold:
        row.update(gold_cook_date=now, gold_cook_times=row["gold_cook_times"] + 1)
    else:
        row["cook_date"] = now
        if row["cook_times"] < int(_conf(world)["cook_times_per_day"]):
            row["cook_times"] += 1
        else:
            row["cook_accumulate"] -= 1
    daytask.notify(world, uid, daytask.KITCHEN_PRODUCE)
    active.add_times(world, uid, active.COOK)
    from . import festival

    festival.add_point(world, uid, festival.COOK)
    task.notify_operate(world, uid, OPERATE_KITCHEN_PRODUCE)
    stock = row["va_kitchen_info"]["stock"]
    stock.setdefault(dish_id, {"num": 0, "id": dish_id})["num"] += num
    return num


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {**row, "va_kitchen_info": {"stock": row["va_kitchen_info"]["stock"]}}


# -- RPC methods ----------------------------------------------------------------------------------------------------
@rpc("kitchen.getUserKitchenInfo")
def get_user_kitchen_info(session: Session, uid: Any = 0) -> Any:
    world, me = session.world, _uid(session)
    target = int(uid) or me
    row = load(world, target, own=target == me)
    return "err" if row is None else _public(row)


@rpc("kitchen.getUserOrderInfo")
def get_user_order_info(session: Session, uid: Any) -> Any:
    world, me = session.world, _uid(session)
    target = int(uid) or me
    row = load(world, target, own=target == me)
    if row is None:
        return "err"
    result = {k: v for k, v in row.items() if k != "va_kitchen_info"}
    result["kitchen_Lv"] = sailboat.cabin_level(world, target, sailboat.KITCHEN)
    return result


@rpc("kitchen.cook")
def cook(session: Session, dish_id: Any, critical: Any) -> dict[str, Any]:
    world, uid, dish_id, critical = session.world, _uid(session), int(dish_id), bool(critical)
    row = _own(world, uid)
    now = int(time.time())
    if row["cook_cd_time"] > now:
        raise RpcError("fake", "cooking cooldown")
    if row["cook_times"] >= int(_conf(world)["cook_times_per_day"]) and row["cook_accumulate"] <= 0:
        raise RpcError("fake", "no cooking left today")
    _cook(world, uid, row, dish_id, critical, gold=False)
    row["cook_cd_time"] = now + int(_conf(world)["cook_cd_up"])
    user.add_resource(world, uid, "gold_num", -(CRITICAL_GOLD if critical else 0))
    user.add_resource(world, uid, "belly_num", -int(_dish(world, dish_id)["base_value"]))
    save(world, row)
    return _public(row)


def _gold_price(done: int, times: int, critical: bool) -> int:
    """``__checkCookGold``"""
    gold = 0
    for _ in range(times):
        gold += next(cost for limit, cost in COOK_COST if done < limit)
        done += 1
    return gold + (CRITICAL_GOLD * times if critical else 0)


@rpc("kitchen.goldCook")
def gold_cook(session: Session, dish_id: Any, critical: Any) -> dict[str, Any]:
    result: dict[str, Any] = gold_cook_by_times(session, dish_id, critical, 1)
    return result


@rpc("kitchen.goldCookByTimes")
def gold_cook_by_times(session: Session, dish_id: Any, critical: Any, times: Any) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    dish_id, critical, times = int(dish_id), bool(critical), int(times)
    if times <= 0:
        raise RpcError("fake", "no times")
    row = _own(world, uid)
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    if row["gold_cook_times"] + times > int(world.table("VIP")[vip].get("cook_max_time") or 0):
        raise RpcError("fake", "gold cooking limit")
    gold = _gold_price(row["gold_cook_times"], times, critical)
    if int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) < gold:
        raise RpcError("fake", "not enough gold")
    for _ in range(times):
        _cook(world, uid, row, dish_id, critical, gold=True)
    user.add_resource(world, uid, "gold_num", -gold)
    save(world, row)
    return {"gold": gold, "info": _public(row)}


@rpc("kitchen.sell")
def sell(session: Session, dish_id: Any) -> int:
    world, uid, dish_id = session.world, _uid(session), int(dish_id)
    row = _own(world, uid)
    stocked = row["va_kitchen_info"]["stock"].get(dish_id)
    if stocked is None:
        raise RpcError("fake", f"no dish {dish_id} in stock")
    belly = sell_belly(world, uid, [stocked])
    user.add_resource(world, uid, "belly_num", belly)
    stocked["num"] = 0
    save(world, row)
    return belly


@rpc("kitchen.getCDTime")
def get_cd_time(session: Session, kind: Any) -> int:
    row = _own(session.world, _uid(session))
    return max(int(row[f"{_kind(kind)}_cd_time"]) - int(time.time()), 0)


def _kind(kind: Any) -> str:
    if kind not in ("cook", "order"):
        raise RpcError("fake", f"no cooldown {kind}")
    return str(kind)


@rpc("kitchen.clearCDByGold")
def clear_cd_by_gold(session: Session, kind: Any) -> int | str:
    world, uid, kind = session.world, _uid(session), _kind(kind)
    row = _own(world, uid)
    now = int(time.time())
    gold: int = math.ceil(max(int(row[f"{kind}_cd_time"]) - now, 0) / int(_conf(world)[f"gold_per_{kind}_cd"]))
    if gold <= 0:
        return 0
    if not user.add_resource(world, uid, "gold_num", -gold):
        return "err"
    row[f"{kind}_cd_time"] = now
    save(world, row)
    return gold


@rpc("kitchen.placeOrder")
def place_order(session: Session, target_uid: Any, dish_id: Any) -> Any:
    """Order a dish at another player's kitchen: both earn belly."""
    world, uid, target, dish_id = session.world, _uid(session), int(target_uid), int(dish_id)
    dish = _dish(world, dish_id)
    if target == uid or not switch.is_open(world, uid, SWITCH_ORDER_LIST):
        raise RpcError("fake", "cannot order here")
    groups = [int(user.get_fields(world, u, ["group_id"])["group_id"]) for u in (target, uid)]
    if groups[0] != groups[1]:
        raise RpcError("fake", "not the same camp")
    theirs, mine = load(world, target, own=False), _own(world, uid)
    if theirs is None or theirs["lv"] < int(dish["need_lv"]):
        raise RpcError("fake", "their cook cannot make this dish")
    conf = _conf(world)
    if theirs["be_order_times"] >= int(conf["be_orders_per_day"]):
        return "err"
    if mine["order_times"] >= int(conf["orders_per_day"]) and mine["order_accumulate"] <= 0:
        raise RpcError("fake", "no orders left")
    now = int(time.time())
    if mine["order_cd_time"] > now:
        raise RpcError("fake", "order cooldown")
    kitchen_lv = sailboat.cabin_level(world, target, sailboat.KITCHEN)
    if kitchen_lv <= 0 or kitchen_lv < int(dish["need_lv"]):
        raise RpcError("fake", "their kitchen is too small")
    num = _sample(dish["critical_cook_num_weights"])
    price = sell_belly(world, uid, [{"id": dish_id, "num": num}], owner=target)
    their_belly = math.floor(price * int(conf["be_order_coefficient"]) / PERCENT)
    my_belly = math.floor(price * int(conf["order_coefficient"]) / PERCENT)
    theirs["be_order_times"] += 1
    save(world, theirs)
    mine.update(order_date=now, order_cd_time=now + int(conf["order_cd_up"]))
    if mine["order_times"] < int(conf["orders_per_day"]):
        mine["order_times"] += 1
    else:
        mine["order_accumulate"] -= 1
    save(world, mine)
    user.add_resource(world, target, "belly_num", their_belly)
    user.add_resource(world, uid, "belly_num", my_belly)
    task.notify_operate(world, uid, OPERATE_ORDER)
    active.add_times(world, uid, active.ORDER)
    from . import festival

    festival.add_ex_point(world, uid, festival.EX_ORDER)
    from . import mail

    mail.send_system(world, target, mail.BOAT_BEING_ORDER_SUCCESS, [mail.template_user(world, uid), their_belly])
    other = world.session_of(target)
    if other is not None:
        other.values.setdefault("push.pending", []).append(
            (PUSH_BE_ORDER, {"beOrderTimes": theirs["be_order_times"], "getBelly": their_belly}))
    return {"cdTime": mine["order_cd_time"], "targetUserBeOrderTimes": theirs["be_order_times"],
            "userBelly": my_belly, "targetUserBelly": their_belly, "num": num, "ordertimes": mine["order_times"],
            "orderAcc": mine["order_accumulate"]}
