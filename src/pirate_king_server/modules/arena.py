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

🧪 Not ported: the ranking reward rounds (rpcfw's cron script paid every 3 days at 22:00 and locked the arena
meanwhile; here the arena never locks and ``reward_time`` is the next such time counted from an invented start,
2013-01-01), the lucky positions, broadcasts, achievements, and the push to an online defender.
"""

from __future__ import annotations

import random
import time
from datetime import datetime, timedelta
from typing import Any

from ..battle import creature
from ..battle.hero import user_formation
from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import battle, daytask, switch, task, user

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
    res["broadcast"] = []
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
    if won:
        info["fight_cdtime"] = now + FIGHT_SUC_CDTIME
        diff = int(info["position"]) - int(defender["position"])
        if diff > 0:
            info["position"], defender["position"] = int(defender["position"]), int(info["position"])
            defender["va_opponents"] = opponent_positions(world, int(defender["position"]))
            info["upgrade_continue"] = int(info["upgrade_continue"]) + diff
            info["history_min_position"] = min(int(info["history_min_position"]), int(info["position"]))
        defender["cur_suc"] = 0
        defender["upgrade_continue"] = 0
        info["va_opponents"] = opponent_positions(world, int(info["position"]))
        info["cur_suc"] = int(info["cur_suc"]) + 1
        info["history_max_suc"] = max(int(info["history_max_suc"]), int(info["cur_suc"]))
        msg["attack_res"] = 1
        result["opponents"] = opponents(world, info["va_opponents"])
    else:
        # 🧪 invented (the user's request, as for campaign fights): no cooldown for VIP characters
        vip = int(user.get_fields(world, uid, ["vip"])["vip"])
        info["fight_cdtime"] = now + (0 if vip > 0 else FIGHT_FAIL_CDTIME)
        info["cur_suc"] = 0
        info["upgrade_continue"] = 0
        defender["cur_suc"] = int(defender["cur_suc"]) + 1
        defender["history_max_suc"] = max(int(defender["history_max_suc"]), int(defender["cur_suc"]))
    # updateChallenge: the two places change hands (``position`` is unique, so one moves aside first)
    world.database.update(TABLE, {"position": -uid}, [("uid", "=", uid)])
    _save(world, defender)
    _save(world, info)
    msg["attack_replay"] = int(server["brid"])
    world.database.insert(MSG_TABLE, msg)

    user.add_resource(world, uid, "prestige_num", reward["prestige"])
    user.add_resource(world, uid, "experience_num", reward["experience"])
    daytask.notify(world, uid, daytask.ARENA_CHALLENGE)
    task.notify_operate(world, uid, OPERATE_ARENA_CHALLENGE)
    fields = user.get_fields(world, uid, ["experience_num", "prestige_num"])
    result.update(atk={"fightRet": fight["client"], "appraisal": server["appraisal"]},
                  experience_num=fields["experience_num"], prestige_num=fields["prestige_num"],
                  fight_cdtime=info["fight_cdtime"], arena_msg=msg)
    return result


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
    """Lucky positions are not drawn here (🧪): both lists stay empty."""
    _check_enter(session.world, _uid(session))
    return {"last": [], "current": []}


@rpc("arena.getPositionReward")
def get_position_reward(session: Session) -> dict[str, Any]:
    """``getPositionReward``: pays a waiting ranking reward (none is ever made here, see the module doc)."""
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
