"""Guilds (``rpcfw/module/guild``). Only what login needs so far."""

from __future__ import annotations

from typing import Any

from ..world import World

#: ``GuildMemberStatus::OK``
MEMBER_OK = 1


def guild_id_of(world: World, uid: int) -> int:
    row = world.database.select_one("t_guild_member", ["guild_id"], [("uid", "=", uid), ("status", "=", MEMBER_OK)])
    return int(row["guild_id"]) if row else 0


def login_info(world: World, uid: int) -> dict[str, Any]:
    """``GuildLogic::getLoginInfo``: ``{}`` or ``{guildId, guildName, emblemId}``."""
    guild_id = guild_id_of(world, uid)
    if not guild_id:
        return {}
    guild = world.database.select_one("t_guild", ["name", "current_emblem_id"], [("guild_id", "=", guild_id)])
    if guild is None:
        return {}
    return {"guildId": guild_id, "guildName": guild["name"], "emblemId": guild["current_emblem_id"]}
