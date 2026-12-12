"""Harbours (``rpcfw/module/port``): where the main ship is moored, and the harbours' resource points.

Every town but the first has harbours (``TOWN.town_enter_ports``, one per camp, 0 for none); moving into a town
moors the main ship in its harbour (``moveIntoPort``). A ship may move to another harbour of the same town
(neutral, or its camp's) once every 6 hours. Harbour pages list 15 ships each, in order of character id. A
harbour's bonuses (``PORT.port_attrs``, ``port_modulus``) apply to sailing.

Ported: berths (``getPort``, ``getMoveCD``, ``enterPort``, ``leavePort``, ``portBerthInfo``, ``selfBerthInfo``,
``moveInPort``, ``getPlunderInfo``, ``resetPlunderCdByGold``) and the resource points (``resourceInfo``,
``selfResourceInfo``, ``enterPortResource``, ``leavePortResource``, ``attackResource``, ``excavateResource``,
``plunderResource``, ``givenupResource``, ``extendResourceTimeByGold``). rpcfw released a point when its time was up
with a timer task (``dueResource``); here (🧪) an overdue point is released when it is next read: at the holder's
login, or when anyone looks at it. Moving releases vassals and master (``EnVassal::resetAll``); taking a
point counts for activity and festival points. 🧪 Looking at a town's berths moors bots in its harbours
(``harbor_bots``).
"""

from __future__ import annotations

import math
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import active, switch, task, user

BERTH_TABLE, RESOURCE_TABLE = "t_port_berth", "t_port_resource"
#: ``PortConfig``
PORT_MOVE_TIME = 21600
PORT_BERTH_NUM_PER_PAGE = 15
#: ``PortDef``
PORT_TYPE_NEUTRAL = 101
ATTR_VOYAGE_BELLY_PERCENT, ATTR_VOYAGE_MODIFY, ATTR_SELL_BELLY_PERCENT, ATTR_BATTLE_INJURE_MODIFY = 1, 2, 3, 4
SESSION_PORT, SESSION_RESOURCE = "global.haborId", "global.resourceId"
#: ``SwitchDef::PORT_RESOURCE_AND_VASSAL``; ``TaskOperateType::ENTER_PORT`` / ``ENTER_RESOURCE_SCENE``
SWITCH_PORT_RESOURCE = 23
OPERATE_ENTER_PORT, OPERATE_ENTER_RESOURCE_SCENE = 7, 43
#: ``SailboatConf::REFIT_ID_01``
DEFAULT_BOAT_TYPE = 1


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def berth(world: World, uid: int) -> dict[str, int]:
    """``PortBerth::getBerthInfo``: the harbour (0 for none), moving cooldown and plunder state."""
    row = world.database.select_one(BERTH_TABLE, ["port_id", "move_cd", "plunder_cd", "plunder_time",
                                                  "last_plunder_time"], [("uid", "=", uid)])
    if row is None:
        return {"port_id": 0, "move_cd": 0, "plunder_cd": 0, "plunder_time": 0, "last_plunder_time": 0}
    return {k: int(v) for k, v in row.items()}


def port_of(world: World, uid: int) -> int:
    return berth(world, uid)["port_id"]


def _port(world: World, port_id: int) -> Any:
    data = world.table("PORT").get(port_id)
    if data is None:
        raise RpcError("config", f"no harbour {port_id}")
    return data


def town_of_port(world: World, port_id: int) -> int:
    return int(_port(world, port_id)["town_id"])


def port_attrs(world: World, port_id: int) -> dict[int, int]:
    """``Port::getPortExtendAttr``: the harbour's bonuses over the defaults (all 0)."""
    attrs = dict.fromkeys((ATTR_VOYAGE_BELLY_PERCENT, ATTR_VOYAGE_MODIFY, ATTR_SELL_BELLY_PERCENT,
                           ATTR_BATTLE_INJURE_MODIFY), 0)
    attrs.update({int(k): int(v) for k, v in (_port(world, port_id).get("port_attrs") or {}).items()})
    return attrs


def port_modulus(world: World, port_id: int) -> int:
    return int(_port(world, port_id)["port_modulus"])


def enter_port_of_town(world: World, town_id: int, group_id: int = 0) -> int:
    """``City::getEnterPort``: the town's harbour for a camp (0: none)."""
    ports = world.table("TOWN")[town_id].get("town_enter_ports") or {}
    return int(ports.get(group_id) or 0)


def move_into_port(world: World, uid: int, port_id: int, move_cd: int | None = None) -> None:
    """``Port::moveIntoPort`` / ``PortBerth::setBerthInfo``: vassals and master are released
    (``EnVassal::resetAll``) and the resource points held are given up (``giveupAllResource``)."""
    db = world.database
    if db.select_one(BERTH_TABLE, ["uid"], [("uid", "=", uid)]) is None:
        db.insert(BERTH_TABLE, {"uid": uid, "port_id": port_id, "move_cd": move_cd or 0, "deleted": 0,
                                "plunder_time": 0, "last_plunder_time": 0, "plunder_cd": 0})
    else:
        values: dict[str, Any] = {"port_id": port_id}
        if move_cd is not None:
            values["move_cd"] = move_cd
        db.update(BERTH_TABLE, values, [("uid", "=", uid)])
    from . import vassal

    vassal.reset_all(world, uid)
    give_up_all(world, uid, world.session_of(uid))


def move_into_town(world: World, uid: int, town_id: int) -> None:
    """``City::moveInTown``'s harbour part: the camp's harbour of the town, else its neutral one."""
    group_id = int(user.get_fields(world, uid, ["group_id"])["group_id"])
    port_id = enter_port_of_town(world, town_id, group_id) or enter_port_of_town(world, town_id)
    if not port_id:
        raise RpcError("fake", f"town {town_id} has no harbour")
    move_into_port(world, uid, port_id)


def _count(world: World, port_id: int, uid: int | None = None) -> int:
    where: list[tuple[str, str, Any]] = [("port_id", "=", port_id), ("deleted", "=", 0)]
    if uid is not None:
        where.append(("uid", "<=", uid))
    return len(world.database.select(BERTH_TABLE, ["uid"], where))


def page_of(world: World, port_id: int, uid: int) -> int:
    """``PortBerth::getPageId``"""
    return math.ceil(_count(world, port_id, uid) / PORT_BERTH_NUM_PER_PAGE)


def berth_list(world: World, port_id: int, page_id: int) -> dict[int, dict[str, Any]]:
    """``PortBerth::getBoatBerthList``: one page of the harbour's ships with their captains."""
    from . import sailboat

    rows = world.database.select(BERTH_TABLE, ["uid"], [("port_id", "=", port_id), ("deleted", "=", 0)])
    uids = [int(r["uid"]) for r in rows]
    start = (page_id - 1) * PORT_BERTH_NUM_PER_PAGE
    result: dict[int, dict[str, Any]] = {}
    for place, uid in enumerate(uids[start:start + PORT_BERTH_NUM_PER_PAGE], 1):
        info = user.get_fields(world, uid, ["uid", "uname", "group_id", "guild_id", "protect_cdtime", "atk_value"])
        info["level"] = user.master_level(world, uid)
        guild_id = int(info["guild_id"] or 0)
        emblem = 0
        if guild_id:
            row = world.database.select_one("t_guild", ["current_emblem_id"], [("guild_id", "=", guild_id)])
            emblem = int((row or {}).get("current_emblem_id") or 0)
        ship = sailboat.stored_boat(world, uid)
        info.update(guild_emblem=emblem, boat_type=int(ship["boat_type"]) if ship else DEFAULT_BOAT_TYPE,
                    place_id=place)
        result[place] = info
    return result


def resource_config(world: World, port_id: int, page_id: int, resource_id: int) -> Any:
    """``PortResource::getResouceInfo``: the resource point's configuration."""
    groups = _port(world, port_id).get("port_resource_groups") or {}
    if page_id not in groups:
        raise RpcError("config", f"harbour {port_id} has no page {page_id}")
    group = world.table("PORTRESOURCE").get(int(groups[page_id]))
    resources = (group or {}).get("port_resource_list") or {}
    if resource_id not in resources:
        raise RpcError("config", f"no resource point {resource_id} in harbour {port_id} page {page_id}")
    return resources[resource_id]


def _resource_times(world: World, row: dict[str, Any], config: Any) -> dict[str, Any]:
    extend = 0
    grade = int(row["grade_id"] or 0)
    if grade > 0:
        extend = int((world.table("RESOURCE_GOLD_EXTEND_TIME").get(grade) or {}).get("time") or 0)
    occupied = int(row["occupy_time"])
    return {
        "due_time": occupied + int(config["port_resource_time"]) + extend
        - int(row["plunder_time"]) * int(world.table("EXCAVATE")["plunder_sub_occpuy_time"]),
        "protect_time": occupied + int(config["port_resource_protected_time"]),
        "plunder_protect_time": row["plunder_protected_time"], "is_excavate": row["is_excavate"],
        "plunder_time": row["plunder_time"], "occpuy_time": row["occupy_time"],
        "gold_extend_count": 1 if grade > 0 else 0,
    }


def _resource_row(world: World, port_id: int, page_id: int, resource_id: int) -> dict[str, Any]:
    """The point's row; rpcfw's install script made one per point beforehand, here it is made on first use."""
    where = [("port_id", "=", port_id), ("page_id", "=", page_id), ("resource_id", "=", resource_id)]
    fields = ["uid", "occupy_time", "due_timer", "is_excavate", "plunder_protected_time", "plunder_time", "grade_id"]
    row = world.database.select_one(RESOURCE_TABLE, fields, where)
    if row is None:
        world.database.insert(RESOURCE_TABLE, {"port_id": port_id, "page_id": page_id, "resource_id": resource_id,
                                               "uid": 0, "occupy_time": 0, "due_timer": 0, "is_excavate": 0,
                                               "plunder_protected_time": 0, "plunder_time": 0, "grade_id": 0})
        row = world.database.select_one(RESOURCE_TABLE, fields, where)
        assert row is not None
    return row


# -- RPC methods ----------------------------------------------------------------------------------------------------
@rpc("port.getPort")
def get_port(session: Session) -> int:
    return port_of(session.world, _uid(session))


@rpc("port.getMoveCD")
def get_move_cd(session: Session) -> int:
    return berth(session.world, _uid(session))["move_cd"]


@rpc("port.enterPort")
def enter_port(session: Session, port_id: Any) -> None:
    task.notify_operate(session.world, _uid(session), OPERATE_ENTER_PORT)
    session.values[SESSION_PORT] = int(port_id)


@rpc("port.leavePort")
def leave_port(session: Session) -> None:
    session.values.pop(SESSION_PORT, None)


@rpc("port.portBerthInfo")
def port_berth_info(session: Session, port_id: Any, page_id: Any) -> dict[str, Any]:
    from . import harbor_bots

    world, port = session.world, int(port_id)
    harbor_bots.ensure_for_port(world, port, _uid(session))
    return {"data": berth_list(world, port, int(page_id)),
            "page_count": math.ceil(_count(world, port) / PORT_BERTH_NUM_PER_PAGE)}


@rpc("port.selfBerthInfo")
def self_berth_info(session: Session) -> Any:
    world, uid = session.world, _uid(session)
    port = port_of(world, uid)
    if not port:
        return []
    from . import harbor_bots

    harbor_bots.ensure_for_port(world, port, uid)
    page = page_of(world, port, uid)
    return {"data": berth_list(world, port, page),
            "page_count": math.ceil(_count(world, port) / PORT_BERTH_NUM_PER_PAGE), "page_id": page}


@rpc("port.moveInPort")
def move_in_port(session: Session, port_id: Any) -> dict[str, Any]:
    """Move the ship to another harbour of its town (neutral or its camp's), once every 6 hours."""
    world, uid = session.world, _uid(session)
    port, now = int(port_id), int(time.time())
    current = berth(world, uid)
    failed = {"move_success": False}
    if current["port_id"] == port or current["move_cd"] >= now:
        return failed
    if town_of_port(world, port) != town_of_port(world, current["port_id"]):
        return failed
    port_type = int(_port(world, port)["port_type"])
    group_id = int(user.get_fields(world, uid, ["group_id"])["group_id"])
    if port_type != PORT_TYPE_NEUTRAL and port_type != group_id:
        return failed
    move_into_port(world, uid, port, now + PORT_MOVE_TIME)
    return {"move_success": True, "belly": user.get_fields(world, uid, ["belly_num"])["belly_num"]}


@rpc("port.getPlunderInfo")
def get_plunder_info(session: Session) -> dict[str, int]:
    info = berth(session.world, _uid(session))
    return {"plunder_time": info["plunder_time"], "plunder_cd": info["plunder_cd"]}


@rpc("port.resetPlunderCdByGold")
def reset_plunder_cd_by_gold(session: Session) -> dict[str, Any]:
    """End the plundering cooldown: one gold per started ``plunder_time_reset_second``."""
    world, uid = session.world, _uid(session)
    left = berth(world, uid)["plunder_cd"] - int(time.time())
    if left <= 0:
        return {"reset_success": False}
    gold = math.ceil(left / int(world.table("EXCAVATE")["plunder_time_reset_second"]))
    if not user.add_resource(world, uid, "gold_num", -gold):
        return {"reset_success": False}
    world.database.update(BERTH_TABLE, {"plunder_cd": 0}, [("uid", "=", uid)])
    return {"reset_success": True, "gold": gold}


def _require_resources(session: Session) -> None:
    if not switch.is_open(session.world, _uid(session), SWITCH_PORT_RESOURCE):
        raise RpcError("fake", "harbour resources are not open")


@rpc("port.resourceInfo")
def resource_info(session: Session, port_id: Any, page_id: Any) -> dict[int, Any]:
    """A page of a harbour's resource points: who holds each and until when (empty when nobody does)."""

    world = session.world
    port, page = int(port_id), int(page_id)
    groups = _port(world, port).get("port_resource_groups") or {}
    if page not in groups or int(groups[page]) not in world.table("PORTRESOURCE"):
        raise RpcError("fake", f"harbour {port} has no page {page}")
    result: dict[int, Any] = {}
    for resource_id in world.table("PORTRESOURCE")[int(groups[page])]["port_resource_list"]:
        _require_resources(session)
        config = resource_config(world, port, page, int(resource_id))
        row = _resource_row(world, port, page, int(resource_id))
        _expire(world, session, port, page, int(resource_id), row)
        holder = int(row["uid"])
        if not holder:
            result[int(resource_id)] = []
            continue
        fields = user.get_fields(world, holder, ["uname", "group_id", "guild_id"])
        guild_id = int(fields["guild_id"] or 0)
        guild_row = world.database.select_one("t_guild", ["current_emblem_id", "name"],
                                              [("guild_id", "=", guild_id)]) if guild_id else None
        result[int(resource_id)] = {
            "resource_id": int(resource_id), "uid": holder, "level": user.master_level(world, holder),
            "uname": fields["uname"], "group_id": fields["group_id"], "guild_id": guild_id,
            "guild_emblem": (guild_row or {}).get("current_emblem_id", 0),
            "guild_name": (guild_row or {}).get("name", ""),
            **_resource_times(world, row, config)}
    return result


@rpc("port.selfResourceInfo")
def self_resource_info(session: Session) -> list[dict[str, Any]]:
    """The resource points the character holds."""
    world, uid = session.world, _uid(session)
    expire_held(world, uid, session)
    rows = world.database.select(RESOURCE_TABLE, ["port_id", "page_id", "resource_id", "uid", "occupy_time",
                                                  "is_excavate", "plunder_protected_time", "plunder_time",
                                                  "grade_id"], [("uid", "=", uid)])
    result = []
    for row in rows:
        config = resource_config(world, int(row["port_id"]), int(row["page_id"]), int(row["resource_id"]))
        result.append({"port_id": row["port_id"], "page_id": row["page_id"], "resource_id": row["resource_id"],
                       **_resource_times(world, row, config)})
    return result


@rpc("port.enterPortResource")
def enter_port_resource(session: Session, port_id: Any) -> list[dict[str, Any]]:
    task.notify_operate(session.world, _uid(session), OPERATE_ENTER_RESOURCE_SCENE)
    session.values[SESSION_RESOURCE] = int(port_id)
    result: list[dict[str, Any]] = self_resource_info(session)
    return result


@rpc("port.leavePortResource")
def leave_port_resource(session: Session) -> None:
    session.values.pop(SESSION_RESOURCE, None)


# -- taking, digging, plundering and giving up resource points (``PortResource``) -------------------------------
#: ``PortConfig`` / ``PortDef``
PORT_CONSUME_EXECUTION = 1
PORT_RESOURCE_FIGHT_CDTIME = 5
PORT_RESOURCE_MODULUS = 0.0002
MODULUS = 10000
ERROR_OK, ERROR_MAX_GOLD_MINE, ERROR_IN_FIGHT_CD, ERROR_NO_HP, ERROR_IN_PROTECTED_TIME, ERROR_INVALID = (
    10000, 10001, 10002, 10003, 10004, 10100)
#: ``UserConf::$GOLD_MINE_MAX``: prestige -> resource points that may be held
GOLD_MINE_MAX = {0: 1, 50000: 2}
#: ``BattleType::RESOURCE`` / ``RESOURCE_PLUNDER``; ``TaskOperateType::OCCUPY_RESOURCE``; ``ElvesDef::RESOURCE_ID``
BATTLE_TYPE_RESOURCE, BATTLE_TYPE_RESOURCE_PLUNDER = 3, 13
OPERATE_OCCUPY_RESOURCE = 41
RESOURCE_ELF = 1
#: ``MailTemplateID``
MAIL_ATTACK_DEFAULT_FAILED, MAIL_ATTACK_SUCCESS, MAIL_ATTACK_FAILED, MAIL_DUE = 101, 102, 103, 104
MAIL_DEFEND_FAILED, MAIL_DEFEND_SUCCESS = 105, 106
MAIL_EXPLOIT_DEFEND_FAILED, MAIL_EXPLOIT_DEFEND_SUCCESS = 107, 108
MAIL_EXPLOIT_ATTACK_FAILED, MAIL_EXPLOIT_ATTACK_SUCCESS = 109, 110
MAIL_EXPLOIT_NOBATTLE_DEFEND, MAIL_EXPLOIT_NOBATTLE_ATTACK = 111, 112
PUSH_UPDATE_RES, PUSH_DUE_TIME = "re.port.updateRes", "re.resource.dueTime"
FESTIVAL_RESOURCE = "festival_resource_reward"
_RESOURCE_FIELDS = ["uid", "occupy_time", "due_timer", "is_excavate", "plunder_protected_time", "plunder_time",
                    "grade_id"]


def _roll() -> int:
    """``rand(0, PortConfig::MODULUS)``: patchable in tests."""
    import random

    return random.randint(0, MODULUS)


def _excavate(world: World) -> Any:
    return world.table("EXCAVATE")


def _today_at(clock: Any, now: int) -> int:
    """``strtotime('HHMMSS')``: that time today."""
    text = str(clock).zfill(6)
    day = time.localtime(now)
    return int(time.mktime((day.tm_year, day.tm_mon, day.tm_mday, int(text[:2]), int(text[2:4]), int(text[4:]),
                            0, 0, -1)))


def _extend_time(world: World, row: dict[str, Any]) -> int:
    grade = int(row["grade_id"] or 0)
    if grade <= 0:
        return 0
    return int((world.table("RESOURCE_GOLD_EXTEND_TIME").get(grade) or {}).get("time") or 0)


def _due_time(world: World, row: dict[str, Any], config: Any) -> int:
    return (int(row["occupy_time"]) + int(config["port_resource_time"]) + _extend_time(world, row)
            - int(row["plunder_time"]) * int(_excavate(world)["plunder_sub_occpuy_time"]))


def max_goldmine(world: World, uid: int) -> int:
    """``getMaxGoldmine``: by prestige."""
    prestige = int(user.get_fields(world, uid, ["prestige_num"])["prestige_num"])
    result = 0
    for need, most in sorted(GOLD_MINE_MAX.items()):
        if prestige < need:
            break
        result = most
    return result


def _held(world: World, uid: int) -> list[dict[str, Any]]:
    return world.database.select(RESOURCE_TABLE, ["port_id", "page_id", "resource_id"], [("uid", "=", uid)])


def _clamped_level(world: World, port_id: int, uid: int) -> int:
    level = user.master_level(world, uid)
    data = _port(world, port_id)
    up, low = data.get("port_resource_user_level_up"), data.get("port_resource_user_level_low")
    if up is not None and low is not None:
        level = max(min(level, int(up)), int(low))
    return level


def _guild_resource_buffer(world: World, uid: int) -> float:
    """``GuildLogic::getBufferByGuildId``'s ``resourceAddition`` as a fraction."""
    from . import guild

    row = guild.get_guild(world, guild.guild_id_of(world, uid))
    return float(row["resource_level"]) * guild.BUFFER_PER_LEVEL / MODULUS if row else 0.0


def _acquire(world: World, port_id: int, row: dict[str, Any], config: Any) -> dict[str, int]:
    """``acquireResource``: belly gathered so far by the holder, and for how long."""
    from .copy import _festival_override

    full = int(config["port_resource_time"]) + _extend_time(world, row)
    gathered = min(int(time.time()) - int(row["occupy_time"]), full)
    excavate_buffer = 0.0
    if int(row["is_excavate"]) == 1:
        gathered = min(gathered, full - int(row["plunder_time"]) * int(_excavate(world)["plunder_sub_occpuy_time"]))
        excavate_buffer = int(_excavate(world)["excavate_output_mulitiply"]) / MODULUS
    holder = int(row["uid"])
    level = _clamped_level(world, port_id, holder)
    belly = int(round(float(config["port_resource_output"]) * gathered * level * PORT_RESOURCE_MODULUS
                      * (1 + _guild_resource_buffer(world, holder))) * (1 + excavate_buffer))
    belly = int(belly * _festival_override(world, FESTIVAL_RESOURCE))
    return {"time": gathered, "belly": max(belly, 1)}


def _info(world: World, port_id: int, page_id: int, resource_id: int, row: dict[str, Any]) -> Any:
    """``PortResource::resourceInfo``: [] when nobody holds the point."""
    holder = int(row["uid"])
    if not holder:
        return []
    config = resource_config(world, port_id, page_id, resource_id)
    fields = user.get_fields(world, holder, ["uname", "group_id", "guild_id"])
    guild_id = int(fields["guild_id"] or 0)
    guild_row = world.database.select_one("t_guild", ["current_emblem_id", "name"],
                                          [("guild_id", "=", guild_id)]) if guild_id else None
    return {"resource_id": resource_id, "uid": holder, "level": user.master_level(world, holder),
            "uname": fields["uname"], "group_id": fields["group_id"], "guild_id": guild_id,
            "guild_emblem": (guild_row or {}).get("current_emblem_id", 0),
            "guild_name": (guild_row or {}).get("name", ""), **_resource_times(world, row, config)}


def _deliver(world: World, current: Session | None, uid: int, name: str, payload: Any) -> None:
    import asyncio

    target = world.session_of(uid)
    if target is None:
        return
    if target is current:
        target.values.setdefault("push.pending", []).append((name, payload))
    else:
        asyncio.ensure_future(target.push(name, payload))


def _send_update(world: World, current: Session | None, port_id: int, page_id: int, resource_id: int,
                 row: dict[str, Any]) -> None:
    """``sendFilterMessage('resource', port_id, 're.port.updateRes')``: to everybody looking at the harbour's
    resource points."""
    payload = {"port_id": port_id, "page_id": page_id,
               "resource_info": _info(world, port_id, page_id, resource_id, row)}
    for target in list(world.sessions):
        if target.uid is not None and target.values.get(SESSION_RESOURCE) == port_id:
            _deliver(world, current, target.uid, PUSH_UPDATE_RES, payload)


def _send_due_time(world: World, current: Session | None, holder: int, port_id: int, page_id: int,
                   resource_id: int, due: int) -> None:
    _deliver(world, current, holder, PUSH_DUE_TIME, {"port_id": port_id, "page_id": page_id,
                                                     "resource_id": resource_id, "due_time": due})


def _set(world: World, port_id: int, page_id: int, resource_id: int, values: dict[str, Any]) -> None:
    world.database.update(RESOURCE_TABLE, values, [("port_id", "=", port_id), ("page_id", "=", page_id),
                                                   ("resource_id", "=", resource_id)])


def _release(world: World, current: Session | None, port_id: int, page_id: int, resource_id: int,
             row: dict[str, Any]) -> int:
    """``__givenupResource``: the holder gets what was gathered (mail 104) and the point is free again."""
    from . import mail

    config = resource_config(world, port_id, page_id, resource_id)
    belly = _acquire(world, port_id, row, config)["belly"]
    holder = int(row["uid"])
    user.add_resource(world, holder, "belly_num", belly)
    empty = {"uid": 0, "occupy_time": 0, "due_timer": 0, "is_excavate": 0, "plunder_protected_time": 0,
             "plunder_time": 0, "grade_id": 0}
    _set(world, port_id, page_id, resource_id, empty)
    row.update(empty)
    mail.send_system(world, holder, MAIL_DUE, [belly])
    _send_update(world, current, port_id, page_id, resource_id, row)
    return belly


def _expire(world: World, current: Session | None, port_id: int, page_id: int, resource_id: int,
            row: dict[str, Any]) -> None:
    """``dueResource`` (🧪 rpcfw's timer task): a point whose time is up is released when it is next read."""
    if int(row["uid"]) and _due_time(world, row, resource_config(world, port_id, page_id, resource_id)) <= time.time():
        _release(world, current, port_id, page_id, resource_id, row)


def expire_held(world: World, uid: int, current: Session | None = None) -> None:
    """Release the character's points whose time is up (at login and when the character looks at them)."""
    for held in _held(world, uid):
        port_id, page_id, resource_id = int(held["port_id"]), int(held["page_id"]), int(held["resource_id"])
        _expire(world, current, port_id, page_id, resource_id, _resource_row(world, port_id, page_id, resource_id))


def give_up_all(world: World, uid: int, current: Session | None = None) -> None:
    """``Port::giveupAllResource``: on moving to another harbour."""
    for held in _held(world, uid):
        port_id, page_id, resource_id = int(held["port_id"]), int(held["page_id"]), int(held["resource_id"])
        row = _resource_row(world, port_id, page_id, resource_id)
        if int(row["uid"]) == uid:
            _release(world, current, port_id, page_id, resource_id, row)


def _point(session: Session, port_id: Any, page_id: Any, resource_id: Any) -> tuple[int, int, int, Any, dict[str, Any]]:
    """``new PortResource``: open, configured; the row with an overdue holder released."""
    _require_resources(session)
    port, page, res = int(port_id), int(page_id), int(resource_id)
    config = resource_config(session.world, port, page, res)
    row = _resource_row(session.world, port, page, res)
    _expire(session.world, session, port, page, res, row)
    return port, page, res, config, row


def _fighters(world: World, uid: int) -> tuple[list[Any], bool]:
    """``EnFormation::getFormationInfo`` + ``checkUserFormation``: refill from the blood package; False when it ran
    short or nobody is in the formation."""
    from ..battle.hero import HeroCreature, user_formation
    from . import hero

    ok = True
    for fighter in user_formation(world, uid):
        if isinstance(fighter, HeroCreature) and not hero.set_to_max_hp(world, fighter.hero):
            ok = False
    fighters = list(user_formation(world, uid))
    return fighters, ok and any(fighters)


def _side(world: World, uid: int, fighters: list[Any]) -> dict[str, Any]:
    from ..battle import creature

    fields = user.get_fields(world, uid, ["uname", "cur_formation"])
    return {"uid": uid, "name": fields["uname"], "level": user.master_level(world, uid), "flag": 0,
            "isPlayer": True, "formation": int(fields["cur_formation"]), "arrHero": creature.formation_info(fighters)}


def _battle_mail(world: World, receiver: int, template_id: int, data: list[Any], brid: int) -> None:
    from . import mail

    mail._send(world, mail.BATTLE_MAIL, mail.SYSTEM_UID, receiver, template_id, "", "",
               {"data": data, "replay": brid})


@rpc("port.attackResource")
def attack_resource(session: Session, port_id: Any, page_id: Any, resource_id: Any) -> dict[str, Any]:
    """``PortResource::attackResource``: fight the point's guards (free) or holder; winning takes it, paying the
    old holder what was gathered."""
    from ..battle import creature
    from . import battle, daytask, mail
    from .copy import _sub_hero_hp

    world, uid = session.world, _uid(session)
    port, page, res, config, row = _point(session, port_id, page_id, resource_id)
    failed = {"error_code": ERROR_INVALID}
    if len(_held(world, uid)) >= max_goldmine(world, uid):
        return {"error_code": ERROR_MAX_GOLD_MINE}
    if not user.sub_extra_execution(world, uid, "resource_execution", PORT_CONSUME_EXECUTION):
        left = int(user.get_fields(world, uid, ["resource_execution"])["resource_execution"])
        if left:
            user.sub_extra_execution(world, uid, "resource_execution", left)
        if not user.add_execution(world, uid, -(PORT_CONSUME_EXECUTION - left)):
            return failed
    if not user.add_fight_cd_time(world, uid, PORT_RESOURCE_FIGHT_CDTIME):
        return {"error_code": ERROR_IN_FIGHT_CD}
    fighters, ready = _fighters(world, uid)
    if not ready:
        return {"error_code": ERROR_NO_HP}
    now = int(time.time())
    if now - int(row["occupy_time"]) < int(config["port_resource_protected_time"]):
        return {"error_code": ERROR_IN_PROTECTED_TIME}
    army_id = int(config["port_resource_army"])
    army = world.table("ARMY").get(army_id)
    if army is None:
        raise RpcError("fake", f"no army {army_id}")
    holder = int(row["uid"])
    if holder == uid:
        raise RpcError("fake", "the point is already yours")
    extra = {"bgid": int(army["background_id"]), "musicId": army["music_path"], "type": BATTLE_TYPE_RESOURCE}
    if not holder:
        team_id = int(army["monster_list_id"])
        enemy = {"uid": army_id, "name": army["name"], "level": army["lv"], "flag": 0, "isPlayer": False,
                 "formation": int(world.table("TEAM")[team_id]["fid"]),
                 "arrHero": creature.formation_info(creature.boss_formation(world.store, team_id))}
    else:
        holder_fighters, _ = _fighters(world, holder)
        enemy = _side(world, holder, holder_fighters)
    fight = battle.do_hero(world, _side(world, uid, fighters), enemy, battle.ROUND_NORMAL, None, None, extra)
    server = fight["server"]
    if holder:
        _sub_hero_hp(world, server["team2"])
    cur_hp = _sub_hero_hp(world, server["team1"])
    won = battle.APPRAISAL[server["appraisal"]] <= battle.APPRAISAL["D"]
    brid = int(server.get("brid") or 0)
    if holder:
        _battle_mail(world, uid, MAIL_ATTACK_SUCCESS if won else MAIL_ATTACK_FAILED,
                     [mail.template_user(world, holder)], brid)
        acquire = _acquire(world, port, row, config)
        data: list[Any] = [mail.template_user(world, uid)]
        if won:  # the holder's defence failed
            data += [{"gather_time": acquire["time"]}, acquire["belly"]]
        _battle_mail(world, holder, MAIL_DEFEND_FAILED if won else MAIL_DEFEND_SUCCESS, data, brid)
    elif not won:
        _battle_mail(world, uid, MAIL_ATTACK_DEFAULT_FAILED, [], brid)
    if won:
        if holder:
            user.add_resource(world, holder, "belly_num", _acquire(world, port, row, config)["belly"])
        taken = {"uid": uid, "occupy_time": now, "due_timer": 0, "is_excavate": 0, "plunder_protected_time": 0,
                 "plunder_time": 0, "grade_id": 0}
        _set(world, port, page, res, taken)
        row.update(taken)
        _send_update(world, session, port, page, res, row)
        if holder:
            _send_due_time(world, session, holder, port, page, res, 0)
    daytask.notify(world, uid, daytask.OCCUPY_RESOURCE)
    task.notify_operate(world, uid, OPERATE_OCCUPY_RESOURCE)
    active.add_times(world, uid, active.RESOURCE)
    from . import festival

    festival.add_point(world, uid, festival.RESOURCE)
    fields = user.get_fields(world, uid, ["blood_package", "fight_cdtime"])
    return {"error_code": ERROR_OK, "fight_ret": fight["client"], "blood_package": fields["blood_package"],
            "fight_cdtime": fields["fight_cdtime"], "cur_hp": cur_hp, "appraisal": server["appraisal"]}


@rpc("port.excavateResource")
def excavate_resource(session: Session, port_id: Any, page_id: Any, resource_id: Any) -> bool:
    """``PortResource::excavate``: dig one's own point once, within ``excavate_time`` of taking it and between the
    day's digging hours; it then yields more, but may be plundered."""
    world, uid = session.world, _uid(session)
    port, page, res, _, row = _point(session, port_id, page_id, resource_id)
    if int(row["uid"]) != uid:
        return False
    now = int(time.time())
    data = _excavate(world)
    if not _today_at(data["excavate_start_time"], now) <= now <= _today_at(data["excavate_end_time"], now):
        return False
    occupied = int(row["occupy_time"])
    if not occupied <= now <= occupied + int(data["excavate_time"]) or int(row["is_excavate"]) == 1:
        return False
    _set(world, port, page, res, {"is_excavate": 1})
    row["is_excavate"] = 1
    _send_update(world, session, port, page, res, row)
    return True


@rpc("port.plunderResource")
def plunder_resource(session: Session, port_id: Any, page_id: Any, resource_id: Any) -> Any:
    """``PortResource::plunder``: take belly from a dug point of another character moored in the same town; the
    holder may fight back (more likely the higher their level), and each plunder shortens their time."""
    from ..util import is_same_day
    from . import battle, mail

    world, uid = session.world, _uid(session)
    data = _excavate(world)
    mine = berth(world, uid)
    now = int(time.time())
    if now < mine["plunder_cd"] or (mine["plunder_time"] >= int(data["max_plunder_time_per_day"])
                                    and is_same_day(mine["last_plunder_time"])):
        return []
    port, page, res, config, row = _point(session, port_id, page_id, resource_id)
    holder = int(row["uid"])
    if not holder or not int(row["is_excavate"]) or holder == uid:
        return []
    if town_of_port(world, mine["port_id"]) != town_of_port(world, port_of(world, holder)):
        return []
    if int(row["plunder_protected_time"]) >= now:
        return []
    gap = user.master_level(world, holder) - user.master_level(world, uid)
    chance = max(int(data["plunder_battle_basic_probablity"])
                 + min(gap * int(data["plunder_battle_modulus"]), int(data["plunder_battle_modulus_max"])),
                 int(data["plunder_battle_modulus_min"]))
    is_battle = _roll() < chance
    won, brid, fight = False, 0, None
    if is_battle:
        army = world.table("ARMY")[int(config["port_resource_army"])]
        mine_fighters, _ = _fighters(world, uid)
        their_fighters, _ = _fighters(world, holder)
        fight = battle.do_hero(world, _side(world, uid, mine_fighters), _side(world, holder, their_fighters),
                               battle.ROUND_NORMAL, None, None,
                               {"bgid": int(army["background_id"]), "musicId": army["music_path"],
                                "type": BATTLE_TYPE_RESOURCE_PLUNDER})
        won = battle.APPRAISAL[fight["server"]["appraisal"]] <= battle.APPRAISAL["D"]
        brid = int(fight["server"].get("brid") or 0)
    me, them = mail.template_user(world, uid), mail.template_user(world, holder)
    success = not is_battle or won
    if not success:
        _battle_mail(world, holder, MAIL_EXPLOIT_DEFEND_FAILED, [me], brid)
        _battle_mail(world, uid, MAIL_EXPLOIT_ATTACK_FAILED, [them], brid)
        world.database.update(BERTH_TABLE, {"plunder_cd": now + int(data["plunder_failed_cd_time"])},
                              [("uid", "=", uid)])
    else:
        level = _clamped_level(world, port, holder)
        belly = int(round(float(config["port_resource_output"]) * int(data["plunder_output_mulitiply"]) * level
                          * PORT_RESOURCE_MODULUS * (1 + _guild_resource_buffer(world, holder))))
        user.add_resource(world, uid, "belly_num", belly)
        row["plunder_time"] = int(row["plunder_time"]) + 1
        row["plunder_protected_time"] = now + int(data["plunder_protected_time"])
        due = _due_time(world, row, config)
        if due <= now:
            _release(world, session, port, page, res, row)
            _send_due_time(world, session, holder, port, page, res, 0)
        else:
            _set(world, port, page, res, {"plunder_time": row["plunder_time"],
                                          "plunder_protected_time": row["plunder_protected_time"]})
            _send_update(world, session, port, page, res, row)
            _send_due_time(world, session, holder, port, page, res, due)
        count = mine["plunder_time"] if is_same_day(mine["last_plunder_time"]) else 0
        world.database.update(BERTH_TABLE, {"plunder_time": count + 1, "last_plunder_time": now},
                              [("uid", "=", uid)])
        if not is_battle:
            mail.send_system(world, holder, MAIL_EXPLOIT_NOBATTLE_DEFEND, [me, belly])
            mail.send_system(world, uid, MAIL_EXPLOIT_NOBATTLE_ATTACK, [them, belly])
        else:
            _battle_mail(world, holder, MAIL_EXPLOIT_DEFEND_SUCCESS, [me, belly], brid)
            _battle_mail(world, uid, MAIL_EXPLOIT_ATTACK_SUCCESS, [them, belly], brid)
    result: dict[str, Any] = {"plunder_success": success, "is_battle": is_battle,
                              "belly": user.get_fields(world, uid, ["belly_num"])["belly_num"]}
    if fight is not None:
        result.update(client=fight["client"], appraisal=fight["server"]["appraisal"])
    return result


@rpc("port.givenupResource")
def givenup_resource(session: Session, port_id: Any, page_id: Any, resource_id: Any) -> dict[str, Any]:
    """``PortResource::givenupResource``: leave one's point early, with what was gathered."""
    world, uid = session.world, _uid(session)
    port, page, res, _, row = _point(session, port_id, page_id, resource_id)
    if int(row["uid"]) != uid:
        return {"giveup_success": False}
    _release(world, session, port, page, res, row)
    return {"giveup_success": True, "belly": user.get_fields(world, uid, ["belly_num"])["belly_num"]}


@rpc("port.extendResourceTimeByGold")
def extend_resource_time_by_gold(session: Session, port_id: Any, page_id: Any, resource_id: Any,
                                 grade_id: Any) -> int:
    """``PortResource::extendTimeByGold``: once per hold, within ``excavate_time`` of taking it, pay gold (free with
    the resource elf) and stamina to keep the point longer. 1 done; -1 not yours, -2 no such grade, -3 gold,
    -4 stamina, -5 too late, -6 already extended, 0 other."""
    from . import elves

    world, uid = session.world, _uid(session)
    port, page, res, config, row = _point(session, port_id, page_id, resource_id)
    grade = int(grade_id)
    if int(row["uid"]) != uid:
        return -1
    extend = world.table("RESOURCE_GOLD_EXTEND_TIME").get(grade)
    if extend is None:
        return -2
    has_elf = elves.load(world, uid)["va_elves"].get(RESOURCE_ELF, 0) > time.time()
    gold = 0 if has_elf else int(extend["gold"])
    fields = user.get_fields(world, uid, ["gold_num", "vip"])
    if int(fields["gold_num"]) < gold:
        return -3
    execution = int(extend["execution"])
    if user.current_execution(world, uid) < execution:
        return -4
    if int(extend["viplevel"]) > 0 and int(fields["vip"]) < int(extend["viplevel"]):
        return 0
    now, occupied = int(time.time()), int(row["occupy_time"])
    if not occupied <= now <= occupied + int(_excavate(world)["excavate_time"]):
        return -5
    if int(row["grade_id"] or 0) > 0:
        return -6
    if gold:
        user.add_resource(world, uid, "gold_num", -gold)
    if execution and not user.add_execution(world, uid, -execution):
        return 0
    row["grade_id"] = grade
    if _due_time(world, row, config) <= now:
        return 0
    _set(world, port, page, res, {"grade_id": grade})
    _send_update(world, session, port, page, res, row)
    return 1
