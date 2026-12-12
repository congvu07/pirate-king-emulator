"""New-world resource mines (``rpcfw/module/npcresource``; ``NPC_RES``, ``NPC_PIRATE``, ``t_npc_resource_info``,
``t_npc_resource_user``, server level in ``t_global`` row 4).

Each page's mines (``res_id_attr_ary``: mine → income rate) are held by NPC pirate crews (``uid`` 1), drawn by
weight without repeats from the crews of the server level's band (``pirate_lev_limit`` / ``pirate_id_ary``). The
server level is the top 20 master levels summed and divided by 20, at least ``enter_min_level``; the crews fight at
``max(1, server level / 4 - 10)``.

From ``enter_min_level``, while the mines are open, a player takes a mine (``occupy_count`` a day; an NPC crew, or
another player once its ``occupy_protect_time`` is over; a 5 s fight wait). The holder is then attacked by the
crew every interval (rpcfw reads ``plunder_count`` for it: 120 s), one level stronger each time it holds; losing
gives the mine back to the crew (paying the defence level in belly, mail 1801). After ``max_occypy_time`` (or on
giving up) the holder is paid ``(25 + √(25 + rate₁ × defence level) - 2.5) × level × (rate₂ + mine rate)`` belly
(mail 1805); a player taking it over pays the old holder the same (mail 1804). ``doNpcAttackNow`` calls the next
attack at once for ``manua_cost`` (belly × level) and a ``manua_cd`` wait. Plundering an NPC-held mine
(``plunder_count`` a day) pays the same formula at the crews' level, half on a defeat, which adds a
``plunder_fail_cd`` wait (mails 1802 / 1803). Battles cost no hp. The day's battle log (100 at most) is kept per
player; ``sc.npcresource.report`` / ``npcAttack`` / ``resourceInfo`` push the changes.

rpcfw's timer tasks are asyncio timers here; whatever fell due while nobody was looking (or the server was down) is
run, in order, on the next call. ``next_npc_timer`` holds the time of the next attack and ``due_timer`` the end.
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
from ..util import is_same_day
from ..world import World
from . import battle, city, guild, item, mail, port, user

INFO_TABLE, USER_TABLE, GLOBAL_TABLE = "t_npc_resource_info", "t_npc_resource_user", "t_global"
INFO_FIELDS = ["page_id", "resource_id", "pirate_id", "uid", "army_id", "occupy_time", "due_timer", "next_npc_timer",
               "npc_count", "plunder_count"]
USER_FIELDS = ["uid", "occupy_count", "last_occupy_time", "plunder_count", "last_plunder_time", "plunder_cool_time",
               "manual_cool_time", "last_battle_time", "va_battle_info"]
#: ``NPCResourceDef``
GLOBAL_ID, GLOBAL_MODULE = 4, "npcresource"
NPC_UID = 1
SERVER_CAL_COUNT = 20
ALLOW_OCCUPY = 1
MAX_BATTLE_COUNT = 100
ARENA_ID = 100
(ERROR_UNKNOWN, ERROR_OK, ERROR_OPEN_TIME, ERROR_PROTECT_TIME, ERROR_OCCUPY_COUNT, ERROR_USER_LEVEL,
 ERROR_SAME_USER, ERROR_BATTLE_CD) = -1, 10000, 10001, 10002, 10003, 10004, 10005, 10006
ERROR_OVER_OCCUPY_COUNT, ERROR_MANUAL_CD, ERROR_GOLD, ERROR_BELLY = 10010, 10011, 10012, 10013
BATTLE_ATTACK_NPC, BATTLE_ATTACK_USER, BATTLE_DEFEND_OK, BATTLE_PLUNDER, BATTLE_DEFEND_FAIL = 1, 2, 3, 4, 5
#: ``BattleType::RESOURCE`` / ``RESOURCE_PLUNDER``
BATTLE_TYPE_RESOURCE, BATTLE_TYPE_PLUNDER = 3, 13
#: ``PortConfig::PORT_RESOURCE_FIGHT_CDTIME``
FIGHT_CDTIME = 5
#: ``MailTemplateID::NEWWORLD_RESOURCE_*``
MAIL_DEF_FAIL, MAIL_ACKNPC_SUCCESS, MAIL_ACKNPC_FAIL, MAIL_ROB_SUCCESS, MAIL_EXPIRE = 1801, 1802, 1803, 1804, 1805
PUSH_INFO, PUSH_NPC_ATTACK, PUSH_REPORT = "sc.npcresource.resourceInfo", "sc.npcresource.npcAttack", \
    "sc.npcresource.report"

_timer: dict[int, asyncio.TimerHandle] = {}


def _conf(world: World) -> Any:
    return world.table("NPC_RES")


def _i(value: Any) -> int:
    return int(value or 0)


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


# -- configuration and server level -----------------------------------------------------------------------------------
def _clock(text: Any, now: float) -> float:
    """🧪 ``strtotime("80000")``: the data's times are read as today's ``HHMMSS``."""
    digits = str(text).zfill(6)
    day = datetime.fromtimestamp(now)
    return day.replace(hour=int(digits[:2]), minute=int(digits[2:4]), second=int(digits[4:6]),
                       microsecond=0).timestamp()


def is_open(world: World, now: float | None = None) -> bool:
    """``checkOpenTime``"""
    now = time.time() if now is None else now
    conf = _conf(world)
    return _clock(conf["start_time"], now) <= now <= _clock(conf["end_time"], now)


def _top_level_average(world: World) -> int:
    """``getMasterTopLevel(0, 20)`` summed and divided by 20."""
    from .harbor_bots import NOT_BOT_SQL

    rows = world.database.conn.execute(
        f"SELECT h.level FROM t_user u JOIN t_hero h ON h.hid = u.master_hid WHERE u.status != 0 AND {NOT_BOT_SQL} "
        "ORDER BY h.level DESC LIMIT ?", (SERVER_CAL_COUNT,)).fetchall()
    return sum(int(r[0]) for r in rows) // SERVER_CAL_COUNT


def server_level(world: World, now: float | None = None) -> int:
    """``getServerLevel``. 🧪 rpcfw's daily script (``NpcResourceProcess``) runs on the first use of each day:
    the level is computed again and the NPC-held mines get new crews (``resetResourceEveryDay``)."""
    now = time.time() if now is None else now
    db = world.database
    row = db.select_one(GLOBAL_TABLE, ["value_1", "value_2"], [("sq_id", "=", GLOBAL_ID)])
    if row is not None and _i(row["value_1"]) and is_same_day(_i(row["value_2"]), now=now):
        return _i(row["value_1"])
    level = max(_top_level_average(world), _i(_conf(world)["enter_min_level"]))
    values = {"value_1": level, "value_2": int(now)}
    if row is None:
        db.insert(GLOBAL_TABLE, {"sq_id": GLOBAL_ID, "module_name": GLOBAL_MODULE, "value_3": 0, **values})
    else:
        db.update(GLOBAL_TABLE, values, [("sq_id", "=", GLOBAL_ID)])
    if row is not None:
        _new_crews(world, level, now)
    return level


def army_level(world: World, now: float | None = None) -> int:
    """``getServerArmyLevel``"""
    return max(1, int(server_level(world, now) / 4 - 10))


def _pirate_ids(world: World, level: int) -> list[int]:
    """``getPirateIdsByServerLevel`` (🧪 a level above every band takes the last)."""
    conf = _conf(world)
    bands = conf["pirate_lev_limit"]
    keys = sorted(bands)
    index = next((k for k in keys if _i(bands[k]["lev_min"]) < level <= _i(bands[k]["lev_max"])), keys[-1])
    ids = conf["pirate_id_ary"][index]
    return [int(ids[k]) for k in sorted(ids)]


def _draw_crews(world: World, level: int, exclude: set[int], number: int) -> list[int]:
    """``Util::noBackSample`` over the band's crews by ``pirate_weights``."""
    pirates = world.table("NPC_PIRATE")
    pool = {p: {"weight": _i(pirates[p]["pirate_weights"])} for p in _pirate_ids(world, level)
            if p not in exclude and p in pirates}
    if len(pool) < number:
        raise RpcError("config", f"{len(pool)} NPC crews for {number} mines")
    return [int(p) for p in item.weighted_sample(pool, number, replace=False)]


def _new_crews(world: World, level: int, now: float) -> None:
    """``resetResourceEveryDay``. 🧪 Mines a player holds keep their crew (rpcfw handed them back unpaid)."""
    for page_id in _conf(world)["res_id_attr_ary"]:
        rows = _page_rows(world, int(page_id))
        free = [r for r in rows if _i(r["uid"]) <= NPC_UID]
        kept = {_i(r["pirate_id"]) for r in rows if _i(r["uid"]) > NPC_UID}
        for row, pirate_id in zip(free, _draw_crews(world, level, kept, len(free)), strict=True):
            _reset(world, int(page_id), _i(row["resource_id"]), now, pirate_id)


# -- mines ------------------------------------------------------------------------------------------------------------
def _page_rows(world: World, page_id: int) -> list[dict[str, Any]]:
    rows = world.database.select(INFO_TABLE, INFO_FIELDS, [("page_id", "=", page_id), ("resource_id", ">", 0),
                                                            ("pirate_id", ">", 0)])
    return [{k: _i(v) for k, v in dict(r).items()} for r in rows]


def _mine(world: World, page_id: int, resource_id: int) -> dict[str, int]:
    """``getResouceInfo``"""
    row = world.database.select_one(INFO_TABLE, INFO_FIELDS, [("page_id", "=", page_id),
                                                               ("resource_id", "=", resource_id)])
    if row is None:
        raise RpcError("fake", f"no mine {page_id}/{resource_id}")
    return {k: _i(v) for k, v in dict(row).items()}


def _init_page(world: World, page_id: int, now: float) -> None:
    """``initResourceToNpcAttack``: crews for the page's mines that have no row yet."""
    pages = _conf(world)["res_id_attr_ary"]
    if page_id not in pages:
        raise RpcError("fake", f"no mine page {page_id}")
    rows = _page_rows(world, page_id)
    have = {r["resource_id"] for r in rows}
    missing = [int(r) for r in sorted(pages[page_id]) if int(r) not in have]
    if not missing:
        return
    crews = _draw_crews(world, server_level(world, now), {r["pirate_id"] for r in rows}, len(missing))
    for resource_id, pirate_id in zip(missing, crews, strict=True):
        world.database.insert(INFO_TABLE, {"page_id": page_id, "resource_id": resource_id, "pirate_id": pirate_id,
                                           "uid": NPC_UID, "army_id": 0, "occupy_time": int(now), "due_timer": 0,
                                           "next_npc_timer": 0, "npc_count": 0, "plunder_count": 0})


def _reset(world: World, page_id: int, resource_id: int, now: float, pirate_id: int | None = None) -> None:
    """``resetResourceToNpcAttack``"""
    values: dict[str, Any] = {"uid": NPC_UID, "army_id": 0, "occupy_time": int(now), "due_timer": 0,
                              "next_npc_timer": 0, "npc_count": 0, "plunder_count": 0}
    if pirate_id is not None:
        values["pirate_id"] = pirate_id
    world.database.update(INFO_TABLE, values, [("page_id", "=", page_id), ("resource_id", "=", resource_id)])


def _rate(world: World, page_id: int, resource_id: int) -> int:
    return _i(_conf(world)["res_id_attr_ary"][page_id][resource_id])


def _income(world: World, page_id: int, resource_id: int, level: int, user_level: int) -> int:
    """``getDefendIncome`` / ``getPlunderIncome``: ``level`` is the defence level or the crews' level."""
    conf = _conf(world)
    rate1, rate2 = _i(conf["income_rate_1"]), _i(conf["income_rate_2"])
    return int((25 + (math.sqrt(25 + rate1 * level) - 2.5)) * user_level * (rate2 + _rate(world, page_id, resource_id)))


def _defend_income(world: World, mine: dict[str, int], uid: int, now: float) -> int:
    """``getDefendIncome`` at ``getFinalDefendMonsterLevel``"""
    return _income(world, mine["page_id"], mine["resource_id"], army_level(world, now) + mine["npc_count"],
                   user.master_level(world, uid))


def _give_income(world: World, mine: dict[str, int], uid: int, now: float) -> int:
    """``giveIncomeToUser``"""
    belly = _defend_income(world, mine, uid, now)
    user.add_resource(world, uid, "belly_num", belly)
    return belly


def _holder_info(world: World, uid: int) -> dict[str, Any]:
    """The holder part of ``buildRetPageResInfo`` / ``_broadcastResInfo``."""
    info: dict[str, Any] = {"level": 0, "uname": "", "group_id": 0, "guild_id": 0, "guild_emblem": 0,
                            "guild_name": ""}
    if uid > NPC_UID:
        fields = user.get_fields(world, uid, ["uname", "group_id"])
        guild_id = guild.guild_id_of(world, uid)
        row = guild.get_guild(world, guild_id) if guild_id else None
        info.update(level=user.master_level(world, uid), uname=fields["uname"], group_id=_i(fields["group_id"]),
                    guild_id=guild_id, guild_emblem=_i(row["current_emblem_id"]) if row else 0,
                    guild_name=row["name"] if row else "")
    return info


def _public(world: World, mine: dict[str, int], now: float) -> dict[str, Any]:
    conf = _conf(world)
    protect = mine["occupy_time"] + _i(conf["occupy_protect_time"]) if mine["uid"] > NPC_UID else 0
    return {"resource_id": mine["resource_id"], "pirate_id": mine["pirate_id"], "uid": mine["uid"],
            "npc_count": mine["npc_count"], "due_time": mine["occupy_time"] + _i(conf["max_occypy_time"]),
            "protect_time": protect, "serverarmylevel": army_level(world, now), **_holder_info(world, mine["uid"])}


# -- pushes -----------------------------------------------------------------------------------------------------------
def _push(world: World, current: Session | None, uid: int, name: str, payload: Any) -> None:
    target = world.session_of(uid)
    if target is None:
        return
    if current is None:
        asyncio.ensure_future(target.push(name, payload))
    else:
        city._send(current, target, name, payload)


def _broadcast(world: World, current: Session | None, page_id: int, resource_id: int, now: float) -> None:
    """``_broadcastResInfo``: to everyone looking at the mines (``global.arenaId`` 100)."""
    info = {"page_id": page_id, **_public(world, _mine(world, page_id, resource_id), now)}
    for target in list(world.sessions):
        if target.uid is not None and target.values.get("global.arenaId") == ARENA_ID:
            if current is None:
                asyncio.ensure_future(target.push(PUSH_INFO, info))
            else:
                city._send(current, target, PUSH_INFO, info)


# -- the player's row and battle log ----------------------------------------------------------------------------------
def _user_row(world: World, uid: int, now: float) -> dict[str, Any]:
    """``getUserInfo``: created on first use; the day's counts and log start again each day."""
    conf = _conf(world)
    db = world.database
    row = db.select_one(USER_TABLE, USER_FIELDS, [("uid", "=", uid)])
    if row is None:
        info: dict[str, Any] = {"uid": uid, "occupy_count": _i(conf["occupy_count"]), "last_occupy_time": int(now),
                                "plunder_count": _i(conf["plunder_count"]), "last_plunder_time": int(now),
                                "plunder_cool_time": 0, "manual_cool_time": 0, "last_battle_time": 0,
                                "va_battle_info": []}
        db.insert(USER_TABLE, info)
    else:
        info = {k: (v if k == "va_battle_info" else _i(v)) for k, v in dict(row).items()}
        info["va_battle_info"] = list(info["va_battle_info"] or [])
    changed: dict[str, Any] = {}
    if not is_same_day(info["last_battle_time"], now=now):
        changed.update(last_battle_time=int(now), va_battle_info=[])
    if not is_same_day(info["last_occupy_time"], now=now):
        changed["occupy_count"] = _i(conf["occupy_count"])
    if not is_same_day(info["last_plunder_time"], now=now):
        changed.update(last_plunder_time=int(now), plunder_count=_i(conf["plunder_count"]))
    if changed:
        info.update(changed)
        db.update(USER_TABLE, changed, [("uid", "=", uid)])
    return info


def _save_user(world: World, info: dict[str, Any]) -> None:
    world.database.update(USER_TABLE, {k: info[k] for k in USER_FIELDS if k != "uid"}, [("uid", "=", info["uid"])])


def _log(info: dict[str, Any], record: dict[str, Any], now: float) -> None:
    """``array_unshift`` + ``_processOverFlowBattleInfo``"""
    log = [record, *info["va_battle_info"]]
    if len(log) > MAX_BATTLE_COUNT:
        log = log[:MAX_BATTLE_COUNT - 1]
    info["va_battle_info"] = log
    info["last_battle_time"] = int(now)


def _report(world: World, uid: int, record: dict[str, Any]) -> dict[str, Any]:
    """``_buildBattleInfo`` for one record of ``uid``'s log. 🧪 A player defender is the record's target (rpcfw
    read an index that does not exist)."""
    kind, success = int(record["type"]), bool(record["isSuccess"])
    me = {"id": uid, "name": user.get_fields(world, uid, ["uname"])["uname"]}
    npc = {"id": NPC_UID, "name": ""}
    if kind == BATTLE_ATTACK_USER:
        target = int(record["target_uid"])
        attacker, defender = me, {"id": target, "name": user.get_fields(world, target, ["uname"])["uname"]}
    elif kind in (BATTLE_DEFEND_OK, BATTLE_DEFEND_FAIL):
        attacker, defender = npc, me
        success = kind == BATTLE_DEFEND_FAIL
    else:
        attacker, defender = me, npc
    return {"pirate_id": record["pirate_id"], "type": kind, "result": success, "brid": record["brid"],
            "time": int(record["time"]), "belly": record["belly"], "npc_count": record["npccount"],
            "attacker": attacker, "defender": defender}


def _record(mine: dict[str, int], kind: int, target: int, success: bool, brid: int, now: float, belly: int,
            npc_count: int) -> dict[str, Any]:
    return {"page_id": mine["page_id"], "res_id": mine["resource_id"], "pirate_id": mine["pirate_id"], "type": kind,
            "target_uid": target, "isSuccess": success, "brid": brid, "time": int(now), "belly": belly,
            "npccount": npc_count}


# -- battles ----------------------------------------------------------------------------------------------------------
def _player_side(world: World, uid: int) -> dict[str, Any]:
    from ..battle import creature
    from ..battle.hero import user_formation

    fields = user.get_fields(world, uid, ["uname", "cur_formation"])
    return {"uid": uid, "name": fields["uname"], "level": user.master_level(world, uid), "flag": 0,
            "isPlayer": True, "formation": _i(fields["cur_formation"]),
            "arrHero": creature.formation_info(list(user_formation(world, uid)))}


def _crew_side(world: World, pirate_id: int, level: int) -> tuple[dict[str, Any], int, dict[str, Any]]:
    """One of the crew's armies (``army_ids``, at random) at ``level``: (side, army id, ARMY row)."""
    from ..battle import creature

    armies = world.table("NPC_PIRATE")[pirate_id]["army_ids"]
    army_id = int(armies[random.choice(sorted(armies))])
    army = world.table("ARMY")[army_id]
    team_id = _i(army["monster_list_id"])
    side = {"uid": army_id, "name": army["name"], "level": level, "flag": 0, "isPlayer": False,
            "formation": _i(world.table("TEAM")[team_id]["fid"]),
            "arrHero": creature.formation_info(creature.boss_formation(world.store, team_id, [level] * 9))}
    return side, army_id, army


def _fight(world: World, first: dict[str, Any], second: dict[str, Any], army: dict[str, Any],
           kind: int) -> tuple[dict[str, Any], bool]:
    """``doHero``: (result, whether the first side won)."""
    result = battle.do_hero(world, first, second, battle.ROUND_NORMAL, None,
                            extra={"bgid": _i(army["background_id"]), "musicId": army["music_path"], "type": kind})
    return result, battle.APPRAISAL[result["server"]["appraisal"]] <= battle.APPRAISAL["D"]


# -- the NPC attacks and the end of a hold (rpcfw's timer tasks) ------------------------------------------------------
def _npc_attack(world: World, current: Session | None, mine: dict[str, int], now: float) -> bool:
    """``attackResourceByNpc``: True while the holder keeps the mine."""
    uid = mine["uid"]
    info = _user_row(world, uid, now)
    level = army_level(world, now) + mine["npc_count"] + 1
    crew, _army_id, army = _crew_side(world, mine["pirate_id"], level)
    result, crew_won = _fight(world, crew, _player_side(world, uid), army, BATTLE_TYPE_RESOURCE)
    held = not crew_won
    brid = int(result["server"]["brid"])
    belly = army_level(world, now) + mine["npc_count"]  # rpcfw pays the defence level itself as belly
    record = _record(mine, BATTLE_DEFEND_OK if held else BATTLE_DEFEND_FAIL, NPC_UID, held, brid, now, belly,
                     mine["npc_count"])
    _log(info, record, now)
    where = [("page_id", "=", mine["page_id"]), ("resource_id", "=", mine["resource_id"])]
    if held:
        mine["npc_count"] += 1
        mine["next_npc_timer"] = int(now) + _i(_conf(world)["plunder_count"])
        world.database.update(INFO_TABLE, {"npc_count": mine["npc_count"], "next_npc_timer": mine["next_npc_timer"]},
                              where)
        _push(world, current, uid, PUSH_NPC_ATTACK, {"pirate_id": mine["pirate_id"],
                                                     "attackTime": mine["next_npc_timer"],
                                                     "npc_count": mine["npc_count"]})
    else:
        user.add_resource(world, uid, "belly_num", belly)
        mail.send_system(world, uid, MAIL_DEF_FAIL, [mine["pirate_id"], int(now), belly, brid])
        _reset(world, mine["page_id"], mine["resource_id"], now)
        _broadcast(world, current, mine["page_id"], mine["resource_id"], now)
    _save_user(world, info)
    _push(world, current, uid, PUSH_REPORT, _report(world, uid, record))
    return held


def _expire(world: World, current: Session | None, mine: dict[str, int], now: float) -> int:
    """``dueNpcResource`` / ``givenupResource``: pay the holder and give the mine back to its crew. 🧪 The expiry
    mail carries the belly (rpcfw's data was empty)."""
    belly = _give_income(world, mine, mine["uid"], now)
    _reset(world, mine["page_id"], mine["resource_id"], now)
    _broadcast(world, current, mine["page_id"], mine["resource_id"], now)
    mail.send_system(world, mine["uid"], MAIL_EXPIRE, [belly])
    return belly


def run_due(world: World, current: Session | None = None, now: float | None = None) -> None:
    """Every NPC attack and end of hold that is due, in time order; then the timer for the next one."""
    now = time.time() if now is None else now
    max_time = _i(_conf(world)["max_occypy_time"])
    with world.database.transaction():
        for row in world.database.select(INFO_TABLE, INFO_FIELDS, [("uid", ">", NPC_UID)]):
            mine = {k: _i(v) for k, v in dict(row).items()}
            due = mine["occupy_time"] + max_time
            while mine["next_npc_timer"] and mine["next_npc_timer"] <= min(now, due):
                if not _npc_attack(world, current, mine, mine["next_npc_timer"]):
                    break
            else:
                if now >= due:
                    _expire(world, current, mine, due)
    _schedule(world)


def _schedule(world: World) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    max_time = _i(_conf(world)["max_occypy_time"])
    times = [min(_i(r["next_npc_timer"]) or 2**62, _i(r["occupy_time"]) + max_time)
             for r in world.database.select(INFO_TABLE, ["next_npc_timer", "occupy_time"], [("uid", ">", NPC_UID)])]
    old = _timer.pop(id(world), None)
    if old is not None:
        old.cancel()
    if times:
        delay = max(0.0, min(times) - time.time()) + 1
        _timer[id(world)] = loop.call_later(delay, _on_timer, world)


def _on_timer(world: World) -> None:
    _timer.pop(id(world), None)
    try:
        run_due(world)
    except Exception:  # noqa: BLE001 - a timer must not take the loop down; the work is done on the next call
        logging.getLogger(__name__).exception("NPC resource timers failed")


# -- calls ------------------------------------------------------------------------------------------------------------
@rpc("npcresource.enterNpcResource")
def enter(session: Session) -> dict[str, Any]:
    """``enterNpcResource`` / ``selfResourceInfo``"""
    world, uid, now = session.world, _uid(session), time.time()
    run_due(world, session, now)
    session.values["global.arenaId"] = ARENA_ID
    conf = _conf(world)
    held = []
    for row in world.database.select(INFO_TABLE, INFO_FIELDS, [("uid", "=", uid)]):
        mine = {k: _i(v) for k, v in dict(row).items()}
        held.append({"page_id": mine["page_id"], "resource_id": mine["resource_id"], "pirate_id": mine["pirate_id"],
                     "npc_count": mine["npc_count"],
                     "due_time": mine["occupy_time"] + _i(conf["max_occypy_time"]),
                     "protect_time": mine["occupy_time"] + _i(conf["occupy_protect_time"]),
                     "nextnpctime": mine["next_npc_timer"]})
    info = _user_row(world, uid, now)
    me = {k: v for k, v in info.items() if k not in ("last_occupy_time", "last_plunder_time", "last_battle_time")}
    me["va_battle_info"] = [_report(world, uid, r) for r in info["va_battle_info"]]
    me["port_id"] = port.port_of(world, uid)
    me["manual_cd"] = info["manual_cool_time"]
    return {"resinfo": held, "selfinfo": me}


@rpc("npcresource.leaveNpcResource")
def leave(session: Session) -> None:
    session.values.pop("global.arenaId", None)


@rpc("npcresource.resourceInfo")
def resource_info(session: Session, page_id: Any) -> list[dict[str, Any]]:
    """``resourceInfo``: the page's mines (made on first sight)."""
    world, now, page_id = session.world, time.time(), int(page_id)
    _uid(session)
    if not 0 < page_id <= _i(_conf(world)["res_page_count"]):
        raise RpcError("fake", f"no mine page {page_id}")
    with world.database.transaction():
        _init_page(world, page_id, now)
    run_due(world, session, now)
    return [_public(world, mine, now) for mine in _page_rows(world, page_id)]


@rpc("npcresource.attackResourceByUser")
def attack(session: Session, page_id: Any, resource_id: Any) -> dict[str, Any]:
    """``attackResourceByUser``: take a mine from its crew or holder."""
    world, uid, now = session.world, _uid(session), time.time()
    page_id, resource_id = int(page_id), int(resource_id)
    if not is_open(world, now):
        return {"ret_code": ERROR_OPEN_TIME}
    run_due(world, session, now)
    conf = _conf(world)
    with world.database.transaction():
        mine = _mine(world, page_id, resource_id)
        holder = mine["uid"]
        if holder > NPC_UID and now < mine["occupy_time"] + _i(conf["occupy_protect_time"]):
            return {"ret_code": ERROR_PROTECT_TIME}
        if world.database.count(INFO_TABLE, [("uid", "=", uid)]) > ALLOW_OCCUPY:
            return {"ret_code": ERROR_OVER_OCCUPY_COUNT}
        info = _user_row(world, uid, now)
        if info["occupy_count"] <= 0:
            return {"ret_code": ERROR_OCCUPY_COUNT}
        if user.master_level(world, uid) < _i(conf["enter_min_level"]):
            return {"ret_code": ERROR_USER_LEVEL}
        if holder == uid:
            return {"ret_code": ERROR_SAME_USER}
        if not user.add_fight_cd_time(world, uid, FIGHT_CDTIME):
            return {"ret_code": ERROR_BATTLE_CD}
        crew, army_id, army = _crew_side(world, mine["pirate_id"], army_level(world, now))
        enemy = crew if holder <= NPC_UID else _player_side(world, holder)
        result, won = _fight(world, _player_side(world, uid), enemy, army, BATTLE_TYPE_RESOURCE)
        brid = int(result["server"]["brid"])
        kind = BATTLE_ATTACK_NPC if holder <= NPC_UID else BATTLE_ATTACK_USER
        record = _record(mine, kind, holder, won, brid, now, 0, 0)
        _log(info, record, now)
        if won:
            info["occupy_count"] -= 1
            info["last_occupy_time"] = int(now)
            next_attack = int(now) + _i(conf["plunder_count"])
            world.database.update(INFO_TABLE, {"uid": uid, "occupy_time": int(now), "army_id": army_id, "npc_count": 0,
                                               "plunder_count": 0, "next_npc_timer": next_attack,
                                               "due_timer": int(now) + _i(conf["max_occypy_time"])},
                                  [("page_id", "=", page_id), ("resource_id", "=", resource_id)])
            npc_count = 0
            if holder > NPC_UID:
                npc_count = mine["npc_count"]
                belly = _defend_income(world, mine, holder, now)
                user.add_resource(world, holder, "belly_num", belly)
                mail.send_system(world, holder, MAIL_ROB_SUCCESS,
                                 [mail.template_user(world, holder), int(now), belly, brid])
            _push(world, session, uid, PUSH_NPC_ATTACK, {"pirate_id": mine["pirate_id"], "attackTime": next_attack,
                                                         "npc_count": npc_count})
            _broadcast(world, session, page_id, resource_id, now)
        _save_user(world, info)
        report = _report(world, uid, record)
        _push(world, session, uid, PUSH_REPORT, report)
        if holder > NPC_UID:
            _push(world, session, holder, PUSH_REPORT, report)
        fight_cd = _i(user.get_fields(world, uid, ["fight_cdtime"])["fight_cdtime"])
    _schedule(world)
    return {"ret_code": ERROR_OK, "brid": brid, "attack_success": won, "fight_ret": result["client"],
            "fight_cdtime": fight_cd, "appraisal": result["server"]["appraisal"],
            "due_time": int(now) + _i(conf["max_occypy_time"]),
            "protect_time": int(now) + _i(conf["occupy_protect_time"])}


@rpc("npcresource.doNpcAttackNow")
def npc_attack_now(session: Session, page_id: Any, resource_id: Any) -> dict[str, Any] | None:
    """``doNpcAttackNow``: the crew's next attack at once, for ``manua_cost``. rpcfw answered nothing when closed,
    waiting or short of money, and ``ret_code`` 10000 with the old wait when the mine was not the caller's."""
    world, uid, now = session.world, _uid(session), time.time()
    if not is_open(world, now):
        return None
    run_due(world, session, now)
    try:
        return _npc_attack_now(session, uid, int(page_id), int(resource_id), now)
    except _Short:
        return None


def _npc_attack_now(session: Session, uid: int, page_id: int, resource_id: int, now: float) -> dict[str, Any] | None:
    world, conf = session.world, _conf(session.world)
    with world.database.transaction():
        info = _user_row(world, uid, now)
        if now <= info["manual_cool_time"]:
            return None
        gold = _i(conf["manua_cost"]["gold"])
        belly = _i(conf["manua_cost"]["belly"]) * user.master_level(world, uid)
        mine = _mine(world, page_id, resource_id)
        if mine["uid"] != uid or now > mine["occupy_time"] + _i(conf["max_occypy_time"]):
            return {"ret_code": ERROR_OK, "manual_cd": info["manual_cool_time"], "cost": gold or belly}
        if not user.add_resource(world, uid, "gold_num", -gold) or not user.add_resource(world, uid, "belly_num",
                                                                                         -belly):
            raise _Short
        _npc_attack(world, session, mine, now)
        info = _user_row(world, uid, now)
        info["manual_cool_time"] = int(now) + _i(conf["manua_cd"])
        _save_user(world, info)
    _schedule(world)
    return {"ret_code": ERROR_OK, "manual_cd": info["manual_cool_time"], "cost": gold or belly}


class _Short(Exception):
    """Not enough gold or belly: everything is rolled back."""


@rpc("npcresource.plunderResource")
def plunder(session: Session, page_id: Any, resource_id: Any) -> dict[str, Any]:
    """``plunderResource``: rob an NPC-held mine."""
    world, uid, now = session.world, _uid(session), time.time()
    refused = {"success": False, "belly": 0, "brid": 0}
    if not is_open(world, now):
        return refused
    run_due(world, session, now)
    conf = _conf(world)
    with world.database.transaction():
        info = _user_row(world, uid, now)
        if info["plunder_count"] <= 0 or now < info["plunder_cool_time"]:
            return refused
        mine = _mine(world, int(page_id), int(resource_id))
        if mine["uid"] != NPC_UID or not user.add_fight_cd_time(world, uid, FIGHT_CDTIME):
            return refused  # rpcfw spent the fight wait on a player-held mine but never saved it
        level = army_level(world, now)
        crew, _army_id, army = _crew_side(world, mine["pirate_id"], level)
        result, won = _fight(world, _player_side(world, uid), crew, army, BATTLE_TYPE_PLUNDER)
        belly = _income(world, mine["page_id"], mine["resource_id"], level, user.master_level(world, uid))
        belly = belly if won else belly // 2
        brid = int(result["server"]["brid"])
        record = _record(mine, BATTLE_PLUNDER, NPC_UID, won, brid, now, belly, 0)
        _log(info, record, now)
        if won:
            info["plunder_count"] -= 1
            info["last_plunder_time"] = int(now)
        else:
            info["plunder_cool_time"] = int(now) + _i(conf["plunder_fail_cd"])
        _save_user(world, info)
        user.add_resource(world, uid, "belly_num", belly)
        mail.send_system(world, uid, MAIL_ACKNPC_SUCCESS if won else MAIL_ACKNPC_FAIL,
                         [mine["pirate_id"], int(now), belly, brid])
        _push(world, session, uid, PUSH_REPORT, _report(world, uid, record))
    return {"success": won, "plunder_count": info["plunder_count"], "belly": belly, "brid": brid,
            "client": result["client"], "appraisal": result["server"]["appraisal"],
            "plunder_cool_time": info["plunder_cool_time"]}


@rpc("npcresource.givenUpNpcResource")
def give_up(session: Session, page_id: Any, resource_id: Any) -> dict[str, Any]:
    """``givenupResource``: the holder is paid as at the end of the hold."""
    world, uid, now = session.world, _uid(session), time.time()
    run_due(world, session, now)
    with world.database.transaction():
        mine = _mine(world, int(page_id), int(resource_id))
        if mine["uid"] != uid:
            return {"success": False, "belly": 0}
        belly = _expire(world, session, mine, now)
    _schedule(world)
    return {"success": True, "belly": belly}


def add_counts(world: World, uid: int, occupy: int = 0, plunder: int = 0) -> None:
    """``addOccupyCount`` / ``addPlunderCount``"""
    info = _user_row(world, uid, time.time())
    info["occupy_count"] += max(0, occupy)
    info["plunder_count"] += max(0, plunder)
    _save_user(world, info)

