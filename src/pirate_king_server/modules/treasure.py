"""Treasure hunt (``rpcfw/module/treasure``): roll a treasure map up its line, sail it home, rob other ships.

* Two lines of maps (``TREASURE_LEVEL[1].line``: 5 maps each). Refreshing (``refresh``) tries the next map of a
  line with its ``rate`` in 10,000: 8 tries a day cost experience (``refreshCostExperience``), then VIP gold ones
  (``VIP.treasure_refresh_gold``). Moving up one line locks the other (``cur_pos`` -1) until the ship is back.
  ``openMapByGold`` jumps straight to map 4 (pos 3) for ``VIP.treasure_open_gold`` (0 at every VIP level here).
* ``hunt`` sails the map at the line's position home: 20 minutes, one of the day's hunts (5 a day, saved up to
  ``TOP_LIMIT`` 4 = 15). Maps of quality 3 and up also give red / purple stars (``SCORE_EXCHANGE.treasure_score``,
  raised by festivals), spent on items with ``exchangeItemWithScore``. Back home pays the map's belly and prestige
  (less what robbers took) and its drop table, with mail 701; ``huntReturnByGold`` lands at once, 1 gold a minute.
* Ships at sea are listed in the return scene (``enterReturnScene``); anybody can ``rob`` one (4 robberies a day,
  each ship robbed at most twice a trip) in a battle of formations. A win takes 10 % of the map's belly and
  prestige, 1 % less for each 5 levels the robber is above (5 % at least), and the ship loses as much. Mails
  702-705 tell both sides; ``TreasureSceneUpdate`` / ``reRobMsg`` go to everybody in the scene.
* Auto hunting (a rented treasure elf, elf 3): ``autoHunt`` rolls a line with the experience refreshes left and
  sails; each landing starts the next trip while hunts are left.

The landing was a timer task in rpcfw (``treasure.huntReturnTimeout``): here a timer is started for a connected
captain, and a trip whose time is up is landed when its row is next read (login, any treasure call, a robbery).
🧪 ``return_tid`` only marks a ship at sea (1). Hunting a map from the fourth place on, and red / purple items
landed or exchanged, are announced in chat; hunts and robberies count for activity and festival points.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import random
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import days_between, is_same_day
from ..world import World
from . import achievements, active, bag, battle, chat_template, elves, guild, item, mail, switch, task, user

TABLE = "t_treasure"
FIELDS = ["uid", "cur_treasure_level", "gold_refresh_num", "gold_refresh_time", "refresh_time",
          "experience_refresh_num", "hunt_num", "hunt_aviable_num", "return_begin_time", "return_end_time",
          "return_tid", "using_map_id", "be_robbed_num", "sub_profit", "rob_cdtime", "rob_time", "rob_num",
          "npc_rob_cnt", "npc_rob_time", "treasure_auto_type", "treasure_auto_begin_time", "va_treasure"]

# TreasureConf
RETURN_COST_TIME = 1200
NPC_BOAT_ROB_CNT = 1
LV_REFRESH_TREASURE = {44: (8, 5), 64: (8, 5), 200: (8, 5)}  # level: (experience refreshes, hunts a day)
RATE_BASE = 10000
ROB_NUM = 4
RETURN_ROBBED_NUM = 2
ROB_CDTIME_PER_GOLD = 60
HUNT_CDTIME_PER_GOLD = 60
ROB_DIFF_LV_BASE = 5
ROB_MAX_PROFIT = 10
ROB_MIN_PROFIT = 5
ROB_CDTIME_ADD = 0
BATTLE_BJID = 28
BATTLE_MUSIC_ID = 38  # ArenaConf::BATTLE_MUSIC_ID, as rpcfw
BATTLE_TYPE_TREASURE = 8
OPEN_MAP_POS = 3
#: ``TreasureConf::MIN_BROADCAST_POS``: maps from this place on are announced
MIN_BROADCAST_POS = 3
STATUS_DOING, STATUS_IDLE = "doing", "stop"
TREASURE_ID = 1  # TreasureDef: the return scene's filter value
TOP_LIMIT_TREASURE = 4  # TopLimitDef::TREASURE_MAX_TIME
TREASURE_ELF = 3  # ElvesDef::TREASURE_ID
NPC_TREASURE_INDEX = 0  # TreasureNpcDef::TREASURE_NPC_DATA_INDEX
SWITCH_TREASURE = switch.TREASURE
OPERATE_TREASURE = 19  # TaskOperateType::TREASURE

MAIL_REWARD, MAIL_ATTACK_FAILED, MAIL_ATTACK_SUCCESS, MAIL_DEFEND_FAILED, MAIL_DEFEND_SUCCESS = 701, 702, 703, 704, 705

SESSION_SCENE = "global.treasureId"
PUSH_SCENE = "TreasureSceneUpdate"
PUSH_ROB = "reRobMsg"
PUSH_ARRIVED = "treasureArrived"
PUSH_AUTO_COST = "updateTreasureAutoCost"

#: Started landing timers: ``{uid: handle}``.
_timers: dict[int, asyncio.TimerHandle] = {}


def _roll() -> int:
    """``rand(1, RATE_BASE)``"""
    return random.randint(1, RATE_BASE)


def _uid(session: Session) -> int:
    assert session.uid is not None
    if not switch.is_open(session.world, session.uid, SWITCH_TREASURE):
        raise RpcError("fake", "the treasure hunt is not open")
    _land_if_due(session.world, session.uid, int(time.time()), session)  # its pushes follow this answer
    return session.uid


def _by_level(level: int, index: int) -> int:
    """``getTreasureCntByLvl`` / ``getExperienceRefresh`` (every tier gives the same today)."""
    num = 0
    for need, values in LV_REFRESH_TREASURE.items():
        num = values[index]
        if need > level:
            break
    return num


def hunts_a_day(level: int) -> int:
    return _by_level(level, 1)


def experience_refreshes(level: int) -> int:
    return _by_level(level, 0)


def _npc_rob_max(world: World) -> int:
    row = world.table("NPC_TREASURE").get(NPC_TREASURE_INDEX) if "NPC_TREASURE" in world.store else None
    return int(row.get("npc_boat_rob_cnt_max") or NPC_BOAT_ROB_CNT) if row else NPC_BOAT_ROB_CNT


def _insert_default(world: World, uid: int, hunts: int) -> None:
    now = int(time.time())
    world.database.insert(TABLE, {
        "uid": uid, "cur_treasure_level": 1, "hunt_num": 0, "hunt_aviable_num": hunts, "gold_refresh_num": 0,
        "gold_refresh_time": now, "experience_refresh_num": 0, "refresh_time": now, "return_begin_time": now,
        "return_end_time": 0, "using_map_id": 0, "return_tid": 0, "be_robbed_num": 0, "sub_profit": 0,
        "rob_cdtime": 0, "rob_time": 0, "rob_num": 0, "npc_rob_cnt": 0, "npc_rob_time": 0, "treasure_auto_type": 1,
        "treasure_auto_begin_time": 0,
        "va_treasure": {"red_score": 0, "purple_score": 0, "line": {1: {"cur_pos": 0}, 2: {"cur_pos": 0}}}})


def _accumulated(world: World, info: dict[str, Any], hunts: int, now: int) -> int:
    """``calcAccumulatedTreasureCnt``: a day's hunts for each day since the last one, up to the cap."""
    old = max(hunts - info["hunt_num"], 0) if info["hunt_num"] > 0 else 0
    available = int(info["hunt_aviable_num"] or 0) + old
    cap = int(world.table("TOP_LIMIT")[TOP_LIMIT_TREASURE])
    for _ in range(days_between(info["return_begin_time"], now=now)):
        available += hunts
        if available > cap:
            available = cap
            break
    return available


def _raw(world: World, uid: int) -> dict[str, Any] | None:
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        return None
    va = dict(row["va_treasure"] or {})
    info: dict[str, Any] = {k: int(v) for k, v in row.items() if k != "va_treasure"}
    va["line"] = {int(k): {"cur_pos": int(v["cur_pos"])} for k, v in dict(va.get("line") or {}).items()}
    va.setdefault("red_score", 0)
    va.setdefault("purple_score", 0)
    info["va_treasure"] = va
    return info


def load(world: World, uid: int, now: int | None = None, settle: bool = True) -> dict[str, Any]:
    """``TreasureLogic::getInfo``: the row with the day's resets applied (not stored until the next change).

    A ship whose trip is over is landed first (rpcfw's timer task)."""
    now = int(time.time()) if now is None else now
    if settle:
        _land_if_due(world, uid, now)
    hunts = hunts_a_day(user.master_level(world, uid))
    info = _raw(world, uid)
    if info is None:
        _insert_default(world, uid, hunts)
        info = _raw(world, uid)
        assert info is not None
    if not is_same_day(info["refresh_time"], now=now):
        for line in info["va_treasure"]["line"].values():
            line["cur_pos"] = 0
        info["experience_refresh_num"] = 0
    if not is_same_day(info["rob_time"], now=now):
        info["rob_num"] = 0
    if not is_same_day(info["npc_rob_time"], now=now):
        info["npc_rob_cnt"] = _npc_rob_max(world)
    info["hunt_aviable_num"] = _accumulated(world, info, hunts, now)
    if now > info["return_end_time"]:
        info["be_robbed_num"] = 0
    if not is_same_day(info["gold_refresh_time"], now=now):
        info["gold_refresh_num"] = 0
    info["line"] = info["va_treasure"]["line"]
    return info


def _update(world: World, uid: int, values: dict[str, Any]) -> None:
    world.database.update(TABLE, values, [("uid", "=", uid)])


def is_home(info: dict[str, Any]) -> bool:
    """``isReturn``: no ship at sea."""
    return int(info["return_tid"]) == 0


def _map(world: World, map_id: int) -> dict[str, Any]:
    return dict(world.table("TREASURE")[map_id])


def _line_map(world: World, info: dict[str, Any], line: int, pos: int) -> int | None:
    maps = world.table("TREASURE_LEVEL")[info["cur_treasure_level"]]["line"][line]
    return int(maps[pos]) if pos in maps else None


def _num(value: Any) -> int:
    return int(value or 0)


def _check_line(line: Any) -> int:
    number = int(line)
    if number not in (1, 2):
        raise RpcError("fake", f"bad treasure line {number}")
    return number


def _only_line(va: dict[str, Any], line: int, pos: int) -> None:
    """Every other line is locked (-1) once one moves."""
    for value in va["line"].values():
        value["cur_pos"] = -1
    va["line"][line] = {"cur_pos": pos}


def _scene(world: World) -> list[Session]:
    return [s for s in world.sessions if s.uid and int(s.values.get(SESSION_SCENE) or 0) == TREASURE_ID]


def _send(current: Session | None, target: Session, name: str, payload: Any) -> None:
    if target is current:
        target.values.setdefault("push.pending", []).append((name, payload))
    else:
        asyncio.ensure_future(target.push(name, payload))


def _to_scene(world: World, current: Session | None, name: str, payload: Any) -> None:
    """``sendFilterMessage('treasure', 1, ...)``: to everybody looking at the return scene."""
    for target in _scene(world):
        _send(current, target, name, payload)


def _to_owner(world: World, current: Session | None, uid: int, name: str, payload: Any) -> None:
    target = world.session_of(uid)
    if target is not None:
        _send(current, target, name, payload)


# --- refreshing ---------------------------------------------------------------------------------------------


@rpc("treasure.getInfo")
def get_info(session: Session) -> dict[str, Any]:
    info = load(session.world, _uid(session))
    ret = {k: v for k, v in info.items() if k not in (
        "treasure_auto_type", "treasure_auto_begin_time", "refresh_time", "rob_time", "va_treasure", "uid",
        "return_tid", "hunt_num", "npc_rob_time")}
    ret["is_return"] = 0 if is_home(info) else 1
    ret["red_score"] = info["va_treasure"]["red_score"]
    ret["purple_score"] = info["va_treasure"]["purple_score"]
    return ret


@rpc("treasure.refresh")
def refresh(session: Session, line: Any) -> dict[str, Any]:
    """Try the next map of a line: ``openNext`` 1 when it is reached."""
    world, uid, line = session.world, _uid(session), _check_line(line)
    info = load(world, uid)
    if not is_home(info):
        raise RpcError("fake", "the ship is at sea")
    level = user.master_level(world, uid)
    pos = int(info["line"][line]["cur_pos"])
    next_map = _line_map(world, info, line, pos + 1)
    if next_map is None or _num(_map(world, next_map)["need_level"]) > level:
        raise RpcError("fake", "no next map")
    now = int(time.time())
    values: dict[str, Any] = {"refresh_time": now}
    if info["experience_refresh_num"] < experience_refreshes(level):
        if not user.add_resource(world, uid, "experience_num", -_num(_map(world, next_map)["refreshCostExperience"])):
            raise RpcError("fake", "not enough experience")
        values["experience_refresh_num"] = info["experience_refresh_num"] + 1
    else:
        vip = world.table("VIP")[int(user.get_fields(world, uid, ["vip"])["vip"])]["treasure_refresh_gold"]
        if int(vip["times"]) <= info["gold_refresh_num"]:
            raise RpcError("fake", "no refresh left today")
        if not user.add_resource(world, uid, "gold_num", -int(vip["gold"])):
            raise RpcError("fake", "not enough gold")
        values.update(gold_refresh_time=now, gold_refresh_num=info["gold_refresh_num"] + 1)
    opened = _roll() <= _num(_map(world, next_map)["rate"])
    va = info["va_treasure"]
    _only_line(va, line, pos + 1 if opened else pos)
    values["va_treasure"] = va
    _update(world, uid, values)
    if opened:
        achievements.notify(world, uid, achievements.TREASURE_QUALITY, _num(_map(world, next_map)["quality"]))
    return {"ret": "ok", "openNext": int(opened)}


@rpc("treasure.openMapByGold")
def open_map_by_gold(session: Session, line: Any, pos: Any) -> str:
    world, uid = session.world, _uid(session)
    gold = _num(world.table("VIP")[int(user.get_fields(world, uid, ["vip"])["vip"])]["treasure_open_gold"])
    if gold == 0:
        raise RpcError("fake", "maps cannot be opened with gold at this VIP level")
    line = _check_line(line)
    if int(pos) != OPEN_MAP_POS:
        raise RpcError("fake", f"bad position {pos}")
    info = load(world, uid)
    if not is_home(info) or info["line"][line]["cur_pos"] >= OPEN_MAP_POS:
        raise RpcError("fake", "cannot open the map")
    map_id = _line_map(world, info, line, OPEN_MAP_POS)
    assert map_id is not None
    if _num(_map(world, map_id)["need_level"]) > user.master_level(world, uid):
        raise RpcError("fake", "level too low")
    if not user.add_resource(world, uid, "gold_num", -gold):
        raise RpcError("fake", "not enough gold")
    va = info["va_treasure"]
    _only_line(va, line, OPEN_MAP_POS)
    _update(world, uid, {"refresh_time": int(time.time()), "va_treasure": va})
    achievements.notify(world, uid, achievements.TREASURE_QUALITY, _num(_map(world, map_id)["quality"]))
    return "ok"


# --- sailing home -------------------------------------------------------------------------------------------


def _scene_entry(world: World, uid: int, info: dict[str, Any]) -> dict[str, Any]:
    fields = user.get_fields(world, uid, ["utid", "uname"])
    guild_id = guild.guild_id_of(world, uid)
    return {"uid": uid, "utid": int(fields["utid"]), "uname": fields["uname"], "level": user.master_level(world, uid),
            "guild_id": guild_id, "guild_name": _guild_name(world, guild_id), "using_map_id": info["using_map_id"],
            "return_begin_time": info["return_begin_time"], "return_end_time": info["return_end_time"],
            "be_robbed_num": info["be_robbed_num"]}


def _guild_name(world: World, guild_id: int) -> str:
    if not guild_id:
        return ""
    row = world.database.select_one("t_guild", ["name"], [("guild_id", "=", guild_id)])
    return str(row["name"]) if row else ""


def _hunt(world: World, uid: int, line: int, pos: int, current: Session | None) -> None:
    """``Treasure::hunt``"""
    info = load(world, uid)
    if pos != info["line"][line]["cur_pos"] or not is_home(info) or info["hunt_aviable_num"] <= 0:
        raise RpcError("fake", "cannot hunt")
    map_id = _line_map(world, info, line, pos)
    if map_id is None:
        raise RpcError("fake", "no map there")
    now = int(time.time())
    values: dict[str, Any] = {"return_begin_time": now, "return_end_time": now + RETURN_COST_TIME, "return_tid": 1,
                              "refresh_time": info["refresh_time"], "hunt_num": 0,
                              "hunt_aviable_num": info["hunt_aviable_num"] - 1, "using_map_id": map_id}
    score = world.table("SCORE_EXCHANGE")["treasure_score"].get(_num(_map(world, map_id)["quality"]))
    if score is not None:
        from .copy import _festival_override

        va = info["va_treasure"]
        va["purple_score"] += math.floor(_festival_override(world, "festival_treasure_purplestar")
                                         * int(score["purple_score"]))
        va["red_score"] += math.floor(_festival_override(world, "festival_treasure_redstar") * int(score["red_score"]))
        values["va_treasure"] = va
    _update(world, uid, values)
    if pos >= MIN_BROADCAST_POS:  # ChatTemplate::sendTreasureMap
        chat_template.tagged(world, uid, chat_template.MSG_TREASURE_MAP, "map_id", map_id)
    achievements.notify(world, uid, achievements.TREASURE_TIMES, 1)
    _start_timer(world, uid, RETURN_COST_TIME)
    info = load(world, uid, settle=False)
    _to_scene(world, current, PUSH_SCENE, [uid, 1, _scene_entry(world, uid, info)])
    task.notify_operate(world, uid, OPERATE_TREASURE)
    active.add_times(world, uid, active.TREASURE)
    from . import festival

    festival.add_ex_point(world, uid, festival.EX_TREASURE)


@rpc("treasure.hunt")
def hunt(session: Session, line: Any, pos: Any) -> str:
    _hunt(session.world, _uid(session), _check_line(line), int(pos), session)
    return "ok"


def _land(world: World, uid: int, info: dict[str, Any]) -> dict[str, Any]:
    """``huntReturn``: pay the map (less what was robbed) and its drop table."""
    result: dict[str, Any] = {"ret": "ok", "belly": 0, "prestige": 0, "grid": {}}
    map_id = info["using_map_id"]
    if map_id == 0:
        result["ret"] = "returned"
        return result
    config = _map(world, map_id)
    keep = 1 - info["sub_profit"] / 100
    result["belly"] = math.ceil(_num(config["reward_belly"]) * keep)
    result["prestige"] = math.ceil(_num(config["reward_prestige"]) * keep)
    user.add_resource(world, uid, "belly_num", result["belly"])
    user.add_resource(world, uid, "prestige_num", result["prestige"])
    va = info["va_treasure"]
    for line in va["line"].values():
        line["cur_pos"] = 0
    now = int(time.time())
    _update(world, uid, {"using_map_id": 0, "return_tid": 0, "experience_refresh_num": 0, "refresh_time": now,
                         "be_robbed_num": 0, "return_end_time": now, "sub_profit": 0, "va_treasure": va})
    _cancel_timer(uid)
    item_ids = bag.drop_items(world, _num(config["reward_droptable_id"]), uid)
    rows = item.get_many(world, item_ids)
    mail.send_system(world, uid, MAIL_REWARD, [result["belly"], result["prestige"], *[
        {"item_template_id": int(r["item_template_id"]), "item_number": int(r["item_num"])} for r in rows.values()]])
    if item_ids:
        the_bag = bag.Bag(world, uid)
        the_bag.add_items(item_ids, True)
        result["grid"] = the_bag.update()
        chat_template.items_gained(world, uid, item_ids, chat_template.MSG_TREASURE_ITEM)
    return result


def _keeps_hunting(world: World, uid: int, info: dict[str, Any]) -> bool:
    """``isAutoContious``"""
    if not is_same_day(info["treasure_auto_begin_time"]):
        return bool(info["hunt_aviable_num"] > hunts_a_day(user.master_level(world, uid)))
    return bool(info["hunt_aviable_num"] > 0)


def _land_if_due(world: World, uid: int, now: int, current: Session | None = None) -> None:
    """``huntReturnTimeout``: land a ship whose trip is over and tell its captain."""
    info = _raw(world, uid)
    if info is None or is_home(info) or info["return_end_time"] > now:
        return
    info = load(world, uid, now, settle=False)
    result = _land(world, uid, info)
    if result["ret"] != "ok":
        return
    _to_owner(world, current, uid, PUSH_ARRIVED, {"ret": "ok"})
    _to_owner(world, current, uid, "re.bag.bagInfo", [result["grid"]])
    fields = user.get_fields(world, uid, ["belly_num", "prestige_num"])
    _to_owner(world, current, uid, "re.user.updateUser",
              {"belly_num": int(fields["belly_num"]), "prestige_num": int(fields["prestige_num"])})
    if info["treasure_auto_begin_time"]:
        if _keeps_hunting(world, uid, info):
            with contextlib.suppress(RpcError):  # rpcfw's timer task just failed
                _auto_hunt(world, uid, info["treasure_auto_type"], current)
        else:
            stop(world, uid)


def _start_timer(world: World, uid: int, delay: float) -> None:
    """rpcfw's ``TimerTask``: land the ship when its time is up (while the server runs)."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    _cancel_timer(uid)
    _timers[uid] = loop.call_later(delay + 1, _on_timer, world, uid)


def _cancel_timer(uid: int) -> None:
    handle = _timers.pop(uid, None)
    if handle is not None:
        handle.cancel()


def _on_timer(world: World, uid: int) -> None:
    _timers.pop(uid, None)
    try:
        _land_if_due(world, uid, int(time.time()))
    except Exception:  # noqa: BLE001 - a timer must not take the loop down; the trip lands on the next read
        logging.getLogger(__name__).exception("treasure landing for %s failed", uid)


def on_login(world: World, uid: int) -> None:
    """``fixTreasure``: land an overdue ship, or start the timer of one still at sea."""
    info = _raw(world, uid)
    if info is None or is_home(info):
        return
    now = int(time.time())
    if info["return_end_time"] <= now:
        _land_if_due(world, uid, now)
    else:
        _start_timer(world, uid, info["return_end_time"] - now)


@rpc("treasure.huntReturnByGold")
def hunt_return_by_gold(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    left = info["return_end_time"] - int(time.time())
    gold = 0
    if left > 0:
        gold = math.ceil(left / HUNT_CDTIME_PER_GOLD)
        if not user.add_resource(world, uid, "gold_num", -gold):
            raise RpcError("fake", "not enough gold")
    result = _land(world, uid, info)
    result["gold"] = 0
    auto = False
    if result["ret"] == "ok":
        result["gold"] = gold
        if info["treasure_auto_begin_time"]:
            if _keeps_hunting(world, uid, info):
                auto = True
                _auto_hunt(world, uid, info["treasure_auto_type"], session)
            else:
                stop(world, uid)
    if not auto:
        _to_scene(world, session, PUSH_SCENE, [uid, 0, []])
    return result


@rpc("treasure.enterReturnScene")
def enter_return_scene(session: Session) -> list[dict[str, Any]]:
    """The ships at sea (``getReturnScene``)."""
    world = session.world
    _uid(session)
    session.values[SESSION_SCENE] = TREASURE_ID
    now = int(time.time())
    rows = world.database.select(TABLE, ["uid"], [("return_end_time", ">", now)])
    result = []
    for row in rows:
        uid = int(row["uid"])
        info = load(world, uid, now, settle=False)
        entry = _scene_entry(world, uid, info)
        entry["sub_profit"] = info["sub_profit"]
        result.append(entry)
    return result


@rpc("treasure.leaveReturnScene")
def leave_return_scene(session: Session) -> str:
    session.values.pop(SESSION_SCENE, None)
    return "ok"


# --- robbing ------------------------------------------------------------------------------------------------


def rob_share(robber_level: int, robbed_level: int) -> int:
    """``battleCallback``: the percent taken: 10, 1 less for each 5 levels above the ship's captain, 5 at least."""
    diff = robber_level - robbed_level
    if diff <= 0:
        return ROB_MAX_PROFIT
    return max(ROB_MAX_PROFIT - (diff - 1) // ROB_DIFF_LV_BASE, ROB_MIN_PROFIT)


@rpc("treasure.rob")
def rob(session: Session, robbed_uid: Any) -> dict[str, Any]:
    world, uid, robbed_uid = session.world, _uid(session), int(robbed_uid)
    if robbed_uid in (uid, 0):
        raise RpcError("fake", "bad target")
    result: dict[str, Any] = {"ret": "ok", "res": 0, "belly": 0, "mapId": 0, "prestige": 0, "rob_cdtime": 0}
    info = load(world, uid)
    now = int(time.time())
    if info["rob_num"] >= ROB_NUM or info["rob_cdtime"] > now:
        raise RpcError("fake", "cannot rob now")
    robbed = load(world, robbed_uid, now)
    if robbed["be_robbed_num"] >= RETURN_ROBBED_NUM:
        return {**result, "ret": "max"}
    if now >= robbed["return_end_time"]:
        return {**result, "ret": "nothing"}
    map_id = robbed["using_map_id"]
    config = _map(world, map_id)
    share = rob_share(user.master_level(world, uid), user.master_level(world, robbed_uid))
    goods = {"belly": math.floor(_num(config["reward_belly"]) / 100 * share),
             "prestige": math.floor(_num(config["reward_prestige"]) / 100 * share)}

    def calculate(server: dict[str, Any]) -> dict[str, Any]:
        won = battle.APPRAISAL[server["appraisal"]] <= battle.APPRAISAL["D"]
        return dict(goods) if won else {"belly": 0, "prestige": 0}

    from .arena import _battle_side

    fight = battle.do_hero(world, _battle_side(world, uid), _battle_side(world, robbed_uid), battle.ROUND_NORMAL,
                           calculate, None, {"bgid": BATTLE_BJID, "musicId": BATTLE_MUSIC_ID,
                                             "type": BATTLE_TYPE_TREASURE})
    server = fight["server"]
    result["fightRet"] = fight["client"]
    result["mapId"] = map_id
    won = battle.APPRAISAL[server["appraisal"]] <= battle.APPRAISAL["D"]
    rob_num = info["rob_num"]
    sub_profit = 0
    if won:
        result["res"] = 1
        sub_profit = robbed["sub_profit"] + share
        _update(world, robbed_uid, {"be_robbed_num": robbed["be_robbed_num"] + 1, "sub_profit": sub_profit})
        result["belly"], result["prestige"] = goods["belly"], goods["prestige"]
        user.add_resource(world, uid, "belly_num", goods["belly"])
        user.add_resource(world, uid, "prestige_num", goods["prestige"])
        rob_num += 1
    result["rob_cdtime"] = now + ROB_CDTIME_ADD
    _update(world, uid, {"rob_num": rob_num, "rob_time": now, "rob_cdtime": result["rob_cdtime"]})
    brid = int(server.get("brid") or 0)
    defender, attacker = mail.template_user(world, robbed_uid), mail.template_user(world, uid)
    mail._send(world, mail.BATTLE_MAIL, mail.SYSTEM_UID, uid, MAIL_ATTACK_SUCCESS if won else MAIL_ATTACK_FAILED,
               "", "", {"data": [{"map_id": map_id}, defender, result["belly"], result["prestige"]] if won
                        else [defender], "replay": brid})
    mail._send(world, mail.BATTLE_MAIL, mail.SYSTEM_UID, robbed_uid,
               MAIL_DEFEND_FAILED if won else MAIL_DEFEND_SUCCESS, "", "",
               {"data": [attacker, result["belly"], result["prestige"]] if won else [attacker], "replay": brid})
    if won:
        names = user.get_fields(world, uid, ["uname"])["uname"], user.get_fields(world, robbed_uid, ["uname"])["uname"]
        _to_scene(world, session, PUSH_ROB, [uid, names[0], robbed_uid, names[1], map_id, result["belly"],
                                             result["prestige"], sub_profit])
    achievements.notify(world, uid, achievements.ROB_TIMES, 1)
    active.add_times(world, uid, active.ROB)
    from . import festival

    festival.add_ex_point(world, uid, festival.EX_ROB)
    return result


@rpc("treasure.clearRobCdtime")
def clear_rob_cdtime(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    now = int(time.time())
    gold = math.ceil((info["rob_cdtime"] - now) / ROB_CDTIME_PER_GOLD) if info["rob_cdtime"] > now else 0
    if not user.add_resource(world, uid, "gold_num", -gold):
        raise RpcError("fake", "not enough gold")
    _update(world, uid, {"rob_cdtime": now})
    return {"ret": "ok", "gold": gold}


def add_score(world: World, uid: int, red: int, purple: int) -> None:
    """``EnTreasure::addScore``: stars from an item."""
    info = load(world, uid)
    va = info["va_treasure"]
    va["red_score"] += red
    va["purple_score"] += purple
    _update(world, uid, {"va_treasure": va})


def get_rob_num_today(world: World, uid: int) -> int:
    """``Treasure::getRobNumToday``"""
    info = _raw(world, uid)
    return info["rob_num"] if info and is_same_day(info["rob_time"]) else 0


# --- stars --------------------------------------------------------------------------------------------------


@rpc("treasure.exchangeItemWithScore")
def exchange_item_with_score(session: Session, template_id: Any) -> dict[str, Any]:
    world, uid, template_id = session.world, _uid(session), int(template_id)
    config = world.table("SCORE_EXCHANGE")["treasure_exchange"].get(template_id)
    if config is None:
        raise RpcError("fake", f"item {template_id} is not exchanged")
    info = load(world, uid)
    va = info["va_treasure"]
    key = f"{config['type']}_score"
    if va[key] < int(config["score"]):
        raise RpcError("fake", "not enough stars")
    va[key] -= int(config["score"])
    item_ids = item.add(world, template_id, 1, uid)
    the_bag = bag.Bag(world, uid)
    if not the_bag.add_items(item_ids):
        for item_id in item_ids:
            item.delete(world, item_id)
        return {"ret": "full", "grid": {}}
    grid = the_bag.update()
    _update(world, uid, {"va_treasure": va})
    chat_template.items_gained(world, uid, item_ids, chat_template.MSG_TREASURE_EXCHANGE_ITEM)
    return {"ret": "ok", "grid": grid}


# --- auto hunting -------------------------------------------------------------------------------------------


def _auto_roll(world: World, uid: int, info: dict[str, Any], line: int, current: Session | None) -> int:
    """``doAutoRollTreasureMap``: spend the experience refreshes left climbing ``line``; its position."""
    if not is_home(info):
        raise RpcError("fake", "the ship is at sea")
    level = user.master_level(world, uid)
    pos = int(info["line"][line]["cur_pos"])
    for other, value in info["line"].items():
        if value["cur_pos"] > 0:
            if other != line:
                raise RpcError("fake", "another line is being climbed")
            pos = value["cur_pos"]
            break
    maps = world.table("TREASURE_LEVEL")[info["cur_treasure_level"]]["line"][line]
    values: dict[str, Any] = {"experience_refresh_num": info["experience_refresh_num"]}
    cost, opened, next_map = 0, False, 0
    while True:
        if pos + 1 not in maps:
            break
        next_map = int(maps[pos + 1])
        if _num(_map(world, next_map)["need_level"]) > level:
            break
        values["refresh_time"] = int(time.time())
        if values["experience_refresh_num"] >= experience_refreshes(level):
            break
        price = _num(_map(world, next_map)["refreshCostExperience"])
        if not user.add_resource(world, uid, "experience_num", -price):
            break
        cost += price
        values["experience_refresh_num"] += 1
        if _roll() <= _num(_map(world, next_map)["rate"]):
            pos += 1
            opened = True
        if pos + 1 >= len(maps):
            break
    _to_owner(world, current, uid, PUSH_AUTO_COST, {"expCost": cost})
    va = info["va_treasure"]
    _only_line(va, line, pos)
    values["va_treasure"] = va
    _update(world, uid, values)
    if opened:
        achievements.notify(world, uid, achievements.TREASURE_QUALITY, _num(_map(world, next_map)["quality"]))
    return pos


def _auto_hunt(world: World, uid: int, line: int, current: Session | None) -> str:
    """``TreasureAutoLogic::autoHunt``"""
    line = _check_line(line)
    if elves.load(world, uid)["va_elves"].get(TREASURE_ELF, 0) <= int(time.time()):  # hasTreasureElf
        return "err"
    info = load(world, uid)
    if not is_home(info) or info["treasure_auto_begin_time"] == 0:  # checkAutoHunt
        ret = "up" if info["treasure_auto_type"] != line or info["treasure_auto_begin_time"] != int(time.time()) \
            else "err"
    else:
        ret = "ok" if info["hunt_aviable_num"] > 0 else "err"
    if ret != "ok":
        if ret == "up":
            _update(world, uid, {"treasure_auto_type": line, "treasure_auto_begin_time": int(time.time())})
        if not is_home(info) or ret == "err":
            return ret
    pos = _auto_roll(world, uid, info, line, current)
    if pos == -1:
        return "err"
    _hunt(world, uid, line, pos, current)
    return "ok"


@rpc("treasure.autoHunt")
def auto_hunt(session: Session, uid: Any, line: Any) -> str:
    own = _uid(session)
    if int(uid) != own:
        raise RpcError("fake", "not your ship")
    return _auto_hunt(session.world, own, int(line), session)


def stop(world: World, uid: int) -> None:
    """``stopAutoHunt``"""
    _update(world, uid, {"treasure_auto_begin_time": 0})


@rpc("treasure.stopAutoHunt")
def stop_auto_hunt(session: Session) -> None:
    stop(session.world, _uid(session))


@rpc("treasure.getTreasureAutoConf")
def get_treasure_auto_conf(session: Session) -> dict[str, Any]:
    info = _raw(session.world, _uid(session))
    if info is None:
        return {}
    ret: dict[str, Any] = {"trea_type": info["treasure_auto_type"],
                           "status": STATUS_DOING if info["treasure_auto_begin_time"] else STATUS_IDLE,
                           "canChange": 1}
    for line, value in info["va_treasure"]["line"].items():
        if value["cur_pos"] > 0:
            ret["canChange"] = 0
            ret["trea_type"] = line
    return ret
