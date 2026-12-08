"""Harbours (``rpcfw/module/port``): where the main ship is moored, and the harbours' resource points.

Every town but the first has harbours (``TOWN.town_enter_ports``, one per camp, 0 for none); moving into a town
moors the main ship in its harbour (``moveIntoPort``). A ship may move to another harbour of the same town
(neutral, or its camp's) once every 6 hours. Harbour pages list 15 ships each, in order of character id. A
harbour's bonuses (``PORT.port_attrs``, ``port_modulus``) apply to sailing.

Ported: berths (``getPort``, ``getMoveCD``, ``enterPort``, ``leavePort``, ``portBerthInfo``, ``selfBerthInfo``,
``moveInPort``, ``getPlunderInfo``, ``resetPlunderCdByGold``), and the resource points as seen (``resourceInfo``,
``selfResourceInfo``, ``enterPortResource``, ``leavePortResource``). Not ported yet: taking, plundering,
excavating and giving up resource points (they need timed events), and subordinates (``EnVassal::resetAll`` on
moving).
"""

from __future__ import annotations

import math
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import switch, task, user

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
    """``Port::moveIntoPort`` / ``PortBerth::setBerthInfo``. Not ported: subordinates are released and resource
    points given up (``EnVassal::resetAll``, ``giveupAllResource``); no resource point can be held yet."""
    db = world.database
    if db.select_one(BERTH_TABLE, ["uid"], [("uid", "=", uid)]) is None:
        db.insert(BERTH_TABLE, {"uid": uid, "port_id": port_id, "move_cd": move_cd or 0, "deleted": 0,
                                "plunder_time": 0, "last_plunder_time": 0, "plunder_cd": 0})
    else:
        values: dict[str, Any] = {"port_id": port_id}
        if move_cd is not None:
            values["move_cd"] = move_cd
        db.update(BERTH_TABLE, values, [("uid", "=", uid)])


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
    world, port = session.world, int(port_id)
    return {"data": berth_list(world, port, int(page_id)),
            "page_count": math.ceil(_count(world, port) / PORT_BERTH_NUM_PER_PAGE)}


@rpc("port.selfBerthInfo")
def self_berth_info(session: Session) -> Any:
    world, uid = session.world, _uid(session)
    port = port_of(world, uid)
    if not port:
        return []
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
