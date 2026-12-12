"""The captain's room (``rpcfw/module/captain``): sailing out for belly.

Sailing (switch 37) costs one of the day's sails (10 more each game day from 04:00, at most 30 kept) and brings
belly: ``(240 × captain's room level + 50 × the sailor rooms' levels + port bonus) × port modulus × (1 + trade
room level × 0.5 % + port bonus %) × festival bonus``. With some luck (10 % plus 0.15 % per cash room level above
the main character's level) it also brings gold, and 40 % of the time a question is met at sea; its answer gives
belly, gold, sails, experience, prestige or blood. Sailing for gold costs gold by the day's count (VIP limit).

The harbour's voyage bonuses apply (none before the first move to another town). A sail sometimes gives the
character's guild the same belly for its tech (``GuildLogic::exploreAddBelly``; ``guildBelly`` is 0 either way, as
in rpcfw); answers can add cooks (``EnKitchen::subCookTimes``); sails count for daily quests, activity, festival
points and achievements.
"""

from __future__ import annotations

import math
import random
import time
from datetime import datetime
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import days_between, is_same_day
from ..world import World
from . import active, sailboat, switch, task, user

TABLE = "t_captain"
FIELDS = ["uid", "sail_times", "sail_date", "cd_time", "fatigue", "gold_sail_times", "gold_sail_date",
          "question_id", "va_sail_info"]
#: ``SwitchDef::SAIL`` / ``TaskOperateType::SAIL``
SWITCH_SAIL, OPERATE_SAIL = 37, 6
#: ``CaptainConf``
SAIL_COST = {2: 1, 3: 2, 4: 3, 5: 4, 6: 5, 7: 6, 8: 7, 9: 8, 10: 9, 31: 10, 51: 25, 101: 50, 999999: 100}
REFRESH_TIME = 14400
PERCENT = 10000
MAX_QUESTION_NUM = 30
SAILOR_ROOMS = range(sailboat.SAILOR_01, sailboat.SAILOR_01 + 10)
#: ``QUESTION`` reward kinds
PAY_BELLY, PAY_GOLD, PAY_SAIL_TIMES, PAY_COOK_TIMES, PAY_EXPERIENCE, PAY_PRESTIGE, PAY_BLOOD = 1, 2, 3, 5, 6, 7, 8


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _questions(row: dict[str, Any]) -> dict[int, int]:
    va = row["va_sail_info"] if isinstance(row["va_sail_info"], dict) else {}
    ids = va.get("question_ids") or {}
    return {int(k): int(v) for k, v in (ids.items() if isinstance(ids, dict) else enumerate(ids))}


def load(world: World, uid: int, now: int | None = None) -> dict[str, Any]:
    """``MyCaptain``: the row (created with the ship), with the day's sails and an expired cooldown brought up to
    date (saved when a new day began, as rpcfw did)."""
    now = int(time.time()) if now is None else now
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        sailboat.boat(world, uid, now)  # rpcfw's captain row exists from the ship's creation on
        row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
        assert row is not None
    row["va_sail_info"] = {"question_ids": _questions(row)}
    if int(row["cd_time"]) <= now:
        row["cd_time"] = now
    room = world.table("CAPTAIN_ROOM")
    new_day = False
    if not is_same_day(int(row["sail_date"]), REFRESH_TIME, now):
        gained = int(room["sail_times_base"]) * days_between(int(row["sail_date"]), REFRESH_TIME, now)
        row["sail_times"] = min(int(row["sail_times"]) + gained, int(room["sail_times_max"]))
        row["sail_date"], new_day = now, True
    if not is_same_day(int(row["gold_sail_date"]), REFRESH_TIME, now):
        row["gold_sail_date"], row["gold_sail_times"], new_day = now, 0, True
    if new_day:
        save(world, row)
    return row


def save(world: World, row: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: v for k, v in row.items() if k != "uid"}, [("uid", "=", row["uid"])])


def festival_override(world: World, key: str = "festival_sail_reward", now: float | None = None) -> float:
    """``EnFestival::getOverRide``: 1 + the running festival's bonus (``JIERIHUODONG``), 1 outside festivals."""
    now = time.time() if now is None else now
    for festival in world.table("JIERIHUODONG").values():
        begin = datetime.strptime(str(festival["festival_begin_date"]), "%Y%m%d%H%M%S").timestamp()
        end = datetime.strptime(str(festival["festival_end_date"]), "%Y%m%d%H%M%S").timestamp()
        if begin <= now <= end:
            return 1 + int(festival.get(key) or 0) / PERCENT
    return 1.0


def sail_belly(world: World, captain_lv: int, sailor_lv: int, trade_lv: int, port_id: int = 0) -> int:
    """``CaptainLogic::getSailBelly``, with the harbour's voyage bonuses and modulus (none without a harbour); the
    merged-server bonus is 1 (this server was never merged)."""
    from . import port

    modulus, modify, percent = PERCENT, 0, 0
    if port_id:
        attrs = port.port_attrs(world, port_id)
        modulus = port.port_modulus(world, port_id)
        modify, percent = attrs[port.ATTR_VOYAGE_MODIFY], attrs[port.ATTR_VOYAGE_BELLY_PERCENT]
    belly = ((int(world.table("CAPTAIN_ROOM")["sail_belly_base"]) * captain_lv
              + int(world.table("SAILOR_ROOM")["sail_belly_base"]) * sailor_lv + modify)
             * (modulus / PERCENT)
             * (1 + int(world.table("TRADE_ROOM")["sail_belly_percent"]) * trade_lv / PERCENT + percent / PERCENT)
             * festival_override(world))
    return math.floor(belly)


def sail_gold(world: World, cash_lv: int, user_lv: int) -> int:
    """``getSailGold``: a chance of gold, better with the cash room above the main character's level."""
    weight = (int(world.table("CAPTAIN_ROOM")["sail_gold_base"])
              + int(world.table("CASH_ROOM")["sail_gold_wight"]) * (cash_lv - user_lv))
    if weight <= 0 or random.randint(0, PERCENT) >= weight:
        return 0
    gold = 0
    for level, num in sorted((int(k), int(v)) for k, v in world.table("CASH_ROOM")["sail_gold_lvs"].items()):
        if cash_lv < level:
            break
        gold = num
    return gold


def encounter(world: World, row: dict[str, Any]) -> Any:
    """``encounter``: 40 % of the time a question from the bag (kept, at most 30; the 31st replaces the
    first); returns the kept question ids, or 0 for none."""
    bag_ = world.table("Q_BAG")[int(world.table("CAPTAIN_ROOM")["answer_id"])]
    roll, miss, count = random.randint(0, PERCENT - 1), int(bag_["miss_wight"]), int(bag_["q_count"])
    if roll < miss:
        return 0
    index = min(math.floor((roll - miss) / ((PERCENT - miss) / count)), count - 1)
    qid = int(bag_["q_id"][index])
    ids = row["va_sail_info"]["question_ids"]
    if len(ids) < MAX_QUESTION_NUM:
        ids[max(ids, default=-1) + 1] = qid
    else:
        ids[0] = qid
    return dict(ids)


def _sail(world: World, uid: int, row: dict[str, Any]) -> tuple[int, int, int | None, Any]:
    ship = sailboat.boat(world, uid)
    cabins = ship["va_boat_info"]["cabin_id_lv"]

    def level(cabin: int) -> int:
        return int(cabins.get(cabin, {}).get("level") or 0)

    question = encounter(world, row)
    gold = sail_gold(world, level(sailboat.CASH_ROOM), user.master_level(world, uid))
    from . import port

    belly = sail_belly(world, level(sailboat.CAPTAIN_ROOM), sum(level(c) for c in SAILOR_ROOMS),
                       level(sailboat.TRADE_ROOM), port.port_of(world, uid))
    from . import achievements

    achievements.notify(world, uid, achievements.SAIL_BELLY, belly)
    guild_belly = None
    if random.randint(0, PERCENT) < int(world.table("CAPTAIN_ROOM")["sail_guild_sc_wight"]):  # giveGuildBelly
        from . import guild

        guild.explore_add_belly(world, uid, belly)  # the guild's tech gets as much as the sail paid
        guild_belly = 0  # rpcfw answered 0 whether or not there was a guild
    task.notify_operate(world, uid, OPERATE_SAIL)
    from . import daytask

    daytask.notify(world, uid, daytask.SAIL)
    active.add_times(world, uid, active.SAIL)
    from . import festival

    festival.add_point(world, uid, festival.SAIL)
    return gold, belly, guild_belly, question


# -- RPC methods ----------------------------------------------------------------------------------------------------
@rpc("captain.getUserCaptainInfo")
def get_user_captain_info(session: Session) -> dict[str, Any]:
    return load(session.world, _uid(session))


@rpc("captain.sail")
def sail(session: Session) -> Any:
    """Sail out with one of the day's sails."""
    world, uid = session.world, _uid(session)
    if not switch.is_open(world, uid, SWITCH_SAIL):
        raise RpcError("fake", "sailing is not open")
    now = int(time.time())
    row = load(world, uid, now)
    if int(row["sail_times"]) <= 0 or int(row["cd_time"]) > now:
        return "err"
    cd_time = now + int(world.table("CAPTAIN_ROOM")["sail_cd_up"])
    row["cd_time"] = cd_time
    gold, belly, guild_belly, question = _sail(world, uid, row)
    user.add_resource(world, uid, "gold_num", gold)
    user.add_resource(world, uid, "belly_num", belly)
    row["sail_date"], row["sail_times"] = now, int(row["sail_times"]) - 1
    save(world, row)
    return {"q_id": question, "guildBelly": guild_belly, "gold": gold, "belly": belly, "cd_time": cd_time}


@rpc("captain.sailByGold")
def sail_by_gold(session: Session) -> Any:
    """Sail out for gold: the n-th of the day costs ``SAIL_COST`` (1 gold for the first, up to 100)."""
    world, uid = session.world, _uid(session)
    if not switch.is_open(world, uid, SWITCH_SAIL):
        raise RpcError("fake", "sailing is not open")
    row = load(world, uid)
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    done = int(row["gold_sail_times"])
    if done >= int(world.table("VIP")[vip]["sail_max_time"]):
        raise RpcError("fake", "no gold sailing left today")
    cost = 0
    for times, price in SAIL_COST.items():
        cost = price
        if done + 1 < times:
            break
    if int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) < cost:
        return "err"
    gold, belly, guild_belly, question = _sail(world, uid, row)
    user.add_resource(world, uid, "gold_num", gold - cost)
    user.add_resource(world, uid, "belly_num", belly)
    row["gold_sail_date"], row["gold_sail_times"] = int(time.time()), done + 1
    save(world, row)
    return {"q_id": question, "guildBelly": guild_belly, "gold": gold, "belly": belly}


@rpc("captain.getCDTime")
def get_cd_time(session: Session) -> int:
    """``CaptainLogic::getCdEndTime``: when the sailing cooldown ends (now when there is none)."""
    return int(load(session.world, _uid(session))["cd_time"])


@rpc("captain.clearCDByGold")
def clear_cd_by_gold(session: Session) -> Any:
    """End the cooldown: one gold per started ``gold_per_cd`` seconds."""
    world, uid = session.world, _uid(session)
    now = int(time.time())
    row = load(world, uid, now)
    gold = math.ceil(max(int(row["cd_time"]) - now, 0) / int(world.table("CAPTAIN_ROOM")["gold_per_cd"]))
    if gold <= 0:
        return 0
    if not user.add_resource(world, uid, "gold_num", -gold):
        return "err"
    row["cd_time"] = now
    save(world, row)
    return gold


@rpc("captain.answer")
def answer(session: Session, question_id: Any, choose_id: Any, index: Any) -> str:
    """Answer a question met at sea; the choice's reward (some multiplied by the main character's level)."""
    world, uid = session.world, _uid(session)
    row = load(world, uid)
    ids = row["va_sail_info"]["question_ids"]
    qid, choice, slot = int(question_id), int(choose_id), int(index)
    if ids.get(slot) != qid:
        raise RpcError("fake", f"question {qid} is not at {slot}")
    option = (world.table("QUESTION").get(qid) or {}).get(choice)
    if option is None:
        raise RpcError("fake", f"question {qid} has no choice {choice}")
    kind, value = int(option.get(0) or 0), int(option.get(1) or 0)
    if int(option.get(2) or 0) == 1:
        value *= user.master_level(world, uid)
    columns = {PAY_BELLY: "belly_num", PAY_GOLD: "gold_num", PAY_EXPERIENCE: "experience_num",
               PAY_PRESTIGE: "prestige_num"}
    if kind in columns:
        user.add_resource(world, uid, columns[kind], value)
    elif kind == PAY_SAIL_TIMES:
        row["sail_times"] = min(int(row["sail_times"]) + value, int(world.table("CAPTAIN_ROOM")["sail_times_max"]))
    elif kind == PAY_BLOOD:
        user.add_blood_package(world, uid, value)
    elif kind == PAY_COOK_TIMES:
        from . import kitchen

        kitchen.add_cook_times(world, uid, value)
    del ids[slot]
    save(world, row)
    return "ok"
