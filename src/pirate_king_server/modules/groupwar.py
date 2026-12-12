"""Camp war, "pirate battlefield" (``rpcfw/module/groupwar``; ``t_group_war_user``, ``t_group_war_resource``).

Every day (``GROUP_BATTLE.battleDayArr``) two halves of ``battleDuration`` seconds, ``halfRoundInterval`` apart, from
``startTime`` (19:45): battle ``2·weekday - 1`` (group 1 attacks group 2), then ``2·weekday`` (group 2 attacks).
Groups 1 and 2 are the war's own two sides, not the camps. From level ``joinMinLevel`` a character enters the
battlefield (``enter`` / ``getEnterInfo``), and joins (``join``) through one of its side's portals: it waits in that
portal's queue, walks its road, fights the first enemy met (the loser leaves the field and waits ``joinCdTime`` to
join again, the winner walks on with what hp it kept) and, reaching the far end, takes one resource from the other
side (``touchDown``). Joining, kills (score by win streak, plus a share of the loser's score when a streak is ended)
and touchdowns give score and honour (the honour shop's points). At each half's end every participant gets the
result (``sc.groupwar.reckon``); after the second half, rank rewards by score (``GROUP_BATTLE_RANK``) and the winning
side's bonus go out by mail 1601.

Ported from rpcfw: the calls, schedule, rewards, score rules, inspiring (costs and cooldown), the join cooldown and
its gold removal, the data tables.

🧪 Invented: the battlefield itself ran in the closed-source lcserver. Here it is a simulation ticked every
``refreshTimeMs`` (``GroupWarConfig::$FIELD_CONF``): roads 0-4 (the middle three until ``addRoadThr`` units are on
the field, then all five, as the client draws them), portals 0-4 for the attackers and 5-9 for the defenders, one
unit let out of a portal every ``presenceIntervalMs``, ``speed`` per ms over ``roadLength``, a fight when two enemies
on a road come within ``collisionRange``, the hp kept between fights of one run, a touchdown moving one resource from
the other side to the scorer's. Inspiring: success chance ``(inspireBaseProp - inspireProbCoef × level) / 10000``,
raising both the attack and the defence level (up to ``attackDefendMaxLevel``), each level worth 1 % more damage
dealt / less taken. Harbour bots (``harbor_bots.war_bots``) fill both sides and join on their own, so a solo player
has a war; they get scores but no rewards. Players are put in a random side on first entering (rpcfw split the
arena's top 500 between the sides, which means nothing with one player). Rewards are mailed when the second half ends
(rpcfw: within 10 minutes). Leaving the battlefield takes the character's unit off the field.
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
import time
from dataclasses import dataclass, field
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import achievements, battle, chat_template, honourshop, mail, user

log = logging.getLogger(__name__)

USER_TABLE, RESOURCE_TABLE = "t_group_war_user", "t_group_war_resource"
#: ``GroupWarDAO::$USER_KEY_2_DB``
USER_KEYS = {"uid": "uid", "uname": "uname", "battleId": "battle_id", "groupId": "group_id", "killNum": "kill_num",
             "winStreak": "win_streak", "score": "score", "honour": "honour", "belly": "belly",
             "experience": "experience", "prestige": "prestige", "resource": "resource", "soul": "soul",
             "scoreTime": "score_time", "removeJoinCd": "remove_join_cd", "maxFightForce": "max_fight_force"}
#: ``GroupWarDef``
SESSION_LAST_INSPIRE_TIME = "groupBattle.lastInspireTime"
SESSION_LEAVE_BATTLE_TIME = "groupBattle.leaveBattleTime"
SESSION_QUIT_BATTLE_TIME = "groupBattle.quitBattleTime"
SESSION_GROUP_BATTLE_ID = "global.groupBattleId"
#: ``GroupWarConfig``
COEF_BASE = 10000
SCORE_TOP_N = 10
SYSTEM_MSG_FIRST_COMING = 300
#: ``GroupWarConfig::$FIELD_CONF``
REFRESH_MS = 1000
ROAD_NUM = 5
ADD_ROAD_THR = 60
BATTLE_END_CONDITION = {"attackRound": 15}
REPLAY_BG_ID, REPLAY_TYPE, REPLAY_MUSIC_ID = 28, 14, 0
#: ``GroupWarConfig::$FRONT_CALLBACKS``
PUSH_REFRESH, PUSH_FIGHT_WIN, PUSH_FIGHT_LOSE = "sc.groupwar.refresh", "sc.groupwar.fightWin", "sc.groupwar.fightLose"
PUSH_TOUCH_DOWN, PUSH_FIGHT_RESULT = "sc.groupwar.touchDown", "sc.groupwar.fightResult"
PUSH_BATTLE_END, PUSH_SCORE_TOP, PUSH_RECKON = "sc.groupwar.battleEnd", "sc.groupwar.scoreTopN", "sc.groupwar.reckon"
#: ``MailTemplateID::GROUPWAR_REWARD``; ``ChatTemplateID::MSG_GROUPWAR_*``
MAIL_REWARD = 1601
MSG_ATK = 1801
MSG_FH_BEING_BEGIN, MSG_FH_BEGIN, MSG_FH_END, MSG_SH_BEGIN = 1803, 1804, 1805, 1806
MSG_BC = {MSG_FH_BEING_BEGIN: 1807, MSG_FH_BEGIN: 1808, MSG_FH_END: 1809, MSG_SH_BEGIN: 1810}
#: 🧪 bots on each side of a battle
BOTS_PER_SIDE = 10
#: 🧪 each inspiring level's damage change, in ``COEF_BASE`` parts
INSPIRE_LEVEL_RATIO = 100
SECONDS_OF_DAY = 86400


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _conf(world: World) -> dict[str, Any]:
    return dict(world.table("GROUP_BATTLE"))


def _int(value: Any) -> int:
    return int(value or 0)


def _pairs(value: Any) -> list[tuple[int, int]]:
    rows = value.values() if isinstance(value, dict) else value
    return [(int(r[0]), int(r[1])) for r in (list(row.values()) if isinstance(row, dict) else row for row in rows)]


def _match_level(levels: list[tuple[int, int]], key: int) -> int:
    """``getMatchLevel``: the value of the first step ``key`` fits in (else the last one)."""
    for bound, value in levels:
        if key <= bound:
            return value
    return levels[-1][1] if levels else 0


# -- schedule -----------------------------------------------------------------------------------------------------
def _clock(day_start: int, text: str) -> int:
    hours, minutes, seconds = (int(x) for x in str(text).split(":"))
    return day_start + hours * 3600 + minutes * 60 + seconds


def _day_start(now: float) -> int:
    day = time.localtime(now)
    return int(time.mktime((day.tm_year, day.tm_mon, day.tm_mday, 0, 0, 0, 0, 0, -1)))


def battle_list(world: World, now: float | None = None) -> dict[int, dict[str, int]]:
    """``getCurBattleList``: this week's battles."""
    from .boss import BOSS_OFFSET

    now = time.time() if now is None else now
    conf = _conf(world)
    weekday = time.localtime(now).tm_wday + 1  # 1 = Monday ... 7 = Sunday (date('w') with 0 -> 7)
    duration, interval = int(conf["battleDuration"]), int(conf["halfRoundInterval"])
    result: dict[int, dict[str, int]] = {}
    for day in sorted(int(d) for d in (conf["battleDayArr"].values() if isinstance(conf["battleDayArr"], dict)
                                       else conf["battleDayArr"])):
        battle_id = day * 2 - 1
        start = _clock(_day_start(now + (day - weekday) * SECONDS_OF_DAY), conf["startTime"])
        if BOSS_OFFSET >= 1800:
            start += duration * 2 + interval
        result[battle_id] = {"id": battle_id, "startTime": start, "endTime": start + duration, "attacker": 1,
                             "defender": 2}
        start += interval + duration
        result[battle_id + 1] = {"id": battle_id + 1, "startTime": start, "endTime": start + duration,
                                 "attacker": 2, "defender": 1}
    return result


def is_first_half(battle_id: int) -> bool:
    return battle_id % 2 == 1


def current_battle(world: World, now: float | None = None) -> dict[str, int] | None:
    now = time.time() if now is None else now
    return next((b for b in battle_list(world, now).values() if b["startTime"] <= now <= b["endTime"]), None)


# -- data ---------------------------------------------------------------------------------------------------------
def group_info(world: World) -> dict[int, dict[str, int]]:
    """``getAllGroupInfo`` (rows made on first use, as ``init_group_war.sql``)."""
    db = world.database
    rows = {int(r["group_id"]): r for r in db.select(RESOURCE_TABLE, ["group_id", "resource", "enter_num"], [])}
    for group_id in (1, 2):
        if group_id not in rows:
            row = {"group_id": group_id, "resource": int(_conf(world)["initResource"]), "enter_num": 0}
            db.insert(RESOURCE_TABLE, row)
            rows[group_id] = row
    return {g: {"groupId": g, "resource": int(r["resource"]), "enterNum": int(r["enter_num"])}
            for g, r in rows.items()}


def _set_group(world: World, group_id: int, **values: int) -> None:
    group_info(world)
    names = {"resource": "resource", "enterNum": "enter_num"}
    world.database.update(RESOURCE_TABLE, {names[k]: v for k, v in values.items()}, [("group_id", "=", group_id)])


def user_info(world: World, uid: int) -> dict[str, Any] | None:
    """``GroupWarDAO::getUserInfo`` (camelCase keys)."""
    row = world.database.select_one(USER_TABLE, list(USER_KEYS.values()), [("uid", "=", uid)])
    if row is None:
        return None
    return {key: row[column] for key, column in USER_KEYS.items()}


def _set_user(world: World, info: dict[str, Any]) -> None:
    """``setUserInfo``: insert, or reset everything but the fight force."""
    values = dict.fromkeys(USER_KEYS.values(), 0)
    values.update({USER_KEYS[k]: v for k, v in info.items()})
    db = world.database
    if db.select_one(USER_TABLE, ["uid"], [("uid", "=", info["uid"])]) is None:
        db.insert(USER_TABLE, values)
    else:
        values.pop("max_fight_force")
        db.update(USER_TABLE, values, [("uid", "=", info["uid"])])


def _update_user(world: World, uid: int, **values: Any) -> None:
    world.database.update(USER_TABLE, {USER_KEYS[k]: v for k, v in values.items()}, [("uid", "=", uid)])


def score_top(world: World, n: int = SCORE_TOP_N) -> list[dict[str, Any]]:
    """``getScoreTopN``"""
    rows = world.database.select(USER_TABLE, ["uid", "uname", "score"], [("battle_id", ">", 0)],
                                 order_by=[("score", False), ("kill_num", False), ("score_time", True),
                                           ("uid", True)], limit=n)
    return [{"uid": int(r["uid"]), "uname": r["uname"], "score": int(r["score"])} for r in rows]


def _entered(world: World, battle_ids: list[int], joined: bool = False) -> list[dict[str, Any]]:
    """``getAllEnterUser``"""
    where: list[tuple[str, str, Any]] = [("battle_id", "IN", battle_ids)]
    if joined:
        where.append(("score", ">", 0))
    rows = world.database.select(USER_TABLE, list(USER_KEYS.values()), where)
    return [{key: row[column] for key, column in USER_KEYS.items()} for row in rows]


def _rank_key(info: dict[str, Any]) -> tuple[int, int, int, int]:
    """``compUserScore``"""
    return (-_int(info["score"]), -_int(info["killNum"]), _int(info["scoreTime"]), _int(info["uid"]))


# -- the battlefield (🧪 lcserver) ------------------------------------------------------------------------------
@dataclass
class Unit:
    uid: int
    name: str
    tid: int
    transfer: int
    attack: bool
    side: dict[str, Any]
    x: float = 0.0
    win_streak: int = 0
    bot: bool = False

    @property
    def road(self) -> int:
        return self.transfer % ROAD_NUM

    def hp(self) -> tuple[int, int]:
        heroes = [h for h in self.side["arrHero"].values() if h]
        return (sum(int(h.get("currHp", h["maxHp"])) for h in heroes), sum(int(h["maxHp"]) for h in heroes))

    def info(self, step: float, road_length: int) -> dict[str, Any]:
        cur, most = self.hp()
        target = self.x + (step if self.attack else -step)
        return {"id": self.uid, "type": 0, "name": self.name, "tid": self.tid, "transferId": self.transfer,
                "roadX": self.x, "stopX": min(max(target, 0), road_length), "curHp": cur, "maxHp": most,
                "winStreak": self.win_streak}


@dataclass
class Battle:
    id: int
    start: int
    end: int
    attacker: int
    defender: int
    conf: dict[str, Any]
    resources: dict[int, int]
    units: dict[int, Unit] = field(default_factory=dict)
    queues: list[list[Unit]] = field(default_factory=lambda: [[] for _ in range(ROAD_NUM * 2)])
    next_out: list[float] = field(default_factory=lambda: [0.0] * (ROAD_NUM * 2))
    bots: dict[int, int] = field(default_factory=dict)  # uid -> group
    bot_ready: dict[int, float] = field(default_factory=dict)
    levels: dict[int, tuple[int, int]] = field(default_factory=dict)  # inspiring: uid -> (attack, defend)
    touchdown: list[dict[str, int]] = field(default_factory=list)
    leave: list[dict[str, int]] = field(default_factory=list)
    handle: asyncio.TimerHandle | None = None
    over: bool = False

    @property
    def prepare_end(self) -> int:
        return self.start + int(self.conf["prepareTime"])

    def group_of_side(self, attack: bool) -> int:
        return self.attacker if attack else self.defender

    def open_roads(self) -> list[int]:
        """``roadState`` 1: the middle three roads; 2: all five (the client's ``changePortals``)."""
        if self.road_state() == 2:
            return list(range(ROAD_NUM))
        return [1, 2, 3]

    def road_state(self) -> int:
        return 2 if len(self.units) + sum(len(q) for q in self.queues) >= ADD_ROAD_THR else 1

    def waiting(self, uid: int) -> bool:
        return any(u.uid == uid for q in self.queues for u in q)


_battles: dict[int, dict[int, Battle]] = {}
_timer: dict[int, asyncio.TimerHandle] = {}


def _battles_of(world: World) -> dict[int, Battle]:
    return _battles.setdefault(id(world), {})


def running(world: World, battle_id: int) -> Battle | None:
    found = _battles_of(world).get(battle_id)
    return found if found is not None and not found.over else None


def _battle_conf(world: World, last_user_num: int) -> dict[str, Any]:
    """``getBattleConf``: the ``diff`` step for last round's number of players."""
    conf = _conf(world)
    diffs = conf["diff"].values() if isinstance(conf["diff"], dict) else conf["diff"]
    chosen: dict[str, Any] = {}
    for step in sorted(diffs, key=lambda d: int(d["userNum"])):
        if last_user_num >= int(step["userNum"]):
            chosen = dict(step)
        else:
            break
    conf.update(chosen)
    return conf


def create_battle(world: World, battle_id: int, now: float | None = None) -> Battle | None:
    """``createBattle``: reset the round at its first half, then open the battlefield."""
    now = time.time() if now is None else now
    existing = _battles_of(world).get(battle_id)
    if existing is not None and existing.end >= now:
        return existing if not existing.over else None
    plan = battle_list(world, now).get(battle_id)
    if plan is None or plan["endTime"] < now:
        return None
    groups = group_info(world)
    last_users = groups[1]["enterNum"] + groups[2]["enterNum"]
    conf = _battle_conf(world, last_users)
    if is_first_half(battle_id):
        world.database.update(USER_TABLE, {c: 0 for c in USER_KEYS.values()
                                           if c not in ("uid", "uname", "max_fight_force")}, [("uid", ">", 0)])
        for group_id in (1, 2):
            _set_group(world, group_id, resource=int(conf["initResource"]))
        groups = group_info(world)
    else:
        world.database.update(USER_TABLE, {"win_streak": 0}, [("uid", ">", 0)])
    found = Battle(id=battle_id, start=plan["startTime"], end=plan["endTime"], attacker=plan["attacker"],
                   defender=plan["defender"], conf=conf,
                   resources={g: groups[g]["resource"] for g in (1, 2)})
    _battles_of(world)[battle_id] = found
    _add_bots(world, found)
    _arm(world, found, now)
    log.info("camp war battle %d open until %s", battle_id, time.strftime("%H:%M:%S", time.localtime(found.end)))
    return found


def _add_bots(world: World, found: Battle) -> None:
    from . import harbor_bots

    level = max((user.master_level(world, s.uid) for s in world.sessions if s.uid is not None), default=40)
    level = max(level, int(found.conf["joinMinLevel"]))
    for index, bot in enumerate(harbor_bots.war_bots(world, BOTS_PER_SIDE * 2, level)):
        group_id = 1 + index % 2
        info = user_info(world, bot)
        if info is None or _int(info["groupId"]) not in (1, 2):
            _set_user(world, {"uid": bot, "uname": user.get_fields(world, bot, ["uname"])["uname"],
                              "groupId": group_id})
            info = user_info(world, bot)
        assert info is not None
        found.bots[bot] = _int(info["groupId"])
        _update_user(world, bot, battleId=found.id)
        found.bot_ready[bot] = found.prepare_end + random.uniform(0, 20)


def _arm(world: World, found: Battle, now: float) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if found.handle is not None:
        found.handle.cancel()
    found.handle = loop.call_later(REFRESH_MS / 1000, _on_tick, world, found.id)


def _on_tick(world: World, battle_id: int) -> None:
    found = _battles_of(world).get(battle_id)
    if found is None or found.over:
        return
    found.handle = None
    try:
        with world.database.transaction():
            tick(world, found)
    except Exception:  # noqa: BLE001 - a timer must not take the loop down
        log.exception("camp war tick failed")
    if not found.over:
        _arm(world, found, time.time())


def _viewers(world: World, battle_id: int) -> list[Session]:
    return [s for s in world.sessions if s.uid is not None and s.values.get(SESSION_GROUP_BATTLE_ID) == battle_id]


def _send(world: World, current: Session | None, uid: int, name: str, payload: Any) -> None:
    target = world.session_of(uid)
    if target is None:
        return
    if target is current:
        target.values.setdefault("push.pending", []).append((name, payload))
    else:
        asyncio.ensure_future(target.push(name, payload))


def _broadcast(world: World, current: Session | None, found: Battle, name: str, payload: Any) -> None:
    for viewer in _viewers(world, found.id):
        assert viewer.uid is not None
        _send(world, current, viewer.uid, name, payload)


def _step(found: Battle) -> float:
    return float(found.conf["speed"]) * REFRESH_MS


def field_info(found: Battle) -> dict[str, Any]:
    step, length = _step(found), int(found.conf["roadLength"])
    return {"road": [u.info(step, length) for u in found.units.values()],
            "transfer": [len(q) for q in found.queues], "roadState": found.road_state(), "roadLength": length,
            "endTime": found.end * 1000}


def tick(world: World, found: Battle, now: float | None = None) -> None:
    """One refresh of the battlefield: bots join, portals let units out, units walk, fight and score."""
    now = time.time() if now is None else now
    if now >= found.end:
        battle_end(world, found)
        return
    if now >= found.prepare_end:
        for bot, ready in list(found.bot_ready.items()):
            if ready <= now and bot not in found.units and not found.waiting(bot):
                attack = found.bots[bot] == found.attacker
                road = random.choice(found.open_roads())
                _enqueue(world, found, bot, road + (0 if attack else ROAD_NUM), now, is_bot=True)
                found.bot_ready.pop(bot)
        _release(found, now)
        _walk(world, found, now)
    _broadcast(world, None, found, PUSH_REFRESH, {
        "attacker": {"resource": found.resources[found.attacker]},
        "defender": {"resource": found.resources[found.defender]},
        "field": {**field_info(found), "touchdown": found.touchdown, "leave": found.leave}})
    found.touchdown, found.leave = [], []


def _release(found: Battle, now: float) -> None:
    length = int(found.conf["roadLength"])
    for transfer, queue in enumerate(found.queues):
        if queue and now >= found.next_out[transfer]:
            unit = queue.pop(0)
            unit.x = 0.0 if unit.attack else float(length)
            found.units[unit.uid] = unit
            found.next_out[transfer] = now + int(found.conf["presenceIntervalMs"]) / 1000


def _walk(world: World, found: Battle, now: float) -> None:
    length, step, reach = int(found.conf["roadLength"]), _step(found), int(found.conf["collisionRange"])
    for road in range(ROAD_NUM):
        fought: set[int] = set()
        while True:
            attackers = sorted((u for u in found.units.values() if u.attack and u.road == road
                                and u.uid not in fought), key=lambda u: -u.x)
            defenders = sorted((u for u in found.units.values() if not u.attack and u.road == road
                                and u.uid not in fought), key=lambda u: u.x)
            if not attackers or not defenders or defenders[0].x - attackers[0].x > reach:
                break
            winner = _fight(world, found, attackers[0], defenders[0], now)
            fought.add(winner.uid)
    for unit in list(found.units.values()):
        if unit.uid in found.units:
            unit.x = min(unit.x + step, length) if unit.attack else max(unit.x - step, 0.0)
            if (unit.attack and unit.x >= length) or (not unit.attack and unit.x <= 0):
                _touch_down(world, found, unit, now)


def _inspired(side: dict[str, Any], attack_level: int, enemy_defend: int) -> dict[str, Any]:
    side = {**side, "arrHero": {k: dict(h) for k, h in side["arrHero"].items()}}
    bonus = (attack_level - enemy_defend) * INSPIRE_LEVEL_RATIO
    for info in side["arrHero"].values():
        for key in ("physicalAttackRatio", "magicAttackRatio", "killAttackRatio"):
            info[key] = info.get(key, 0) + bonus
    return side


def _fight(world: World, found: Battle, attacker: Unit, defender: Unit, now: float) -> Unit:
    """Two enemies meet: the replay is stored, the loser leaves the field, the winner keeps its hp."""
    atk_levels, def_levels = found.levels.get(attacker.uid, (0, 0)), found.levels.get(defender.uid, (0, 0))
    side1 = _inspired(attacker.side, atk_levels[0], def_levels[1])
    side2 = _inspired(defender.side, def_levels[0], atk_levels[1])
    result = battle.do_hero(world, side1, side2, battle.ROUND_NORMAL, None, BATTLE_END_CONDITION,
                            {"bgid": REPLAY_BG_ID, "musicId": REPLAY_MUSIC_ID, "type": REPLAY_TYPE})
    server = result["server"]
    won = battle.APPRAISAL[server["appraisal"]] <= battle.APPRAISAL["D"]
    winner, loser = (attacker, defender) if won else (defender, attacker)
    team = server["team1"] if won else server["team2"]
    hp = {int(f["hid"]): int(f["hp"]) for f in team if "hid" in f}
    for slot, info in list(winner.side["arrHero"].items()):
        if info and int(info.get("hid", 0)) in hp:
            info["currHp"] = hp[int(info["hid"])]
            if info["currHp"] <= 0:  # fallen for the rest of this run
                del winner.side["arrHero"][slot]
    terminal = loser.win_streak
    winner.win_streak += 1
    found.units.pop(loser.uid, None)
    brid = int(server["brid"])
    found.leave.append({"type": 0, "id": loser.uid})
    reward = reward_when_kill(world, winner.uid, loser.uid, winner.win_streak, terminal)
    top = score_top(world)
    for uid, key, other in ((loser.uid, PUSH_FIGHT_LOSE, "winnerName"), (winner.uid, PUSH_FIGHT_WIN, "loserName")):
        name = winner.name if other == "winnerName" else loser.name
        _send(world, None, uid, key, {"reward": reward["loser" if key == PUSH_FIGHT_LOSE else "winner"],
                                      "extra": {other: name}, "topN": top})
    _left(world, found, loser, now)
    _broadcast(world, None, found, PUSH_FIGHT_RESULT, {
        "winnerId": winner.uid, "winnerName": winner.name, "winnerType": 0, "loserId": loser.uid,
        "loserName": loser.name, "loserType": 0, "brid": brid, "winStreak": winner.win_streak,
        "terminalStreak": terminal})
    if not (attacker.bot and defender.bot):  # ``sendGroupWarAtkMeg`` (🧪 not for bot-only fights)
        chat_template.system(world, chat_template.message(MSG_ATK, [
            chat_template.user_info(world, attacker.uid), chat_template.user_info(world, defender.uid),
            {"brid": brid}]))
    return winner


def _left(world: World, found: Battle, unit: Unit, now: float) -> None:
    """Off the field: a bot comes back after the join cooldown, a player may join again after it."""
    if unit.bot:
        found.bot_ready[unit.uid] = now + int(found.conf["joinCdTime"]) + random.uniform(0, 10)
        return
    session = world.session_of(unit.uid)
    if session is not None:
        session.values[SESSION_LEAVE_BATTLE_TIME] = int(now)


def _touch_down(world: World, found: Battle, unit: Unit, now: float) -> None:
    """``touchDown``: the unit leaves the field with one resource of the other side."""
    found.units.pop(unit.uid, None)
    found.touchdown.append({"type": 0, "id": unit.uid})
    mine, theirs = found.group_of_side(unit.attack), found.group_of_side(not unit.attack)
    if found.resources[theirs] > 0:
        found.resources[theirs] -= 1
        found.resources[mine] += 1
    for group_id in (1, 2):
        _set_group(world, group_id, resource=found.resources[group_id])
    reward = reward_when_touch_down(world, unit.uid)
    _send(world, None, unit.uid, PUSH_TOUCH_DOWN, {"reward": reward, "topN": score_top(world)})
    _left(world, found, unit, now)


def _enqueue(world: World, found: Battle, uid: int, transfer: int, now: float, is_bot: bool = False,
             side: dict[str, Any] | None = None) -> float:
    """A unit waits at a portal; returns when it should be let out."""
    if side is None:
        from .port import _fighters, _side

        fighters, _ok = _fighters(world, uid)
        side = _side(world, uid, fighters)
    from . import hero

    fields = user.get_fields(world, uid, ["uname"])
    tid = int(hero.master_row(world, uid)["htid"])
    unit = Unit(uid=uid, name=fields["uname"], tid=tid, transfer=transfer, attack=transfer < ROAD_NUM, side=side,
                bot=is_bot)
    queue = found.queues[transfer]
    interval = int(found.conf["presenceIntervalMs"]) / 1000
    out = max(found.next_out[transfer], now, found.prepare_end) + len(queue) * interval
    queue.append(unit)
    return out


def battle_end(world: World, found: Battle, current: Session | None = None) -> None:
    """``battleEnd``: save the sides' resources, tell every participant the result, free the field; after the second
    half, mail the round's rewards."""
    if found.over:
        return
    found.over = True
    if found.handle is not None:
        found.handle.cancel()
        found.handle = None
    round_end = not is_first_half(found.id)
    users = _entered(world, [found.id] if not round_end else [found.id, found.id - 1])
    if round_end:
        counts = {1: 0, 2: 0}
        for info in users:
            if _int(info["groupId"]) in counts:
                counts[_int(info["groupId"])] += 1
        for group_id in (1, 2):
            _set_group(world, group_id, resource=found.resources[group_id], enterNum=counts[group_id])
    else:
        for group_id in (1, 2):
            _set_group(world, group_id, resource=found.resources[group_id])
    win_group = _win_group(found.resources[1], found.resources[2])
    for rank, info in enumerate(sorted(users, key=_rank_key), 1):
        if _int(info["battleId"]) == found.id:
            _send(world, current, _int(info["uid"]), PUSH_RECKON, {
                "roundEnd": int(round_end), "resource1": found.resources[1], "resource2": found.resources[2],
                "winGroup": win_group, "rank": rank, "score": _int(info["score"]), "killNum": _int(info["killNum"])})
    _broadcast(world, current, found, PUSH_BATTLE_END, {})
    if is_first_half(found.id):
        chat_template.system(world, chat_template.message(MSG_FH_END, []))
        chat_template.broadcast(world, chat_template.message(MSG_BC[MSG_FH_END], []))
    else:
        reward_on_end(world, found.id)
    found.units.clear()
    found.queues = [[] for _ in range(ROAD_NUM * 2)]


def _win_group(resource1: int, resource2: int) -> int:
    return 1 if resource1 > resource2 else 2 if resource1 < resource2 else 0


# -- rewards ------------------------------------------------------------------------------------------------------
def reward_when_join(world: World, uid: int) -> dict[str, int]:
    """``rewardWhenJoin``"""
    conf = _conf(world)
    score, honour = int(conf["joinScore"]), int(conf["joinHonour"])
    info = user_info(world, uid) or {}
    values: dict[str, Any] = {"score": _int(info.get("score")) + score, "honour": _int(info.get("honour")) + honour,
                              "scoreTime": int(time.time())}
    if uid > 0:
        from ..battle.hero import fight_force

        force = fight_force(world, uid)
        if force > _int(info.get("maxFightForce")):
            values["maxFightForce"] = force
    _update_user(world, uid, **values)
    if not _is_bot(world, uid):
        honourshop.add_points(world, uid, honour)
        achievements.notify(world, uid, achievements.PIRATE_BATTLE_JOIN_CNT, 1)
    return {"score": score, "honour": honour}


def reward_when_touch_down(world: World, uid: int) -> dict[str, int]:
    """``rewardWhenTouchDown``"""
    conf = _conf(world)
    score, honour = int(conf["plunderScore"]), int(conf["plunderHonour"])
    info = user_info(world, uid) or {}
    if score > 0 or honour > 0:
        _update_user(world, uid, score=_int(info.get("score")) + score, honour=_int(info.get("honour")) + honour,
                     resource=_int(info.get("resource")) + 1, scoreTime=int(time.time()))
        if not _is_bot(world, uid):
            honourshop.add_points(world, uid, honour)
    if not _is_bot(world, uid):
        achievements.notify(world, uid, achievements.PIRATE_BATTLE_RESOURCE_CNT, 1)
    return {"score": score, "honour": honour}


def reward_when_kill(world: World, winner: int, loser: int, win_streak: int, terminal: int) -> dict[str, Any]:
    """``rewardWhenKill``: the winner's score by its streak, plus a share of the loser's score when a streak is
    ended (taken from the loser)."""
    conf = _conf(world)
    kill_score = _match_level(_pairs(conf["killScoreArr"]), win_streak)
    streak_coef = _match_level(_pairs(conf["streakCoefArr"]), terminal)
    streak_honour = _match_level(_pairs(conf["streakHonourArr"]), win_streak)
    loser_info, winner_info = user_info(world, loser) or {}, user_info(world, winner) or {}
    ex_score = math.ceil(streak_coef * _int(loser_info.get("score")) / COEF_BASE)
    win_score, lose_score = kill_score + ex_score, -ex_score
    win_honour = int(conf["killHonour"]) + streak_honour
    level = user.master_level(world, winner)
    belly, exp = level * int(conf["killBelly"]), level * int(conf["killExperience"])
    prestige = int(conf["killPrestige"])
    if win_score > 0 or win_honour > 0 or belly > 0 or exp > 0 or prestige > 0:
        _update_user(world, winner, killNum=_int(winner_info.get("killNum")) + 1, winStreak=win_streak,
                     score=_int(winner_info.get("score")) + win_score,
                     honour=_int(winner_info.get("honour")) + win_honour,
                     belly=_int(winner_info.get("belly")) + belly,
                     experience=_int(winner_info.get("experience")) + exp,
                     prestige=_int(winner_info.get("prestige")) + prestige, scoreTime=int(time.time()))
        if not _is_bot(world, winner):
            for column, amount in (("belly_num", belly), ("experience_num", exp), ("prestige_num", prestige)):
                if amount:
                    user.add_resource(world, winner, column, amount)
            honourshop.add_points(world, winner, win_honour)
    if lose_score != 0:
        _update_user(world, loser, score=_int(loser_info.get("score")) + lose_score, winStreak=0)
    if not _is_bot(world, winner):
        achievements.notify(world, winner, achievements.PIRATE_BATTLE_ENEMIES_KILL, 1)
        achievements.notify(world, winner, achievements.PIRATE_BATTLE_ROB_JIFEN_CNT, ex_score)
        achievements.notify(world, winner, achievements.PIRATE_BATTLE_CONTIOUS_WIN, win_streak)
    if not _is_bot(world, loser):
        achievements.notify(world, loser, achievements.PIRATE_BATTLE_LOSE_CNT, 1)
    return {"winner": {"score": win_score, "plunderScore": ex_score, "honour": win_honour, "belly": belly,
                       "experience": exp, "prestige": prestige},
            "loser": {"score": lose_score, "plunderScore": ex_score}}


def _is_bot(world: World, uid: int) -> bool:
    from .harbor_bots import is_bot

    return is_bot(world, uid)


def group_reward_coef(world: World, resource1: int, resource2: int) -> dict[int, float]:
    """``calcGroupRewardCoef``"""
    conf = _conf(world)
    win_group = _win_group(resource1, resource2)
    if not win_group:
        return {1: 1.0, 2: 1.0}
    win, lose = (resource1, resource2) if win_group == 1 else (resource2, resource1)
    ratio = 10000 if lose == 0 else win / lose
    top, low = int(conf["resourceRewardMax"]), int(conf["resourceRewardMin"])
    return {win_group: 1 + min(top, max((ratio - 1) * top, low)) / COEF_BASE, 3 - win_group: 1.0}


def rank_reward(world: World, uid: int, rank: int, coef: float) -> dict[str, Any]:
    """``getRankReward``: the rank's row (the last one past the table)."""
    table = world.table("GROUP_BATTLE_RANK")
    row = table.get(rank) or table[max(table)]
    level = user.master_level(world, uid)
    items = row.get("itemArr") or {}
    return {"belly": math.floor(int(row["belly"]) * level * coef),
            "experience": math.floor(int(row["experience"]) * level * coef),
            "prestige": math.floor(int(row["prestige"]) * coef), "execution": math.floor(int(row["execution"]) * coef),
            "gold": int(row["gold"]), "honour": math.floor(int(row["honour"]) * coef),
            "items": list(items.values()) if isinstance(items, dict) else list(items)}


def reward_on_end(world: World, battle_id: int) -> None:
    """``doRewardOnEnd``: the round's ranks by score, rewarded by mail (bots are ranked but not rewarded)."""
    if is_first_half(battle_id):
        return
    users = sorted(_entered(world, [battle_id, battle_id - 1], joined=True), key=_rank_key)
    groups = group_info(world)
    coefs = group_reward_coef(world, groups[1]["resource"], groups[2]["resource"])
    win_group = _win_group(groups[1]["resource"], groups[2]["resource"])
    conf = _conf(world)
    for rank, info in enumerate(users, 1):
        uid, group_id = _int(info["uid"]), _int(info["groupId"])
        if group_id > 2 or _is_bot(world, uid):
            continue
        got = rank_reward(world, uid, rank, coefs[group_id])
        belly, honour = got["belly"], got["honour"]
        if group_id == win_group:
            belly += int(conf["winBelly"]) * user.master_level(world, uid)
            honour += int(conf["winHonour"])
        honourshop.add_points(world, uid, honour)
        for column, amount in (("belly_num", belly), ("experience_num", got["experience"]),
                               ("prestige_num", got["prestige"]), ("gold_num", got["gold"])):
            if amount:
                user.add_resource(world, uid, column, amount)
        if got["execution"]:
            user.add_execution(world, uid, got["execution"])
        mail.send_system(world, uid, MAIL_REWARD, [_int(info["score"]), rank, belly, got["experience"],
                                                   got["prestige"], honour])
        if rank == 1:
            achievements.notify(world, uid, achievements.PIRATE_BATTLE_JIFEN_FIRST, 1)
        _update_user(world, uid, groupId=group_id + 10)


# -- timers (rpcfw: ``createTodayBattle`` by crontab, ``TimerTask``) ---------------------------------------------
def run_due(world: World, now: float | None = None) -> None:
    """Open the battle running now (if any) and set a timer for the next start (or its 5-minute notice)."""
    now = time.time() if now is None else now
    current = current_battle(world, now)
    if current is not None and running(world, current["id"]) is None and current["endTime"] - now > 5:
        found = create_battle(world, current["id"], now)
        if found is not None and now - current["startTime"] < 5:
            msg = MSG_FH_BEGIN if is_first_half(current["id"]) else MSG_SH_BEGIN
            chat_template.system(world, chat_template.message(msg, []))
            chat_template.broadcast(world, chat_template.message(MSG_BC[msg], []))
    upcoming = []
    for plan in battle_list(world, now).values():
        for at in (plan["startTime"] - SYSTEM_MSG_FIRST_COMING, plan["startTime"]):
            if at > now:
                upcoming.append(at)
    for plan in battle_list(world, now + 7 * SECONDS_OF_DAY).values():
        if plan["startTime"] > now:
            upcoming.append(plan["startTime"])
    _schedule(world, now, min(upcoming))


def _schedule(world: World, now: float, at: float) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    old = _timer.pop(id(world), None)
    if old is not None:
        old.cancel()
    _timer[id(world)] = loop.call_later(max(1.0, at - now + 0.5), _on_timer, world)


def _on_timer(world: World) -> None:
    _timer.pop(id(world), None)
    now = time.time()
    try:
        with world.database.transaction():
            for plan in battle_list(world, now).values():
                if is_first_half(plan["id"]) and 0 <= plan["startTime"] - now <= SYSTEM_MSG_FIRST_COMING + 1 \
                        and plan["startTime"] - now > 2:
                    chat_template.system(world, chat_template.message(MSG_FH_BEING_BEGIN, []))
                    chat_template.broadcast(world, chat_template.message(MSG_BC[MSG_FH_BEING_BEGIN], []))
            run_due(world, now)
    except Exception:  # noqa: BLE001 - a timer must not take the loop down
        log.exception("camp war timer failed")


# -- RPC methods --------------------------------------------------------------------------------------------------
@rpc("groupwar.groupBattleInfo")
def group_battle_info(session: Session) -> dict[str, Any]:
    world = session.world
    init = int(_conf(world)["initResource"])
    groups = {g: {"initResource": init, "curResource": info["resource"]} for g, info in group_info(world).items()}
    return {"battleList": list(battle_list(world).values()), "groupList": groups,
            "userInfo": user_info(world, _uid(session)) or []}


@rpc("groupwar.enter")
def enter(session: Session, battle_id: Any = 0) -> dict[str, Any]:
    """``enter``: into the running battle's scene (the side is drawn on the first time)."""
    from .status import SERVER_OPEN_YMD

    world, uid, now = session.world, _uid(session), time.time()
    conf = _conf(world)
    opened = time.mktime(time.strptime(SERVER_OPEN_YMD, "%Y%m%d"))
    if now < opened + int(conf["startDays"]) * SECONDS_OF_DAY:
        raise RpcError("fake", "camp war not open yet")
    plans = battle_list(world, now)
    wanted = int(battle_id or 0)
    plan = plans.get(wanted) if wanted else current_battle(world, now)
    if plan is None or not plan["startTime"] <= now <= plan["endTime"]:
        return {"ret": "fail"}  # 🧪 rpcfw threw; the client shows "not open" for any answer but ok / full
    if user.master_level(world, uid) < int(conf["joinMinLevel"]):
        raise RpcError("fake", "level too low for the camp war")
    found = running(world, plan["id"]) or create_battle(world, plan["id"], now)
    if found is None:
        return {"ret": "fail"}
    info = user_info(world, uid)
    if info is None or _int(info["groupId"]) == 0:
        _set_user(world, {"uid": uid, "uname": user.get_fields(world, uid, ["uname"])["uname"],
                          "groupId": random.randint(1, 2)})
    session.values[SESSION_GROUP_BATTLE_ID] = found.id
    return {"ret": "ok", "res": found.id}


@rpc("groupwar.getEnterInfo")
def get_enter_info(session: Session, battle_id: Any) -> dict[str, Any]:
    """``getEnterInfo``: the player, the sides and the field, as lcserver sent them."""
    world, uid, now = session.world, _uid(session), time.time()
    wanted = int(battle_id)
    if wanted <= 0 or wanted != session.values.get(SESSION_GROUP_BATTLE_ID):
        raise RpcError("fake", f"not in camp war battle {wanted}")
    info = user_info(world, uid)
    found = running(world, wanted)
    if info is None or found is None:
        raise RpcError("fake", "no camp war data")
    first = int(_int(info["battleId"]) == 0)
    _update_user(world, uid, battleId=wanted)
    conf = found.conf
    leave_time = _int(session.values.get(SESSION_LEAVE_BATTLE_TIME))
    attack, defend = found.levels.get(uid, (0, 0))
    last_inspire = _int(session.values.get(SESSION_LAST_INSPIRE_TIME))
    return {"ret": "ok", "res": {
        "user": {"groupId": _int(info["groupId"]), "attackLevel": attack, "defendLevel": defend,
                 "canJoinTime": leave_time + int(conf["joinCdTime"]) if leave_time else 0,
                 "readyTime": found.prepare_end, "canInspreTime": last_inspire + int(conf["inspireCdTime"])
                 if last_inspire else 0, "winStreak": found.units[uid].win_streak if uid in found.units else 0,
                 "extra": {"info": {"score": _int(info["score"]), "honour": honourshop.load(world, uid)["honour_point"],
                                    "resource": _int(info["resource"]), "removeJoinCd": _int(info["removeJoinCd"]),
                                    "isFirst": first},
                           "topN": score_top(world)}},
        "attacker": {"groupId": found.attacker, "resource": found.resources[found.attacker]},
        "defender": {"groupId": found.defender, "resource": found.resources[found.defender]},
        "field": field_info(found), "refreshMs": REFRESH_MS}} if now <= found.end else {"ret": "fail"}


@rpc("groupwar.leave")
def leave(session: Session, battle_id: Any) -> bool:
    """``leave``: out of the scene; 🧪 the character's unit leaves the field and its portal queue too."""
    world, uid = session.world, _uid(session)
    found = running(world, int(battle_id or 0))
    if found is not None:
        if found.units.pop(uid, None) is not None:
            found.leave.append({"type": 0, "id": uid})
        found.queues = [[u for u in q if u.uid != uid] for q in found.queues]
    session.values.pop(SESSION_GROUP_BATTLE_ID, None)
    return True


@rpc("groupwar.join")
def join(session: Session, battle_id: Any, transfer_id: Any) -> dict[str, Any]:
    """``join``: wait at one of the side's portals, if the join cooldown is over and the formation is fit."""
    from .port import _fighters, _side

    world, uid, now = session.world, _uid(session), time.time()
    wanted, transfer = int(battle_id), int(transfer_id)
    if wanted <= 0 or not 0 <= transfer < ROAD_NUM * 2:
        raise RpcError("fake", "bad camp war portal")
    found = running(world, wanted)
    info = user_info(world, uid)
    if found is None or info is None:
        raise RpcError("fake", "no camp war battle")
    conf = found.conf
    wait = _int(session.values.get(SESSION_QUIT_BATTLE_TIME)) + int(conf["joinReadyTime"]) - now
    if session.values.get(SESSION_QUIT_BATTLE_TIME) and wait > 0:
        return {"ret": "waitTime", "waitTime": int(wait)}
    if now < found.prepare_end:
        return {"ret": "waitTime", "waitTime": int(found.prepare_end - now) + 1}
    remain = _int(session.values.get(SESSION_LEAVE_BATTLE_TIME)) + int(conf["joinCdTime"]) - now
    if remain > 0:
        return {"ret": "cdtime", "cdtime": int(remain)}
    fighters, ok = _fighters(world, uid)
    if not ok:
        return {"ret": "lack_hp"}
    if uid in found.units or found.waiting(uid):
        return {"ret": "battling"}
    attack = _int(info["groupId"]) == found.attacker
    if (transfer < ROAD_NUM) != attack or transfer % ROAD_NUM not in found.open_roads():
        raise RpcError("fake", "not this side's portal")
    if len(found.queues[transfer]) >= int(conf["maxWaitQueue"]):
        return {"ret": "full"}
    out = _enqueue(world, found, uid, transfer, now, side=_side(world, uid, fighters))
    reward = reward_when_join(world, uid)
    return {"ret": "ok", "outTime": int(out), "reward": reward, "topN": _broadcast_top(world, session, found)}


def _broadcast_top(world: World, session: Session | None, found: Battle) -> list[dict[str, Any]]:
    """``broadcastScoreTopN`` (rpcfw sent it with a 10 % chance; here always)."""
    top = score_top(world)
    _broadcast(world, session, found, PUSH_SCORE_TOP, top)
    return top


@rpc("groupwar.inspire")
def inspire(session: Session, is_gold: Any) -> dict[str, Any]:
    """``inspire``: gold, or experience (``inspireExperienceNum`` × level, with a cooldown); a roll may raise the
    attack and defence levels (🧪 lcserver's part)."""
    world, uid, now = session.world, _uid(session), time.time()
    conf = _conf(world)
    gold = bool(is_gold)
    found = running(world, _int(session.values.get(SESSION_GROUP_BATTLE_ID)))
    if found is None:
        raise RpcError("fake", "not in a camp war battle")
    if gold:
        cost = int(conf["inspireGoldNum"])
        if not user.add_resource(world, uid, "gold_num", -cost):
            raise RpcError("fake", "lack gold")
    else:
        remain = _int(session.values.get(SESSION_LAST_INSPIRE_TIME)) + int(conf["inspireCdTime"]) - now
        if remain > 0:
            return {"ret": "cdtime", "res": int(remain)}
        cost = user.master_level(world, uid) * int(conf["inspireExperienceNum"])
        if not user.add_resource(world, uid, "experience_num", -cost):
            raise RpcError("fake", "lack experience")
        session.values[SESSION_LAST_INSPIRE_TIME] = int(now)
    attack, defend = found.levels.get(uid, (0, 0))
    top = int(conf["attackDefendMaxLevel"])
    if attack >= top and defend >= top:
        return {"ret": "full", "res": {"cost": cost, "attackLevel": attack, "defendLevel": defend}}
    chance = int(conf["inspireBaseProp"]) - int(conf["inspireProbCoef"]) * max(attack, defend)
    if random.randint(0, COEF_BASE) >= chance:
        return {"ret": "no_inspire", "res": {"cost": cost, "attackLevel": attack, "defendLevel": defend}}
    found.levels[uid] = (min(attack + 1, top), min(defend + 1, top))
    attack, defend = found.levels[uid]
    return {"ret": "ok", "res": {"cost": cost, "attackLevel": attack, "defendLevel": defend}}


@rpc("groupwar.removeJoinCd")
def remove_join_cd(session: Session) -> dict[str, Any]:
    """``removeJoinCd``: end the join cooldown for gold, dearer each time this round."""
    world, uid, now = session.world, _uid(session), time.time()
    conf = _conf(world)
    remain = _int(session.values.get(SESSION_LEAVE_BATTLE_TIME)) + int(conf["joinCdTime"]) - now
    if remain <= 0:
        return {"ret": "ok", "res": 0}
    info = user_info(world, uid)
    if info is None:
        raise RpcError("fake", "no camp war data")
    gold = int(conf["joinCdBaseGold"]) + _int(info["removeJoinCd"]) * int(conf["joinCdIncGold"])
    if not user.add_resource(world, uid, "gold_num", -gold):
        raise RpcError("fake", "lack gold")
    session.values[SESSION_LEAVE_BATTLE_TIME] = 0
    _update_user(world, uid, removeJoinCd=_int(info["removeJoinCd"]) + 1)
    return {"ret": "ok", "res": gold}


@rpc("groupwar.getAutoJoin")
def get_auto_join(session: Session) -> dict[str, int]:
    return {"isAuto": 0}


@rpc("groupwar.setAutoJoin")
def set_auto_join(session: Session, *args: Any) -> None:
    return None
