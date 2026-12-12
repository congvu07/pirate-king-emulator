"""The daily arena tournament, "Olympics" (``rpcfw/module/olympic``; ``OLYMPIC``, ``OLYMPIC_PRIZE``, ``t_olympic``,
``t_olympic_log``, ``t_user_olympic``, the jackpot in ``t_global`` row 3).

Every day from 12:30 (``OlympicConf``): 5 minutes of sign-up, where 32 places (8 per camp and 8 neutral) are taken
by signing up on a free one or by beating its holder (``challenge``, a 30 s wait, ``clearCdByGold`` 1 gold a started
10 s); a minute's pause, in which the 32 are drawn into a bracket (``drawBlock``); then the knockout rounds (last 32,
16, quarters, semis, final; byes go through), fought by the server, the side with more fight force striking first.
Then the prizes (``OLYMPIC_PRIZE`` by the rank reached: belly and experience × level, gold, prestige, points; mails
1201-1206); those who cheered the champion (``cheer``: once a day, from the last 32 to the semis, ``cheer_belly`` ×
level, twice that into the jackpot) get the cheer prize (mail 1210); five cheerers drawn at random a lucky prize
(mail 1211). On Saturdays a sixth a super lucky prize (mail 1212), and the jackpot is shared out by points (mail
1213), which start again from 0.

rpcfw's crontab (``OlympicFinals.script.php``) runs here as each stage's work done on the first call after its time
(or by an asyncio timer), once a day each (``t_emu_meta``).
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
import time
from datetime import datetime
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import achievements, battle, chat_template, city, guild, item, mail, switch, user

TABLE, LOG_TABLE, USER_TABLE, GLOBAL_TABLE = "t_olympic", "t_olympic_log", "t_user_olympic", "t_global"
USER_FIELDS = ["uid", "cd_time", "integral", "integral_time", "cheer_times", "cheer_uid", "cheer_time", "va_olympic",
               "status"]
#: ``OlympicDef``
OUT_RANGE, SIGN_UP, FINAL_16_PER, FINAL_8_PER, FINAL_QUARTER, FINAL_SEMI, FINALS, AWARDS, REPLAY = range(1, 10)
DELAY = 99
DELAY_TIME = 60
CHAMPION, RUNNER_UP = 1, 2
SEA = (1, 2, 3)
NEXT = {2: 32, 3: 16, 4: 8, 5: 4, 6: 2, 7: 1}
STEP = {3: 2, 4: 4, 5: 8, 6: 16, 7: 32}
PRIZE_IDS = {32: 1, 16: 2, 8: 3, 4: 4, 2: 5, 1: 6}
OFF_SET = 10
NEUTRAL = 4
TEN_SEC = 10
GLOBAL_ID, GLOBAL_MODULE = 3, "olympic"
PLAYERS = 32
MIN_USER_LEVEL = 40
PERCENT = 10000
TYPE_CHEER, TYPE_WIN, TYPE_LUCKY, TYPE_CHEER_LUCKY = 1, 2, 3, 4
#: ``OlympicConf``
START_TIME = "123000"
LAST_TIMES = (300, 60, 300, 60, 60, 60, 60)
PERCENT_NUM = 2
HAPPY_WEEK = 6
CHEER_NEED_BELLY_RATE = 2
#: ``SwitchDef::ACTIVE``
SWITCH_ACTIVE = 21
#: ``ArenaConf::BATTLE_BJID`` / ``BATTLE_MUSIC_ID``, ``BattleType::OLYMPIC``
BATTLE_BG, BATTLE_MUSIC, BATTLE_TYPE = 31, 38, 12
#: ``MailTemplateID::CHANLLEDGE_*``
MAIL_TOP = {32: 1201, 16: 1202, 8: 1203, 4: 1204, 2: 1205, 1: 1206}
MAIL_CHEER_TOP1, MAIL_LUCKY, MAIL_SUPER_LUCKY, MAIL_PRIZE_POOL = 1210, 1211, 1212, 1213
PUSH_FIGHT, PUSH_INFO, PUSH_CHEER, PUSH_POOL, PUSH_INTEGRAL = ("re.olympic.fightResultInfo", "re.olympic.getFightInfo",
                                                               "re.olympic.cheerInfo", "re.challenge.freshPrizePool",
                                                               "re.challenge.freshIntegral")

_timer: dict[int, asyncio.TimerHandle] = {}


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _conf(world: World) -> Any:
    return world.table("OLYMPIC")


# -- the day's schedule -----------------------------------------------------------------------------------------------
def start_time(now: float) -> int:
    """Today's ``START_TIME`` (``GameConf::BOSS_OFFSET`` is 0)."""
    day = datetime.fromtimestamp(now)
    return int(day.replace(hour=int(START_TIME[:2]), minute=int(START_TIME[2:4]), second=int(START_TIME[4:]),
                           microsecond=0).timestamp())


def end_time(start: int, kind: int, delay: bool = False) -> int:
    """``OlympicUtil::getEndTime``"""
    return start + sum(LAST_TIMES[:kind + 1]) + (DELAY_TIME if delay else 0)


def stage(now: float | None = None) -> int:
    """``OlympicUtil::getNow``"""
    now = time.time() if now is None else now
    start = start_time(now)
    if now < start:
        return OUT_RANGE
    if now < end_time(start, 0) - 5:
        return SIGN_UP
    if end_time(start, 0) <= now < end_time(start, 0, True):
        return DELAY
    for kind, name in enumerate((FINAL_16_PER, FINAL_8_PER, FINAL_QUARTER, FINAL_SEMI, FINALS, AWARDS), start=1):
        if end_time(start, kind - 1, True) <= now < end_time(start, kind, True):
            return name
    return OUT_RANGE


def is_olympic_time(now: float | None = None) -> bool:
    """``EnOlympic::isOlympicTime``"""
    now = time.time() if now is None else now
    start = start_time(now)
    return start <= now <= end_time(start, 6, True)


def _ymd(now: float) -> int:
    return int(datetime.fromtimestamp(now).strftime("%Y%m%d"))


def _is_happy_day(now: float) -> bool:
    """``isHappyDay``: Saturday (``date('w')`` 6)."""
    return datetime.fromtimestamp(now).isoweekday() % 7 == HAPPY_WEEK


def _sign_up_end(now: float) -> int:
    return end_time(start_time(now), 0)


def _jobs(now: float) -> list[tuple[int, str, int]]:
    """rpcfw's crontab for today: (time, job, stage). 🧪 Each runs at its stage's start (the crontab's own times
    belong to an older schedule); the clearing half an hour before."""
    start = start_time(now)
    jobs = [(start - 1800, "clear", 0), (end_time(start, 0), "draw", 0)]
    jobs += [(end_time(start, kind - 1, True), "final", name)
             for kind, name in enumerate((FINAL_16_PER, FINAL_8_PER, FINAL_QUARTER, FINAL_SEMI, FINALS), start=1)]
    jobs += [(end_time(start, 5, True), "award", 0), (end_time(start, 6, True), "lucky", 0)]
    if _is_happy_day(now):
        jobs.append((end_time(start, 6, True) + 60, "jackpot", 0))
    return jobs


def _meta_key(now: float, job: str, kind: int) -> str:
    return f"olympic.{_ymd(now)}.{job}.{kind}"


def run_due(world: World, now: float | None = None) -> None:
    """The day's jobs whose time has come, in order; then the timer for the next."""
    now = time.time() if now is None else now
    conn = world.database.conn
    for at, job, kind in _jobs(now):
        if at > now:
            break
        key = _meta_key(now, job, kind)
        if conn.execute("SELECT 1 FROM t_emu_meta WHERE key = ?", (key,)).fetchone():
            continue
        with world.database.transaction():
            conn.execute("INSERT INTO t_emu_meta (key, value) VALUES (?, ?)", (key, str(int(now))))
            {"clear": _clear, "draw": _draw_block, "final": _start_finals, "award": _award_prizes,
             "lucky": _generate_lucky, "jackpot": _distribute_jackpot}[job](world, now, kind)
    _schedule(world, now)


def _schedule(world: World, now: float) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    old = _timer.pop(id(world), None)
    if old is not None:
        old.cancel()
    upcoming = [at for at, _job, _kind in _jobs(now) if at > now]
    tomorrow = start_time(now + 86400) - 1800
    _timer[id(world)] = loop.call_later((upcoming[0] if upcoming else tomorrow) - now + 1, _on_timer, world)


def _on_timer(world: World) -> None:
    _timer.pop(id(world), None)
    try:
        run_due(world)
    except Exception:  # noqa: BLE001 - a timer must not take the loop down; the job runs on the next call
        logging.getLogger(__name__).exception("Olympics job failed")


# -- the 32 places, the log and the jackpot ---------------------------------------------------------------------------
def _places(world: World) -> list[dict[str, int]]:
    """``getOlympicInfo`` (🧪 the 32 rows rpcfw's install made are made on first use)."""
    db = world.database
    if db.count(TABLE, [("status", "=", 0)]) != PLAYERS:
        for group_id in (*SEA, NEUTRAL):
            for index in range(8):
                if db.select_one(TABLE, ["uid"], [("sign_up_index", "=", index), ("group_id", "=", group_id)]) is None:
                    db.insert(TABLE, {"sign_up_index": index, "group_id": group_id, "uid": 0, "final_rank": 0,
                                      "status": 0})
    rows = db.conn.execute("SELECT sign_up_index, group_id, uid, final_rank FROM t_olympic WHERE status = 0 "
                           "ORDER BY sign_up_index, group_id").fetchall()
    return [{"sign_up_index": int(r[0]), "group_id": int(r[1]), "uid": int(r[2]), "final_rank": int(r[3])}
            for r in rows]


def _set_place(world: World, group_id: int, index: int, uid: int, rank: int) -> None:
    world.database.update(TABLE, {"uid": uid, "final_rank": rank}, [("sign_up_index", "=", index),
                                                                    ("group_id", "=", group_id)])


def _place_of(places: list[dict[str, int]], uid: int) -> dict[str, int] | None:
    return next((p for p in places if p["uid"] == uid), None)


def _place_at(places: list[dict[str, int]], group_id: int, index: int) -> dict[str, int] | None:
    return next((p for p in places if p["group_id"] == group_id and p["sign_up_index"] == index), None)


def _log(world: World, ymd: int, status: int) -> Any:
    row = world.database.select_one(LOG_TABLE, ["va_olympic"], [("date_ymd", "=", ymd), ("status", "=", status)])
    return None if row is None else row["va_olympic"]


def _set_log(world: World, ymd: int, status: int, value: Any) -> None:
    db = world.database
    if db.select_one(LOG_TABLE, ["status"], [("date_ymd", "=", ymd), ("status", "=", status)]) is None:
        db.insert(LOG_TABLE, {"date_ymd": ymd, "status": status, "va_olympic": value})
    else:
        db.update(LOG_TABLE, {"va_olympic": value}, [("date_ymd", "=", ymd), ("status", "=", status)])


def _last_day(world: World) -> dict[int, Any] | None:
    """``getMaxOlympicLog``: the latest day's logs by status."""
    row = world.database.conn.execute("SELECT MAX(date_ymd) FROM t_olympic_log WHERE status != 0").fetchone()
    if not row or not row[0]:
        return None
    rows = world.database.select(LOG_TABLE, ["status", "va_olympic"], [("date_ymd", "=", int(row[0]))])
    return {int(r["status"]): r["va_olympic"] for r in rows}


def _top_master_level(world: World) -> int:
    from .harbor_bots import NOT_BOT_SQL

    row = world.database.conn.execute("SELECT MAX(h.level) FROM t_user u JOIN t_hero h ON h.hid = u.master_hid "
                                      f"WHERE u.status != 0 AND {NOT_BOT_SQL}").fetchone()
    return int(row[0] or 0) if row else 0


def _jackpot_row(world: World) -> dict[str, int]:
    row = world.database.select_one(GLOBAL_TABLE, ["value_1", "value_2", "value_3"], [("sq_id", "=", GLOBAL_ID)])
    if row is None:  # 🧪 rpcfw's install made it
        _reset_jackpot(world, time.time())
        return _jackpot_row(world)
    return {k: int(v or 0) for k, v in dict(row).items()}


def _reset_jackpot(world: World, now: float) -> None:
    """``updJackPot(0, true)``: ``Jackpot_min`` × the top master level (at least 40)."""
    level = max(_top_master_level(world), MIN_USER_LEVEL)
    values = {"value_1": level * int(_conf(world)["Jackpot_min"]), "value_2": int(now), "value_3": level}
    db = world.database
    if db.select_one(GLOBAL_TABLE, ["sq_id"], [("sq_id", "=", GLOBAL_ID)]) is None:
        db.insert(GLOBAL_TABLE, {"sq_id": GLOBAL_ID, "module_name": GLOBAL_MODULE, **values})
    else:
        db.update(GLOBAL_TABLE, values, [("sq_id", "=", GLOBAL_ID)])


def jackpot(world: World) -> int:
    """``getJackPot``: capped at ``Jackpot_max`` × the level of the last reset."""
    row = _jackpot_row(world)
    return min(row["value_1"], row["value_3"] * int(_conf(world)["Jackpot_max"]))


# -- a player's record ------------------------------------------------------------------------------------------------
def _latest_happy_time(now: float) -> int:
    """``getLastestHappyTime``: the latest Saturday prize time since the server opened (0: none yet)."""
    from .status import SERVER_OPEN_YMD

    opened = datetime.strptime(SERVER_OPEN_YMD, "%Y%m%d").timestamp()
    first = end_time(start_time(opened), 6, True) + 3600
    weekday = datetime.fromtimestamp(first).isoweekday() % 7
    award = first + (HAPPY_WEEK - weekday) * 86400
    if now < award:
        return 0
    return int(award + ((now - award) // (7 * 86400)) * 7 * 86400)


def _record(world: World, uid: int, now: float | None = None) -> dict[str, Any]:
    """``MyOlympic``: made on first use; points start again after each Saturday share-out, cheering each day."""
    now = time.time() if now is None else now
    db = world.database
    row = db.select_one(USER_TABLE, USER_FIELDS, [("uid", "=", uid)])
    if row is None:
        rec: dict[str, Any] = {"uid": uid, "cd_time": 0, "integral": 0, "integral_time": 0, "cheer_times": 0,
                               "cheer_uid": 0, "cheer_time": 0, "va_olympic": {}, "status": 0}
        db.insert(USER_TABLE, rec)
    else:
        rec = {k: (v if k == "va_olympic" else int(v or 0)) for k, v in dict(row).items()}
        rec["va_olympic"] = dict(rec["va_olympic"] or {})
    if rec["integral_time"] < _latest_happy_time(now):
        rec.update(integral_time=int(now), integral=0)
    if rec["cheer_time"] < start_time(now):
        rec["cheer_times"] = 0
    return rec


def _save(world: World, rec: dict[str, Any]) -> None:
    world.database.update(USER_TABLE, {k: rec[k] for k in USER_FIELDS if k != "uid"}, [("uid", "=", rec["uid"])])


def _add_integral(world: World, uid: int, points: int, now: float) -> None:
    rec = _record(world, uid, now)
    rec["integral"] += points
    rec["integral_time"] = int(now)
    _save(world, rec)


def _save_replay(world: World, uid: int, replay: dict[str, Any], now: float) -> None:
    """``saveReplay``: today's sign-up fights of the player, by replay id."""
    rec = _record(world, uid, now)
    day = str(_ymd(now))
    replays = {day: dict((rec["va_olympic"].get("replay") or {}).get(day) or {})}
    replays[day][str(replay["replay"])] = replay
    rec["va_olympic"]["replay"] = replays
    _save(world, rec)


# -- pushes -----------------------------------------------------------------------------------------------------------
def _send(world: World, current: Session | None, target: Session, name: str, payload: Any) -> None:
    if current is None:
        asyncio.ensure_future(target.push(name, payload))
    else:
        city._send(current, target, name, payload)


def _to_arena(world: World, current: Session | None, camps: tuple[int, ...], name: str, payload: Any) -> None:
    """``sendFilterMessage('arena', camp + 10, ...)``"""
    wanted = {camp + OFF_SET for camp in camps}
    for target in list(world.sessions):
        if target.uid is not None and target.values.get("global.arenaId") in wanted:
            _send(world, current, target, name, payload)


def _to_user(world: World, current: Session | None, uid: int, name: str, payload: Any) -> None:
    target = world.session_of(uid)
    if target is not None:
        _send(world, current, target, name, payload)


def _camps(group_id: int) -> tuple[int, ...]:
    return SEA if group_id == NEUTRAL else (group_id,)


# -- fighting ---------------------------------------------------------------------------------------------------------
def _user_info(world: World, uid: int, fight_force: int = 0) -> dict[str, Any]:
    """``OlympicUtil::getUserInfo``"""
    from . import hero

    fields = user.get_fields(world, uid, ["uname", "master_hid"])
    master = hero.get_heroes(world, [fields["master_hid"]], ["htid"]).get(fields["master_hid"], {})
    info: dict[str, Any] = {"uid": uid, "uname": fields["uname"], "htid": int(master.get("htid") or 0)}
    if fight_force:
        info["fightForce"] = fight_force
    return info


def _fight_force(world: World, uid: int) -> int:
    """``getFightForce``"""
    from ..battle.hero import fight_force

    return fight_force(world, uid)


def _battle_side(world: World, uid: int) -> dict[str, Any]:
    """``getUserForBattle``: the formation at full hp, with its fight force."""
    from ..battle import creature
    from ..battle.hero import HeroCreature, user_formation

    fighters = list(user_formation(world, uid))
    heroes = [f for f in fighters if isinstance(f, HeroCreature)]
    if not heroes:
        raise RpcError("fake", "no hero in the formation")
    fields = user.get_fields(world, uid, ["uname", "cur_formation"])
    return {"uid": uid, "name": fields["uname"], "level": user.master_level(world, uid), "isPlayer": True, "flag": 0,
            "formation": int(fields["cur_formation"]), "arrHero": creature.formation_info(fighters),
            "fightForce": _fight_force(world, uid)}


def _fight(world: World, first: dict[str, Any], second: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """(result, whether ``first`` won)"""
    result = battle.do_hero(world, {k: v for k, v in first.items() if k != "fightForce"},
                            {k: v for k, v in second.items() if k != "fightForce"}, battle.ROUND_NORMAL, None,
                            extra={"bgid": BATTLE_BG, "musicId": BATTLE_MUSIC, "type": BATTLE_TYPE})
    return result, battle.APPRAISAL[result["server"]["appraisal"]] <= battle.APPRAISAL["D"]


def _do_fight(world: World, uid: int, group_id: int, index: int, kind: int, final: bool,
              now: float) -> dict[str, Any]:
    """``OlympicLogic::doFight`` for the stage ``kind``: ``uid`` against the holder of the place (a bye or an empty
    place goes through)."""
    places = _places(world)
    target = _place_at(places, group_id, index)
    mine = _place_of(places, uid) or {"uid": uid, "sign_up_index": index, "group_id": group_id}
    rank = NEXT[kind]
    if target is None or not target["uid"]:
        taken = mine if final else (target or mine)
        if target is not None or final:
            _set_place(world, taken["group_id"], taken["sign_up_index"], uid, rank)
        winner = _user_info(world, uid, _fight_force(world, uid))
        if final:
            _append_day_replay(world, now, {"winer": winner, "final_rank": rank})
            achievements.notify(world, uid, achievements.OLYMPIC_NO_TIMES, rank, 1)
        _chat_fight(world, rank, uid)
        return {"winer": winner, "index": {"index": index, "groupID": group_id}, "final_rank": rank}
    other = target["uid"]
    me, them = _battle_side(world, uid), _battle_side(world, other)
    offensive, defensive = (me, them) if not final or me["fightForce"] >= them["fightForce"] else (them, me)
    result, first_won = _fight(world, offensive, defensive)
    i_won = first_won == (offensive is me)
    brid = int(result["server"]["brid"])
    if i_won:
        taken = mine if final else target
        _set_place(world, taken["group_id"], taken["sign_up_index"], uid, rank)
        winner, loser = _user_info(world, uid, me["fightForce"]), _user_info(world, other, them["fightForce"])
    else:
        if final:
            _set_place(world, target["group_id"], target["sign_up_index"], other, rank)
        winner, loser = _user_info(world, other, them["fightForce"]), _user_info(world, uid, me["fightForce"])
    _chat_fight(world, rank, uid if i_won else other, other if i_won else uid, brid)
    ret = {"winer": winner, "loser": loser, "replay": brid, "index": {"index": index, "groupID": group_id},
           "final_rank": rank, "offensive": offensive["uid"]}
    if final:
        _append_day_replay(world, now, {k: ret[k] for k in ("replay", "winer", "loser", "final_rank", "offensive")})
        achievements.notify(world, uid if i_won else other, achievements.OLYMPIC_NO_TIMES, rank, 1)
    return ret


def _chat_fight(world: World, rank: int, winner: int, loser: int | None = None, brid: int = 0) -> None:
    """``OlympicUtil::sendChatMsg``: the semifinals (for second place) and the final are announced."""
    if rank in (RUNNER_UP, CHAMPION):
        chat_template.challenge_fight(world, rank == CHAMPION, winner, loser, brid)


def _append_day_replay(world: World, now: float, entry: dict[str, Any]) -> None:
    """``__executeSaveReplay``"""
    ymd = _ymd(now)
    replays = list(_log(world, ymd, REPLAY) or [])
    replays.append(entry)
    _set_log(world, ymd, REPLAY, replays)


# -- the jobs ---------------------------------------------------------------------------------------------------------
def _clear(world: World, now: float, kind: int) -> None:
    """``clearYesterdayData``"""
    _places(world)
    world.database.update(TABLE, {"final_rank": 0, "uid": 0}, [("status", "=", 0)])


def _draw_block(world: World, now: float, kind: int) -> None:
    """``drawBlock``: the 32 places in a random order make the bracket."""
    places = _places(world)
    uids = [p["uid"] for p in places]
    random.shuffle(uids)
    for uid in uids:
        if uid:
            achievements.notify(world, uid, achievements.OLYMPIC_NO_TIMES, 32, 1)
    _set_log(world, _ymd(now), SIGN_UP, uids)
    if any(uids):
        order = {uid: i for i, uid in enumerate(uids) if uid}
        names = {p["uid"]: user.get_fields(world, p["uid"], ["uname"])["uname"] for p in places if p["uid"]}
        info = [{**p, **({"uname": names[p["uid"]], "order": order[p["uid"]]} if p["uid"] else {})} for p in places]
        _to_arena(world, None, SEA, PUSH_INFO, info)


def _start_finals(world: World, now: float, kind: int) -> None:
    """``startFinals``: the round's pairs from the bracket, among those who reached it."""
    order = list(_log(world, _ymd(now), SIGN_UP) or [])
    if not order:
        return
    step, reached = STEP[kind], NEXT[kind - 1]
    for start in range(0, 31, step):
        places = _places(world)
        pair = [p for uid in order[start:start + step] if uid
                for p in places if p["uid"] == uid and p["final_rank"] == reached]
        if not pair:
            continue
        group_id, index = (pair[1]["group_id"], pair[1]["sign_up_index"]) if len(pair) > 1 else (0, 0)
        try:
            ret = _do_fight(world, pair[0]["uid"], group_id, index, kind, True, now)
        except RpcError:  # 🧪 an empty formation: rpcfw's job failed there; here only this pair is skipped
            logging.getLogger(__name__).warning("Olympics pair %s skipped", [p["uid"] for p in pair])
            continue
        _to_arena(world, None, SEA, PUSH_FIGHT, ret)


def _award_prizes(world: World, now: float, kind: int) -> None:
    """``awardPrizes``"""
    ranks: dict[int, int] = {}
    for place in _places(world):
        if not place["uid"]:
            continue
        ranks[place["uid"]] = place["final_rank"]
        if place["final_rank"] in PRIZE_IDS:
            award(world, place["final_rank"], place["uid"], TYPE_WIN, now)
        if place["final_rank"] == CHAMPION:
            for row in _cheerers(world, now, place["uid"]):
                award(world, 0, row, TYPE_CHEER, now)
    _set_log(world, _ymd(now), AWARDS, ranks)


def _cheerers(world: World, now: float, cheered: int | None = None) -> list[int]:
    where: list[tuple[str, str, Any]] = [("cheer_time", ">", _sign_up_end(now))]
    if cheered is not None:
        where.append(("cheer_uid", "=", cheered))
    return [int(r["uid"]) for r in world.database.select(USER_TABLE, ["uid"], where)]


def _generate_lucky(world: World, now: float, kind: int) -> None:
    """``generatLucky``: five of today's cheerers; on Saturdays one more for the super prize."""
    uids = _cheerers(world, now)
    random.shuffle(uids)
    for uid in uids[:5]:
        award(world, 0, uid, TYPE_CHEER_LUCKY, now)
    if uids:
        chat_template.challenge_lucky(world, uids[:5], False)
    if _is_happy_day(now) and uids:
        random.shuffle(uids)
        award(world, 0, uids[0], TYPE_LUCKY, now)
        chat_template.challenge_lucky(world, uids[:1], True)


def _distribute_jackpot(world: World, now: float, kind: int) -> None:
    """``distribute500wBelly``: ``prize_percent`` / 10000 of the jackpot for each point; points back to 0."""
    per_point = int(jackpot(world) * int(_conf(world)["prize_percent"]) / PERCENT)
    for row in world.database.select(USER_TABLE, ["uid", "integral"], [("integral", ">", 0)]):
        uid, points = int(row["uid"]), int(row["integral"])
        user.add_resource(world, uid, "belly_num", points * per_point)
        mail.send_system(world, uid, MAIL_PRIZE_POOL, [points, points * per_point])
        rec = _record(world, uid, now)
        rec.update(integral=0, integral_time=int(now))
        _save(world, rec)
        _to_user(world, None, uid, PUSH_INTEGRAL, 0)
    _reset_jackpot(world, now)


def award(world: World, rank: int, uid: int, kind: int, now: float) -> None:
    """``__executeAward``: belly and experience × level, gold, prestige, blue soul, points, items (mailed)."""
    conf, prizes = _conf(world), world.table("OLYMPIC_PRIZE")
    if kind == TYPE_CHEER:
        prize, points, template = prizes[int(conf["cheer_prize_id"])], 0, MAIL_CHEER_TOP1
    elif kind == TYPE_WIN:
        prize_id = PRIZE_IDS[rank]
        prize, template = prizes[prize_id], MAIL_TOP[rank]
        points = int(conf["prize_scores"][prize_id - 1])
    elif kind == TYPE_LUCKY:
        prize, points, template = prizes[int(conf["max_lucky_prize_id"])], int(conf["max_lucky_score"]), \
            MAIL_SUPER_LUCKY
    else:
        prize, points, template = prizes[int(conf["cheer_lucky_prize_id"])], int(conf["cheer_lucky_score"]), MAIL_LUCKY
    entries = prize.get("items") or {}
    templates: dict[int, int] = {}
    for key in sorted(entries):
        pair = entries[key]
        templates[int(pair[0])] = templates.get(int(pair[0]), 0) + int(pair[1])
    item_ids = item.add_many(world, templates, uid) if templates else []
    level = user.master_level(world, uid)
    belly, experience = int(prize["belly"]) * level, int(prize["experience"]) * level
    gold, prestige, soul = int(prize["gold"]), int(prize["prestige"]), int(prize.get("soul") or 0)
    for column, amount in (("belly_num", belly), ("experience_num", experience), ("gold_num", gold),
                           ("prestige_num", prestige)):
        if amount:
            user.add_resource(world, uid, column, amount)
    if soul:
        from . import soul as soul_module

        row = soul_module.load(world, uid)
        row["blue"] += soul
        soul_module.save(world, row)
    if points:
        _add_integral(world, uid, points, now)
        _to_user(world, None, uid, PUSH_INTEGRAL, [points])
    fields = user.get_fields(world, uid, ["belly_num", "experience_num", "gold_num", "prestige_num"])
    _to_user(world, None, uid, "re.user.updateUser", {k: int(v) for k, v in fields.items()})
    if belly or experience or gold or prestige or soul or points or item_ids:
        data: list[Any] = [belly, gold, experience, prestige, 0, soul, points]
        for item_id in item_ids:
            row_item = item.get(world, item_id)
            assert row_item is not None
            data.append({"item_template_id": int(row_item["item_template_id"]),
                         "item_number": int(row_item["item_num"])})
        if item_ids:
            mail.send_items(world, uid, item_ids, template, data)
        else:
            mail.send_system(world, uid, template, data)


# -- calls ------------------------------------------------------------------------------------------------------------
def _can_enter(world: World, uid: int) -> None:
    """``OlympicUtil::canEnter``"""
    if not switch.is_open(world, uid, SWITCH_ACTIVE):
        raise RpcError("fake", "activities are not open")


@rpc("olympic.enterArena")
def enter_arena(session: Session) -> str:
    world, uid = session.world, _uid(session)
    run_due(world)
    group_id = int(user.get_fields(world, uid, ["group_id"])["group_id"])
    _can_enter(world, uid)
    if group_id == 0:
        return "err"
    session.values["global.arenaId"] = group_id + OFF_SET
    return "ok"


@rpc("olympic.levelArena")
def leave_arena(session: Session) -> None:
    session.values.pop("global.arenaId", None)


@rpc("olympic.getFightInfo")
def get_fight_info(session: Session) -> dict[str, Any]:
    """``getFightInfo``: the places while signing up; the bracket (and ranks reached, or today's final ranks after
    the tournament) and the finals' replays otherwise."""
    from . import hero

    world, uid, now = session.world, _uid(session), time.time()
    run_due(world, now)
    cd = _record(world, uid, now)["cd_time"]
    current = stage(now)
    if current == SIGN_UP:
        return {"now": current, "info": _places(world), "cd": cd, "replay": []}
    ret: dict[int, dict[str, Any]] = {}
    replay: Any = []
    day = _last_day(world)
    if day is not None:
        places = _places(world)
        awards = dict(day.get(AWARDS) or {})
        for order, other in enumerate(day.get(SIGN_UP) or []):
            if not other:
                continue
            fields = user.get_fields(world, other, ["uname", "master_hid"])
            master = hero.get_heroes(world, [fields["master_hid"]], ["htid"]).get(fields["master_hid"], {})
            entry: dict[str, Any] = {"uid": other, "order": order, "htid": int(master.get("htid") or 0),
                                     "uname": fields["uname"]}
            if current != OUT_RANGE:
                place = _place_of(places, other) or {}
                entry.update(final_rank=place.get("final_rank", 0), sign_up_index=place.get("sign_up_index", 0),
                             group_id=place.get("group_id", 0))
            else:
                entry["final_rank"] = awards.get(other, awards.get(str(other), 0))
            ret[other] = entry
        replay = day.get(REPLAY) or []
    return {"now": current, "info": ret, "cd": cd, "replay": replay}


def _check_place(session: Session, group_id: int) -> tuple[World, int, int] | None:
    """The checks ``signUp`` and ``challenge`` share; ``None`` answers ``err``."""
    world, uid, now = session.world, _uid(session), time.time()
    run_due(world, now)
    _can_enter(world, uid)
    if stage(now) != SIGN_UP:
        return None
    need = user.master_level(world, uid) * int(_conf(world)["join_belly"])
    if int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) < need:
        return None
    if int(user.get_fields(world, uid, ["group_id"])["group_id"]) != group_id and group_id != NEUTRAL:
        raise RpcError("fake", f"not camp {group_id}")
    return world, uid, need


def _bad_place(group_id: int, index: int) -> bool:
    return not (0 <= group_id <= 4 and 0 <= index <= 7)


@rpc("olympic.signUp")
def sign_up(session: Session, group_id: Any, index: Any) -> str:
    """``signUp``: an empty place of one's camp or a neutral one."""
    group_id, index = int(group_id), int(index)
    if _bad_place(group_id, index):
        return "err"
    checked = _check_place(session, group_id)
    if checked is None:
        return "err"
    world, uid, need = checked
    with world.database.transaction():
        places = _places(world)
        if _place_of(places, uid) is not None:
            return "err"
        place = _place_at(places, group_id, index)
        if place is None or place["uid"]:
            return "full"
        _set_place(world, group_id, index, uid, NEXT[SIGN_UP])
        user.add_resource(world, uid, "belly_num", -need)
        achievements.notify(world, uid, achievements.OLYMPIC_SIGN_TIMES, 1)
    _to_arena(world, session, _camps(group_id), PUSH_FIGHT,
              {"winer": _user_info(world, uid), "index": {"index": index, "groupID": group_id}})
    return "ok"


@rpc("olympic.challenge")
def challenge(session: Session, group_id: Any, index: Any) -> Any:
    """``challenge``: fight the holder of a place for it (an empty one is just taken); a 30 s wait after."""
    group_id, index = int(group_id), int(index)
    if _bad_place(group_id, index):
        return "err"
    checked = _check_place(session, group_id)
    if checked is None:
        return "err"
    world, uid, need = checked
    now = time.time()
    with world.database.transaction():
        rec = _record(world, uid, now)
        if rec["cd_time"] - now > 0:
            return "cd"
        if _place_of(_places(world), uid) is not None:
            return "err"
        ret = _do_fight(world, uid, group_id, index, SIGN_UP, False, now)
        user.add_resource(world, uid, "belly_num", -need)
        rec = _record(world, uid, now)
        rec["cd_time"] = int(now) + int(_conf(world)["fight_cd"])
        _save(world, rec)
        ret["cd"] = rec["cd_time"]
        if "replay" in ret:  # 🧪 an empty place taken has no fight to keep
            replay = {k: ret[k] for k in ("replay", "winer", "loser", "offensive")}
            _save_replay(world, uid, replay, now)
            other = ret["loser"]["uid"] if ret["winer"]["uid"] == uid else ret["winer"]["uid"]
            _save_replay(world, other, replay, now)
        if ret["winer"]["uid"] == uid:
            achievements.notify(world, uid, achievements.OLYMPIC_SIGN_TIMES, 1)
    if ret["winer"]["uid"] == uid:
        _to_arena(world, session, _camps(group_id), PUSH_FIGHT, ret)
    else:
        _to_user(world, session, ret["winer"]["uid"], PUSH_FIGHT, ret)
    return ret


@rpc("olympic.clearCdByGold")
def clear_cd_by_gold(session: Session) -> Any:
    """``clearCdByGold``: ``ceil(seconds left / 10 / cd_gold)`` gold."""
    world, uid, now = session.world, _uid(session), time.time()
    with world.database.transaction():
        rec = _record(world, uid, now)
        num = math.ceil((rec["cd_time"] - now) / TEN_SEC / int(_conf(world)["cd_gold"]))
        if num <= 0:
            return 0
        if not user.add_resource(world, uid, "gold_num", -num):
            return "err"
        rec["cd_time"] = 0
        _save(world, rec)
    return num


@rpc("olympic.cheer")
def cheer(session: Session, obj_uid: Any) -> str:
    """``cheer``: once a day, for one of the 32 not yet in the final, from the last 32 to the semis."""
    world, uid, now = session.world, _uid(session), time.time()
    run_due(world, now)
    obj_uid = int(obj_uid)
    if not FINAL_16_PER <= stage(now) <= FINAL_SEMI:
        return "err"
    place = _place_of(_places(world), obj_uid)
    if place is None or not obj_uid:
        raise RpcError("fake", f"{obj_uid} is not one of the 32")
    if place["final_rank"] < 4:
        raise RpcError("fake", "already in the final")
    with world.database.transaction():
        rec = _record(world, uid, now)
        if rec["cheer_times"] != 0:
            return "err"
        need = user.master_level(world, uid) * int(_conf(world)["cheer_belly"])
        if not user.add_resource(world, uid, "belly_num", -need):
            return "err"
        rec.update(cheer_time=int(now), cheer_times=rec["cheer_times"] + 1, cheer_uid=obj_uid)
        _save(world, rec)
        row = _jackpot_row(world)
        world.database.update(GLOBAL_TABLE, {"value_1": row["value_1"] + need * CHEER_NEED_BELLY_RATE},
                              [("sq_id", "=", GLOBAL_ID)])
        achievements.notify(world, uid, achievements.OLYMPIC_CHEER_TIMES, 1)
    if uid % PERCENT_NUM == 0:  # rpcfw's ``uid % 2 * 3 == 0`` is the same test
        _to_arena(world, session, SEA, PUSH_CHEER, all_cheers(world, now))
        _to_arena(world, session, SEA, PUSH_POOL, [jackpot(world)])
    return "ok"


def all_cheers(world: World, now: float) -> dict[int, int]:
    """``getAllCheerObj``: today's cheers by who was cheered."""
    counts: dict[int, int] = {}
    for row in world.database.select(USER_TABLE, ["cheer_uid"], [("cheer_time", ">", _sign_up_end(now))]):
        counts[int(row["cheer_uid"])] = counts.get(int(row["cheer_uid"]), 0) + 1
    return counts


@rpc("olympic.getAllCheerObj")
def get_all_cheer_obj(session: Session) -> dict[int, int]:
    _uid(session)
    return all_cheers(session.world, time.time())


@rpc("olympic.getJackPot")
def get_jackpot(session: Session) -> int:
    _uid(session)
    return jackpot(session.world)


@rpc("olympic.getUserOlympicInfo")
def get_user_olympic_info(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    run_due(world)
    rec = _record(world, uid)
    _save(world, rec)
    return rec


@rpc("olympic.getSelfOrder")
def get_self_order(session: Session) -> int:
    """``getUserIntegralRank``: 0 without points."""
    world, uid = session.world, _uid(session)
    rec = _record(world, uid)
    if rec["integral"] == 0:
        return 0
    db = world.database
    return db.count(USER_TABLE, [("integral", ">", rec["integral"])]) + \
        db.count(USER_TABLE, [("integral", "=", rec["integral"]), ("integral_time", "<=", rec["integral_time"])])


@rpc("olympic.getTop")
def get_top(session: Session, start: Any, offset: Any) -> list[dict[str, Any]]:
    """``getIntegralList``: by points, then who got them first."""
    world = session.world
    _uid(session)
    rows = world.database.conn.execute(
        "SELECT uid, integral, integral_time FROM t_user_olympic WHERE uid > 0 AND integral != 0 "
        "ORDER BY integral DESC, integral_time ASC, uid ASC LIMIT ? OFFSET ?",
        (max(0, int(offset)), max(0, int(start)))).fetchall()
    out = []
    for uid, integral, integral_time in rows:
        fields = user.get_fields(world, int(uid), ["uname", "utid", "group_id"])
        guild_id = guild.guild_id_of(world, int(uid))
        row = guild.get_guild(world, guild_id) if guild_id else None
        out.append({"uid": int(uid), "integral": int(integral), "integral_time": int(integral_time),
                    "guild_name": row["name"] if row else "", "level": user.master_level(world, int(uid)),
                    "uname": fields["uname"], "utid": int(fields["utid"]), "guild_id": guild_id,
                    "group_id": int(fields["group_id"])})
    return out

