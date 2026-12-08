"""The world map (``rpcfw/module/map``): ``map.mapInfo``, what the map shows when it opens."""

from __future__ import annotations

from typing import Any

from ..rpc import RpcError, Session, rpc
from . import city, switch

#: ``SwitchDef::WORLD_MAP``
SWITCH_WORLD_MAP = 5


def berth(session: Session) -> dict[str, Any]:
    """``PortBerth::getBerthInfo``: the harbour the main ship is moored in (0 and no cooldown when none)."""
    from . import port

    assert session.uid is not None
    return port.berth(session.world, session.uid)


def world_resource_infos(session: Session) -> dict[int, dict[str, Any]]:
    """``WorldResource::worldResourceInfos``: the world resources held by a guild, with the guild's name, emblem
    and level."""
    db = session.world.database
    infos = {}
    for row in db.select("t_world_resource", ["resource_id", "guild_id"], [("guild_id", ">", 0)]):
        guild = db.select_one("t_guild", ["name", "guild_level", "current_emblem_id"],
                              [("guild_id", "=", row["guild_id"])]) or {}
        infos[int(row["resource_id"])] = {
            "guild_id": int(row["guild_id"]), "guild_name": guild.get("name"),
            "guild_emblem": int(guild.get("current_emblem_id") or 0), "guild_level": int(guild.get("guild_level") or 0)}
    return infos


@rpc("map.mapInfo")
def map_info(session: Session) -> dict[str, Any]:
    """``Map::mapInfo``: the main ship's harbour and moving cooldown, the towns the character may enter, the world
    resources' owners. ``port_infos`` was always empty."""
    assert session.uid is not None
    if not switch.is_open(session.world, session.uid, SWITCH_WORLD_MAP):
        raise RpcError("fake", "the world map is not open")
    moored = berth(session)
    return {"port_id": int(moored["port_id"]), "move_cd": int(moored["move_cd"]),
            "enter_town_list": city.enter_town_list(session.world, session.uid),
            "world_resource_infos": world_resource_infos(session), "port_infos": []}
