"""Guild resource battles, the world's gold mines (``rpcfw/module/worldResource``; ``t_world_resource``,
``t_world_resource_attack``; client ``WorldResBattle.swf``).

Seven gold mines (``WORLDRESOURCE``) are held by guilds. Every two days (``BATTLE_INTERVAL``) from 20:00 of the
server's opening day there is a 24-hour signup: a guild president or vice president signs the guild up for one mine
(guild level at least the mine's ``world_resource_guild_level``, not one it holds). At the signup's end the two
signed-up guilds with the most weekly contribution get the battles of that mine: the first at 19:00 of the next day
against the holder (or the mine's 15 guard armies when nobody holds it), the second at 19:20 against the first one's
winner, 10 minutes each (``SINGLE_BATTLE_DURATION``). At 20:00 the last winner holds the mine (a guild holds one at
most: winning another gives the old one up). Every day each member of a holding guild gets
``output × level × title coefficient × (1 + the guild's resource bonus)`` belly by mail 206.

Ported from rpcfw: signup and its checks and error codes, the signup ranking, the battle order, who defends, the
results, holding and giving up, the lists the client shows, the daily belly, the chat notices, guild achievement
403. From ``GuildLogic``: ``guild.inspire`` (gold 5 or experience level × 5, 10 s cooldown, achievement 305) and
``guild.openFlag`` (50 gold).

🧪 Invented: the battle scene was lcserver's (closed source), rebuilt from the client (``WRBLProxy``, ``BFMediator``):
members of both guilds enter the scene during the battle's 10 minutes; ``worldResource.battleFieldUpdate`` pushes
``[id, type, data]`` (0 enter, 1 leave, 2 vote, 3 inspire, 4 duel over, 5 duel joined, 6 battle over). Inspiring
succeeds with chance ``(9000 - 300 × level) / 10000`` (the camp war's numbers) and raises the attack or the defence
level by one, up to 10; a war flag (``Guild::$MAP_FLAG_BUFFER``: 2 wins more in a row, 10 attack levels, 10 defence
levels, both) is bought with gold, one not yet held at random. A level is 1 % more damage dealt (attack ratios) or
ignored (damage-ignore ratios). Votes (egg or flower) are one per battle and only counted. A duel
(``gb.chanllenge``) is fought at once against the other side's first member, 25 s apart, counted in the side's
``singleCount``. At the battle's end the members in the scene fight as teams on three lines
(``battle.do_multi_hero``): each fights on until beaten, up to 3 wins in a row (+2 with flag 1) against a guild; a
guild facing the guards has no win limit (as the copy group armies, so that a small guild can take a mine). Nobody in
the scene loses. The members in the scene see the replay (``ENTER_TEAM_WAR``); there is no other reward. The daily
belly goes out at 21:00 (rpcfw's crontab time is not in the repack).
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass, field
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import achievements, battle, chat_template, guild, mail, user

log = logging.getLogger(__name__)

TABLE, ATTACK_TABLE = "t_world_resource", "t_world_resource_attack"
#: ``WorldResourceConfig``
BATTLE_TIME = (0, 1200)
TIMER_SHIFT = 30
FIRST_BATTLE_END = "20:00:00"
SIGNUP_DURATION = 86400
BATTLE_DURATION = 3600
SINGLE_BATTLE_DURATION = 600
BATTLE_INTERVAL = 172800
SIGNUP_QUEUE_MAX_LENGTH = 2
MAX_OCCUPY_RESOURCE = 1
#: ``WorldResourceDef``
NO_GUILD = 0
MODULUS = 10000
ERR_OK, ERR_ALREADY_SIGNUP, ERR_HAS_RESOURCE, ERR_NOT_IN_SIGNUP_TIME = 10000, 10001, 10002, 10003
ERR_ALREADY_SIGNUP_OTHER, ERR_INVALID = 10004, 11000
#: ``MailTemplateID::WORLD_RESOURCE_AWARD``; ``ChatTemplateID::MSG_WORLD_RESOURCE_*``
MAIL_AWARD = 206
MSG_BATTLE, MSG_SIGNUP, MSG_BATTLE_NPC = 1301, 1302, 1303
#: ``GuildConf``
INSPIRE_CDTIME, INSPIRE_GOLD_NUM, INSPIRE_EXPERIENCE_NUM, OPEN_FLAG_GOLD_NUM = 10, 5, 5, 50
SESSION_LAST_INSPIRE = "guild.lastInsireTime"
PUSH_UPDATE = "worldResource.battleFieldUpdate"
PUSH_UPDATE_RES = "re.worldResource.updateRes"
FLAG_BUFFER = {1: {"attackLevel": 0, "defendLevel": 0, "maxWin": 2},
               2: {"attackLevel": 10, "defendLevel": 0, "maxWin": 0},
               3: {"attackLevel": 0, "defendLevel": 10, "maxWin": 0},
               4: {"attackLevel": 10, "defendLevel": 10, "maxWin": 0}}
#: ``GuildConf::$ARR_ROLE_RESOURCE_COEF`` / ``$ARR_OFFICIAL_RESOURCE_COEF``
ROLE_COEF = {guild.ROLE_PRESIDENT: 1.35, guild.ROLE_VICE_PRESIDENT: 1.25}
OFFICIAL_COEF = {1: 1.25, 2: 1.15, 3: 1.1, 4: 1.0, 5: 0.9, 6: 0.8}
#: the scene's update types (``WRBLProxy``)
UP_ENTER, UP_LEAVE, UP_VOTE, UP_INSPIRE, UP_CHALLENGE_OVER, UP_JOIN_CHALLENGE, UP_BATTLE_OVER = range(7)
#: 🧪 the scene
INSPIRE_MAX_LEVEL = 10
INSPIRE_BASE_PROP, INSPIRE_PROB_COEF = 9000, 300
LEVEL_RATIO = 100
BASE_MAX_WIN = 3
CHALLENGE_CD = 25
ARENA_COUNT = 3
REPLAY_BG_ID, REPLAY_MUSIC_ID = 31, 9  # ``GuildConf::MAIN_BGID`` / ``MAIN_MUSIC_ID``
REPLAY_MAIN_TYPE, REPLAY_SUB_TYPE = 5, 7  # as the copy group armies
REWARD_HOUR = 21


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _resources(world: World) -> dict[int, dict[str, Any]]:
    return {int(k): v for k, v in world.table("WORLDRESOURCE").items()}


def _resource(world: World, resource_id: int) -> dict[str, Any]:
    found = _resources(world).get(resource_id)
    if found is None:
        raise RpcError("config", f"invalid world resource id:{resource_id}")
    return found


# -- schedule -----------------------------------------------------------------------------------------------------
def first_battle_end() -> int:
    from .status import SERVER_OPEN_YMD

    return int(time.mktime(time.strptime(f"{SERVER_OPEN_YMD} {FIRST_BATTLE_END}", "%Y%m%d %H:%M:%S")))


def signup_start(now: float) -> int:
    first = first_battle_end()
    return first + int((now - first) // BATTLE_INTERVAL) * BATTLE_INTERVAL


def signup_end(now: float) -> int:
    return signup_start(now) + SIGNUP_DURATION


def battle_end_time(now: float) -> int:
    return signup_start(now) + BATTLE_INTERVAL


def battle_start_time(now: float) -> int:
    return battle_end_time(now) - BATTLE_DURATION


def in_signup(now: float) -> bool:
    return signup_start(now) < now < signup_end(now)


def fight_window(now: float, index: int) -> tuple[int, int]:
    start = battle_start_time(now) + BATTLE_TIME[index]
    return start, start + SINGLE_BATTLE_DURATION


def current_fight(now: float) -> int:
    """The battle (0 or 1) whose 10 minutes are running, else -1."""
    for index in range(len(BATTLE_TIME)):
        start, end = fight_window(now, index)
        if start <= now <= end:
            return index
    return -1


# -- data ---------------------------------------------------------------------------------------------------------
def _ensure_rows(world: World) -> None:
    """``initWorldResource.scripts.php``: a row per mine."""
    db = world.database
    have = {int(r["resource_id"]) for r in db.select(TABLE, ["resource_id"], [])}
    for resource_id in _resources(world):
        if resource_id not in have:
            db.insert(TABLE, {"resource_id": resource_id, "guild_id": 0, "cur_guild_id": 0, "signup_end_timer_id": 0,
                              "battle_end_timer_id": 0})


def _row(world: World, resource_id: int) -> dict[str, Any]:
    _ensure_rows(world)
    row = world.database.select_one(TABLE, ["resource_id", "guild_id", "cur_guild_id", "signup_end_timer_id",
                                            "battle_end_timer_id"], [("resource_id", "=", resource_id)])
    if row is None:
        raise RpcError("config", f"invalid world resource id:{resource_id}")
    return {k: int(v) for k, v in row.items()}


def occupy_guild(world: World, resource_id: int) -> int:
    return int(_row(world, resource_id)["guild_id"])


def _set_occupy(world: World, resource_id: int, guild_id: int) -> None:
    """``setOccupyGuildID``"""
    world.database.update(TABLE, {"guild_id": guild_id, "cur_guild_id": guild_id, "battle_end_timer_id": 0},
                          [("resource_id", "=", resource_id)])


def _guild_info(world: World, guild_id: int) -> dict[str, Any]:
    row = guild.get_guild(world, guild_id) or {}
    return {"guild_id": guild_id, "guild_name": row.get("name", ""),
            "guild_emblem": int(row.get("current_emblem_id") or 0), "guild_level": int(row.get("guild_level") or 0)}


def _npc_info(world: World, resource_id: int) -> dict[str, Any]:
    data = _resource(world, resource_id)
    return {"guild_id": NO_GUILD, "guild_name": data["world_resource_group_name"], "guild_emblem": 0,
            "guild_level": int(data["world_resource_level"])}


def _attacks(world: World, start: int, end: int, resource_id: int | None = None,
             guild_id: int | None = None) -> list[dict[str, Any]]:
    where: list[tuple[str, str, Any]] = [("signup_time", ">=", start), ("signup_time", "<=", end)]
    if resource_id is not None:
        where.append(("resource_id", "=", resource_id))
    if guild_id is not None:
        where.append(("guild_id", "=", guild_id))
    rows = world.database.select(ATTACK_TABLE, ["signup_id", "resource_id", "guild_id", "signup_time",
                                                "is_know_defend", "defend_guild_id", "battle_timer", "battle_replay",
                                                "win"], where)
    return sorted(({k: int(v) for k, v in r.items()} for r in rows), key=lambda r: r["signup_id"])


def _scheduled(world: World, now: float, resource_id: int | None = None) -> list[dict[str, Any]]:
    """The battles of this cycle (signups that won a place), in their order."""
    rows = [r for r in _attacks(world, signup_start(now), signup_end(now), resource_id) if r["battle_timer"]]
    return sorted(rows, key=lambda r: (r["resource_id"], r["battle_timer"]))


# -- signup end, battles, battle end (rpcfw's timers) -------------------------------------------------------------
def signup_ended(world: World, now: float) -> None:
    """``signupEnd`` for every mine: the two guilds with the most weekly contribution get the battles; the holder
    defends the first."""
    if now < signup_end(now):
        return
    for resource_id in _resources(world):
        rows = _attacks(world, signup_start(now), signup_end(now), resource_id)
        if not rows or any(r["battle_timer"] for r in rows):
            continue
        ranked = sorted(rows, key=lambda r: -int((guild.get_guild(world, r["guild_id"]) or {})
                                                 .get("week_contribute_data") or 0))
        for index, row in enumerate(ranked[:SIGNUP_QUEUE_MAX_LENGTH]):
            values = {"battle_timer": index + 1, "is_know_defend": int(index == 0),
                      "defend_guild_id": occupy_guild(world, resource_id) if index == 0 else NO_GUILD}
            world.database.update(ATTACK_TABLE, values, [("signup_id", "=", row["signup_id"])])


@dataclass
class Member:
    uid: int
    uname: str
    guild_id: int
    attack_level: int = 0
    defend_level: int = 0
    flags: list[int] = field(default_factory=list)

    def info(self) -> dict[str, Any]:
        return {"uid": self.uid, "uname": self.uname, "guildId": self.guild_id, "attackLevel": self.attack_level,
                "defendLevel": self.defend_level, "flags": list(self.flags)}


@dataclass
class Field:
    """One battle's scene (🧪 lcserver)."""
    resource_id: int
    signup_id: int
    index: int
    attack_guild: int
    defend_guild: int
    end: int
    members: dict[int, Member] = field(default_factory=dict)
    votes: dict[int, dict[str, int]] = field(default_factory=dict)
    voted: set[int] = field(default_factory=set)
    single: dict[int, int] = field(default_factory=dict)
    challenger: dict[int, int] = field(default_factory=dict)
    challenges: list[dict[str, Any]] = field(default_factory=list)
    last_challenge: dict[int, float] = field(default_factory=dict)
    handle: asyncio.TimerHandle | None = None
    over: bool = False

    def side(self, guild_id: int) -> str:
        return "attacker" if guild_id == self.attack_guild else "defender"


_fields: dict[int, dict[int, Field]] = {}
_timer: dict[int, asyncio.TimerHandle] = {}


def _fields_of(world: World) -> dict[int, Field]:
    return _fields.setdefault(id(world), {})


def _defender_now(world: World, resource_id: int) -> int:
    """``createBattle``: the current holder (this evening's winner so far), else the holder."""
    row = _row(world, resource_id)
    return int(row["cur_guild_id"] or row["guild_id"])


def open_field(world: World, resource_id: int, now: float) -> Field | None:
    """The scene of the battle running now on ``resource_id`` (made when missing)."""
    index = current_fight(now)
    if index < 0:
        return None
    rows = _scheduled(world, now, resource_id)
    row = next((r for r in rows if r["battle_timer"] == index + 1), None)
    if row is None:
        return None
    found = _fields_of(world).get(row["signup_id"])
    if found is None:
        defend = _defender_now(world, resource_id)
        found = Field(resource_id=resource_id, signup_id=row["signup_id"], index=index,
                      attack_guild=row["guild_id"], defend_guild=defend, end=fight_window(now, index)[1])
        if not row["is_know_defend"] or row["defend_guild_id"] != defend:
            world.database.update(ATTACK_TABLE, {"is_know_defend": 1, "defend_guild_id": defend},
                                  [("signup_id", "=", row["signup_id"])])
        _fields_of(world)[row["signup_id"]] = found
        _arm(world, found, now)
    return found if not found.over else None


def _arm(world: World, found: Field, now: float) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    found.handle = loop.call_later(max(0.5, found.end - now), _on_field_end, world, found.signup_id)


def _on_field_end(world: World, signup_id: int) -> None:
    found = _fields_of(world).get(signup_id)
    if found is None or found.over:
        return
    try:
        with world.database.transaction():
            fight(world, found)
    except Exception:  # noqa: BLE001 - a timer must not take the loop down
        log.exception("guild resource battle failed")


def _send(world: World, current: Session | None, uid: int, name: str, payload: Any) -> None:
    guild._push(world, current, uid, name, payload)


def _to_scene(world: World, current: Session | None, found: Field, payload: list[Any]) -> None:
    for uid in list(found.members):
        _send(world, current, uid, PUSH_UPDATE, payload)


def _to_all(world: World, current: Session | None, name: str, payload: Any) -> None:
    for session in list(world.sessions):
        if session.uid is not None:
            _send(world, current, session.uid, name, payload)


def _level_bonus(info: dict[str, Any], attack: int, defend: int) -> None:
    for key in ("physicalAttackRatio", "magicAttackRatio", "killAttackRatio"):
        info[key] = info.get(key, 0) + attack * LEVEL_RATIO
    for key in ("physicalDamageIgnoreRatio", "magicDamageIgnoreRatio", "killDamageIgnoreRatio"):
        info[key] = info.get(key, 0) + defend * LEVEL_RATIO


def _player(world: World, member: Member, max_win: int | None) -> dict[str, Any]:
    from .group_battle import _member

    team = _member(world, member.uid)
    attack, defend = member.attack_level, member.defend_level
    bonus_win = 0
    for flag in member.flags:
        attack += FLAG_BUFFER[flag]["attackLevel"]
        defend += FLAG_BUFFER[flag]["defendLevel"]
        bonus_win += FLAG_BUFFER[flag]["maxWin"]
    for info in team["arrHero"].values() if isinstance(team["arrHero"], dict) else team["arrHero"]:
        if info:
            _level_bonus(info, attack, defend)
    team["maxWin"] = max_win if max_win is not None else BASE_MAX_WIN + bonus_win
    return team


def _guards(world: World, resource_id: int) -> dict[str, Any]:
    """The mine's guard armies as a team (``defendNpc``)."""
    from ..battle import creature

    data = _resource(world, resource_id)
    members = []
    for army_id in data["world_resource_army_ids"].values():
        army = world.table("ARMY")[int(army_id)]
        team_id = int(army["monster_list_id"])
        team = world.table("TEAM")[team_id]
        members.append({"name": army.get("name") or team["display_name"], "level": int(team["display_lv"]),
                        "isPlayer": False, "flag": 0, "formation": int(team["fid"]), "uid": int(army_id),
                        "arrHero": creature.formation_info(creature.boss_formation(world.store, team_id))})
    return {"name": data["world_resource_group_name"], "level": int(data["world_resource_level"]),
            "members": members}


def _members_of(found: Field, guild_id: int) -> list[Member]:
    return [m for m in found.members.values() if m.guild_id == guild_id]


def fight(world: World, found: Field, current: Session | None = None) -> bool:
    """The battle's end: the members in the scene fight as teams; ``attackEnd`` records the winner. Returns whether
    the attackers won."""
    if found.over:
        return False
    found.over = True
    if found.handle is not None:
        found.handle.cancel()
        found.handle = None
    npc = found.defend_guild == NO_GUILD
    attackers = _members_of(found, found.attack_guild)
    if npc:
        side2 = _guards(world, found.resource_id)
        limit: int | None = max(1, len(side2["members"]))
    else:
        defenders = _members_of(found, found.defend_guild)
        side2 = {**_guild_side(world, found.defend_guild),
                 "members": [_player(world, m, None) for m in defenders]}
        limit = None
    side1 = {**_guild_side(world, found.attack_guild), "members": [_player(world, m, limit) for m in attackers]}
    if not side1["members"]:
        won, brid, client = False, 0, None
    elif not side2["members"]:
        won, brid, client = True, 0, None
    else:
        extra = {"arrEndCondition": 0, "mainBgid": REPLAY_BG_ID, "subBgid": REPLAY_BG_ID,
                 "mainMusicId": REPLAY_MUSIC_ID, "subMusicId": REPLAY_MUSIC_ID, "mainType": REPLAY_MAIN_TYPE,
                 "subType": REPLAY_SUB_TYPE}
        result = battle.do_multi_hero(world, ARENA_COUNT, BASE_MAX_WIN, side1, side2, extra)
        won, brid, client = bool(result["server"]["result"]), int(result["server"]["brid"]), result["client"]
    winner = found.attack_guild if won else found.defend_guild
    attack_end(world, found.signup_id, winner, brid)
    if client is not None:
        _to_scene(world, current, found, [0, UP_BATTLE_OVER, {"battle": client, "reward": {"prestige": 0}}])
    log.info("guild resource battle on %d: guild %d %s", found.resource_id, found.attack_guild,
             "won" if won else "lost")
    return won


def _guild_side(world: World, guild_id: int) -> dict[str, Any]:
    info = _guild_info(world, guild_id)
    return {"name": info["guild_name"], "level": info["guild_level"]}


def attack_end(world: World, signup_id: int, guild_id: int, replay_id: int) -> None:
    """``attackEnd``: the winner holds the mine for now and defends the next battle."""
    db = world.database
    row = db.select_one(ATTACK_TABLE, ["resource_id", "guild_id", "battle_timer", "signup_time"],
                        [("signup_id", "=", signup_id)])
    if row is None:
        log.error("world resource battle: signup %d does not exist", signup_id)
        return
    resource_id = int(row["resource_id"])
    db.update(TABLE, {"cur_guild_id": guild_id}, [("resource_id", "=", resource_id)])
    db.update(ATTACK_TABLE, {"battle_replay": replay_id, "win": int(int(row["guild_id"]) == guild_id)},
              [("signup_id", "=", signup_id)])
    start = signup_start(int(row["signup_time"]))
    nxt = [r for r in _attacks(world, start, start + SIGNUP_DURATION, resource_id)
           if r["battle_timer"] == int(row["battle_timer"]) + 1]
    for r in nxt:
        db.update(ATTACK_TABLE, {"is_know_defend": 1, "defend_guild_id": guild_id},
                  [("signup_id", "=", r["signup_id"])])


def battle_end(world: World, resource_id: int, current: Session | None = None) -> None:
    """``battleEnd``: the evening's last winner holds the mine, giving up any other it held."""
    info = _row(world, resource_id)
    winner, holder = info["cur_guild_id"], info["guild_id"]
    if winner != NO_GUILD:
        for other in world.database.select(TABLE, ["resource_id", "cur_guild_id"], [("guild_id", "=", winner)]):
            other_id = int(other["resource_id"])
            if other_id == resource_id:
                continue
            values = {"guild_id": NO_GUILD}
            if int(other["cur_guild_id"]) == winner:
                values["cur_guild_id"] = NO_GUILD
            world.database.update(TABLE, values, [("resource_id", "=", other_id)])
            _to_all(world, current, PUSH_UPDATE_RES, [other_id, resource_info(world, other_id)])
    _set_occupy(world, resource_id, winner)
    if holder != winner:
        _to_all(world, current, PUSH_UPDATE_RES, [resource_id, resource_info(world, resource_id)])
    if winner:
        achievements.guild_notify(world, winner, achievements.GET_WORLD_RES, 1)


def cycle_end(world: World, at: float) -> None:
    """The battle end of the cycle running at ``at``: battles never fought (nobody came, or the server was down) are
    lost by the attackers (🧪); then ``battleEnd`` for each mine fought over."""
    for found in list(_fields_of(world).values()):
        if not found.over:
            fight(world, found)
    for resource_id in _resources(world):
        rows = _scheduled(world, at, resource_id)
        if not rows:
            continue
        for row in rows:
            if not row["battle_replay"] and row["signup_id"] not in _fields_of(world):
                attack_end(world, row["signup_id"], _defender_now(world, resource_id), 0)
        battle_end(world, resource_id)


def reward(world: World, resource_id: int) -> None:
    """``reward``: the day's belly to each member of the holding guild, by mail."""
    guild_id = occupy_guild(world, resource_id)
    if guild_id == NO_GUILD:
        return
    output = int(_resource(world, resource_id)["world_resource_output"])
    row = guild.get_guild(world, guild_id)
    buffer = float(row["resource_level"]) * guild.BUFFER_PER_LEVEL / MODULUS if row else 0.0
    for member in world.database.select(guild.MEMBER_TABLE, ["uid"], [("guild_id", "=", guild_id),
                                                                       ("status", "=", guild.MEMBER_OK)]):
        uid = int(member["uid"])
        info = guild.member_info(world, uid)
        coef = ROLE_COEF.get(int(info["role_type"]), OFFICIAL_COEF.get(int(info["official"]), 1.0))
        belly = int(round(output * user.master_level(world, uid) * coef * (1 + buffer)))
        user.add_resource(world, uid, "belly_num", belly)
        mail.send_system(world, uid, MAIL_AWARD, [{"world_resource_id": resource_id}, belly])


# -- timers -------------------------------------------------------------------------------------------------------
def _jobs(now: float) -> list[tuple[float, str, int]]:
    """This cycle's (and the next day's) times: signup end, the battles' starts, the battle end, the daily belly."""
    jobs: list[tuple[float, str, int]] = []
    for base in (now, now + BATTLE_INTERVAL):
        jobs.append((signup_start(base), "signup", 0))
        jobs.append((signup_end(base), "signupEnd", 0))
        for index in range(len(BATTLE_TIME)):
            jobs.append((fight_window(base, index)[0], "battleStart", index))
        jobs.append((battle_end_time(base) - TIMER_SHIFT, "battleEnd", 0))
    day = time.localtime(now)
    for days in (0, 1):
        at = time.mktime((day.tm_year, day.tm_mon, day.tm_mday + days, REWARD_HOUR, 0, 0, 0, 0, -1))
        jobs.append((at, "reward", 0))
    return sorted(jobs)


def _done(world: World, key: str, now: float) -> bool:
    conn = world.database.conn
    if conn.execute("SELECT 1 FROM t_emu_meta WHERE key = ?", (key,)).fetchone():
        return True
    conn.execute("INSERT INTO t_emu_meta (key, value) VALUES (?, ?)", (key, str(int(now))))
    return False


def run_due(world: World, now: float | None = None) -> None:
    """The cycle's jobs whose time has come (once each), the running battles' scenes, then a timer for the next."""
    now = time.time() if now is None else now
    _ensure_rows(world)
    signup_ended(world, now)
    for found in list(_fields_of(world).values()):
        if not found.over and now >= found.end:
            fight(world, found)
    for end in (signup_start(now), battle_end_time(now)):  # the last cycle's end, this cycle's end
        due = now >= end - TIMER_SHIFT and bool(_scheduled(world, end - BATTLE_DURATION))
        if due and not _done(world, f"worldres.end.{end}", now):
            cycle_end(world, end - BATTLE_DURATION)
    if current_fight(now) >= 0:
        for resource_id in _resources(world):
            open_field(world, resource_id, now)
    day = time.strftime("%Y%m%d", time.localtime(now))
    if time.localtime(now).tm_hour >= REWARD_HOUR and not _done(world, f"worldres.reward.{day}", now):
        for resource_id in _resources(world):
            reward(world, resource_id)
    _schedule(world, now)


def _notices(world: World, now: float) -> None:
    """``chatSignupStart`` / ``chatBattleStart`` when their time is now."""
    if abs(now - signup_start(now)) < 5:
        chat_template.system(world, chat_template.message(MSG_SIGNUP, []))
    index = current_fight(now)
    if index >= 0 and now - fight_window(now, index)[0] < 5:
        for row in _scheduled(world, now):
            if row["battle_timer"] != index + 1:
                continue
            attack = {"guild_id": row["guild_id"], "guild_name": _guild_info(world, row["guild_id"])["guild_name"]}
            defend_id = _defender_now(world, row["resource_id"])
            members = _guild_uids(world, row["guild_id"])
            if defend_id == NO_GUILD:
                msg = chat_template.message(MSG_BATTLE_NPC, [{"world_resource_id": row["resource_id"]}, attack])
            else:
                defend = {"guild_id": defend_id, "guild_name": _guild_info(world, defend_id)["guild_name"]}
                msg = chat_template.message(MSG_BATTLE, [{"world_resource_id": row["resource_id"]}, attack, defend])
                members += _guild_uids(world, defend_id)
            chat_template.personal(world, members, msg)


def _guild_uids(world: World, guild_id: int) -> list[int]:
    rows = world.database.select(guild.MEMBER_TABLE, ["uid"], [("guild_id", "=", guild_id),
                                                               ("status", "=", guild.MEMBER_OK)])
    return [int(r["uid"]) for r in rows]


def _schedule(world: World, now: float) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    old = _timer.pop(id(world), None)
    if old is not None:
        old.cancel()
    upcoming = [at for at, _job, _index in _jobs(now) if at > now + 1]
    _timer[id(world)] = loop.call_later(max(1.0, min(upcoming) - now + 0.5), _on_timer, world)


def _on_timer(world: World) -> None:
    _timer.pop(id(world), None)
    now = time.time()
    try:
        with world.database.transaction():
            _notices(world, now)
            run_due(world, now)
    except Exception:  # noqa: BLE001 - a timer must not take the loop down
        log.exception("guild resource timer failed")


def chat_for_login(world: World, uid: int, now: float | None = None) -> None:
    """``chatBattle4UserLogin``: a member of a guild fighting now is told so on login."""
    now = time.time() if now is None else now
    guild_id = guild.guild_id_of(world, uid)
    index = current_fight(now)
    if not guild_id or index < 0:
        return
    for row in _scheduled(world, now):
        defend_id = _defender_now(world, row["resource_id"])
        if row["battle_timer"] != index + 1 or guild_id not in (row["guild_id"], defend_id) or row["battle_replay"]:
            continue
        attack = {"guild_id": row["guild_id"], "guild_name": _guild_info(world, row["guild_id"])["guild_name"]}
        if defend_id == NO_GUILD:
            msg = chat_template.message(MSG_BATTLE_NPC, [{"world_resource_id": row["resource_id"]}, attack])
        else:
            defend = {"guild_id": defend_id, "guild_name": _guild_info(world, defend_id)["guild_name"]}
            msg = chat_template.message(MSG_BATTLE, [{"world_resource_id": row["resource_id"]}, attack, defend])
        chat_template.personal(world, [uid], msg)


# -- lists --------------------------------------------------------------------------------------------------------
def resource_info(world: World, resource_id: int) -> dict[str, Any] | list[Any]:
    """``worldResourceInfo``: the holder, or ``[]``."""
    holder = occupy_guild(world, resource_id)
    return _guild_info(world, holder) if holder != NO_GUILD else []


def resource_infos(world: World) -> dict[int, dict[str, Any]]:
    """``worldResourceInfos`` (the mines held)."""
    _ensure_rows(world)
    return {int(r["resource_id"]): _guild_info(world, int(r["guild_id"]))
            for r in world.database.select(TABLE, ["resource_id", "guild_id"], [("guild_id", ">", 0)])}


def _is_manager(world: World, uid: int) -> bool:
    """``isGuildRight``: a president or vice president."""
    member = guild.get_member(world, uid)
    return bool(member and member["guild_id"] and member["status"] == guild.MEMBER_OK
                and member["role_type"] in guild.PRIV_BOTH)


@rpc("worldResource.guildworldResourceInfos")
def guild_world_resource_infos(session: Session) -> dict[str, Any]:
    """``guildworldResourceInfos``: the mines held, and this cycle's signups of the guild."""
    world, now = session.world, time.time()
    guild_id = guild.guild_id_of(world, _uid(session))
    rows = _attacks(world, signup_start(now), signup_end(now), guild_id=guild_id) if guild_id else []
    return {"world_resources": resource_infos(world), "signup_list": [{"resource_id": r["resource_id"]}
                                                                       for r in rows]}


@rpc("worldResource.worldResourceInfos")
def world_resource_infos(session: Session) -> dict[int, Any]:
    return resource_infos(session.world)


@rpc("worldResource.worldResourceInfo")
def world_resource_info(session: Session, resource_id: Any) -> Any:
    return resource_info(session.world, int(resource_id))


@rpc("worldResource.worldResourceSignupList")
def world_resource_signup_list(session: Session, resource_id: Any) -> list[dict[str, Any]]:
    """``worldResourceSignupList``: the guilds signed up for a mine (only during the signup)."""
    world, now = session.world, time.time()
    if not in_signup(now):
        return []
    result = []
    for row in _attacks(world, signup_start(now), signup_end(now), int(resource_id)):
        info = _guild_info(world, row["guild_id"])
        week = int((guild.get_guild(world, row["guild_id"]) or {}).get("week_contribute_data") or 0)
        result.append({**info, "guild_week_contribution": week})
    return result


@rpc("worldResource.worldResourceAttackList")
def world_resource_attack_list(session: Session) -> dict[int, list[dict[str, Any]]]:
    """``worldResourceAttackList``: this cycle's battles (during the signup, the last cycle's)."""
    world, now = session.world, time.time()
    start, end = signup_start(now), signup_end(now)
    if in_signup(now):
        start, end = start - BATTLE_INTERVAL, end - BATTLE_INTERVAL
    result: dict[int, list[dict[str, Any]]] = {}
    for row in _attacks(world, start, end):
        if not row["battle_timer"]:
            continue
        entry: dict[str, Any] = {"attack": _guild_info(world, row["guild_id"])}
        if row["is_know_defend"]:
            entry["defend"] = [] if row["defend_guild_id"] == NO_GUILD else _guild_info(world, row["defend_guild_id"])
        entry.update({"replay": row["battle_replay"], "win": row["win"]})
        result.setdefault(row["resource_id"], []).append(entry)
    return result


# -- signup, give up ------------------------------------------------------------------------------------------------
@rpc("worldResource.signup")
def signup(session: Session, resource_id: Any) -> dict[str, int]:
    """``signup``"""
    world, uid, now = session.world, _uid(session), time.time()
    wanted = int(resource_id)
    if not in_signup(now):
        return {"error_code": ERR_NOT_IN_SIGNUP_TIME}
    if not _is_manager(world, uid):
        return {"error_code": ERR_INVALID}
    guild_id = guild.guild_id_of(world, uid)
    row = guild.get_guild(world, guild_id)
    if row is None:
        return {"error_code": ERR_INVALID}
    if int(_resource(world, wanted)["world_resource_guild_level"]) > int(row["guild_level"]):
        return {"error_code": ERR_INVALID}
    if occupy_guild(world, wanted) == guild_id:
        return {"error_code": ERR_HAS_RESOURCE}
    mine = [r["resource_id"] for r in _attacks(world, signup_start(now), signup_end(now), guild_id=guild_id)]
    if wanted in mine:
        return {"error_code": ERR_ALREADY_SIGNUP}
    if mine:
        return {"error_code": ERR_ALREADY_SIGNUP_OTHER}
    signup_id = int(world.database.conn.execute(f"SELECT COALESCE(MAX(signup_id), 0) + 1 FROM {ATTACK_TABLE}")
                    .fetchone()[0])
    world.database.insert(ATTACK_TABLE, {"signup_id": signup_id, "resource_id": wanted, "guild_id": guild_id,
                                         "signup_time": int(now), "is_know_defend": 0, "defend_guild_id": 0,
                                         "battle_timer": 0, "battle_replay": 0, "win": 0})
    return {"error_code": ERR_OK}


@rpc("worldResource.cancelSignup")
def cancel_signup(session: Session, *_: Any) -> None:
    """``cancelSignup`` was empty in rpcfw."""
    return None


@rpc("worldResource.giveup")
def giveup(session: Session, resource_id: Any) -> bool:
    """``giveup``: the holding guild's (vice) president lets the mine go, during the signup only."""
    world, uid, now = session.world, _uid(session), time.time()
    wanted = int(resource_id)
    if not in_signup(now) or not _is_manager(world, uid):
        return False
    guild_id = guild.guild_id_of(world, uid)
    if occupy_guild(world, wanted) != guild_id:
        raise RpcError("fake", f"world resource {wanted} does not belong to guild {guild_id}")
    _set_occupy(world, wanted, NO_GUILD)
    _to_all(world, session, PUSH_UPDATE_RES, [wanted, resource_info(world, wanted)])
    return True


# -- the scene ------------------------------------------------------------------------------------------------------
def _scene_of(session: Session) -> Field | None:
    found = _fields_of(session.world).get(int(session.values.get("worldResource.signupId") or 0))
    return found if found is not None and not found.over else None


def _side_info(world: World, found: Field, guild_id: int) -> dict[str, Any]:
    if guild_id == NO_GUILD:
        armies = _resource(world, found.resource_id)["world_resource_army_ids"].values()
        members = [{"uid": int(a), "uname": "", "flags": [], "attackLevel": 0, "defendLevel": 0} for a in armies]
        info = _npc_info(world, found.resource_id)
    else:
        members = [m.info() for m in _members_of(found, guild_id)]
        info = _guild_info(world, guild_id)
    return {"guildInfo": info, "members": members, "singleCount": found.single.get(guild_id, 0),
            "vote": found.votes.get(guild_id, {"egg": 0, "flower": 0}),
            "chanllenger": found.challenger.get(guild_id, 0)}


@rpc("worldResource.enter")
def enter(session: Session, resource_id: Any) -> Any:
    """``enter``: a member of either guild of the battle running now comes into its scene (🧪 the scene's state is
    the answer, as lcserver's was)."""
    world, uid, now = session.world, _uid(session), time.time()
    found = open_field(world, int(resource_id), now)
    if found is None:
        return "not_found"
    guild_id = guild.guild_id_of(world, uid)
    if not guild_id or guild_id not in (found.attack_guild, found.defend_guild):
        return "not_found"
    member = found.members.get(uid)
    if member is None:
        member = Member(uid=uid, uname=user.get_fields(world, uid, ["uname"])["uname"], guild_id=guild_id)
        found.members[uid] = member
        _to_scene(world, session, found, [uid, UP_ENTER, member.info()])
    session.values["worldResource.signupId"] = found.signup_id
    return {"lastInspireTime": int(session.values.get(SESSION_LAST_INSPIRE) or 0), "flags": list(member.flags),
            "attacker": _side_info(world, found, found.attack_guild),
            "defender": _side_info(world, found, found.defend_guild), "chanllenge": found.challenges}


@rpc("worldResource.leave")
def leave(session: Session, *_: Any) -> None:
    """``leave``: out of the scene (and out of the battle)."""
    found = _scene_of(session)
    uid = _uid(session)
    session.values.pop("worldResource.signupId", None)
    if found is not None and found.members.pop(uid, None) is not None:
        _to_scene(session.world, session, found, [uid, UP_LEAVE, {}])
    return None


@rpc("guild.inspire")
def inspire(session: Session, is_gold: Any) -> str:
    """``GuildLogic::inspire``: the cost and cooldown; 🧪 the roll and the raised level (lcserver's part)."""
    world, uid, now = session.world, _uid(session), time.time()
    found = _scene_of(session)
    if found is None or uid not in found.members:
        raise RpcError("fake", "not in a guild battle")
    if int(session.values.get(SESSION_LAST_INSPIRE) or 0) + INSPIRE_CDTIME > now:
        return "cdtime"
    gold = bool(is_gold)
    cost = INSPIRE_GOLD_NUM if gold else user.master_level(world, uid) * INSPIRE_EXPERIENCE_NUM
    if not user.add_resource(world, uid, "gold_num" if gold else "experience_num", -cost):
        return "lack_cost"
    session.values[SESSION_LAST_INSPIRE] = int(now)
    achievements.notify(world, uid, achievements.INSPIRE_TIMES, 1)
    member = found.members[uid]
    open_levels = [k for k in ("attack_level", "defend_level") if getattr(member, k) < INSPIRE_MAX_LEVEL]
    chance = INSPIRE_BASE_PROP - INSPIRE_PROB_COEF * max(member.attack_level, member.defend_level)
    if not open_levels or random.randint(0, MODULUS) >= chance:
        return "no_inspire"
    key = random.choice(open_levels)
    setattr(member, key, getattr(member, key) + 1)
    _to_scene(world, session, found, [uid, UP_INSPIRE, member.info()])
    return "ok"


@rpc("guild.openFlag")
def open_flag(session: Session) -> str:
    """``GuildLogic::openFlag``: 50 gold; 🧪 a war flag not yet held, at random."""
    world, uid = session.world, _uid(session)
    found = _scene_of(session)
    if found is None or uid not in found.members:
        raise RpcError("fake", "not in a guild battle")
    member = found.members[uid]
    left = [f for f in FLAG_BUFFER if f not in member.flags]
    if not left:
        raise RpcError("fake", "every war flag is held")
    if not user.add_resource(world, uid, "gold_num", -OPEN_FLAG_GOLD_NUM):
        return "lack_cost"
    member.flags.append(random.choice(left))
    _to_scene(world, session, found, [uid, UP_INSPIRE, member.info()])
    return "ok"


@rpc("gb.vote")
def vote(session: Session, guild_id: Any, is_flower: Any) -> str:
    """🧪 An egg or a flower for one side, once a battle."""
    found = _scene_of(session)
    uid, target = _uid(session), int(guild_id)
    if found is None or target not in (found.attack_guild, found.defend_guild):
        raise RpcError("fake", "not in a guild battle")
    if uid in found.voted:
        return "voted"
    found.voted.add(uid)
    kind = {"egg": 0, "flower": 1} if is_flower else {"egg": 1, "flower": 0}
    total = found.votes.setdefault(target, {"egg": 0, "flower": 0})
    for key, value in kind.items():
        total[key] += value
    _to_scene(session.world, session, found, [target, UP_VOTE, kind])
    return "ok"


@rpc("gb.chanllenge")
def challenge(session: Session, *_: Any) -> str:
    """🧪 A duel at once against the other side's first member (a guard army when the mine is unheld)."""
    world, uid, now = session.world, _uid(session), time.time()
    found = _scene_of(session)
    if found is None or uid not in found.members:
        raise RpcError("fake", "not in a guild battle")
    if found.last_challenge.get(uid, 0) + CHALLENGE_CD > now:
        return "cdTime"
    member = found.members[uid]
    other = found.defend_guild if member.guild_id == found.attack_guild else found.attack_guild
    if other == NO_GUILD:
        enemy_team = _guards(world, found.resource_id)["members"][0]
    else:
        enemies = _members_of(found, other)
        if not enemies:
            return "no_enemy"
        enemy_team = _player(world, enemies[0], 1)
    found.last_challenge[uid] = now
    found.challenger[member.guild_id] = uid
    _to_scene(world, session, found, [uid, UP_JOIN_CHALLENGE, member.guild_id])
    mine = _player(world, member, 1)
    extra = {"arrEndCondition": 0, "mainBgid": REPLAY_BG_ID, "subBgid": REPLAY_BG_ID, "mainMusicId": REPLAY_MUSIC_ID,
             "subMusicId": REPLAY_MUSIC_ID, "mainType": REPLAY_MAIN_TYPE, "subType": REPLAY_SUB_TYPE}
    result = battle.do_multi_hero(world, 1, 1, {**_guild_side(world, member.guild_id), "members": [mine]},
                                  {"name": enemy_team["name"], "level": enemy_team["level"],
                                   "members": [enemy_team]}, extra)
    won = bool(result["server"]["result"])
    if won:
        found.single[member.guild_id] = found.single.get(member.guild_id, 0) + 1
    attacker_side = member.guild_id == found.attack_guild
    found.challenges.append({"attacker": {"uname": member.uname if attacker_side else enemy_team["name"]},
                             "defender": {"uname": enemy_team["name"] if attacker_side else member.uname},
                             "result": "W" if won == attacker_side else "F",
                             "record": int(result["server"]["brid"])})
    found.challenger.pop(member.guild_id, None)
    _to_scene(world, session, found, [uid, UP_CHALLENGE_OVER, {}])
    return "ok"
