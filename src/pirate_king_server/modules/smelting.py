"""Smelting (``rpcfw/module/smelting``, "装备制作"): ten smeltings make a ring or a cloak of the quality gathered.

* A smelting (``smeltingOnce``) of a ring (1) or a cloak (2) costs belly (500) or, at VIP levels that open them,
  gold (``VIP.gold_smelt_open``: more base quality), and adds quality: the base, the hired craftsmen's bonuses, and
  on a critical (15 %, plus craftsmen) 15 % more. A lucky one (4 %) does not use up one of the day's smeltings
  (50 a day, saved up to ``TOP_LIMIT`` 5 = 120 more). After 10, ``getSmeltingItem`` makes the item from the
  ``RING`` / ``CLOAK`` drop of the quality reached and gives red / purple stars by quality
  (``SCORE_EXCHANGE.grade_integral``), spent on items with ``integralExchange``.
* Craftsmen (``ARTIFICER``, one of each type, a better one replacing a worse) come by chance with a smelting
  (12 %, plus craftsmen) or for gold (``inviteArtificer``: ``VIP.artificer_times_gold`` a day); they all leave
  every 3 days (``refreshArtificer``, from 04:00 on the first day: kept in ``t_global`` row 1).
* ``smeltingAll`` (VIP ``smelting_all`` or level 85) smelts and makes items until the day's smeltings run out.

🧪 Quality is stored as a whole number (rpcfw's MySQL column rounded the critical's fractions). The craftsmen's
3-day timer is rolled forward when read. Made and exchanged items are announced; smelting counts for
activity and festival points.
"""

from __future__ import annotations

import math
import random
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import days_between, is_same_day
from ..world import World
from . import achievements, active, bag, item, switch, task, user

TABLE = "t_smelting"
FIELDS = ["uid", "smelt_times", "smelt_accumulate", "last_smelt_time", "cd_time", "gold_artificer_times",
          "gold_artificer_time", "artificer_time", "smelt_times_1", "quality_1", "smelt_times_2", "quality_2",
          "va_smelt_info"]

# SmeltingConf
REFRESH_TIME = 14400
LITTLE_WHITE_PERCENT = 10000
TYPE_BELLY, TYPE_RING, TYPE_CLOAK = 0, 1, 2
COLOR_RED, COLOR_PURPLE = 1, 2
MAX_SMELTING_TIMES = 10
ARTIFICER_SQ_NO = 1
NEXT_REFRESH_TIME = 259200
SWITCH_EQUIPMENT = 26
OPERATE_ARMING_PRODUCE = 18
TOP_LIMIT_SMELTING = 5


def _roll() -> int:
    """``rand(0, LITTLE_WHITE_PERCENT)``"""
    return random.randint(0, LITTLE_WHITE_PERCENT)


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _conf(world: World) -> dict[str, Any]:
    return dict(world.table("SMELTING"))


# -- the craftsmen's departure (server-wide) -------------------------------------------------------------------------
def artificer_times(world: World, now: int | None = None) -> tuple[int, int]:
    """``refreshArtificer``: (when the craftsmen last left, when they leave next), rolled forward to ``now``."""
    now = int(time.time()) if now is None else now
    db = world.database
    row = db.select_one("t_global", ["value_1", "value_2"], [("sq_id", "=", ARTIFICER_SQ_NO)])
    if row is None:
        day = time.localtime(now)
        leave = int(time.mktime((day.tm_year, day.tm_mon, day.tm_mday, 4, 0, 0, 0, 0, -1)))
        if leave > now:  # before 04:00 they last left yesterday, not later today
            leave -= 86400
        refresh = leave + NEXT_REFRESH_TIME
        db.insert("t_global", {"sq_id": ARTIFICER_SQ_NO, "value_1": leave, "value_2": refresh, "value_3": 0,
                               "module_name": "smelting"})
    else:
        leave, refresh = int(row["value_1"]), int(row["value_2"])
    if refresh <= now:
        while refresh <= now:
            leave, refresh = refresh, refresh + NEXT_REFRESH_TIME
        db.update("t_global", {"value_1": leave, "value_2": refresh}, [("sq_id", "=", ARTIFICER_SQ_NO)])
    return leave, refresh


# -- the character's row ---------------------------------------------------------------------------------------------
def smelts_a_day(world: World, uid: int) -> int:
    """``getUserSmeltingTimes``"""
    level = user.master_level(world, uid)
    for entry in _conf(world)["lv_smelt_times"].values():
        if level < int(entry["lv"]):
            return int(entry["times"])
    return 0


def load(world: World, uid: int, now: int | None = None) -> dict[str, Any]:
    """``MySmelting``: the row (made once equipment making is open), with the day's resets applied (kept when the
    row is next saved) and the craftsmen gone if they left since they came."""
    now = int(time.time()) if now is None else now
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid), ("status", "!=", 0)])
    if row is None:
        if not switch.is_open(world, uid, SWITCH_EQUIPMENT):
            raise RpcError("fake", "equipment making is not open")
        row = {"uid": uid, "smelt_times": 0, "smelt_accumulate": 0, "last_smelt_time": now, "cd_time": 0,
               "gold_artificer_times": 0, "gold_artificer_time": 0, "artificer_time": 0, "smelt_times_1": 0,
               "quality_1": 0, "smelt_times_2": 0, "quality_2": 0,
               "va_smelt_info": {"artificers": [], "integral": {"red": 0, "purple": 0}}}
        world.database.insert(TABLE, {**row, "status": 1})
    info: dict[str, Any] = {k: int(v) for k, v in row.items() if k != "va_smelt_info"}
    va = dict(row["va_smelt_info"] or {})
    if "artificers" not in va:  # addKeyForArtificers: old rows held only the craftsmen
        va = {"integral": {"red": 0, "purple": 0}, "artificers": list(va.values())}
    va["artificers"] = [dict(a) for a in (va["artificers"].values() if isinstance(va["artificers"], dict)
                                          else va["artificers"])]
    va["integral"] = {"red": int(va["integral"]["red"]), "purple": int(va["integral"]["purple"])}
    info["va_smelt_info"] = va
    # getUserArtificers
    leave, _ = artificer_times(world, now)
    if info["artificer_time"] and info["artificer_time"] < leave:
        va["artificers"] = []
    # getTodaySmeltTimes
    if not is_same_day(info["gold_artificer_time"], REFRESH_TIME, now):
        info.update(gold_artificer_time=now, gold_artificer_times=0)
    if not is_same_day(info["last_smelt_time"], REFRESH_TIME, now):
        days = days_between(info["last_smelt_time"], REFRESH_TIME, now) - 1
        num = smelts_a_day(world, uid)
        info["smelt_accumulate"] += num - info["smelt_times"] + days * num
        cap = int(world.table("TOP_LIMIT")[TOP_LIMIT_SMELTING]) - num
        info["smelt_accumulate"] = min(info["smelt_accumulate"], cap)
        info.update(last_smelt_time=now, smelt_times=0)
    return info


def save(world: World, info: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: info[k] for k in FIELDS[1:]}, [("uid", "=", info["uid"])])


def smelts_left(world: World, info: dict[str, Any]) -> int:
    return smelts_a_day(world, info["uid"]) - int(info["smelt_times"]) + int(info["smelt_accumulate"])


def _counters(item_type: int) -> tuple[str, str]:
    if item_type == TYPE_RING:
        return "smelt_times_1", "quality_1"
    if item_type == TYPE_CLOAK:
        return "smelt_times_2", "quality_2"
    raise RpcError("fake", f"bad item type {item_type}")


@rpc("smelting.getSmeltingInfo")
def get_smelting_info(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    result = {k: v for k, v in info.items() if k != "smelt_times"}
    result["last_smelt_times"] = smelts_left(world, info)
    result["artificer_leave_time"] = artificer_times(world)[1]
    return result


# -- smelting --------------------------------------------------------------------------------------------------------
def _new_artificer(world: World, info: dict[str, Any]) -> int:
    """``__checkGetArtificer``: a craftsman the character lacks (by level weights, then his own weight)."""
    hired = info["va_smelt_info"]["artificers"]
    table = world.table("ARTIFICER")
    level_weights = {int(k): {"lv": int(v["lv"]), "weight": int(v["weight"])}
                     for k, v in _conf(world)["art_lv_weight"].items()}
    for artificer in hired:
        for bonus in table[int(artificer["id"])]["new_art_wights"].values():
            lv = int(bonus["lv"])
            if lv:
                level_weights.setdefault(lv, {"lv": lv, "weight": 0})["weight"] += int(bonus["weight"])
    level = user.master_level(world, info["uid"])
    candidates = []
    for art in table.values():
        if int(art["need_lv"]) > level:
            continue
        if any(int(art["id"]) == int(h["id"]) or (int(art["type"]) == int(h["type"]) and int(art["lv"]) <= int(h["lv"]))
               for h in hired):
            continue
        candidates.append({"id": int(art["id"]), "type": int(art["type"]), "lv": int(art["lv"]),
                           "weight": int(art["weight"])})
    if not candidates:
        return 0
    max_lv = max(c["lv"] for c in candidates)
    levels = {lv: w for lv, w in level_weights.items() if lv <= max_lv and any(c["lv"] == lv for c in candidates)}
    lv = levels[item.weighted_sample(levels, 1, replace=False)[0]]["lv"]
    pool = {i: c for i, c in enumerate(candidates) if c["lv"] == lv}
    chosen = pool[item.weighted_sample(pool, 1, replace=False)[0]]
    # addNewArtificer: one of each type
    info["artificer_time"] = int(time.time())
    same = next((h for h in hired if int(h["type"]) == chosen["type"]), None)
    if same is not None:
        same.update(id=chosen["id"], lv=chosen["lv"])
    else:
        hired.append({"id": chosen["id"], "type": chosen["type"], "lv": chosen["lv"]})
    achievements.notify(world, info["uid"], achievements.ARTIFICER_NUM, len(hired))
    return int(chosen["id"])


def _smelt_once(world: World, uid: int, kind: int, item_type: int) -> dict[str, Any] | str:
    """``smeltingOnce``"""
    level = user.master_level(world, uid)
    conf = _conf(world)
    base = next((b for b in conf["belly_smelt_bases"].values() if int(b["lv"]) > level), None)
    if base is None:
        raise RpcError("fake", "no smelting at this level")
    quality = float(base["base"])
    fields = user.get_fields(world, uid, ["vip", "belly_num", "gold_num"])
    if kind == TYPE_BELLY:
        price, column = int(base["belly"]), "belly_num"
    else:
        opened = dict(world.table("VIP")[int(fields["vip"])]["gold_smelt_open"] or {}).get(kind)
        if not opened:
            raise RpcError("fake", f"gold smelting {kind} not open")
        price, column = int(opened["gold"]), "gold_num"
        quality += int(opened["base"])
    if price > int(fields[column]):
        return "err"
    info = load(world, uid)
    if info["cd_time"] > time.time() or smelts_left(world, info) <= 0:
        raise RpcError("fake", "cannot smelt now")
    times_key, quality_key = _counters(item_type)
    if info[times_key] >= MAX_SMELTING_TIMES:
        raise RpcError("fake", "the item is ready")
    new_art, lucky = int(conf["drop_art_weight"]), int(conf["lucky"])
    critical, critical_ratio = int(conf["critical_base"]), int(conf["critical_ratio_base"])
    for hired in info["va_smelt_info"]["artificers"]:
        art = world.table("ARTIFICER")[int(hired["id"])]
        quality += int(art["quality_low"]) + int(art["quality_high"])
        critical += int(art["critical_low"]) + int(art["critical_high"])
        new_art += int(art["new_artificer"])
        critical_ratio += int(art["critical_ratio"])
        lucky += int(art["lucky"])
    is_critical = _roll() <= critical
    if is_critical:
        quality *= 1 + critical_ratio / LITTLE_WHITE_PERCENT
    user.add_resource(world, uid, column, -price)
    info[times_key] += 1
    info[quality_key] = int(round(info[quality_key] + quality))
    is_lucky = _roll() <= lucky
    if not is_lucky:  # addSmeltingTimes
        info["last_smelt_time"] = int(time.time())
        if info["smelt_times"] < smelts_a_day(world, uid):
            info["smelt_times"] += 1
        else:
            info["smelt_accumulate"] -= 1
    art_id = _new_artificer(world, info) if _roll() < new_art else 0
    save(world, info)
    task.notify_operate(world, uid, OPERATE_ARMING_PRODUCE)
    achievements.notify(world, uid, achievements.SMELTING_QUALITY, info[quality_key])
    return {f"quality_{item_type}": quality, "isLucky": int(is_lucky), "artID": art_id, "isCritical": int(is_critical)}


@rpc("smelting.smeltingOnce")
def smelting_once(session: Session, kind: Any, item_type: Any) -> Any:
    return _smelt_once(session.world, _uid(session), int(kind), int(item_type))


def _make_item(world: World, uid: int, item_type: int) -> dict[str, Any]:
    """``getSmeltingItem``: the item of the quality gathered, stars, the cooldown."""
    info = load(world, uid)
    if info["cd_time"] > time.time():
        raise RpcError("fake", "cooling down")
    times_key, quality_key = _counters(item_type)
    if info[times_key] < MAX_SMELTING_TIMES:
        raise RpcError("fake", "not smelted enough")
    quality = info[quality_key]
    drop_id = 0
    for dropper in world.table("RING" if item_type == TYPE_RING else "CLOAK").values():
        drop_id = int(dropper["drop_id"])
        if int(dropper["quality_min"]) <= quality <= int(dropper["quality_max"]):
            break
    item_ids = bag.drop_items(world, drop_id, uid)
    if not item_ids:
        raise RpcError("fake", f"drop {drop_id} gave nothing")
    item_id = item_ids[0]
    row = item.get(world, item_id)
    assert row is not None
    the_bag = bag.Bag(world, uid)
    if not the_bag.add_item(item_id, True):
        item.delete(world, item_id)
        return {"itemInfo": "err", "cd_time": 0, "integral": []}
    item_info: Any = {"item": item.info(world, row), "bag": the_bag.update()}
    from . import chat_template

    chat_template.items_gained(world, uid, item_ids[:1], chat_template.MSG_SMELTING_ITEM)
    # getIntegral
    grade = {"type": COLOR_RED, "integral": 0}
    for entry in world.table("SCORE_EXCHANGE")["grade_integral"].values():
        if int(entry["value"]) > quality:
            break
        grade = entry
    from .copy import _festival_override

    integral = info["va_smelt_info"]["integral"]
    color = "red" if int(grade["type"]) == COLOR_RED else "purple"
    integral[color] += int(int(grade["integral"]) * _festival_override(world, f"festival_makeitem_{color}star"))
    info["cd_time"] = int(time.time()) + int(_conf(world)["cd_time"])
    info[times_key] = info[quality_key] = 0
    save(world, info)
    achievements.notify(world, uid, achievements.SMELTING_TIMES, 1)
    active.add_times(world, uid, active.SMELTING)
    from . import festival

    festival.add_ex_point(world, uid, festival.EX_SMELTING)
    return {"itemInfo": item_info, "cd_time": info["cd_time"], "integral": dict(integral)}


@rpc("smelting.getSmeltingItem")
def get_smelting_item(session: Session, item_type: Any) -> dict[str, Any]:
    return _make_item(session.world, _uid(session), int(item_type))


@rpc("smelting.smeltingAll")
def smelting_all(session: Session, kind: Any, item_type: Any) -> dict[str, Any]:
    """Smelt and make items until the day's smeltings or the money run out."""
    world, uid, kind, item_type = session.world, _uid(session), int(kind), int(item_type)
    fields = user.get_fields(world, uid, ["vip"])
    allowed = world.table("VIP")[int(fields["vip"])]["smelting_all"]
    if int(allowed["can"]) == 0 and user.master_level(world, uid) < int(allowed["lv"]):
        raise RpcError("fake", "smelting all is not open")
    times_key, _ = _counters(item_type)
    quality: float = 0
    lucky_times, art_ids = 0, list[int]()
    integral: Any = []
    items: dict[int, Any] = {}
    grids: dict[int, Any] = {}

    def answer() -> dict[str, Any]:
        return {"itemInfo": {"item": items, "bag": grids}, "integral": integral, "artIDs": art_ids,
                "luckyTimes": lucky_times, f"quality_{item_type}": quality}

    info = load(world, uid)
    while smelts_left(world, info) > 0:
        if info[times_key] >= MAX_SMELTING_TIMES:
            made = _make_item(world, uid, item_type)
            if made["itemInfo"] == "err":
                return answer()
            integral = made["integral"]
            got = made["itemInfo"]["item"]
            items[int(got["item_id"])] = {**got, "quality": quality}
            grids[int(got["item_id"])] = made["itemInfo"]["bag"]
            quality = 0
        else:
            once = _smelt_once(world, uid, kind, item_type)
            if once == "err":
                return answer()
            assert isinstance(once, dict)
            quality += once[f"quality_{item_type}"]
            lucky_times += once["isLucky"]
            if once["artID"]:
                art_ids.append(once["artID"])
        info = load(world, uid)
    return answer()


@rpc("smelting.inviteArtificer")
def invite_artificer(session: Session) -> Any:
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    fields = user.get_fields(world, uid, ["vip", "gold_num"])
    offer = world.table("VIP")[int(fields["vip"])]["artificer_times_gold"]
    if int(offer["times"]) == 0 or int(offer["times"]) <= info["gold_artificer_times"]:
        raise RpcError("fake", "no invitation left today")
    gold = int(offer["gold"])
    if gold > int(fields["gold_num"]):
        return "err"
    art_id = _new_artificer(world, info)
    if art_id:
        info["gold_artificer_times"] += 1
        info["gold_artificer_time"] = int(time.time())
        save(world, info)
        user.add_resource(world, uid, "gold_num", -gold)
    return art_id


@rpc("smelting.clearCDByGold")
def clear_cd_by_gold(session: Session) -> Any:
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    gold = math.ceil((info["cd_time"] - time.time()) / 60) * int(_conf(world)["gold_per_time"])
    if gold <= 0:
        return 0
    if not user.add_resource(world, uid, "gold_num", -gold):
        return "err"
    info["cd_time"] = 0
    save(world, info)
    return gold


@rpc("smelting.integralExchange")
def integral_exchange(session: Session, template_id: Any) -> Any:
    world, uid, template_id = session.world, _uid(session), int(template_id)
    if template_id <= 0:
        raise RpcError("fake", "bad item")
    config = world.table("SCORE_EXCHANGE")["exchange_ring_magic"].get(template_id)
    if not config:
        raise RpcError("fake", f"item {template_id} is not exchanged")
    info = load(world, uid)
    color = "red" if int(config["type"]) == COLOR_RED else "purple"
    if int(config["integral"]) > info["va_smelt_info"]["integral"][color]:
        raise RpcError("fake", "not enough stars")
    item_ids = item.add(world, template_id, 1, uid)
    the_bag = bag.Bag(world, uid)
    if not the_bag.add_item(item_ids[0]):
        item.delete(world, item_ids[0])
        return "err"
    info["va_smelt_info"]["integral"][color] -= int(config["integral"])
    save(world, info)
    from . import chat_template

    chat_template.items_gained(world, uid, item_ids[:1], chat_template.MSG_SMELTING_EXCHANGE_ITEM)
    return {"bag": the_bag.update(), "type": int(config["type"])}


def add_integral(world: World, uid: int, red: int, purple: int, festival: bool = True) -> None:
    """``EnSmelting::addIntegral`` / ``addIntegralWithoutFestival``"""
    if not switch.is_open(world, uid, SWITCH_EQUIPMENT):
        return
    from .copy import _festival_override

    info = load(world, uid)
    for color, value in (("red", red), ("purple", purple)):
        rate = _festival_override(world, f"festival_makeitem_{color}star") if festival else 1
        info["va_smelt_info"]["integral"][color] += int(value * rate)
    save(world, info)


@rpc("smelting.refreshArtificer")
def refresh_artificer(session: Session) -> None:
    """``Smelting::refreshArtificer`` (rpcfw's timer task, also sent by the client): the craftsmen's leaving time
    moves on by itself whenever it is read (``artificer_times``)."""
    artificer_times(session.world)
