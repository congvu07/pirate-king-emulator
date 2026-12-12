"""NPC treasure ships (``rpcfw/module/treasurenpc``, ``t_treasure_npc``).

Three times a day (``NPC_TREASURE``: 09:00-10:30, 14:00-16:00, 19:00-20:30) ``npc_boat_rand_cnt`` NPC ships, picked by
weight from the list for the top main character's level, sail home through the treasure return scene, each at a
random moment of the window and for ``npc_boat_return_time``. A player robs one with ``huntTreasureNpc`` (once a day,
``npc_rob_cnt`` of ``t_treasure``): a fight against one of the ship's armies, paying its win or loss belly and
prestige.

As in rpcfw the ships are made when the window is first looked at (``getTreasureNpc`` or the login's
``getHasTreasureNpc``); each then has a timer: when it shows up, town 1 is told (``returnBoat``), the return scene
gets it (``updateNpcBoat``) and the chat announces it; when it fades out the chat says the hunt is over. 🧪 The
timers live in memory (rpcfw's were stored): after a restart the ships stay but are not announced. A ship can only
be robbed while it is in the scene (rpcfw also allowed it before it showed up). Rows are made on first use (rpcfw's
install script made them)."""

from __future__ import annotations

import asyncio
import datetime
import logging
import random
import time
from typing import Any

from ..battle import creature
from ..battle.hero import user_formation
from ..rpc import RpcError, Session, rpc
from ..world import World
from . import battle, copy, treasure, user

TABLE = "t_treasure_npc"
FIELDS = ["npc_boat_id", "return_begin_time", "return_end_time", "avi_robbed_cnt", "boat_npc_status"]
DATA_INDEX = 0
RETURN_TIME = 1800  # TREASURE_NPC_RETURN_TIME: the window is looked up until this long after its end
STATUS_OK, STATUS_FAIL = 1, 0
REWARDS_BELLY, REWARDS_PRESTIGE, REWARDS_DROP = 0, 1, 3
PUSH_UPDATE = "updateNpcBoat"
PUSH_ROB = "reRobNpcBoatMsg"
PUSH_RETURN = "returnBoat"
#: ``TreasureNpcDef::TREASURE_NPC_SENDTEMPLATEID``: the town told of a ship coming home
NOTICE_TOWN = 1
MASTER_HTIDS = (11001, 11006)


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _config(world: World) -> dict[str, Any]:
    result: dict[str, Any] = world.table("NPC_TREASURE")[DATA_INDEX]
    return result


def _ints(value: Any) -> list[int]:
    return [int(v) for v in (value.values() if isinstance(value, dict) else value or [])]


def window(world: World, now: int, offset: int = 0) -> tuple[int, int] | None:
    """``getTreasureNpcTime``: today's window holding ``now`` (its end pushed back by ``offset``)."""
    times = _config(world).get("npc_boat_refresh_times") or {}
    begins, ends = sorted(_ints(times.get("begin_time"))), sorted(_ints(times.get("end_time")))
    day = int(datetime.datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    for begin, end in zip(begins, ends, strict=False):
        if day + begin <= now < day + end + offset:
            return day + begin, day + end
    return None


def _server_level(world: World) -> int:
    """``getServerTopNLvl(1)``: the highest main character's level."""
    rows = world.database.select("t_hero", ["level"], [("htid", ">=", MASTER_HTIDS[0]),
                                                      ("htid", "<=", MASTER_HTIDS[1])])
    return max((int(r["level"]) for r in rows), default=0)


def _pick_boats(world: World) -> list[int]:
    """``genTreasureNpcIDs``"""
    config, level = _config(world), _server_level(world)
    tiers = [_ints(pair) for pair in (config["npc_boat_refresh_lvls"] or {}).values()]
    index = next((i for i, (low, high) in enumerate(tiers) if low <= level < high), len(tiers) - 1)
    ids = _ints((config["npc_boat_ids"] or {}).get(index))
    boats = world.table("NPC_BOAT")
    count = min(int(config["npc_boat_rand_cnt"]), len(ids))
    picked: list[int] = []
    while len(picked) < count:
        left = [i for i in ids if i not in picked]
        picked.append(random.choices(left, [int(boats[i]["npc_boat_army_weights"]) for i in left])[0])
    return picked


def _save(world: World, row: dict[str, Any]) -> None:
    where = [("npc_boat_id", "=", row["npc_boat_id"])]
    if world.database.select_one(TABLE, ["npc_boat_id"], where) is None:
        world.database.insert(TABLE, row)
    else:
        world.database.update(TABLE, {k: v for k, v in row.items() if k != "npc_boat_id"}, where)


def _make_boats(world: World, act: tuple[int, int], now: int) -> list[dict[str, Any]]:
    """``activateTreasureNpc``: each ship comes home at a random moment of the rest of the window."""
    made = []
    for boat_id in _pick_boats(world):
        config = world.table("NPC_BOAT")[boat_id]
        begin = now + random.randint(0, max(act[1] - now, 0))
        row = {"npc_boat_id": boat_id, "return_begin_time": begin,
               "return_end_time": begin + int(config["npc_boat_return_time"]),
               "avi_robbed_cnt": int(config["npc_boat_rob_cnt"]), "boat_npc_status": STATUS_OK}
        _save(world, row)
        made.append(row)
        _schedule(world, row)
    return made


#: (world, ship, "in" / "out") -> its timer
_timers: dict[tuple[int, int, str], asyncio.TimerHandle] = {}


def _schedule(world: World, row: dict[str, Any]) -> None:
    """rpcfw's ``trigerNpcBoatInfo`` (the ship shows up) and ``broadcastTreasureNpc`` (it fades out) timer tasks.
    🧪 They live in memory: a restart loses them (the ship itself stays and can still be robbed)."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    for when, job in ((int(row["return_begin_time"]), "in"), (int(row["return_end_time"]), "out")):
        key = (id(world), int(row["npc_boat_id"]), job)
        old = _timers.pop(key, None)
        if old is not None:
            old.cancel()
        delay = when - time.time()  # the real clock: ``now`` may be a caller's
        if delay >= 0:
            _timers[key] = loop.call_later(delay, _on_timer, world, int(row["npc_boat_id"]), job)


def _on_timer(world: World, boat_id: int, job: str) -> None:
    _timers.pop((id(world), boat_id, job), None)
    try:
        with world.database.transaction():
            if job == "in":
                show_up(world, boat_id)
            else:
                from . import chat_template

                chat_template.npc_treasure(world, False)  # sendNpcTreasuerEnd
    except Exception:  # noqa: BLE001 - a timer must not take the loop down
        logging.getLogger(__name__).exception("treasure ship timer failed")


def show_up(world: World, boat_id: int) -> None:
    """``trigerNpcBoatInfo``: a ship still in the game comes home: the town and the return scene are told, and the
    chat."""
    row = world.database.select_one(TABLE, FIELDS, [("npc_boat_id", "=", boat_id)])
    if row is None or int(row["boat_npc_status"]) == STATUS_FAIL or int(row["avi_robbed_cnt"]) <= 0:
        return
    from . import chat, chat_template

    for target in chat._online(world):
        if chat._matches(world, target, "town", NOTICE_TOWN):
            treasure._send(None, target, PUSH_RETURN, {"ret": "ok"})
    treasure._to_scene(world, None, PUSH_UPDATE, {"npc_boat": [dict(row)]})
    chat_template.npc_treasure(world, True)  # sendNpcTreasuerBegin


def _in_scene(row: dict[str, Any], now: int) -> bool:
    """``checkBoatNpc`` (strict)."""
    return (int(row["boat_npc_status"]) != STATUS_FAIL and int(row["return_begin_time"]) <= now
            < int(row["return_end_time"]) and int(row["avi_robbed_cnt"]) > 0)


def boats(world: World, now: int | None = None) -> list[dict[str, Any]]:
    """``getTreasureNpc``: this window's ships (made on the first look) that are in the scene now."""
    now = int(time.time()) if now is None else now
    look = window(world, now, RETURN_TIME)
    if look is None:
        return []
    rows = [dict(r) for r in world.database.select(TABLE, FIELDS, [("boat_npc_status", "=", STATUS_OK)])
            if look[0] <= int(r["return_begin_time"]) <= look[1]]
    if not rows:
        act = window(world, now)
        if act is not None:
            rows = _make_boats(world, act, now)
    return [r for r in rows if _in_scene(r, now)]


@rpc("treasurenpc.getTreasureNpc")
def get_treasure_npc(session: Session) -> dict[str, Any]:
    return {"ret": "ok", "npc_boat": boats(session.world)}


@rpc("treasurenpc.getHasTreasureNpc")
def get_has_treasure_npc(session: Session) -> str:
    return "yes" if boats(session.world) else "no"


@rpc("treasurenpc.huntTreasureNpc")
def hunt_treasure_npc(session: Session, boat_id: Any) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    boat_id = int(boat_id or 0)
    row = world.database.select_one(TABLE, FIELDS, [("npc_boat_id", "=", boat_id)])
    now = int(time.time())
    if row is None or not _in_scene(dict(row), now):
        return {"ret": "err"}
    info = treasure.load(world, uid)
    if int(info["npc_rob_cnt"]) <= 0:
        return {"ret": "err"}
    config = world.table("NPC_BOAT")[boat_id]
    enemy_id = random.choice(_ints(config["npc_boat_army_ids"]))
    army = world.table("ARMY")[enemy_id]
    team_id = int(army["monster_list_id"])
    fighters: list[creature.Creature | None] = list(user_formation(world, uid))
    checked = copy._check_formation(world, fighters, copy.ARMY_TYPE_NML, 0)
    if checked == "not_enough_hp":
        return {"ret": "hp"}
    if checked != "ok":
        raise RpcError("fake", f"formation: {checked}")
    enemy = creature.boss_formation(world.store, team_id)
    fields = user.get_fields(world, uid, ["uname", "cur_formation"])
    goods: dict[str, Any] = {}

    def calculate(server: dict[str, Any]) -> dict[str, Any]:
        """``calculateFightRet``: the win or loss rewards."""
        won = battle.APPRAISAL[server["appraisal"]] <= battle.APPRAISAL["D"]
        rewards = _ints(config["npc_boat_rob_succ_rewards" if won else "npc_boat_rob_fail_rewards"])
        goods.update(belly=rewards[REWARDS_BELLY], prestige=rewards[REWARDS_PRESTIGE], grid=[])
        if goods["belly"] > 0:
            user.add_resource(world, uid, "belly_num", goods["belly"])
        if goods["prestige"] > 0:
            user.add_resource(world, uid, "prestige_num", goods["prestige"])
        return {"belly": goods["belly"], "prestige": goods["prestige"]}

    fight = battle.do_hero(
        world,
        {"name": fields["uname"], "level": user.master_level(world, uid), "isPlayer": True, "flag": 0,
         "formation": int(fields["cur_formation"]), "uid": uid, "arrHero": creature.formation_info(fighters)},
        {"name": army["name"], "level": army["lv"], "isPlayer": False, "flag": 0,
         "formation": int(world.table("TEAM")[team_id]["fid"]), "uid": enemy_id,
         "arrHero": creature.formation_info(enemy)},
        battle.ROUND_FORCE if copy._int(army["battle_type"]) == battle.ROUND_FORCE else battle.ROUND_NORMAL, calculate,
        None, {"bgid": copy._int(army["background_id"]), "musicId": army["music_path"],
               "type": treasure.BATTLE_TYPE_TREASURE})
    server = fight["server"]
    won = battle.APPRAISAL[server["appraisal"]] <= battle.APPRAISAL["D"]
    left = max(int(row["avi_robbed_cnt"]) - 1, 0)
    boat = {**dict(row), "avi_robbed_cnt": left, "boat_npc_status": STATUS_OK if left else STATUS_FAIL}
    _save(world, boat)
    treasure._update(world, uid, {"npc_rob_cnt": int(info["npc_rob_cnt"]) - 1, "npc_rob_time": now})
    treasure._to_scene(world, session, PUSH_UPDATE, {"npc_boat": [boat]})
    if won:
        treasure._to_scene(world, session, PUSH_ROB, [uid, fields["uname"], boat_id, goods.get("belly", 0),
                                                      goods.get("prestige", 0)])
    return {"ret": "ok", "cd": int(user.get_fields(world, uid, ["fight_cdtime"])["fight_cdtime"]),
            "belly": goods.get("belly", 0), "prestige": goods.get("prestige", 0), "grid": goods.get("grid", []),
            "reward": server.get("reward"), "appraisal": battle.APPRAISAL[server["appraisal"]],
            "fightRet": fight["client"]}
