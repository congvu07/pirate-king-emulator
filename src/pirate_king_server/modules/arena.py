"""The arena (``rpcfw/module/arena``): a ladder of positions; challenging one of five opponents near your place and
winning swaps the two places.

* Joining (first look, switch 19): the place after the last one. The five arena guards (uids 10001-10005, level 20)
  hold places 1-5 from the seed.
* Opponents (``getOpponentPosition``): 3 places above and 2 below, picked at random within ±10 places (±10 % past
  place 100); refreshing them costs 5 gold.
* 20 free challenges a day, then bought ones (``VIP.arena_times_gold``: up to ``num`` a day for ``gold`` each).
  Each challenge: 10 prestige and 10 × level experience points, won or lost. A loss starts a 3-minute cooldown
  (2 gold a minute to clear; 🧪 none for VIP characters, the user's request). Fighters start at full health.
* ``challenge`` counts for quests (``TaskOperateType::ARENA_CHALLENGE``) and daily tasks.

Ranking rewards (``ArenaRound::generateReward``, rpcfw's cron scripts ``ArenaEnd``, ``ArenaGenerateReward``,
``ArenaBroadcastTop``, ``ArenaStart``): every 3 days at 22:00 each of places 1-4000 (``ARENA_REWARD``) gets belly,
prestige and level × experience (×2 inside ``ArenaActivity``), by mail 502 and ``re.arena.rewardRefresh``; taken
with ``getPositionReward`` within 3 days. Chat announces the end, the top three, and (22:30) the new round.
🧪 Run by ``run_due`` at login and a timer instead of the crontab; a round ended while the server was down is paid
at the next start, older missed ones are not; rounds are counted from an invented start, 2013-01-01, and numbered
by this server's paid rounds; the arena never locks (rpcfw refused challenges 22:00-22:30).
Each round also draws 10 lucky places for the next one (``ArenaLuckyLogic``: a 100- or 50-gold item and item
120008 by mail 501). An online defender is told (``arenaDataRefresh`` / ``arena.defeatedNotice``). Fight lines
go out through ``arenaBroadcast``. Not ported: ``t_arena_history`` (only for guild war).
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from datetime import datetime, timedelta
from typing import Any

from ..battle import creature
from ..battle.hero import user_formation
from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import achievements, active, battle, chat_template, daytask, switch, task, user

TABLE, MSG_TABLE = "t_arena", "t_arena_msg"
#: ``ArenaConf``
FREE_CHALLENGE_NUM = 20
OPPONENT_BEFORE, OPPONENT_AFTER = 3, 2
FIGHT_SUC_CDTIME, FIGHT_FAIL_CDTIME = 0, 180
MSG_NUM, CDTIME_PER_GOLD, NUM_OF_POSITION_LIST = 10, 60, 10
REWARD_PRESTIGE, REWARD_EXPERIENCE = 10, 10
BATTLE_BJID, BATTLE_MUSIC_ID, BATTLE_TYPE_ARENA = 31, 38, 1
REFRESH_OPPONENTS_GOLD = 5
#: ``ArenaActivity``
ACTIVITY_BEGIN, ACTIVITY_END, ACTIVITY_RATE = "2017-12-10 04:00:00", "2018-12-10 04:00:00", 2
#: ``SwitchDef::ARENA``; ``TaskOperateType::ARENA_CHALLENGE``
SWITCH_ARENA, OPERATE_ARENA_CHALLENGE = 19, 14
#: ``ArenaDateConf::LOCK_TIME``; 🧪 the first round's day (rpcfw: ``t_arena_round``, written by the cron script)
LOCK_HOUR = 22
ROUND_START = datetime(2013, 1, 1)
FIELDS = ["uid", "position", "challenge_num", "added_challenge_num", "last_challenge_time", "last_buy_challenge_time",
          "cur_suc", "history_max_suc", "history_min_position", "upgrade_continue", "fight_cdtime", "va_opponents"]


def can_challenge_num_and_cdtime(world: World, uid: int) -> tuple[int, int]:
    """``EnArena::getCanChallengeNumAndCdtime``: (free challenges left + bought ones, cooldown end time)."""
    info = world.database.select_one(
        TABLE,
        ["challenge_num", "last_challenge_time", "added_challenge_num", "last_buy_challenge_time", "fight_cdtime"],
        [("uid", "=", uid)],
    )
    if info is None:
        return 0, 0
    # ArenaLogic::get: the counters belong to the day they were last used.
    challenged = info["challenge_num"] if is_same_day(info["last_challenge_time"]) else 0
    added = info["added_challenge_num"] if is_same_day(info["last_buy_challenge_time"]) else 0
    return max(FREE_CHALLENGE_NUM - challenged, 0) + added, int(info["fight_cdtime"])


#: ``ArenaDateConf::LAST_DAYS`` / ``ArenaConf::DEFEATED_NOTICE_NUM``
REWARD_LAST_DAYS, DEFEATED_NOTICE_NUM = 3, 3
MSG_FIELDS = ["attack_uid", "attack_name", "defend_uid", "defend_name", "attack_time", "attack_position",
              "defend_position", "attack_res", "attack_replay"]


@rpc("arena.hasReward")
def has_reward(session: Session) -> int:
    """1 when the last ranking reward is waiting, not taken and at most 3 days old."""
    assert session.uid is not None
    row = session.world.database.select_one("t_arena", ["va_reward", "reward_time"], [("uid", "=", session.uid)])
    if row is None or not row["va_reward"]:
        return 0
    return int(int(row["reward_time"]) >= time.time() - REWARD_LAST_DAYS * 86400)


@rpc("arena.getDefeatedNotice")
def get_defeated_notice(session: Session) -> list[dict[str, Any]]:
    """The challenges this character lost its place to since its last logoff (at most 3, newest first)."""
    assert session.uid is not None
    # ``getLastLogoffTime``: rpcfw kept it in the session from ``va_user.wallow.logoff`` (0 when unknown).
    since = int(session.values.get("global.last_logoff_time") or 0)
    rows = session.world.database.select(
        "t_arena_msg", MSG_FIELDS,
        [("attack_time", ">", since), ("defend_uid", "=", session.uid), ("attack_res", "=", 1)],
        order_by=[("attack_time", False)])
    return [r for r in rows if int(r["attack_position"]) > int(r["defend_position"])][:DEFEATED_NOTICE_NUM]


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _check_enter(world: World, uid: int) -> None:
    if not switch.is_open(world, uid, SWITCH_ARENA):
        raise RpcError("fake", "the arena is not open")


def _count(world: World) -> int:
    return len(world.database.select(TABLE, ["uid"], [("uid", ">", 0)]))


def _rand_seq(low: int, high: int, num: int) -> list[int]:
    """``getRandSeq``: ``num`` different numbers in ``low..high``."""
    if low > high or num <= 0 or high - low + 1 < num:
        raise RpcError("sys", "not enough arena places")
    picked: list[int] = []
    for _ in range(num):
        x = random.randint(low, high)
        while x in picked:
            x = low if x + 1 > high else x + 1
        picked.append(x)
    return picked


def opponent_positions(world: World, pos: int, count: int | None = None) -> list[int]:
    """``getOpponentPosition``"""
    count = _count(world) if count is None else count
    num = OPPONENT_BEFORE + OPPONENT_AFTER
    if count < num or pos > count + 1:
        raise RpcError("sys", "not enough arena places")
    if pos <= 100:
        low, high = max(pos - 10, 1), pos + 10
    else:
        low, high = int(pos * 0.9), int(pos * 1.1)
    high = min(high, count)
    before, after = OPPONENT_BEFORE, OPPONENT_AFTER
    if pos <= OPPONENT_BEFORE:
        before = pos - 1
        after = num - before
    if count - pos < after:
        after = max(count - pos, 0)
        before = num - after
    result = _rand_seq(low, pos - 1, before) if before else []
    if after:
        result += _rand_seq(pos + 1, high, after)
    return sorted(result)


def _get(world: World, uid: int) -> dict[str, Any] | None:
    """``ArenaLogic::get``: the counters of an earlier day are reset."""
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        return None
    info = dict(row)
    info["va_opponents"] = [int(p) for p in (info["va_opponents"] or [])]
    if not is_same_day(int(info["last_challenge_time"])):
        info["challenge_num"] = 0
    if not is_same_day(int(info["last_buy_challenge_time"])):
        info["last_buy_challenge_time"] = 0
        info["added_challenge_num"] = 0
    return info


def _save(world: World, info: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: v for k, v in info.items() if k in FIELDS and k != "uid"},
                          [("uid", "=", info["uid"])])


def join(world: World, uid: int) -> None:
    """``joinArena``: the place after the last."""
    rows = world.database.select(TABLE, ["position"], [("uid", ">", 0)])
    pos = max((int(r["position"]) for r in rows), default=0) + 1
    world.database.insert(TABLE, {
        "uid": uid, "position": pos, "last_challenge_time": 0, "challenge_num": 0, "last_buy_challenge_time": 0,
        "added_challenge_num": 0, "cur_suc": 0, "history_max_suc": 0, "history_min_position": pos,
        "upgrade_continue": 0, "fight_cdtime": 0, "va_opponents": opponent_positions(world, pos, len(rows)),
        "reward_time": 0, "va_reward": []})


def opponents(world: World, positions: list[int]) -> list[dict[str, Any]]:
    """``getOpponents``: uid, uname, level, utid, master_htid and position of the characters at ``positions``."""
    result = []
    for pos in positions:
        row = world.database.select_one(TABLE, ["uid", "position"], [("position", "=", pos)])
        if row is None:
            continue
        result.append(_user_info(world, int(row["uid"])) | {"position": int(row["position"])})
    return result


def _user_info(world: World, uid: int) -> dict[str, Any]:
    fields = user.get_fields(world, uid, ["uname", "utid"])
    return {"uid": uid, "uname": fields["uname"], "level": user.master_level(world, uid),
            "utid": int(fields["utid"]), "master_htid": user.USER_INFO[int(fields["utid"])][1]}


def reward_time(now: float | None = None) -> int:
    """``ArenaRound::getRewardTime``: the next 22:00 of a round's last day (rounds last 3 days; 🧪 from
    ``ROUND_START``)."""
    current = datetime.fromtimestamp(time.time() if now is None else now)
    days = (current.date() - ROUND_START.date()).days
    end = ROUND_START + timedelta(days=days - days % REWARD_LAST_DAYS, hours=LOCK_HOUR)
    while end <= current:
        end += timedelta(days=REWARD_LAST_DAYS)
    return int(end.timestamp())


#: ``ArenaDateConf::OPEN_TIME`` (22:30): minutes after the lock when the next round is announced
OPEN_DELAY = 30 * 60
#: ``MailTemplateID::ARENA_AWARD``; ``re.arena.rewardRefresh``
MAIL_ARENA_AWARD, PUSH_REWARD_REFRESH = 502, "re.arena.rewardRefresh"
META_ROUND = "arena.round"
#: pushed to a defender (``Arena::arenaDataRefresh``)
PUSH_DATA_REFRESH, PUSH_DEFEATED_NOTICE = "arenaDataRefresh", "arena.defeatedNotice"
#: ``ArenaBroadcast``: streak / climb thresholds and their template offsets; a broken streak is told from 15
CONTINUE_SUC, UPGRADE_CONTINUE, MIN_CONTINUE_END = {15: 0, 20: 1, 30: 2, 50: 3}, {200: 0, 500: 1, 800: 2, 1000: 3}, 15
PUSH_BROADCAST = "arena.refreshBroadcast"
#: ``ArenaLogic::setBroadcast`` (memcache): the last arena line, per world
_last_broadcast: dict[int, dict[str, Any]] = {}


def arena_broadcast(world: World, msg: dict[str, Any]) -> None:
    """``ArenaLogic::arenaBroadcast``: to everyone in the arena, to the broadcast channel, and kept for
    ``enterArena``."""
    from . import city

    text = {"message_text": msg}
    for target in list(world.sessions):
        if target.values.get("global.arenaId") == 1:
            city._send(target, target, PUSH_BROADCAST, text)
    chat_template.broadcast(world, msg)
    _last_broadcast[id(world)] = text


def upgrade_broadcast(old: int, new: int) -> int:
    """``isBroadcastUpgradeContinue``: the climb threshold passed going from ``old`` to ``new`` places, or -1."""
    passed = [p for p in UPGRADE_CONTINUE if p <= new]
    return passed[-1] if passed and passed[-1] > old else -1


def _attack_broadcast(world: World, found: dict[int, int], uid: int, other: int) -> None:
    """``arenaAtkBroadcast``: only the most important line (first place, broken streak, streak, climb)."""
    if not found:
        return
    kind = min(found)
    me, them = chat_template.user_info(world, uid), chat_template.user_info(world, other)
    if kind == 0:
        msg = chat_template.message(chat_template.MSG_ARENA_TOP_CHANGE, [me, them])
    elif kind == 1:
        msg = chat_template.message(chat_template.MSG_ARENA_CONSECUTIVE_END, [me, them, found[1]])
    elif kind == 2:
        msg = chat_template.message(chat_template.MSG_ARENA_CONSECUTIVE_0 + CONTINUE_SUC[found[2]], [me])
    else:
        msg = chat_template.message(chat_template.MSG_ARENA_LEVELUP_0 + UPGRADE_CONTINUE[found[3]], [me])
    arena_broadcast(world, msg)
#: ``ArenaConf::$LUCKY_POSITION_CONFIG`` (lowest, highest place, prize item), ``LUCKY_ITEM_ID``, ``$ITEM_GOLD``;
#: ``MailTemplateID::ARENA_LUCKY_AWARD``
LUCKY_POSITIONS = [(1, 500, 70011)] * 3 + [(1, 20, 70010), (21, 50, 70010), (51, 100, 70010), (101, 200, 70010),
                                           (201, 300, 70010), (301, 400, 70010), (401, 500, 70010)]
LUCKY_ITEM_ID, ITEM_GOLD, MAIL_ARENA_LUCKY_AWARD = 120008, {70011: 100, 70010: 50}, 501
LUCKY_TABLE = "t_arena_lucky"


def _date(at: int) -> int:
    return int(datetime.fromtimestamp(at).strftime("%Y%m%d"))


def generate_lucky(world: World, end: int) -> None:
    """``ArenaLuckyLogic::generatePosition``: the next round's lucky places, one per range, no place twice."""
    picked: list[int] = []
    lucky = []
    for low, high, prize in LUCKY_POSITIONS:
        for _ in range(1000):
            position = random.randint(low, high)
            if position not in picked:
                picked.append(position)
                lucky.append({"position": position, "item": prize})
                break
    begin = _date(end + REWARD_LAST_DAYS * 86400)
    world.database.conn.execute(f"DELETE FROM {LUCKY_TABLE} WHERE begin_date = ?", (begin,))
    world.database.insert(LUCKY_TABLE, {"begin_date": begin, "va_lucky": lucky})


def reward_lucky(world: World, end: int, round_num: int) -> None:
    """``ArenaLuckyLogic::rewardLuckyPosition``: the round's lucky places each get their prize and a 120008."""
    row = world.database.select_one(LUCKY_TABLE, ["va_lucky"], [("begin_date", "=", _date(end))])
    if row is None or not row["va_lucky"]:
        return
    arena_broadcast(world, chat_template.message(chat_template.MSG_ARENA_LUCKY_AWARD, []))
    from . import item, mail

    lucky = list(row["va_lucky"])
    for entry in lucky:
        if entry.get("uid"):
            continue
        holder = world.database.select_one(TABLE, ["uid"], [("position", "=", int(entry["position"]))])
        if holder is None:
            continue
        uid = int(holder["uid"])
        fields = user.get_fields(world, uid, ["uname", "utid"])
        entry.update(uid=uid, uname=fields["uname"], utid=int(fields["utid"]))
        ids = item.add(world, int(entry["item"]), 1, uid) + item.add(world, LUCKY_ITEM_ID, 1, uid)
        data: list[Any] = [{"arena_turn_num": round_num}, {"arena_position": int(entry["position"])}]
        data += [{"item_template_id": t, "item_number": 1} for t in (int(entry["item"]), LUCKY_ITEM_ID)]
        mail.send_items(world, uid, ids, MAIL_ARENA_LUCKY_AWARD, data)
    world.database.update(LUCKY_TABLE, {"va_lucky": lucky}, [("begin_date", "=", _date(end))])


def lucky_lists(world: World) -> dict[str, list[dict[str, Any]]]:
    """``getRewardLuckyList``: ``last`` the paid round's winners, ``current`` the coming round's places, each
    with its prize as gold."""
    rows = world.database.select(LUCKY_TABLE, ["begin_date", "va_lucky"], [])
    rows.sort(key=lambda r: -int(r["begin_date"]))

    def shown(entries: Any) -> list[dict[str, Any]]:
        out = []
        for entry in entries or []:
            shown_entry = {k: v for k, v in entry.items() if k != "item"}
            shown_entry["gold"] = ITEM_GOLD.get(int(entry.get("item") or 0), 0)
            out.append(shown_entry)
        return out

    current = shown(rows[0]["va_lucky"]) if rows else []
    last = shown(rows[1]["va_lucky"]) if len(rows) > 1 else []
    for entry in last:
        if entry.get("utid"):
            entry["master_htid"] = user.USER_INFO[int(entry["utid"])][1]
    return {"last": last, "current": current}


def active_rate(now: float) -> int:
    """``ArenaRound::getActiveRate`` (``EnMergeServer::theNewKing`` is 1: no merged servers)."""
    begin, end = (datetime.fromisoformat(t).timestamp() for t in (ACTIVITY_BEGIN, ACTIVITY_END))
    return ACTIVITY_RATE if begin <= now <= end else 1


def generate_reward(world: World, now: int) -> int:
    """``ArenaRound::generateReward``: every rewarded place's prize, waiting in ``va_reward``. Returns the round."""
    conn = world.database.conn
    got = conn.execute("SELECT value FROM t_emu_meta WHERE key = ?", (META_ROUND,)).fetchone()
    round_num = int(got[0]) + 1 if got else 1
    conn.execute("INSERT OR REPLACE INTO t_emu_meta (key, value) VALUES (?, ?)", (META_ROUND, str(round_num)))
    table, rate = world.table("ARENA_REWARD"), active_rate(now)
    rows = world.database.select(TABLE, ["uid", "position"], [("position", "<=", len(table))])
    from . import city, friend, mail

    levels = {uid: int(info["level"]) for uid, info in friend._users(world, [int(r["uid"]) for r in rows]).items()}
    for row in rows:
        uid, position = int(row["uid"]), int(row["position"])
        prize = table.get(position)
        if prize is None or uid not in levels:  # Util::getArrUser: deleted characters get nothing
            continue
        reward = {"belly": int(prize["belly"]) * rate, "prestige": int(prize["prestige"]) * rate,
                  "experience": int(prize["experience"]) * levels[uid] * rate, "gold": 0,
                  "position": position}
        world.database.update(TABLE, {"reward_time": now, "va_reward": reward}, [("uid", "=", uid)])
        mail.send_system(world, uid, MAIL_ARENA_AWARD, [
            {"arena_turn_num": round_num}, {"arena_position": position}, reward["belly"], reward["experience"],
            reward["prestige"], reward["gold"]])
        target = world.session_of(uid)
        if target is not None:
            city._send(target, target, PUSH_REWARD_REFRESH, [1])
    return round_num


def _broadcast_top(world: World) -> None:
    """``ArenaRound::broadcastTop``: places 1-3."""
    top = {int(r["position"]): int(r["uid"])
           for r in world.database.select(TABLE, ["uid", "position"], [("position", "<=", 3)])}
    if len(top) == 3:
        arena_broadcast(world, chat_template.message(
            chat_template.MSG_ARENA_AWARD, [chat_template.user_info(world, top[p]) for p in (1, 2, 3)]))


_timer: dict[int, asyncio.TimerHandle] = {}


def run_due(world: World, now: float | None = None) -> None:
    """🧪 The round jobs that are due (rpcfw's crontab), then a timer for the next one."""
    now = int(time.time() if now is None else now)
    end = reward_time(now) - REWARD_LAST_DAYS * 86400  # the last round's 22:00
    if end > ROUND_START.timestamp() and _once(world, f"arena.reward.{end}"):
        arena_broadcast(world, chat_template.message(chat_template.MSG_ARENA_END, []))
        round_num = generate_reward(world, now)
        reward_lucky(world, end, round_num)
        generate_lucky(world, end)
        _broadcast_top(world)
    if now >= end + OPEN_DELAY and now < end + 86400 and _once(world, f"arena.start.{end}"):
        arena_broadcast(world, chat_template.message(chat_template.MSG_ARENA_START, []))
    _schedule(world, now, end + OPEN_DELAY if now < end + OPEN_DELAY else reward_time(now))


def _once(world: World, key: str) -> bool:
    from . import boss

    return boss._once(world, key)


def _schedule(world: World, now: int, at: int) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    old = _timer.pop(id(world), None)
    if old is not None:
        old.cancel()
    _timer[id(world)] = loop.call_later(max(1, at - now + 1), _on_timer, world)


def _on_timer(world: World) -> None:
    _timer.pop(id(world), None)
    try:
        with world.database.transaction():
            run_due(world)
    except Exception:  # noqa: BLE001 - a timer must not take the loop down; the job runs on the next call
        logging.getLogger(__name__).exception("arena timer failed")


def _info(world: World, uid: int) -> dict[str, Any]:
    """``ArenaLogic::getInfo`` plus the activity fields, without ``va_opponents``."""
    info = _get(world, uid)
    if info is None:
        join(world, uid)
        info = _get(world, uid)
        assert info is not None
    res = {k: v for k, v in info.items() if k != "va_opponents"}
    res["opponents"] = opponents(world, info["va_opponents"])
    res["reward_time"] = reward_time()
    res["last_day"] = REWARD_LAST_DAYS
    res["activity_begin_time"] = int(datetime.fromisoformat(ACTIVITY_BEGIN).timestamp())
    res["activety_end_time"] = int(datetime.fromisoformat(ACTIVITY_END).timestamp())
    res["active_rate"] = ACTIVITY_RATE
    return res


def messages(world: World, uid: int) -> list[dict[str, Any]]:
    """``getMsg``: the latest 10 challenges made or received."""
    rows = [*world.database.select(MSG_TABLE, ["id", *MSG_FIELDS], [("attack_uid", "=", uid)]),
            *world.database.select(MSG_TABLE, ["id", *MSG_FIELDS], [("defend_uid", "=", uid)])]
    rows.sort(key=lambda r: -int(r["id"]))
    return [dict(r) for r in rows[:MSG_NUM]]


@rpc("arena.getInfo")
def get_info(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    _check_enter(world, uid)
    return {"ret": "ok", "res": _info(world, uid)}


@rpc("arena.enterArena")
def enter_arena(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    _check_enter(world, uid)
    session.values["global.arenaId"] = 1
    res = _info(world, uid)
    res["arena_msg"] = messages(world, uid)
    res["broadcast"] = _last_broadcast.get(id(world), [])
    return {"ret": "ok", "res": res}


@rpc("arena.leaveArena")
def leave_arena(session: Session) -> None:
    _check_enter(session.world, _uid(session))
    session.values.pop("global.arenaId", None)


def _cd_cost(cdtime: int) -> int:
    """``fightcdtimeCost``: 2 gold a started minute."""
    diff = int(cdtime) - int(time.time())
    return 0 if diff <= 0 else -(-diff // CDTIME_PER_GOLD) * 2


def _pay(world: World, uid: int, gold: int) -> None:
    if gold and not user.add_resource(world, uid, "gold_num", -gold):
        raise RpcError("fake", "not enough gold")


@rpc("arena.clearCdtime")
def clear_cdtime(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    _check_enter(world, uid)
    info = _get(world, uid)
    if info is None:
        raise RpcError("fake", "not in the arena")
    cost = _cd_cost(int(info["fight_cdtime"]))
    _pay(world, uid, cost)
    world.database.update(TABLE, {"fight_cdtime": int(time.time())}, [("uid", "=", uid)])
    return {"ret": "ok", "cost": cost}


def _buy(world: World, uid: int, info: dict[str, Any], num: int) -> int:
    """``buyAddedChallenge__``: the gold for ``num`` more challenges today."""
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    config = world.table("VIP")[vip]["arena_times_gold"]
    if num <= 0 or int(info["added_challenge_num"]) + num > int(config["num"]):
        raise RpcError("fake", "cannot buy that many challenges")
    info["added_challenge_num"] = int(info["added_challenge_num"]) + num
    info["last_buy_challenge_time"] = int(time.time())
    return num * int(config["gold"])


@rpc("arena.buyAddedChallenge")
def buy_added_challenge(session: Session, num: Any) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    _check_enter(world, uid)
    info = _get(world, uid)
    if info is None:
        raise RpcError("fake", "not in the arena")
    cost = _buy(world, uid, info, int(num))
    _pay(world, uid, cost)
    _save(world, info)
    return {"ret": "ok", "cost": cost}


def _battle_side(world: World, uid: int) -> dict[str, Any]:
    """``getUserForBattle``: the current formation at full health."""
    fighters = list(user_formation(world, uid))
    if not any(fighters):
        raise RpcError("fake", "no hero in the formation")
    heroes = creature.formation_info(fighters)
    for info in heroes.values():
        info["currHp"] = info["maxHp"]
    fields = user.get_fields(world, uid, ["uname", "cur_formation"])
    return {"name": fields["uname"], "level": user.master_level(world, uid), "isPlayer": True, "flag": 0,
            "formation": int(fields["cur_formation"]), "uid": uid, "arrHero": heroes}


@rpc("arena.challenge")
def challenge(session: Session, position: Any, atked_uid: Any = 0, buy_num: Any = 0,
              clear_cd: Any = 0) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    _check_enter(world, uid)
    position, atked_uid = int(position), int(atked_uid or 0)
    result: dict[str, Any] = {"ret": "ok", "atk": {}, "cost": 0, "opponents": []}
    info = _get(world, uid)
    if info is None:
        raise RpcError("sys", "not in the arena")
    if int(buy_num):
        cost = _buy(world, uid, info, int(buy_num))
        _pay(world, uid, cost)
        result["cost"] += cost
    if int(info["challenge_num"]) >= FREE_CHALLENGE_NUM:
        if int(info["added_challenge_num"]) <= 0:
            raise RpcError("fake", "no challenge left today")
        info["added_challenge_num"] = int(info["added_challenge_num"]) - 1
    if int(info["fight_cdtime"]) > time.time():
        if not int(clear_cd):
            raise RpcError("fake", "cooldown")
        cost = _cd_cost(int(info["fight_cdtime"]))
        _pay(world, uid, cost)
        result["cost"] += cost
    if position not in info["va_opponents"]:
        return {**result, "ret": "position_err"}
    defender_row = world.database.select_one(TABLE, ["uid", "position", "cur_suc", "history_max_suc", "va_opponents"],
                                             [("position", "=", position)])
    if defender_row is None:
        return {**result, "ret": "position_err"}
    defender = dict(defender_row)
    if atked_uid and atked_uid != int(defender["uid"]):
        return {**result, "ret": "opponents_err"}
    atked_uid = int(defender["uid"])

    me, them = user.get_fields(world, uid, ["uname"]), user.get_fields(world, atked_uid, ["uname"])
    msg = {"attack_uid": uid, "attack_name": me["uname"], "defend_uid": atked_uid, "defend_name": them["uname"],
           "attack_time": int(time.time()), "attack_position": int(info["position"]),
           "defend_position": int(defender["position"]), "attack_res": 0, "attack_replay": 0}
    level = user.master_level(world, uid)
    reward = {"prestige": REWARD_PRESTIGE, "experience": REWARD_EXPERIENCE * level}
    fight = battle.do_hero(world, _battle_side(world, uid), _battle_side(world, atked_uid), battle.ROUND_NORMAL,
                           lambda server: dict(reward), None,
                           {"bgid": BATTLE_BJID, "musicId": BATTLE_MUSIC_ID, "type": BATTLE_TYPE_ARENA})
    server = fight["server"]
    won = battle.APPRAISAL[server["appraisal"]] <= battle.APPRAISAL["D"]
    now = int(time.time())
    info["challenge_num"] = int(info["challenge_num"]) + 1
    info["last_challenge_time"] = now
    notices: list[tuple[int, int, int, int]] = []  # EnAchievements::notify (uid, kind, value, value 2)
    found: dict[int, int] = {}  # arrBroadcast: priority -> value
    if won:
        info["fight_cdtime"] = now + FIGHT_SUC_CDTIME
        diff = int(info["position"]) - int(defender["position"])
        if diff > 0:
            info["position"], defender["position"] = int(defender["position"]), int(info["position"])
            defender["va_opponents"] = opponent_positions(world, int(defender["position"]))
            info["upgrade_continue"] = int(info["upgrade_continue"]) + diff
            info["history_min_position"] = min(int(info["history_min_position"]), int(info["position"]))
            if info["position"] == 1:
                notices.append((uid, achievements.ARENA_NO_1, 1, 1))
                found[0] = 1
            climb = upgrade_broadcast(int(info["upgrade_continue"]) - diff, int(info["upgrade_continue"]))
            if climb != -1:
                found[3] = climb
            notices.append((uid, achievements.ARENA_POSITION_UP, int(defender["position"]), int(info["position"])))
        if int(defender["cur_suc"]) >= MIN_CONTINUE_END:
            found[1] = int(defender["cur_suc"])
        defender["cur_suc"] = 0
        defender["upgrade_continue"] = 0
        info["va_opponents"] = opponent_positions(world, int(info["position"]))
        info["cur_suc"] = int(info["cur_suc"]) + 1
        if info["cur_suc"] in CONTINUE_SUC:
            found[2] = info["cur_suc"]
        if info["cur_suc"] > int(info["history_max_suc"]):
            info["history_max_suc"] = info["cur_suc"]
            notices.append((uid, achievements.ARENA_KEEP_WIN_NUM, info["cur_suc"], 1))
        msg["attack_res"] = 1
        result["opponents"] = opponents(world, info["va_opponents"])
    else:
        # 🧪 invented (the user's request, as for campaign fights): no cooldown for VIP characters
        vip = int(user.get_fields(world, uid, ["vip"])["vip"])
        info["fight_cdtime"] = now + (0 if vip > 0 else FIGHT_FAIL_CDTIME)
        info["cur_suc"] = 0
        info["upgrade_continue"] = 0
        defender["cur_suc"] = int(defender["cur_suc"]) + 1
        if defender["cur_suc"] > int(defender["history_max_suc"]):
            defender["history_max_suc"] = defender["cur_suc"]
            notices.append((int(defender["uid"]), achievements.ARENA_KEEP_WIN_NUM, defender["cur_suc"], 1))
    # updateChallenge: the two places change hands (``position`` is unique, so one moves aside first)
    world.database.update(TABLE, {"position": -uid}, [("uid", "=", uid)])
    _save(world, defender)
    _save(world, info)
    msg["attack_replay"] = int(server["brid"])
    world.database.insert(MSG_TABLE, msg)
    _refresh_defender(world, defender, msg, won)
    for who, kind, value_1, value_2 in notices:
        achievements.notify(world, who, kind, value_1, value_2)
    if any(kind == achievements.ARENA_NO_1 for _who, kind, _v1, _v2 in notices):  # sendArenaTopFailed
        chat_template.arena_top_failed(world, uid, int(defender["uid"]), int(server["brid"]))
    _attack_broadcast(world, found, uid, int(defender["uid"]))

    user.add_resource(world, uid, "prestige_num", reward["prestige"])
    user.add_resource(world, uid, "experience_num", reward["experience"])
    daytask.notify(world, uid, daytask.ARENA_CHALLENGE)
    active.add_times(world, uid, active.ARENA)
    from . import festival

    festival.add_ex_point(world, uid, festival.EX_ARENA)
    task.notify_operate(world, uid, OPERATE_ARENA_CHALLENGE)
    fields = user.get_fields(world, uid, ["experience_num", "prestige_num"])
    result.update(atk={"fightRet": fight["client"], "appraisal": server["appraisal"]},
                  experience_num=fields["experience_num"], prestige_num=fields["prestige_num"],
                  fight_cdtime=info["fight_cdtime"], arena_msg=msg)
    return result


def _refresh_defender(world: World, defender: dict[str, Any], msg: dict[str, Any], won: bool) -> None:
    """``executeTask('arena.arenaDataRefresh')``: an online defender in the arena gets its new place and opponents
    (``arenaDataRefresh``); one elsewhere who lost a place is told (``arena.defeatedNotice``)."""
    target = world.session_of(int(defender["uid"]))
    if target is None:
        return
    from . import city

    info: dict[str, Any] = {"position": int(defender["position"]), "arena_msg": msg,
                            "opponents": opponents(world, defender["va_opponents"]) if won else []}
    if target.values.get("global.arenaId") == 1:
        city._send(target, target, PUSH_DATA_REFRESH, info)
    elif msg["attack_res"] == 1 and msg["attack_position"] > msg["defend_position"]:
        city._send(target, target, PUSH_DEFEATED_NOTICE, [info])


@rpc("arena.getPositionList")
def get_position_list(session: Session) -> list[dict[str, Any]]:
    world, uid = session.world, _uid(session)
    _check_enter(world, uid)
    rows = world.database.select(TABLE, ["uid", "position"], [("position", "<=", NUM_OF_POSITION_LIST),
                                                              ("position", ">", 0)])
    return [{"uid": int(r["uid"]), "position": int(r["position"])} | _user_info(world, int(r["uid"]))
            for r in sorted(rows, key=lambda r: int(r["position"]))]


@rpc("arena.refreshPlayerList")
def refresh_player_list(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    info = _get(world, uid)
    if info is None:
        raise RpcError("sys", "not in the arena")
    new = opponent_positions(world, int(info["position"]))
    _pay(world, uid, REFRESH_OPPONENTS_GOLD)
    world.database.update(TABLE, {"va_opponents": new}, [("uid", "=", uid)])
    return {"ret": "ok", "opponents": opponents(world, new)}


@rpc("arena.getRewardLuckyList")
def get_reward_lucky_list(session: Session) -> dict[str, Any]:
    """``getRewardLuckyList``"""
    _check_enter(session.world, _uid(session))
    return lucky_lists(session.world)


@rpc("arena.getPositionReward")
def get_position_reward(session: Session) -> dict[str, Any]:
    """``getPositionReward``: pays the waiting ranking reward."""
    world, uid = session.world, _uid(session)
    _check_enter(world, uid)
    row = world.database.select_one(TABLE, ["va_reward", "reward_time"], [("uid", "=", uid)])
    if row is None:
        raise RpcError("fake", "not in the arena")
    reward = row["va_reward"]
    if not reward:
        return {"ret": "fail", "res": {}}
    if int(row["reward_time"]) <= time.time() - REWARD_LAST_DAYS * 86400:
        return {"ret": "out_of_date", "res": {}}
    world.database.update(TABLE, {"va_reward": []}, [("uid", "=", uid)])
    res = {k: reward[k] for k in ("belly", "prestige", "experience", "position")}
    user.add_resource(world, uid, "belly_num", int(res["belly"]))
    user.add_resource(world, uid, "prestige_num", int(res["prestige"]))
    user.add_resource(world, uid, "experience_num", int(res["experience"]))
    return {"ret": "ok", "res": res}
