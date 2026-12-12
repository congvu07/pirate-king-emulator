"""Calls the client makes right after login whose systems are small, stubs in rpcfw, or not ported.

The client drops an answer whose ``err`` is not ``ok`` without telling whatever waits for it, so every one of these
needs a real answer or parts of the screen never fill in (the belly and gold bar, the campaign's formation).
Each answers as rpcfw did for a character who has not used the system yet, creating the same default row where
rpcfw did. Systems ported since (pets, charity, festival, payback...) moved to their own modules.
"""

from __future__ import annotations

import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import DAY_OFFSET, game_date, is_same_day
from ..world import World


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _get_or_insert(world: World, table: str, fields: list[str], where: list[Any],
                   default: dict[str, Any]) -> dict[str, Any]:
    row = world.database.select_one(table, fields, where)
    if row is None:
        world.database.insert(table, default)
        row = world.database.select_one(table, fields, where)
        assert row is not None
    return row


# -- small systems -----------------------------------------------------------------------------------------------
@rpc("payback.getCurAvailablePayBackIds")
def payback_ids(session: Session) -> dict[int, Any]:
    """Compensation offers open now and not yet taken (``t_pay_back_info``); the server never adds any."""
    now = int(time.time())
    taken = {int(r["payback_id"]) for r in session.world.database.select(
        "t_pay_back_user", ["payback_id"], [("uid", "=", _uid(session))])}
    offers = session.world.database.select("t_pay_back_info", ["payback_id", "time_start", "time_end", "isopen",
                                                               "va_payback_info"], [])
    return {int(o["payback_id"]): o["va_payback_info"] for o in offers
            if int(o["isopen"]) and int(o["time_start"]) <= now <= int(o["time_end"])
            and int(o["payback_id"]) not in taken}


@rpc("mergeserver.getIsCompensation")
def merge_is_compensation(session: Session) -> int:
    """1: nothing to claim (this server was never merged)."""
    return 1


@rpc("mergeserver.getMergerServerTimes")
def merge_server_times(session: Session) -> str:
    return "err"


@rpc("gm.getInfoBeforeExit")
def info_before_exit(session: Session) -> list[Any]:
    return []


#: ``GameConf::SERVER_OPEN_YMD`` of this server (game 20002)
SERVER_OPEN_YMD = "20170901"


@rpc("luckypointer.getInfo")
def lucky_pointer_info(session: Session) -> dict[str, int]:
    """The lucky wheel was a stub in rpcfw: fixed numbers (``roll`` too)."""
    return {"freetimes": 10, "goldtimes": 2, "multiple": 3, "rewardid": 20009}


@rpc("luckypointer.roll")
def lucky_pointer_roll(session: Session) -> dict[str, Any]:
    from . import bag

    return {"needGold": 100, "reward": [{"id": 20009, "multiple": 2}, {"id": 20001, "multiple": 3}],
            "baginfo": bag.get_bag(session).update()}


@rpc("luckypointer.getRollLog")
def lucky_pointer_roll_log(session: Session) -> None:
    return None


#: (2017-01-25), so the shop never ran here


@rpc("taskfight.getInfo")
def taskfight_info(session: Session) -> list[Any]:
    return []


@rpc("retrieve.getInfo")
def retrieve_info(session: Session) -> list[Any]:
    return []


@rpc("worldpeak.getUserPeakInfo")
def user_peak_info(session: Session) -> None:
    return None  # an empty method in rpcfw


@rpc("elvessystem.getUserElvesInfo")
def user_elves_info(session: Session) -> list[Any]:
    return []  # a placeholder in rpcfw


@rpc("elvessystem.getCollectionInfo")
def elves_collection_info(session: Session) -> list[Any]:
    return []  # a placeholder in rpcfw


@rpc("mergeserver.getRewardLast")
def merge_reward_last(session: Session) -> dict[str, Any]:
    """``MergeServerLogic::getRewardLast``: this server was never merged (no ``MERGE_SERVER_OPEN_DATE``)."""
    return {"ret": "over", "res": {"reward": 3, "can": False}}


@rpc("mergeserver.Reward")
def merge_reward(session: Session) -> dict[str, Any]:
    """``MergeServerLogic::getReward``: never merged, nothing to take."""
    return {"ret": "over", "res": {"belly": 0, "execution": 0}}


@rpc("blood.getInfo")
def blood_info(session: Session) -> dict[str, Any]:
    """``Blood::getInfo``: rpcfw's fixed answer (the feature was never finished there)."""
    return {"max_lv": 0, "max_star": 0, "cur_star": 1000, "receive_count": 0, "already_buy_count": 0,
            "hids_mutil": [1], "hids_single": [2]}


@rpc("blood.create")
def blood_create(session: Session, enemy_id: Any, auto_start: Any = False, join_limit: Any = 0) -> str:
    """``Blood::create``: a team room as ``copy.createTeam`` makes (rpcfw asked no checks: the battle behind it was
    never finished)."""
    from . import group_battle

    if session.values.get(group_battle.SESSION_TEAM):
        return "err"
    session.values[group_battle.SESSION_TEAM] = {"room": int(enemy_id), "autoStart": bool(auto_start),
                                                 "limitType": int(join_limit or 0)}
    return "ok"


@rpc("blood.join")
def blood_join(session: Session, team_id: Any) -> str:
    """``Blood::join``: no other team exists to join (as ``copy.joinTeam``)."""
    return "err"


@rpc("boatbattle.boatBattleUserInfo")
def boat_battle_user_info(session: Session) -> dict[str, int]:
    return dict.fromkeys(("bestPassed", "bestScore", "totalPoint", "leftScore", "leftTimes", "buyTimes"), 1)  # rpcfw


@rpc("twelvemountain.getTwelveMountainInfo")
def twelve_mountain_info(session: Session) -> None:
    return None  # an empty method in rpcfw


@rpc("burningCrusade.getAutoFormationInfo")
def burning_crusade_auto_formation(session: Session) -> None:
    return None  # an empty method in rpcfw


@rpc("worldboat.getUserActiveInfo")
def world_boat_active_info(session: Session) -> list[Any]:
    return []  # a placeholder in rpcfw


@rpc("worldbullfightarena.getUserActiveInfo")
def bullfight_active_info(session: Session) -> list[Any]:
    return []  # a placeholder in rpcfw


@rpc("weekcard.getInfo")
def weekcard_info(session: Session) -> dict[str, Any]:
    return {"left": 0, "buytime": 0, "isbuyed": False, "isrewarded": False, "sum_gold": 0}


@rpc("guildskill.getAllGuildTechLv")
def all_guild_tech_lv(session: Session) -> dict[str, Any]:
    """``GuildSkillLogic::getAllGuildTechLv``: guild skill levels (those the main character's level opens start
    at 0), and the daily study count (up to 5, one more per day since)."""
    from . import user

    world, uid = session.world, _uid(session)
    fields = ["TechPoint", "times", "time", "va_level"]
    row = _get_or_insert(world, "t_guild_skill", fields, [("uid", "=", uid)],
                         {"uid": uid, "TechPoint": 0, "times": 5, "time": int(time.time()), "va_level": {}})
    # Stored rows come back with string keys ("20007"): without int keys the check below added each skill again,
    # and the client was sent the same skill twice ({"20007": 0, 20007: 0}).
    levels = {int(k): int(v) for k, v in (row["va_level"] or {}).items()}
    level = user.master_level(world, uid)
    for sid, data in world.table("GUILDBOSS_SKILL").items():
        if int(sid) not in levels and level >= int(data.get("openlevel") or 0):
            levels[int(sid)] = 0
    row["va_level"] = levels
    if int(row["times"]) <= 5 and not is_same_day(int(row["time"])):
        days = max(0, (int(time.time()) - int(row["time"])) // 86400)
        row["times"] = min(5, int(row["times"]) + days)
    world.database.update("t_guild_skill", row, [("uid", "=", uid)])
    return {"TechPoint": row["TechPoint"], "times": row["times"], "time": row["time"], "level": levels}


#: ``GuildSkillLogic::PurchaseTechPoint``: type -> (points, belly, gold); type 0 uses a daily belly purchase
TECH_POINT_PRICES = {0: (400, 500_000, 0), 1: (200, 0, 500), 2: (1200, 0, 2000), 3: (12000, 0, 20000)}


def _tech_row(session: Session) -> dict[str, Any]:
    row = all_guild_tech_lv(session)
    return {"TechPoint": int(row["TechPoint"]), "times": int(row["times"]), "time": int(row["time"]),
            "va_level": {int(k): int(v) for k, v in row["level"].items()}}


@rpc("guildskill.plusGuildTechLv")
def plus_guild_tech_lv(session: Session, skill_id: Any) -> dict[str, Any]:
    """``GuildSkillLogic::plusGuildTechLv``: one level for ``ST_LV[costid]``'s experience in tech points. 🧪 rpcfw
    checked nothing (points went negative, unopened or maxed skills failed in PHP); those are refused here."""
    world, uid, skill_id = session.world, _uid(session), int(skill_id)
    row = _tech_row(session)
    skill = world.table("GUILDBOSS_SKILL").get(skill_id)
    if skill is None or skill_id not in row["va_level"]:
        raise RpcError("fake", f"guild skill {skill_id} not open")
    cost = (world.table("ST_LV").get(int(skill["costid"])) or {}).get(row["va_level"][skill_id] + 1)
    if cost is None or row["TechPoint"] < int(cost["experience"]):
        raise RpcError("fake", f"guild skill {skill_id}: highest level or not enough points")
    row["TechPoint"] -= int(cost["experience"])
    row["va_level"][skill_id] += 1
    world.database.update("t_guild_skill", row, [("uid", "=", uid)])
    return {"TechPoint": row["TechPoint"], "times": row["times"], "time": row["time"],
            "allLV": {"level": row["va_level"]}}


@rpc("guildskill.getBellyPurchaseTimes")
def belly_purchase_times(session: Session) -> int:
    """``GuildSkillLogic::getBellyPurchaseTimes``"""
    return int(_tech_row(session)["times"])


@rpc("guildskill.PurchaseTechPoint")
def purchase_tech_point(session: Session, kind: Any) -> dict[str, Any]:
    """``GuildSkillLogic::PurchaseTechPoint``: 400 points for 500,000 belly (5 a day), or 200 / 1,200 / 12,000 for
    500 / 2,000 / 20,000 gold. 🧪 rpcfw never checked the belly, gold or purchases left; short ones are refused."""
    from . import user

    world, uid = session.world, _uid(session)
    price = TECH_POINT_PRICES.get(int(kind))
    if price is None:
        raise RpcError("fake", f"bad tech point purchase {kind}")
    points, belly, gold = price
    row = _tech_row(session)
    with world.database.transaction():
        if belly:
            if row["times"] <= 0:
                raise RpcError("fake", "no belly purchases left today")
            row["times"] -= 1
            row["time"] = int(time.time())
        if not user.add_resource(world, uid, "belly_num", -belly) or not user.add_resource(world, uid, "gold_num",
                                                                                            -gold):
            raise RpcError("fake", "not enough belly or gold")
        row["TechPoint"] += points
        world.database.update("t_guild_skill", row, [("uid", "=", uid)])
    return {"TechPoint": row["TechPoint"], "times": row["times"], "time": row["time"], "level": row["va_level"]}


#: ``WorldwarDef::SIGNUP`` / ``WORLD_ADVANCED_2``: the first and last stage of a cross-server war.
WW_SIGNUP, WW_LAST = 1, 14


@rpc("worldwar.getUserWorldWarInfo")
def user_world_war_info(session: Session) -> dict[str, Any]:
    """``WorldwarLogic::getUserWorldWarInfo``: the cross-server war row, and ``session``: the war running now, else
    the last one held (``WorldwarUtil::getSession(TRUE)``)."""
    world, uid = session.world, _uid(session)
    fields = ["uid", "win_team_lose_times", "lose_team_lose_times", "team", "cheer_uid", "cheer_uid_server_id",
              "cheer_time", "worship_times", "worship_time", "update_fmt_time", "sign_time", "sign_session",
              "group_prize_id", "group_prize_time", "world_prize_id", "world_prize_time"]
    default = {f: 0 for f in fields} | {"uid": uid, "cheer_uid_server_id": "0",
                                         "va_world_war": {"replay": [], "cheer": [], "fight_para": []}}
    row = _get_or_insert(world, "t_user_world_war", fields, [("uid", "=", uid)], default)
    now, last = int(time.time()), 0
    current = None
    for wid, war in world.table("WORLDWAR").items():
        stages = war["time"]
        if int(stages[WW_SIGNUP]["start"]) <= now <= int(stages[WW_LAST]["end"]):
            current = int(wid)
            break
        if now > int(stages[WW_LAST]["end"]):
            last = int(wid)
    # Not ported: clearing the cheer and replays when a new war's sign-up has begun.
    row["session"] = current if current is not None else last
    return row


# -- rewards (``module/reward``) -----------------------------------------------------------------------------------
#: 🧪 The holiday online gift as the client's ``summer_online_prize.xml`` has it (this server's own edit: "Lợi ích
#: hàng ngày của OP", every day from 2017 to 2099). The server's ``REWARD_SUMMER`` (Fridays / weekends, ended in 2024)
#: no longer matched it, so the client showed a gift the server refused. Step -> (seconds online today, reward id).
HOLIDAY_PRIZES = {0: (600, 806), 1: (1200, 807), 2: (1800, 808), 3: (2400, 809), 4: (3600, 810)}
#: gold to take every gift left at once, by gifts already taken
HOLIDAY_ALL_GOLD = {0: 10000, 1: 8000, 2: 6000, 3: 4000, 4: 2000}
#: the client counts the time itself; its clock may run a little ahead
HOLIDAY_SLACK = 30
HOLIDAY_TABLE = "t_reward_summerholidays"


def _holiday_event(world: World, now: int) -> int:
    """🧪 ``getValidGiftId``: the game day (``YYYYMMDD``, from 04:00) is the row id, so the gifts start over each day
    (rpcfw kept one row per event and never reset it)."""
    return int(game_date(now).replace("-", ""))


def _holidays_row(world: World, uid: int) -> tuple[int, dict[str, Any]]:
    """``getHolidaysInfo``: today's row; online time is counted from ``begin_time`` while online and kept in
    ``accumulate_time`` at logoff."""
    now = int(time.time())
    event = _holiday_event(world, now)
    fields = ["begin_time", "end_time", "accumulate_time", "va_rewardInfo"]
    where = [("uid", "=", uid), ("id", "=", event)]
    row = dict(_get_or_insert(world, HOLIDAY_TABLE, fields, where,
                              {"uid": uid, "id": event, "begin_time": now, "end_time": 0, "accumulate_time": 0,
                               "va_rewardInfo": []}))
    row["va_rewardInfo"] = [int(v) for v in (row["va_rewardInfo"].values() if isinstance(row["va_rewardInfo"], dict)
                                             else row["va_rewardInfo"] or [])]
    for key in ("begin_time", "end_time", "accumulate_time"):
        row[key] = int(row[key])
    if not row["begin_time"]:  # back after a logoff
        row.update(begin_time=now, end_time=0)
        world.database.update(HOLIDAY_TABLE, {"begin_time": now, "end_time": 0}, where)
    return event, row


def holidays_logoff(world: World, uid: int) -> None:
    """``RewardHolidaysLogic::logoff``: keep today's online time."""
    now = int(time.time())
    where = [("uid", "=", uid), ("id", "=", _holiday_event(world, now))]
    row = world.database.select_one(HOLIDAY_TABLE, ["begin_time", "accumulate_time"], where)
    if row is not None and int(row["begin_time"]):
        begin = max(int(row["begin_time"]), int(_day_start(now)))
        world.database.update(HOLIDAY_TABLE, {"accumulate_time": int(row["accumulate_time"]) + max(0, now - begin),
                                              "begin_time": 0, "end_time": 0}, where)


def _day_start(now: int) -> float:
    import datetime

    day = datetime.datetime.strptime(game_date(now), "%Y-%m-%d")
    return day.timestamp() + DAY_OFFSET


def _online_today(row: dict[str, Any]) -> int:
    running = max(0, int(time.time()) - int(row["begin_time"])) if row["begin_time"] else 0
    return int(row["accumulate_time"]) + running


@rpc("reward.holidaysReward")
def holidays_reward(session: Session, step: Any) -> dict[str, Any]:
    """``RewardHolidaysLogic::holidaysReward``: one of the day's 5 gifts. 🧪 It needs its online time (rpcfw left the
    count to the client)."""
    from . import reward

    world, uid = session.world, _uid(session)
    event, row = _holidays_row(world, uid)
    step = int(step)
    if step in row["va_rewardInfo"] or step not in HOLIDAY_PRIZES:
        raise RpcError("fake", f"holiday gift {step} taken or unknown")
    seconds, reward_id = HOLIDAY_PRIZES[step]
    if _online_today(row) + HOLIDAY_SLACK < seconds:
        raise RpcError("fake", f"holiday gift {step} needs {seconds} s online")
    got = reward.reward_by_id(world, uid, reward_id, True)
    row["va_rewardInfo"].append(step)
    world.database.update(HOLIDAY_TABLE, {"va_rewardInfo": row["va_rewardInfo"]},
                          [("uid", "=", uid), ("id", "=", event)])
    return got


@rpc("reward.allHolidaysReward")
def all_holidays_reward(session: Session) -> list[dict[str, Any]]:
    """``allHolidaysReward``: the gifts not taken yet at once, for ``allGold[gifts taken]`` gold (🧪 refused without
    the gold; rpcfw gave them anyway)."""
    from . import reward, user

    world, uid = session.world, _uid(session)
    event, row = _holidays_row(world, uid)
    left = [step for step in HOLIDAY_PRIZES if step not in row["va_rewardInfo"]]
    if not left:
        raise RpcError("fake", "every holiday gift is taken")
    gold = HOLIDAY_ALL_GOLD.get(len(row["va_rewardInfo"]), 0)
    if gold and not user.add_resource(world, uid, "gold_num", -gold):
        raise RpcError("fake", "not enough gold")
    got = [reward.reward_by_id(world, uid, HOLIDAY_PRIZES[step][1], True) for step in left]
    world.database.update(HOLIDAY_TABLE, {"va_rewardInfo": sorted(HOLIDAY_PRIZES)},
                          [("uid", "=", uid), ("id", "=", event)])
    return got


@rpc("reward.getHolidaysInfo")
def holidays_info(session: Session) -> dict[str, Any]:
    """``RewardHolidaysLogic::getHolidaysInfo``: today's online time and gifts taken."""
    _, row = _holidays_row(session.world, _uid(session))
    return {"begin_time": row["begin_time"], "accumulate_time": row["accumulate_time"],
            "va_rewardInfo": row["va_rewardInfo"]}


@rpc("reward.getSignInfo")
def sign_info(session: Session) -> dict[str, Any]:
    """``RewardSignLogic::get`` (``reward/rewardSign``): the daily sign-in row; ``out_of_date`` outside its event."""
    world, uid = session.world, _uid(session)
    events = world.table("REWARD_SIGN")
    first_id = next(iter(events))
    steps = len(events[first_id]["reward_id"])
    fields = ["sign_time", "step", "id", "upgrade_time"]
    row = _get_or_insert(world, "t_reward_sign", fields, [("uid", "=", uid)],
                         {"uid": uid, "sign_time": int(time.time()) - 86400, "step": steps, "id": int(first_id),
                          "upgrade_time": 0})
    event = events.get(int(row["id"])) or {}
    now = time.time()
    ok = bool(event) and int(event["begin"]) <= now <= int(event["end"])
    return {"ret": "ok" if ok else "out_of_date", "res": row}


#: ``RewardGoldConf::$REWARD_GOLD_NUM``
REWARD_GOLD_NUM = [100000, 0, 0]


@rpc("reward.getRewardGoldInfo")
def reward_gold_info(session: Session) -> dict[str, Any]:
    """``RewardGoldLogic::get``: the online gold gift's progress (``over`` once every step is taken)."""
    world, uid = session.world, _uid(session)
    row = _get_or_insert(world, "t_reward_gold", ["reward_time", "step"], [("uid", "=", uid)],
                         {"uid": uid, "reward_time": 0, "step": 0})
    return {"ret": "over" if int(row["step"]) >= len(REWARD_GOLD_NUM) else "ok", "res": row}


# -- payment and world boss timing ------------------------------------------------------------------------------
@rpc("user.isGetPayReward")
def is_get_pay_reward(session: Session) -> dict[str, int]:
    return pay_reward(session.world, _uid(session))


def pay_reward(world: World, uid: int) -> dict[str, int]:
    """``User::isGetPayReward``: ``is_pay`` once the character has a top-up (``t_bbpay_gold``; the website's
    exchange makes them); the reward is the stored ``va_user.pay_reward`` (0 unless set)."""
    from . import user

    paid = world.database.conn.execute("SELECT 1 FROM t_bbpay_gold WHERE uid = ? LIMIT 1", (uid,)).fetchone()
    va_user = user.get_fields(world, uid, ["va_user"])["va_user"] or {}
    return {"is_pay": 1 if paid else 0, "reward": int(va_user.get("pay_reward") or 0)}


@rpc("user.getSecondPayInfo")
def get_second_pay_info(session: Session) -> dict[str, int]:
    """rpcfw answered this constant: the second top-up reward is taken."""
    return {"is_getreward": 1}


#: ``PayBackDef::PAYBACK_RET_STATUS_*``
PAYBACK_OK, PAYBACK_ERR_ARG, PAYBACK_TIMEOUT, PAYBACK_GOT = 1, -1, -2, -3
#: ``PayBackDef::PAYBACK_TYPE_CROSS_SERVER``: belly and experience are per character level
PAYBACK_TYPE_CROSS_SERVER = 1
#: payback key -> ``t_user`` column (``execution`` goes through ``add_execution``)
_PAYBACK_COLUMNS = {"belly": "belly_num", "experience": "experience_num", "gold": "gold_num",
                    "prestige": "prestige_num", "execution": ""}


def _merge_payback(world: World, uid: int, offers: list[dict[str, Any]]) -> dict[str, Any]:
    """``PaybackLogic::mergePayBackInfo``: the offers' amounts added up, items by template."""
    from . import user

    merged: dict[str, Any] = {}
    for offer in offers:
        va = dict(offer["va_payback_info"] or {})
        cross = int(va.get("type") or 0) == PAYBACK_TYPE_CROSS_SERVER
        for key, value in va.items():
            if key in _PAYBACK_COLUMNS:
                amount = int(value) * (user.master_level(world, uid) if cross and key in ("belly", "experience")
                                       else 1)
                if amount > 0:
                    merged[key] = merged.get(key, 0) + amount
            elif key == "item_ids":
                items = merged.setdefault(key, {})
                for template_id, num in dict(value or {}).items():
                    items[int(template_id)] = items.get(int(template_id), 0) + int(num)
    return merged


@rpc("payback.executeAllPayBack")
def execute_all_pay_back(session: Session, payback_ids: Any) -> dict[str, Any]:
    """``PayBack::executeAllPayBack``: claim the compensation offers asked for that are open and not taken, all at
    once. They are marked taken first (as rpcfw: even if the bag cannot hold the items); items go to the bag or the
    temporary bag, those that fit in neither are lost. Offers are rows of ``t_pay_back_info`` (rpcfw's admin
    tools added them; this server has none of its own)."""
    from . import bag, item, user

    world, uid = session.world, _uid(session)
    ids = [int(v) for v in (payback_ids.values() if isinstance(payback_ids, dict) else payback_ids or [])]
    if not ids:
        return {"ret_status": PAYBACK_ERR_ARG}
    taken = {int(r["payback_id"]) for r in world.database.select("t_pay_back_user", ["payback_id"],
                                                                 [("uid", "=", uid)])}
    wanted = [i for i in ids if i not in taken]
    if not wanted:
        return {"ret_status": PAYBACK_GOT}
    now = int(time.time())
    offers = world.database.select("t_pay_back_info", ["payback_id", "va_payback_info"], [
        ("payback_id", "IN", wanted), ("time_start", "<=", now), ("time_end", ">=", now), ("isopen", ">", 0)])
    if not offers:
        return {"ret_status": PAYBACK_TIMEOUT}
    for offer in offers:
        world.database.insert("t_pay_back_user", {"uid": uid, "payback_id": int(offer["payback_id"]),
                                                  "time_execute": now})
    merged = _merge_payback(world, uid, offers)
    result: dict[str, Any] = {key: 0 for key in _PAYBACK_COLUMNS} | {"baginfo": []}
    for key, column in _PAYBACK_COLUMNS.items():
        if key in merged:
            if column:
                user.add_resource(world, uid, column, merged[key])
            else:
                user.add_execution(world, uid, merged[key])
            result[key] = merged[key]
    if merged.get("item_ids"):
        the_bag = bag.Bag(world, uid)
        full = False
        for item_id in item.add_many(world, merged["item_ids"], uid):
            if full or not the_bag.add_item(item_id, True):
                full = True
                item.delete(world, item_id)
        result["baginfo"] = the_bag.update()
    result["ret_status"] = PAYBACK_OK
    return result


@rpc("mergeserver.getCompensation")
def merge_compensation(session: Session) -> list[Any]:
    """``MergeServerLogic::getCompensation``: nothing (this server was never merged with another)."""
    return []


# -- calls rpcfw left as fixed answers ------------------------------------------------------------------------------
@rpc("change.changeMasterHeroHtid")
def change_master_hero_htid(session: Session, *_: Any) -> dict[str, str]:
    """rpcfw changed nothing."""
    return {"error": "ok"}


@rpc("change.changeName")
def change_name(session: Session, *_: Any) -> None:
    """rpcfw's body was empty."""
    return None


@rpc("tehuishop.getInitInfo")
def tehuishop_init_info(session: Session) -> list[Any]:
    return []


@rpc("tehuishop.buy")
def tehuishop_buy(session: Session, *_: Any) -> list[str]:
    return ["bag"]


@rpc("pachinko.getUserPachinkoInfo")
def pachinko_info(session: Session) -> dict[str, int]:
    return {"coins": 1, "gold_play_times": 2, "inner_circle": 3}


@rpc("pachinko.play")
def pachinko_play(session: Session, *_: Any) -> dict[str, Any]:
    return {"bag": [], "id": 2}


@rpc("pachinko.showHand")
def pachinko_show_hand(session: Session, *_: Any) -> dict[str, Any]:
    return {"bag": [], "ids": [], "inner_circle": 1}


# -- guild war, team war: rpcfw's placeholders -----------------------------------------------------------------------
@rpc("worldteam.getTeamWarInfo")
def team_war_info(session: Session) -> list[Any]:
    """``WorldTeam``: a placeholder in rpcfw, answering nothing."""
    return []


@rpc("guildwar.getUserGuildWarInfo")
def guild_war_user_info(session: Session) -> dict[str, int]:
    """``GuildWar``: rpcfw's fixed answer (session 1, nothing done)."""
    return {"session": 1, "cheer_time": 0, "worship_times": 0, "worship_time": 0, "sign_time": 0,
            "world_prize_id": 0, "update_fmt_time": 0, "world_prize_time": 0, "is_player": 1, "cheer_guild_id": 0,
            "cheer_guild_server_id": 0, "fight_force": 0, "max_win_times": 0, "max_win_time": 0,
            "send_prize_time": 0}


@rpc("guildwar.getGuildWarInfoByID")
def guild_war_info_by_id(session: Session, *_: Any) -> list[Any]:
    return []
