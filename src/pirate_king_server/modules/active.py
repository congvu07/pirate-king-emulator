"""Daily activity points (``rpcfw/module/active``, ``t_active``).

Doing a feature a number of times a day (``ACTIVE_DEGREE[type].times``) earns its points; points open the five prize
boxes of ``ACTIVE_PRIZE`` (only the first four can be taken: ``ActiveDef::$CASE_INDEX`` has four bits). Everything
starts over at 04:00. Opened by switch 39 (``SwitchDef::ACTIVE_DEGREE``)."""

from __future__ import annotations

import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import bag, switch, user

TABLE = "t_active"
SWITCH_ACTIVE_DEGREE = 39
REFRESH_TIME = 14400
CASE_INDEX = [1, 2, 4, 8]

# ActiveDef
SAIL, COOK, ORDER, DAY_TASK, SALARY, SLAVE, REINFORCE, ELITE_COPY, EXPLORE, ARENA = 2, 3, 4, 5, 6, 7, 8, 9, 10, 11
ROB, PORT_ATK, DONATE, RESOURCE, TALKS, TREASURE, SMELTING, RAPID, GOOD_WILL = 12, 13, 14, 15, 16, 17, 18, 19, 20
ASTRO_EXP, SOUL_GOLD = 22, 23

#: ``ActiveConf::$ACT_NAME``: type -> counter (a column of ``t_active``, else a key of ``va_active_info``)
ACT_NAME = {2: "sail_times", 3: "cook_times", 4: "order_times", 5: "day_task_times", 6: "fetch_salary",
            7: "play_slave_times", 8: "reinforce_times", 9: "elite_atk_times", 10: "explore_times",
            11: "arena_times", 12: "rob_times", 13: "port_atk_times", 14: "donate_times", 15: "resource_times",
            16: "talks_times", 17: "treasure_times", 18: "smelting_times", 19: "hero_rapid_times",
            20: "goodwill_gift_times", 22: "astro_exp_times", 23: "gold_soul_times", 24: "impel_prize_times",
            25: "card_salary_times", 26: "bejeweled_times", 27: "summon_crystal", 28: "allblue_collect_times",
            29: "cruise_times", 30: "haki_times", 31: "dailyworship_times", 32: "reforceworldboat_times",
            33: "buyguildtechpoint_times", 34: "buyelementpoint_times", 35: "allblue_catchfish_times",
            36: "elves_feed", 37: "tm_get_hero_income"}
ACT_INDEX = {name: t for t, name in ACT_NAME.items()}

COLUMNS = ["sail_times", "cook_times", "copy_atk_times", "elite_atk_times", "conquer_times", "port_atk_times",
           "arena_times", "play_slave_times", "order_times", "hero_rapid_times", "day_task_times", "fetch_salary",
           "reinforce_times", "explore_times", "treasure_times", "smelting_times", "talks_times", "resource_times",
           "donate_times", "rob_times", "goodwill_gift_times", "prized_num"]
FIELDS = ["uid", *COLUMNS, "update_time", "va_active_info", "status"]


def _save(world: World, info: dict[str, Any]) -> None:
    info["update_time"] = int(time.time())
    world.database.update(TABLE, {k: v for k, v in info.items() if k not in ("uid", "point")},
                          [("uid", "=", info["uid"])])


def load(world: World, uid: int) -> dict[str, Any]:
    """``MyActive``: the row (made when the switch is open), cleared on a new day (``checkAllTimes``)."""
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        if not switch.is_open(world, uid, SWITCH_ACTIVE_DEGREE):
            raise RpcError("fake", "activity points are not open")
        row = {"uid": uid, **dict.fromkeys(COLUMNS, 0), "update_time": int(time.time()), "va_active_info": {},
               "status": 1}
        world.database.insert(TABLE, row)
    info = dict(row)
    info["va_active_info"] = dict(info["va_active_info"] or {})
    if not is_same_day(int(info["update_time"]), REFRESH_TIME):
        info.update(dict.fromkeys(COLUMNS, 0))
        info["va_active_info"] = dict.fromkeys(info["va_active_info"], 0)
        _save(world, info)
    return info


def add_times(world: World, uid: int, kind: int) -> None:
    """``EnActive::add*Times``: one more of ``kind`` today, up to what earns its points."""
    if not switch.is_open(world, uid, SWITCH_ACTIVE_DEGREE):
        return
    degree = world.table("ACTIVE_DEGREE").get(kind)
    if degree is None:
        return
    info = load(world, uid)
    name = ACT_NAME[kind]
    holder = info if name in info else info["va_active_info"]
    if int(holder.get(name, 0)) < int(degree["times"]):
        holder[name] = int(holder.get(name, 0)) + 1
        _save(world, info)


def points(world: World, info: dict[str, Any]) -> int:
    """``calculateActivePoint``: the points of every counter that reached its times."""
    degrees = world.table("ACTIVE_DEGREE")
    total = 0
    for counters in (info, info["va_active_info"]):
        for name, times in counters.items():
            kind = ACT_INDEX.get(name)
            if kind in degrees and int(times) >= int(degrees[kind]["times"]):
                total += int(degrees[kind]["point"])
    return total


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


@rpc("active.getActiveInfo")
def get_active_info(session: Session) -> dict[str, Any]:
    info = load(session.world, _uid(session))
    info["point"] = points(session.world, info)
    return info


@rpc("active.fetchPrize")
def fetch_prize(session: Session, case_id: Any) -> Any:
    """``ActiveLogic::fetchPrize``: open a prize box. Answers the bag changes, or ``err``."""
    world, uid, case_id = session.world, _uid(session), int(case_id)
    if case_id < 0:
        raise RpcError("fake", "bad prize")
    info = get_active_info(session)
    prize = world.table("ACTIVE_PRIZE").get(case_id)
    if (case_id >= len(CASE_INDEX) or not prize or int(prize["point"]) > info["point"]
            or int(info["prized_num"]) & CASE_INDEX[case_id]):
        return "err"
    the_bag = bag.Bag(world, uid)
    with world.database.transaction():
        if int(prize["item_num"]) and not the_bag.add_by_template(int(prize["item_id"]), int(prize["item_num"])):
            return "err"
        level = user.master_level(world, uid)
        user.add_resource(world, uid, "belly_num", int(prize["lv_belly"]) * level)
        user.add_resource(world, uid, "gold_num", int(prize["gold"]))
        user.add_resource(world, uid, "experience_num", int(prize["lv_experience"]) * level)
        user.add_resource(world, uid, "prestige_num", int(prize["prestige"]))
        info["prized_num"] = int(info["prized_num"]) + CASE_INDEX[case_id]
        _save(world, info)
    return the_bag.update()
