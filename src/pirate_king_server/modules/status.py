"""Read-only calls the client makes right after login, for systems not ported yet.

The client drops an answer whose ``err`` is not ``ok`` without telling whatever waits for it, so every one of these
needs a real answer or parts of the screen never fill in (the belly and gold bar, the campaign's formation).
Each answers as rpcfw did for a character who has not used the system yet, creating the same default row where
rpcfw did; the systems themselves (achievements, pets, guild skills, the reward events...) are not ported.
"""

from __future__ import annotations

import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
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


# -- achievements (``module/achievements``): none is earned yet ------------------------------------------------
@rpc("achievements.getKeepOnlineAchievements")
def keep_online_achievements(session: Session) -> list[Any]:
    """``EnAchievements::notify(KEEP_ONLINE_TIME)``: the achievements earned by this; none, as achievements are not
    ported."""
    return []


@rpc("achievements.getLastOnlineAchievements")
def last_online_achievements(session: Session) -> list[Any]:
    return []


@rpc("achievements.getNameList")
def achievement_name_list(session: Session) -> list[dict[str, Any]]:
    """``AchievementsLogic::getNameList``: the character's titles (``t_user_title``, status 1) still in date."""
    now = int(time.time())
    titles = session.world.table("TITLE")
    rows = session.world.database.select("t_user_title", ["title_id", "is_show", "get_time"],
                                         [("uid", "=", _uid(session)), ("status", "=", 1)])
    kept = []
    for row in rows:
        last = int((titles.get(int(row["title_id"])) or {}).get("last_time") or 0)
        if last == 0 or int(row["get_time"]) + last > now:
            kept.append(row)
    return kept


def _achievements(session: Session) -> list[dict[str, Any]]:
    return session.world.database.select("t_user_achieve", ["achieve_id", "is_show", "is_get", "get_time", "va_a_info"],
                                         [("uid", "=", _uid(session)), ("status", "=", 1)])


@rpc("achievements.getAchievementPoints")
def achievement_points(session: Session) -> int:
    achieve = session.world.table("ACHIEVE")
    return sum(int((achieve.get(int(a["achieve_id"])) or {}).get("score") or 0)
               for a in _achievements(session) if int(a["is_get"]))


@rpc("achievements.getShowAchievements")
def show_achievements(session: Session) -> list[dict[str, Any]]:
    return [a for a in _achievements(session) if int(a["is_show"]) and int(a["is_get"])]


@rpc("achievements.getAchievementsByIDs")
def achievements_by_ids(session: Session, ids: Any) -> list[dict[str, Any]]:
    wanted = {int(i) for i in (ids.values() if isinstance(ids, dict) else ids or [])}
    return [a for a in _achievements(session) if int(a["achieve_id"]) in wanted]


@rpc("achievements.getLatestAchievements")
def latest_achievements(session: Session, num: Any) -> list[dict[str, Any]]:
    if int(num) <= 0:
        raise RpcError("fake", f"bad number {num}")
    hidden = session.world.table("OPEN_PRIZE").get("achieve_list") or {}
    hidden_ids = {int(v) for v in (hidden.values() if isinstance(hidden, dict) else hidden)}
    got = [a for a in _achievements(session) if int(a["is_get"]) and int(a["achieve_id"]) not in hidden_ids]
    return got[: int(num)]


@rpc("achievements.getAchievementsPointsByType")
def achievement_points_by_type(session: Session) -> dict[int, int]:
    achieve = session.world.table("ACHIEVE")
    points: dict[int, int] = {}
    for a in _achievements(session):
        if int(a["is_get"]):
            data = achieve.get(int(a["achieve_id"])) or {}
            kind = int(data.get("major_type") or 0)
            points[kind] = points.get(kind, 0) + int(data.get("score") or 0)
    return points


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


@rpc("festival.getFestivalUserInfo")
def festival_user_info(session: Session) -> Any:
    """``Festival::getFestivalUserInfo``: the card-flipping chances of the festival running now (``JIERIHUODONG``);
    False when none runs (the last one ended in 2024). The flipping itself is not ported."""
    world, uid = session.world, _uid(session)
    now = time.strftime("%Y%m%d%H%M%S")
    festival = next((f for f in world.table("JIERIHUODONG").values()
                     if str(f["festival_begin_date"]) <= now <= str(f["festival_end_date"])), None)
    if festival is None:
        return False
    if int(festival["festival_flopcard_onoff"] or 0) != 1:
        return {"times": 0, "point": 0}
    stamp = int(time.time())
    row = _get_or_insert(world, "t_festival", ["times", "point", "update_time"], [("uid", "=", uid)],
                         {"uid": uid, "times": 0, "point": 0, "update_time": stamp, "exchange_point": 0,
                          "exchange_point_gold": 0, "exchange_point_spend": 0, "exchange_gold": 0,
                          "exchange_point_time": stamp, "status": 1})
    if not is_same_day(int(row["update_time"]), 14400):  # FestivalConf::REFRESH_TIME
        world.database.update("t_festival", {"times": 0, "point": 0, "update_time": stamp}, [("uid", "=", uid)])
        return {"times": 0, "point": 0}
    earned = int(row["point"]) // max(1, int(festival["festival_flopcard_point"] or 1))
    return {"times": max(0, earned - int(row["times"])), "point": int(row["point"])}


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


@rpc("festival.getFeedbackUserInfo")
def festival_feedback(session: Session) -> list[Any]:
    return []


@rpc("taskfight.getInfo")
def taskfight_info(session: Session) -> list[Any]:
    return []


@rpc("retrieve.getInfo")
def retrieve_info(session: Session) -> list[Any]:
    return []


@rpc("worldpeak.getUserPeakInfo")
def user_peak_info(session: Session) -> None:
    return None  # an empty method in rpcfw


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
    levels = dict(row["va_level"] or {})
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
@rpc("reward.getGiftInfo")
def gift_info(session: Session) -> list[Any]:
    """``RewardGiftLogic::getArr``: the gift events running now (``REWARD_GIFT``; the only one ended in 2024).
    🧪 an event running now would need ``RewardGiftLogic`` ported."""
    now = time.time()
    running = [g for g in session.world.table("REWARD_GIFT").values() if int(g["begin"]) < now < int(g["end"])]
    if running:
        raise RpcError("fake", "reward gift events are not ported")
    return []


def _holiday_event(world: World, now: int) -> int:
    """``getValidGiftId``: the ``REWARD_SUMMER`` event running today, else 0."""
    weekday = time.localtime(now).tm_wday + 1
    for eid, data in world.table("REWARD_SUMMER").items():
        days = data.get("weekdays") or {}
        if int(data["begin"]) < now < int(data["end"]) and weekday in {int(d) for d in days.values()}:
            return int(eid)
    return 0


def _holidays_row(world: World, uid: int) -> tuple[int, dict[str, Any]]:
    event = _holiday_event(world, int(time.time()))
    fields = ["begin_time", "end_time", "accumulate_time", "va_rewardInfo"]
    row = dict(_get_or_insert(world, "t_reward_summerholidays", fields, [("uid", "=", uid), ("id", "=", event)],
                              {"uid": uid, "id": event, "begin_time": int(time.time()), "end_time": 0,
                               "accumulate_time": 0, "va_rewardInfo": []}))
    row["va_rewardInfo"] = [int(v) for v in (row["va_rewardInfo"].values() if isinstance(row["va_rewardInfo"], dict)
                                             else row["va_rewardInfo"] or [])]
    return event, row


def _holiday_config(world: World, event: int) -> dict[str, Any]:
    config = world.table("REWARD_SUMMER").get(event)
    if not config:  # rpcfw failed here too: no event runs (the last one ended in 2024)
        raise RpcError("fake", "no holiday event runs now")
    result: dict[str, Any] = config
    return result


@rpc("reward.holidaysReward")
def holidays_reward(session: Session, step: Any) -> dict[str, Any]:
    """``RewardHolidaysLogic::holidaysReward``: one of the event's 5 gifts (the client counts the online time)."""
    from . import reward

    world, uid = session.world, _uid(session)
    event, row = _holidays_row(world, uid)
    config, step = _holiday_config(world, event), int(step)
    if step in row["va_rewardInfo"] or step not in config["prize"]:
        raise RpcError("fake", f"holiday gift {step} taken or unknown")
    got = reward.reward_by_id(world, uid, int(config["prize"][step]), True)
    row["va_rewardInfo"].append(step)
    world.database.update("t_reward_summerholidays", {"va_rewardInfo": row["va_rewardInfo"]},
                          [("uid", "=", uid), ("id", "=", event)])
    return got


@rpc("reward.allHolidaysReward")
def all_holidays_reward(session: Session) -> list[dict[str, Any]]:
    """``allHolidaysReward``: the gifts not taken yet at once, for ``allGold[gifts taken]`` gold (🧪 refused without
    the gold; rpcfw gave them anyway)."""
    from . import reward, user

    world, uid = session.world, _uid(session)
    event, row = _holidays_row(world, uid)
    config = _holiday_config(world, event)
    gold = int(dict(config["allGold"]).get(len(row["va_rewardInfo"])) or 0)
    if gold and not user.add_resource(world, uid, "gold_num", -gold):
        raise RpcError("fake", "not enough gold")
    got = [reward.reward_by_id(world, uid, int(prize), True) for step, prize in dict(config["prize"]).items()
           if int(step) not in row["va_rewardInfo"]]
    world.database.update("t_reward_summerholidays", {"va_rewardInfo": [0, 1, 2, 3, 4]},
                          [("uid", "=", uid), ("id", "=", event)])
    return got


@rpc("reward.getHolidaysInfo")
def holidays_info(session: Session) -> dict[str, Any]:
    """``RewardHolidaysLogic::getHolidaysInfo``: online time during the holiday event (``REWARD_SUMMER``; none runs
    now, which rpcfw stored under id 0)."""
    world, uid = session.world, _uid(session)
    now = int(time.time())
    weekday = time.localtime(now).tm_wday + 1
    event = 0
    for eid, data in world.table("REWARD_SUMMER").items():
        days = data.get("weekdays") or {}
        if int(data["begin"]) < now < int(data["end"]) and weekday in {int(d) for d in days.values()}:
            event = int(eid)
            break
    fields = ["begin_time", "end_time", "accumulate_time", "va_rewardInfo"]
    where = [("uid", "=", uid), ("id", "=", event)]
    row = _get_or_insert(world, "t_reward_summerholidays", fields, where,
                         {"uid": uid, "id": event, "begin_time": now, "end_time": 0, "accumulate_time": 0,
                          "va_rewardInfo": []})
    if int(row["begin_time"]) and int(row["end_time"]):
        row["accumulate_time"] = int(row["accumulate_time"]) + int(row["end_time"]) - int(row["begin_time"])
        row.update(begin_time=now, end_time=0)
        world.database.update("t_reward_summerholidays", row, where)
    elif not int(row["begin_time"]) and not int(row["end_time"]):
        row["begin_time"] = now
        world.database.update("t_reward_summerholidays", row, where)
    return {"begin_time": row["begin_time"], "accumulate_time": row["accumulate_time"],
            "va_rewardInfo": row["va_rewardInfo"] or []}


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


# -- mount decorations: needed before the hero list counts as loaded (haki: ``haki.py``) ---------------------------
@rpc("horsedecoration.getInfo")
def horse_decoration_info(session: Session) -> dict[str, Any]:
    """``HorseDecorationLogic::getInfo``: the mount decorations (``t_horse_decoration``), six empty slots at first."""
    world, uid = session.world, _uid(session)
    default = {"uid": uid, "resource": 0, "va_info": {
        "collection": [], "refreshinfo": {"old_attr": [], "new_attr": []},
        "suitposition": {pos: {"itemid": 0, "level": 0} for pos in range(1, 7)}}}
    return _get_or_insert(world, "t_horse_decoration", ["resource", "va_info"], [("uid", "=", uid)], default)


# -- payment and world boss timing ------------------------------------------------------------------------------
@rpc("user.isGetPayReward")
def is_get_pay_reward(session: Session) -> dict[str, int]:
    """``User::isGetPayReward``: no top-up is ever made on this server, so ``is_pay`` is 0 and the reward is the
    stored ``va_user.pay_reward`` (0 unless set)."""
    from . import user

    va_user = user.get_fields(session.world, _uid(session), ["va_user"])["va_user"] or {}
    return {"is_pay": 0, "reward": int(va_user.get("pay_reward") or 0)}


@rpc("user.getSecondPayInfo")
def get_second_pay_info(session: Session) -> dict[str, int]:
    """rpcfw answered this constant: the second top-up reward is taken."""
    return {"is_getreward": 1}


@rpc("boss.getBossOffset")
def get_boss_offset(session: Session) -> int:
    """``GameConf::BOSS_OFFSET`` (0 for every server)."""
    return 0
