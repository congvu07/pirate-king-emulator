"""Guilds (``rpcfw/module/guild``): founding, applications, members and ranks, donations and the guild techs.

* Founding (``create``) costs 10,000 belly and needs a camp; the name is at most 6 characters, without blanks or
  filtered words. A character belongs to one guild; it may apply to up to 3 guilds of its camp at once.
* Roles: the president (1), vice presidents (2: 2 at guild level 1, 3 from 50, 4 from 100, 5 from 150) and members.
  The president alone sets vice presidents, buys places / emblems, hands over the presidency and dismisses (an
  empty guild; both need the guild password, ``rxhzw`` until changed). Presidents absent for 7 days can be
  impeached for 100 gold.
* Members are ranked by contribution; the rank names an official title (top 6, 20, 50, 100, 150, the rest).
  Places: 2 a guild level + 48, +10 for each bought (5 at most, 500 gold + 200 a purchase).
* Donations raise the guild's chosen tech (``default_tech``: guild level, the experience / exp / resource
  bonuses, each capped by the guild level) through ``EXP_TBL`` 10001-10004: belly (up to 250 × level a day, one
  contribution point each, 1 prestige for each 62.5) and gold once a day (``VIP.guild_donate``: reward points
  1 per 20 gold, contribution level × (25 + gold / 5), the table's prestige). Reward points buy gold emblems and
  banquet levels (``EXP_TBL`` 10005).
* The techs' bonuses (``getBuffer``: 2.5 % a level) raise campaign rewards (``copy._guild_buffer``) and world
  resources.

The guild club (``enterClub`` / ``leaveClub``) is a town of its own, laid out as town 20, whose guild NPC (9001)
wears the president's name and look.

Banquets: a president or vice president sets today's (``holdBanquet``); countdown lines in the guild's chat, then
5 minutes in which members in the club gain ``banquet_level × 25`` experience every 10 s (``refreshBanquet``); after
it every member gets execution and prestige by banquet level, more for those who took part.

Members' joins, leaves, kicks, promotions and impeachments are told in chat; donations count for activity and
festival points. The guild battle calls ``inspire`` and ``openFlag`` are in ``world_resource``.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import random
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import active

TABLE, MEMBER_TABLE, APPLY_TABLE, RECORD_TABLE = "t_guild", "t_guild_member", "t_guild_apply", "t_guild_record"
GUILD_FIELDS = ["guild_id", "name", "group_id", "creator_uid", "create_time", "president_uid", "gold_member_num",
                "default_tech", "guild_level", "guild_data", "exp_level", "exp_data", "experience_level",
                "experience_data", "resource_level", "resource_data", "banquet_level", "reward_point",
                "current_emblem_id", "last_banquet_time", "week_contribute_data", "last_contribute_time", "va_info",
                "vip_reward_time", "last_level_time"]
MEMBER_FIELDS = ["guild_id", "uid", "role_type", "contribute_data", "day_belly_num", "last_belly_time",
                 "last_gold_time", "last_banquet_time", "status", "va_info"]

#: ``GuildMemberStatus`` / ``GuildStatus``
MEMBER_OK = GUILD_OK = 1
MEMBER_DEL = GUILD_DEL = 0
#: ``GuildRoleType``
ROLE_NONE, ROLE_PRESIDENT, ROLE_VICE_PRESIDENT = 0, 1, 2
#: ``GuildApplyStatus``
APPLY_OK, APPLY_CANCEL, APPLY_REFUSED, APPLY_AGREED = 1, 2, 3, 4
#: ``GuildTech``
TECH_GUILD, TECH_EXPERIENCE, TECH_EXP, TECH_RESOURCE = 1, 2, 3, 4
TECH_COLUMNS = {TECH_GUILD: ("guild_level", "guild_data"), TECH_EXPERIENCE: ("experience_level", "experience_data"),
                TECH_EXP: ("exp_level", "exp_data"), TECH_RESOURCE: ("resource_level", "resource_data")}
TECH_LEVEL_TABLE = {TECH_EXPERIENCE: 10004, TECH_EXP: 10003, TECH_GUILD: 10001, TECH_RESOURCE: 10002}
BANQUET_LEVEL_TABLE = 10005
#: ``GuildContributeType``
CONTRIBUTE_BELLY, CONTRIBUTE_GOLD, CONTRIBUTE_SAIL = 1, 2, 3
#: ``EmblemType``
EMBLEM_NORMAL, EMBLEM_GOLD = 1, 2

# GuildConf
MAX_IMPEACHMENT_TIME = 604800
IMPEACH_GOLD_NUM = 100
MAX_RECORD_NUM = 5
MAX_CREATE_NUM_PER_USER = 10
MAX_GUILD_LEVEL = 100
CREATE_BELLY_COST = 10000
MAX_NAME_LENGTH = 6
MAX_APPLY_COUNT = 3
MAX_SLOGAN_LENGTH = MAX_POST_LENGTH = 80
DEFAULT_TECH_ID = DEFAULT_LEVEL = DEFAULT_EMBLEM_ID = 1
MAX_GOLD_MEMBER_NUM = 5
VP_NUM = {1: 2, 50: 3, 100: 4, 150: 5}
#: rank: ``GuildOfficialType`` (core captain ... informal pirate)
OFFICIAL_RANK = {6: 1, 20: 2, 50: 3, 100: 4, 150: 5, 999: 6}
DEFAULT_PASSWD = "rxhzw"
BUFFER_PER_LEVEL = 25

# GuildPrivType: who may (president 1, vice president 2)
PRIV_BOTH = (ROLE_PRESIDENT, ROLE_VICE_PRESIDENT)
PRIV_PRESIDENT = (ROLE_PRESIDENT,)

PUSH_JOIN, PUSH_ROLE, PUSH_KICK, PUSH_BANQUET = "guild.joinGuild", "guild.setJob", "re.guild.expel", \
    "guild.banquetReady"
MAIL_APPLY_SUCCESS, MAIL_APPLY_FAILED, MAIL_KICKOUT = 201, 202, 203
SWITCH_GUILD = 22
OPERATE_JOIN_OR_CREATE_GUILD = 15


# -- reading ---------------------------------------------------------------------------------------------------------
def guild_id_of(world: World, uid: int) -> int:
    row = world.database.select_one(MEMBER_TABLE, ["guild_id"], [("uid", "=", uid), ("status", "=", MEMBER_OK)])
    return int(row["guild_id"]) if row else 0


def login_info(world: World, uid: int) -> dict[str, Any]:
    """``GuildLogic::getLoginInfo``: ``{}`` or ``{guildId, guildName, emblemId}``."""
    guild_id = guild_id_of(world, uid)
    if not guild_id:
        return {}
    guild = world.database.select_one(TABLE, ["name", "current_emblem_id"], [("guild_id", "=", guild_id)])
    if guild is None:
        return {}
    return {"guildId": guild_id, "guildName": guild["name"], "emblemId": guild["current_emblem_id"]}


def _int_row(row: dict[str, Any]) -> dict[str, Any]:
    return {k: (v if k in ("name", "va_info") else int(v or 0)) for k, v in row.items()}


def get_guild(world: World, guild_id: int) -> dict[str, Any] | None:
    """``GuildDao::getGuild``"""
    row = world.database.select_one(TABLE, GUILD_FIELDS, [("guild_id", "=", guild_id)])
    if row is None:
        return None
    guild = _int_row(row)
    guild["va_info"] = dict(guild["va_info"] or {})
    guild["va_info"].setdefault("arrEmblem", [])
    return guild


def _guild(world: World, guild_id: int) -> dict[str, Any]:
    guild = get_guild(world, guild_id)
    if guild is None:
        raise RpcError("fake", f"no guild {guild_id}")
    return guild


def get_member(world: World, uid: int) -> dict[str, Any] | None:
    row = world.database.select_one(MEMBER_TABLE, MEMBER_FIELDS, [("uid", "=", uid)])
    if row is None:
        return None
    member = _int_row(row)
    member["va_info"] = dict(member["va_info"] or {})
    return member


def _update_guild(world: World, guild_id: int, values: dict[str, Any]) -> None:
    world.database.update(TABLE, values, [("guild_id", "=", guild_id)])


def _update_member(world: World, uid: int, values: dict[str, Any]) -> None:
    world.database.update(MEMBER_TABLE, values, [("uid", "=", uid)])


def _uid(session: Session) -> int:
    """``checkAccess``"""
    from . import switch

    assert session.uid is not None
    if not switch.is_open(session.world, session.uid, SWITCH_GUILD):
        raise RpcError("fake", "guilds are not open")
    return session.uid


def _own_guild(world: World, uid: int) -> int:
    """``checkGuildIdExists``"""
    guild_id = guild_id_of(world, uid)
    if not guild_id:
        raise RpcError("fake", "not in a guild")
    return guild_id


def _no_guild(world: World, uid: int) -> None:
    """``checkGuildIdNone``"""
    if guild_id_of(world, uid):
        raise RpcError("fake", "already in a guild")


def _check_priv(world: World, uid: int, guild_id: int, roles: tuple[int, ...]) -> int:
    member = get_member(world, uid)
    if member is None or member["role_type"] not in roles:
        raise RpcError("fake", "not allowed")
    if member["guild_id"] != guild_id:
        raise RpcError("close", "guild changed")
    return int(member["role_type"])


def _next_key(table: dict[int, Any], value: int) -> int:
    """``GuildUtil::getNextKey``: the first key at least ``value``."""
    for key in table:
        if key >= value:
            return key
    raise RpcError("inter", f"no key for {value}")


def _member_count(world: World, guild_id: int) -> int:
    return world.database.count(MEMBER_TABLE, [("guild_id", "=", guild_id), ("status", "=", MEMBER_OK)])


def max_member_num(guild: dict[str, Any]) -> int:
    return int(guild["guild_level"]) * 2 + 48 + int(guild["gold_member_num"]) * 10


def _official(rank: int) -> int:
    return OFFICIAL_RANK[_next_key(OFFICIAL_RANK, rank)]


def _rank_count(world: World, guild: dict[str, Any], extra: list[tuple[str, str, Any]]) -> int:
    where = [("status", "=", GUILD_OK), *extra]
    level, time_ = guild["guild_level"], guild["last_level_time"]
    return (world.database.count(TABLE, [*where, ("guild_level", ">", level)])
            + world.database.count(TABLE, [*where, ("guild_level", "=", level), ("last_level_time", "<", time_)])
            + world.database.count(TABLE, [*where, ("guild_level", "=", level), ("last_level_time", "=", time_),
                                           ("guild_id", "<", guild["guild_id"])]) + 1)


def _public(guild: dict[str, Any]) -> dict[str, Any]:
    """A guild row as answered (🧪 without the password hash rpcfw sent along)."""
    va = {k: v for k, v in guild["va_info"].items() if k != "passwd"}
    return {**guild, "va_info": va}


def guild_info_by_id(world: World, guild_id: int) -> dict[str, Any]:
    """``getGuildInfoById``"""
    from . import user

    guild = _guild(world, guild_id)
    result = _public(guild)
    result["worldRank"] = _rank_count(world, guild, [])
    result["groupRank"] = _rank_count(world, guild, [("group_id", "=", guild["group_id"])])
    result["currMemberNum"] = _member_count(world, guild_id)
    result["maxMemberNum"] = max_member_num(guild)
    result["presidentUname"] = user.get_fields(world, guild["president_uid"], ["uname"])["uname"]
    return result


def member_info(world: World, uid: int) -> dict[str, Any]:
    """``getMemberInfo``: the row with its rank and official title."""
    guild_id = guild_id_of(world, uid)
    if not guild_id:
        return {}
    member = get_member(world, uid)
    assert member is not None
    rank = world.database.count(MEMBER_TABLE, [("contribute_data", ">=", member["contribute_data"]),
                                               ("guild_id", "=", guild_id), ("status", "=", MEMBER_OK)])
    return {**member, "official": _official(rank), "rank": rank}


def _template_guild(world: World, guild_id: int) -> dict[str, Any]:
    guild = _guild(world, guild_id)
    return {"guild_id": guild_id, "guild_name": guild["name"]}


#: ``ChatTemplateID::MSG_GUILD_*`` (the banquet ones are with the banquets)
MSG_APPLY, MSG_APPLY_ACCEPT, MSG_APPLY_ACCEPT_ME, MSG_APPLY_REJECT_ME, MSG_EXIT = 601, 602, 603, 604, 605
MSG_PRESIDENT_TRANSFER, MSG_ME_FIRST_LOGIN, MSG_ME_KICK_OUT, MSG_KICK_OUT = 606, 612, 613, 614
MSG_ME_TO_VICE_PRESIDENT, MSG_TO_VICE_PRESIDENT, MSG_IMPEACH_PRESIDENT = 615, 616, 618


def _who(world: World, uid: int) -> dict[str, Any]:
    """``getTemplateUserInfo``"""
    from . import chat_template

    return chat_template.user_info(world, uid)


def _tell(world: World, uid: int, template_id: int, data: list[Any]) -> None:
    """``ChatLogic::sendSystemByPersonal`` of a ``ChatTemplate`` message."""
    from . import chat_template

    chat_template.personal(world, [uid], chat_template.message(template_id, data))


def _list(world: World, where: list[tuple[str, str, Any]], fields: list[str], offset: Any,
          limit: Any) -> dict[str, Any]:
    """``GuildDao::getGuildList`` ordered by level, then who got there first."""
    rows = world.database.select(TABLE, fields, where,
                                 order_by=[("guild_level", False), ("last_level_time", True), ("guild_id", True)],
                                 limit=int(limit), offset=int(offset))
    return {"count": world.database.count(TABLE, where), "offset": int(offset),
            "data": [_int_row(dict(r)) for r in rows]}


def _push(world: World, current: Session | None, uid: int, name: str, payload: Any) -> None:
    import asyncio

    target = world.session_of(uid)
    if target is None:
        return
    if target is current:
        target.values.setdefault("push.pending", []).append((name, payload))
    else:
        asyncio.ensure_future(target.push(name, payload))


def _set_user_guild(world: World, uid: int, guild_id: int) -> None:
    world.database.update("t_user", {"guild_id": guild_id}, [("uid", "=", uid)])


def _town_update(world: World, uid: int) -> None:
    """lcserver's ``updateTown``: the guild shown over the character in town."""
    info = login_info(world, uid) or {"guildName": "", "emblemId": 0, "guildId": 0}
    for presences in world.towns.values():
        if uid in presences:
            presences[uid].info.update(info)


def on_change(world: World, uid: int, joined: bool, current: Session | None = None) -> None:
    """``GuildLogic::update``: the character joined or left a guild."""
    _town_update(world, uid)
    banquet = 0
    if joined:
        guild = get_guild(world, guild_id_of(world, uid))
        if guild and guild["last_banquet_time"] >= time.time():
            banquet = guild["last_banquet_time"]
        from . import task

        task.notify_operate(world, uid, OPERATE_JOIN_OR_CREATE_GUILD)
    _push(world, current, uid, PUSH_BANQUET, banquet)


def _add_member(world: World, uid: int, guild_id: int, role: int) -> None:
    """``GuildDao::addMember`` (insert or update)."""
    values = {"guild_id": guild_id, "role_type": role, "status": MEMBER_OK, "va_info": {}}
    if world.database.select_one(MEMBER_TABLE, ["uid"], [("uid", "=", uid)]) is None:
        world.database.insert(MEMBER_TABLE, {"uid": uid, **values, "day_belly_num": 0, "contribute_data": 0,
                                             "last_belly_time": 0, "last_gold_time": 0, "last_banquet_time": 0})
    else:
        _update_member(world, uid, values)
    _set_user_guild(world, uid, guild_id)


def _cancel_all_applies(world: World, uid: int) -> None:
    world.database.update(APPLY_TABLE, {"status": APPLY_CANCEL}, [("uid", "=", uid), ("status", "=", APPLY_OK)])


def _text(world: World, value: Any, length: int) -> str:
    """``checkLength`` then the word filter."""
    text = str(value or "")
    if not text or len(text) > length:
        raise RpcError("fake", "bad text length")
    return world.word_filter.replace(text) if world.word_filter is not None else text


def _md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def _check_passwd(guild: dict[str, Any], passwd: Any) -> bool:
    if not isinstance(passwd, str):
        return False
    return _md5(passwd) == (guild["va_info"].get("passwd") or _md5(DEFAULT_PASSWD))


# -- founding and joining --------------------------------------------------------------------------------------------
@rpc("guild.create")
def create(session: Session, name: Any, slogan: Any, post: Any, passwd: Any = "") -> dict[str, Any]:
    from . import user

    world, uid = session.world, _uid(session)
    _no_guild(world, uid)
    group_id = int(user.get_fields(world, uid, ["group_id"])["group_id"])
    if not group_id:
        raise RpcError("fake", "no camp")
    name = str(name or "")
    if not name or len(name) > MAX_NAME_LENGTH:
        raise RpcError("fake", "bad name length")
    slogan_text = _text(world, slogan, MAX_SLOGAN_LENGTH)
    post_text = _text(world, post, MAX_POST_LENGTH)
    if world.word_filter is not None and world.word_filter.contains(name):
        return {"err": "harmony"}
    if " " in name or "　" in name:
        return {"err": "blank"}
    if world.database.count(TABLE, [("creator_uid", "=", uid), ("status", "=", GUILD_OK)]) >= MAX_CREATE_NUM_PER_USER:
        return {"err": "exceed"}
    if world.database.count(TABLE, [("name", "=", name), ("status", "=", GUILD_OK)]):
        return {"err": "used"}
    if world.database.select_one(TABLE, ["guild_id"], [("name", "=", name)]) is not None:
        return {"err": "used"}  # the name stays taken by a dismissed guild (a unique key in rpcfw)
    with world.database.transaction():
        if not user.add_resource(world, uid, "belly_num", -CREATE_BELLY_COST):
            return {"err": "lack_money"}
        guild_id = world.database.next_id("guild_id")
        now = int(time.time())
        world.database.insert(TABLE, {
            "guild_id": guild_id, "creator_uid": uid, "create_time": now, "president_uid": uid, "name": name,
            "gold_member_num": 0, "default_tech": DEFAULT_TECH_ID, "guild_level": DEFAULT_LEVEL, "guild_data": 0,
            "exp_level": DEFAULT_LEVEL, "exp_data": 0, "experience_level": DEFAULT_LEVEL, "experience_data": 0,
            "resource_level": DEFAULT_LEVEL, "resource_data": 0, "banquet_level": DEFAULT_LEVEL, "reward_point": 0,
            "current_emblem_id": DEFAULT_EMBLEM_ID, "group_id": group_id, "week_contribute_data": 0,
            "last_contribute_time": now, "vip_reward_time": 0, "last_banquet_time": 0, "last_level_time": 0,
            "status": GUILD_OK,
            "va_info": {"slogan": slogan_text, "post": post_text, "arrEmblem": [],
                        **({"passwd": _md5(passwd)} if isinstance(passwd, str) and passwd else {})}})
        _cancel_all_applies(world, uid)
        _add_member(world, uid, guild_id, ROLE_PRESIDENT)
    on_change(world, uid, True, session)
    return {"err": "ok", "guildId": guild_id, "cost": CREATE_BELLY_COST}


@rpc("guild.apply")
def apply(session: Session, guild_id: Any) -> str:
    from . import user

    world, uid, guild_id = session.world, _uid(session), int(guild_id)
    _no_guild(world, uid)
    if world.database.count(APPLY_TABLE, [("uid", "=", uid), ("status", "=", APPLY_OK)]) >= MAX_APPLY_COUNT:
        return "exceed"
    guild = _guild(world, guild_id)
    if int(user.get_fields(world, uid, ["group_id"])["group_id"]) != guild["group_id"]:
        return "diff_group"
    values = {"apply_time": int(time.time()), "status": APPLY_OK}
    where = [("uid", "=", uid), ("guild_id", "=", guild_id)]
    if world.database.select_one(APPLY_TABLE, ["uid"], where) is None:
        world.database.insert(APPLY_TABLE, {"uid": uid, "guild_id": guild_id, **values})
    else:
        world.database.update(APPLY_TABLE, values, where)
    _guild_chat(world, guild_id, MSG_APPLY, [_who(world, uid)])
    return "ok"


@rpc("guild.cancel")
def cancel(session: Session, guild_id: Any) -> str:
    world, uid = session.world, _uid(session)
    world.database.update(APPLY_TABLE, {"status": APPLY_CANCEL},
                          [("uid", "=", uid), ("guild_id", "=", int(guild_id)), ("status", "=", APPLY_OK)])
    return "ok"


def _applied_guild_ids(world: World, uid: int) -> list[int]:
    rows = world.database.select(APPLY_TABLE, ["guild_id"], [("uid", "=", uid), ("status", "=", APPLY_OK)],
                                 order_by=[("apply_time", False)], limit=100)
    return [int(r["guild_id"]) for r in rows]


@rpc("guild.getPersonalApplyList")
def get_personal_apply_list(session: Session) -> list[dict[str, Any]]:
    world, uid = session.world, _uid(session)
    ids = _applied_guild_ids(world, uid)
    if not ids:
        return []
    return list(_list(world, [("guild_id", "IN", ids), ("status", "=", GUILD_OK)],
                      ["guild_id", "name", "guild_level", "current_emblem_id"], 0, len(ids))["data"])


@rpc("guild.getGuildApplyList")
def get_guild_apply_list(session: Session, offset: Any, limit: Any) -> dict[str, Any]:
    from . import user

    world, uid = session.world, _uid(session)
    guild_id = _own_guild(world, uid)
    _check_priv(world, uid, guild_id, PRIV_BOTH)
    where = [("guild_id", "=", guild_id), ("status", "=", APPLY_OK)]
    rows = world.database.select(APPLY_TABLE, ["uid"], where, order_by=[("apply_time", False)], limit=int(limit),
                                 offset=int(offset))
    data = []
    for row in rows:
        other = int(row["uid"])
        fields = user.get_fields(world, other, ["uname", "vip", "last_login_time", "status"])
        member = world.database.select_one(MEMBER_TABLE, ["contribute_data"], [("uid", "=", other)])
        data.append({"uid": other, "uname": fields["uname"], "level": user.master_level(world, other),
                     "vip": int(fields["vip"]), "last_login_time": int(fields["last_login_time"]),
                     "status": int(fields["status"]),
                     "contribute_data": int(member["contribute_data"]) if member else 0})
    return {"count": world.database.count(APPLY_TABLE, where), "offset": int(offset), "data": data}


@rpc("guild.agree")
def agree(session: Session, apply_uid: Any) -> str:
    from . import achievements, mail

    world, uid, apply_uid = session.world, _uid(session), int(apply_uid)
    guild_id = _own_guild(world, uid)
    _check_priv(world, uid, guild_id, PRIV_BOTH)
    count = _member_count(world, guild_id)
    if count >= max_member_num(_guild(world, guild_id)):
        return "exceed"
    where = [("guild_id", "=", guild_id), ("uid", "=", apply_uid), ("status", "=", APPLY_OK)]
    if world.database.select_one(APPLY_TABLE, ["uid"], where) is None or guild_id_of(world, apply_uid):
        return "dispatched"
    world.database.update(APPLY_TABLE, {"status": APPLY_AGREED}, where)
    _cancel_all_applies(world, apply_uid)
    _add_member(world, apply_uid, guild_id, ROLE_NONE)
    achievements.guild_notify(world, guild_id, achievements.GUILD_MEMBER_NUM, count + 1)
    on_change(world, apply_uid, True, session)
    _guild_chat(world, guild_id, MSG_APPLY_ACCEPT, [_who(world, apply_uid)])
    _tell(world, apply_uid, MSG_APPLY_ACCEPT_ME, [_template_guild(world, guild_id)])
    mail.send_system(world, apply_uid, MAIL_APPLY_SUCCESS, [_template_guild(world, guild_id)])
    _push(world, session, apply_uid, PUSH_JOIN, [guild_id, _guild(world, guild_id)["name"]])
    return "ok"


@rpc("guild.refuse")
def refuse(session: Session, apply_uid: Any) -> str:
    from . import mail

    world, uid, apply_uid = session.world, _uid(session), int(apply_uid)
    guild_id = _own_guild(world, uid)
    _check_priv(world, uid, guild_id, PRIV_BOTH)
    where = [("guild_id", "=", guild_id), ("uid", "=", apply_uid), ("status", "=", APPLY_OK)]
    if world.database.select_one(APPLY_TABLE, ["uid"], where) is None:
        return "dispatched"
    world.database.update(APPLY_TABLE, {"status": APPLY_REFUSED}, where)
    _tell(world, apply_uid, MSG_APPLY_REJECT_ME, [_template_guild(world, guild_id)])
    mail.send_system(world, apply_uid, MAIL_APPLY_FAILED, [_template_guild(world, guild_id)])
    return "ok"


@rpc("guild.quit")
def quit_guild(session: Session) -> str:
    world, uid = session.world, _uid(session)
    _own_guild(world, uid)
    member = get_member(world, uid)
    if member is None or member["role_type"] == ROLE_PRESIDENT:
        return "failed"
    _update_member(world, uid, {"status": MEMBER_DEL, "guild_id": 0})
    _set_user_guild(world, uid, 0)
    _guild_chat(world, int(member["guild_id"]), MSG_EXIT, [_who(world, uid)])
    on_change(world, uid, False, session)
    return "ok"


@rpc("guild.kickMember")
def kick_member(session: Session, target_uid: Any) -> str:
    from . import mail, user

    world, uid, target = session.world, _uid(session), int(target_uid)
    if uid == target:
        raise RpcError("fake", "cannot kick oneself")
    guild_id = _own_guild(world, uid)
    role = _check_priv(world, uid, guild_id, PRIV_BOTH)
    member = get_member(world, target)
    if (member is None or member["status"] != MEMBER_OK or member["guild_id"] != guild_id
            or member["role_type"] == ROLE_PRESIDENT
            or (role == ROLE_VICE_PRESIDENT and member["role_type"] != ROLE_NONE)):
        return "fail"
    _update_member(world, target, {"status": MEMBER_DEL, "role_type": ROLE_NONE, "guild_id": 0})
    _set_user_guild(world, target, 0)
    on_change(world, target, False, session)
    fields = user.get_fields(world, uid, ["uname", "utid"])
    mail.send_system(world, target, MAIL_KICKOUT, [{"uid": uid, "uname": fields["uname"], "utid": int(fields["utid"])},
                                                   _template_guild(world, guild_id)])
    kicked = _who(world, target)
    _guild_chat(world, guild_id, MSG_KICK_OUT, [kicked])
    _tell(world, target, MSG_ME_KICK_OUT, [_who(world, uid), kicked])
    _push(world, session, target, PUSH_KICK, [])
    return "ok"


@rpc("guild.dismiss")
def dismiss(session: Session, passwd: Any = "") -> str:
    world, uid = session.world, _uid(session)
    guild_id = _own_guild(world, uid)
    _check_priv(world, uid, guild_id, PRIV_PRESIDENT)
    if not _check_passwd(_guild(world, guild_id), passwd):
        return "err_passwd"
    if _member_count(world, guild_id) != 1:
        return "member"
    _update_member(world, uid, {"status": MEMBER_DEL, "guild_id": 0})
    _update_guild(world, guild_id, {"status": GUILD_DEL})
    world.database.update(APPLY_TABLE, {"status": APPLY_CANCEL}, [("guild_id", "=", guild_id),
                                                                  ("status", "=", APPLY_OK)])
    _set_user_guild(world, uid, 0)
    on_change(world, uid, False, session)
    return "ok"


# -- lists and information -------------------------------------------------------------------------------------------
@rpc("guild.getWorldList")
def get_world_list(session: Session, offset: Any, limit: Any, exclude: Any = True) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    where: list[tuple[str, str, Any]] = [("status", "=", GUILD_OK)]
    if exclude:
        own = guild_id_of(world, uid)
        excluded = [own] if own else _applied_guild_ids(world, uid)
        if excluded:
            where.append(("guild_id", "NOT IN", excluded))
    return _list(world, where, ["guild_id", "name", "guild_level", "current_emblem_id", "group_id"], offset, limit)


@rpc("guild.getGroupList")
def get_group_list(session: Session, offset: Any, limit: Any, exclude: Any = True) -> dict[str, Any]:
    from . import user

    world, uid = session.world, _uid(session)
    group_id = int(user.get_fields(world, uid, ["group_id"])["group_id"])
    if not group_id:
        raise RpcError("inter", "no camp")
    where: list[tuple[str, str, Any]] = [("group_id", "=", group_id), ("status", "=", GUILD_OK)]
    applied = _applied_guild_ids(world, uid) if exclude else []
    if applied:
        where.append(("guild_id", "NOT IN", applied))
    return _list(world, where, ["guild_id", "name", "guild_level", "current_emblem_id"], offset, limit)


@rpc("guild.getGuildByName")
def get_guild_by_name(session: Session, name: Any, offset: Any, limit: Any) -> dict[str, Any]:
    world = session.world
    _uid(session)
    where = [("name", "LIKE", f"%{str(name or '').strip()}%"), ("status", "=", GUILD_OK)]
    return _list(world, where, ["guild_id", "name", "guild_level", "current_emblem_id"], offset, limit)


@rpc("guild.getTopGuild")
def get_top_guild(session: Session, limit: Any) -> list[dict[str, Any]]:
    """``EnGuild::getTopGuild``"""
    return list(_list(session.world, [("status", "=", GUILD_OK)],
                      ["guild_id", "name", "guild_level", "current_emblem_id", "group_id"], 0, limit)["data"])


@rpc("guild.getGuildInfo")
def get_guild_info(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    guild_id = guild_id_of(world, uid)
    return guild_info_by_id(world, guild_id) if guild_id else {}


@rpc("guild.getGuildInfoById")
def get_guild_info_by_id(session: Session, guild_id: Any) -> dict[str, Any]:
    return guild_info_by_id(session.world, int(guild_id))


@rpc("guild.getMemberInfo")
def get_member_info(session: Session) -> dict[str, Any]:
    return member_info(session.world, _uid(session))


@rpc("guild.getGuildAndMemberInfo")
def get_guild_and_member_info(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    member = member_info(world, uid)
    if member:
        member["user_banquet_time"] = member.pop("last_banquet_time")
    guild_id = guild_id_of(world, uid)
    guild = guild_info_by_id(world, guild_id) if guild_id else {}
    if guild:
        guild["va_guild_info"] = guild.pop("va_info")
    return {**guild, **member}  # PHP's ``+``: the member's keys win


def _members(world: World, guild_id: int, offset: int, limit: int) -> list[dict[str, Any]]:
    """``getMemberListByGuildId``: by contribution, with ranks and titles."""
    rows = world.database.select(MEMBER_TABLE, ["uid", "contribute_data", "role_type"],
                                 [("guild_id", "=", guild_id), ("status", "=", MEMBER_OK)],
                                 order_by=[("contribute_data", False)], limit=limit, offset=offset)
    return [{**_int_row(dict(r)), "rank": offset + i + 1, "official": _official(offset + i + 1)}
            for i, r in enumerate(rows)]


def _with_user(world: World, member: dict[str, Any]) -> dict[str, Any]:
    from . import user

    fields = user.get_fields(world, member["uid"], ["uname", "status", "last_login_time"])
    return {**member, "uname": fields["uname"], "status": int(fields["status"]),
            "level": user.master_level(world, member["uid"]), "last_login_time": int(fields["last_login_time"])}


@rpc("guild.getMemberList")
def get_member_list(session: Session, offset: Any, limit: Any) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    guild_id = _own_guild(world, uid)
    data = [_with_user(world, m) for m in _members(world, guild_id, int(offset), int(limit))]
    return {"count": _member_count(world, guild_id), "offset": int(offset), "data": data}


@rpc("guild.getMemberArenaList")
def get_member_arena_list(session: Session, offset: Any, limit: Any) -> dict[str, Any]:
    """The member list with arena positions and VIP levels; the first page starts with the character."""
    from . import user

    world, uid = session.world, _uid(session)
    result: dict[str, Any] = get_member_list(session, offset, limit)
    members: list[dict[str, Any]] = result["data"]
    if int(offset) == 0:
        mine = next((i for i, m in enumerate(members) if m["uid"] == uid), -1)
        if mine == -1:
            members.insert(0, _with_user(world, member_info(world, uid)))
            members.pop()
        else:
            members.insert(0, members.pop(mine))
    for member in members:
        row = world.database.select_one("t_arena", ["position"], [("uid", "=", member["uid"])])
        member["position"] = int(row["position"]) if row else 0
        member["vip"] = int(user.get_fields(world, member["uid"], ["vip"])["vip"])
    result["data"] = members
    return result


@rpc("guild.getRecordList")
def get_record_list(session: Session) -> list[dict[str, Any]]:
    from . import user

    world, uid = session.world, _uid(session)
    guild_id = _own_guild(world, uid)
    rows = world.database.select(RECORD_TABLE, ["uid", "contribute_type", "contribute_data", "contribute_tech",
                                                "contribute_time"], [("guild_id", "=", guild_id)],
                                 order_by=[("contribute_time", False), ("grid", False)], limit=MAX_RECORD_NUM)
    return [{**_int_row(dict(r)), "uname": user.get_fields(world, int(r["uid"]), ["uname"])["uname"]} for r in rows]


@rpc("guild.getBuffer")
def get_buffer(session: Session) -> dict[str, int]:
    world, uid = session.world, _uid(session)
    guild = get_guild(world, guild_id_of(world, uid))
    if guild is None:
        return {"battleExpAddition": 0, "battleExperienceAddition": 0, "resourceAddition": 0}
    return {"battleExpAddition": guild["exp_level"] * BUFFER_PER_LEVEL,
            "battleExperienceAddition": guild["experience_level"] * BUFFER_PER_LEVEL,
            "resourceAddition": guild["resource_level"] * BUFFER_PER_LEVEL}


# -- officers --------------------------------------------------------------------------------------------------------
@rpc("guild.setVicePresident")
def set_vice_president(session: Session, target_uid: Any) -> str:
    world, uid, target = session.world, _uid(session), int(target_uid)
    if uid == target:
        raise RpcError("fake", "cannot appoint oneself")
    guild_id = _own_guild(world, uid)
    _check_priv(world, uid, guild_id, PRIV_PRESIDENT)
    guild = _guild(world, guild_id)
    count = world.database.count(MEMBER_TABLE, [("guild_id", "=", guild_id), ("role_type", "=", ROLE_VICE_PRESIDENT),
                                                ("status", "=", MEMBER_OK)])
    if count >= VP_NUM[_next_key(VP_NUM, guild["guild_level"])]:
        return "full"
    member = get_member(world, target)
    if (member is None or member["status"] != MEMBER_OK or member["guild_id"] != guild_id
            or member["role_type"] != ROLE_NONE):
        return "no_member"
    _update_member(world, target, {"role_type": ROLE_VICE_PRESIDENT})
    _tell(world, target, MSG_ME_TO_VICE_PRESIDENT, [_template_guild(world, guild_id)])
    _guild_chat(world, guild_id, MSG_TO_VICE_PRESIDENT, [_who(world, target), _template_guild(world, guild_id)])
    _push(world, session, target, PUSH_ROLE, [ROLE_VICE_PRESIDENT])
    return "ok"


@rpc("guild.unsetVicePresident")
def unset_vice_president(session: Session, target_uid: Any) -> str:
    world, uid, target = session.world, _uid(session), int(target_uid)
    guild_id = _own_guild(world, uid)
    _check_priv(world, uid, guild_id, PRIV_PRESIDENT)
    member = get_member(world, target)
    if (member is None or member["status"] != MEMBER_OK or member["guild_id"] != guild_id
            or member["role_type"] != ROLE_VICE_PRESIDENT):
        raise RpcError("fake", "not a vice president")
    _update_member(world, target, {"role_type": ROLE_NONE})
    _push(world, session, target, PUSH_ROLE, [ROLE_NONE])
    return "ok"


def _hand_over(world: World, guild_id: int, old: int, new: int) -> None:
    guild = _guild(world, guild_id)
    va = {k: v for k, v in guild["va_info"].items() if k != "passwd"}  # the password resets
    _update_guild(world, guild_id, {"president_uid": new, "va_info": va})
    _update_member(world, new, {"role_type": ROLE_PRESIDENT})
    _update_member(world, old, {"role_type": ROLE_NONE})


@rpc("guild.transPresident")
def trans_president(session: Session, target_uid: Any, passwd: Any = "") -> str:
    world, uid, target = session.world, _uid(session), int(target_uid)
    if uid == target:
        raise RpcError("fake", "already president")
    guild_id = _own_guild(world, uid)
    _check_priv(world, uid, guild_id, PRIV_PRESIDENT)
    if not _check_passwd(_guild(world, guild_id), passwd):
        return "err_passwd"
    member = get_member(world, target)
    if member is None or member["guild_id"] != guild_id or member["status"] != MEMBER_OK:
        return "no_member"
    _hand_over(world, guild_id, uid, target)
    _guild_chat(world, guild_id, MSG_PRESIDENT_TRANSFER, [_who(world, uid), _who(world, target)])
    _push(world, session, target, PUSH_ROLE, [ROLE_PRESIDENT])
    return "ok"


@rpc("guild.impeach")
def impeach(session: Session) -> str:
    from . import user

    world, uid = session.world, _uid(session)
    guild_id = _own_guild(world, uid)
    president = _guild(world, guild_id)["president_uid"]
    if president == uid:
        return "self"
    if time.time() - int(user.get_fields(world, president, ["last_login_time"])["last_login_time"]) \
            < MAX_IMPEACHMENT_TIME:
        return "time"
    if not user.add_resource(world, uid, "gold_num", -IMPEACH_GOLD_NUM):
        return "gold"
    _hand_over(world, guild_id, president, uid)
    _guild_chat(world, guild_id, MSG_IMPEACH_PRESIDENT, [_who(world, uid), _who(world, president),
                                                         _template_guild(world, guild_id)])
    return "ok"


@rpc("guild.updateSlogan")
def update_slogan(session: Session, slogan: Any) -> dict[str, Any]:
    return _update_text(session, "slogan", slogan, MAX_SLOGAN_LENGTH)


@rpc("guild.updatePost")
def update_post(session: Session, post: Any) -> dict[str, Any]:
    return _update_text(session, "post", post, MAX_POST_LENGTH)


def _update_text(session: Session, key: str, value: Any, length: int) -> dict[str, Any]:
    world = session.world
    text = _text(world, value, length)
    uid = _uid(session)
    guild_id = _own_guild(world, uid)
    _check_priv(world, uid, guild_id, PRIV_BOTH)
    va = _guild(world, guild_id)["va_info"]
    va[key] = text
    _update_guild(world, guild_id, {"va_info": va})
    return {"err": "ok", key: text}


@rpc("guild.modifyPasswd")
def modify_passwd(session: Session, old: Any, new: Any) -> bool:
    world, uid = session.world, _uid(session)
    guild_id = _own_guild(world, uid)
    _check_priv(world, uid, guild_id, PRIV_PRESIDENT)
    guild = _guild(world, guild_id)
    if not _check_passwd(guild, old):
        return False
    if not isinstance(new, str):
        raise RpcError("fake", "bad password")
    guild["va_info"]["passwd"] = _md5(new)
    _update_guild(world, guild_id, {"va_info": guild["va_info"]})
    return True


@rpc("guild.setDefaultTech")
def set_default_tech(session: Session, tech: Any) -> None:
    world, uid, tech = session.world, _uid(session), int(tech)
    if tech not in TECH_COLUMNS:
        raise RpcError("fake", f"bad tech {tech}")
    guild_id = _own_guild(world, uid)
    _check_priv(world, uid, guild_id, PRIV_BOTH)
    _update_guild(world, guild_id, {"default_tech": tech})


# -- donations -------------------------------------------------------------------------------------------------------
def _next_tech_level(world: World, tech: int, level: int, data: int, max_level: int) -> tuple[int, int]:
    """``getNextTechLevel``: the points spent and the level reached with ``data`` points."""
    table = world.table("EXP_TBL")[TECH_LEVEL_TABLE[tech]]
    cost = 0
    while level < max_level:
        step = cost + int(table[level + 1])
        if data < step:
            break
        cost = step
        level += 1
    return cost, level


def _record(world: World, uid: int, guild_id: int, kind: int, amount: int, tech: int) -> None:
    world.database.insert(RECORD_TABLE, {"grid": world.database.next_id("grid"), "uid": uid, "guild_id": guild_id,
                                         "contribute_type": kind, "contribute_data": amount, "contribute_tech": tech,
                                         "contribute_time": int(time.time())})


def _add_contribution(world: World, uid: int, points: int, extra: dict[str, Any] | None = None) -> None:
    member = get_member(world, uid)
    assert member is not None
    _update_member(world, uid, {"contribute_data": member["contribute_data"] + points, **(extra or {})})


def add_belly(world: World, uid: int, guild_id: int, num: int, levy: bool, day_belly_num: int = 0) -> str:
    """``GuildLogic::addBelly``: belly into the guild's chosen tech (``levy``: from sailing, ``exploreAddBelly``)."""
    from . import achievements

    if num < 0:
        raise RpcError("fake", "negative belly")
    guild = _guild(world, guild_id)
    tech = guild["default_tech"]
    max_level = MAX_GUILD_LEVEL if tech == TECH_GUILD else guild["guild_level"]
    level_key, data_key = TECH_COLUMNS[tech]
    level, data = guild[level_key], guild[data_key] + num  # bellyToContributePoint: 1 a belly
    if level >= max_level:
        if levy:
            _add_contribution(world, uid, num)
            _record(world, uid, guild_id, CONTRIBUTE_BELLY, num, tech)
        return "overflow"
    cost, next_level = _next_tech_level(world, tech, level, data, max_level)
    values: dict[str, Any] = {data_key: data - cost}
    if next_level != level:
        values[level_key] = next_level
        if tech == TECH_GUILD:
            values["last_level_time"] = int(time.time())
    _update_guild(world, guild_id, values)
    if next_level != level and tech == TECH_GUILD:
        achievements.guild_notify(world, guild_id, achievements.GUILD_ST_LEVEL, next_level)
    if levy:
        _add_contribution(world, uid, num)
    else:
        _add_contribution(world, uid, num, {"day_belly_num": day_belly_num + num, "last_belly_time": int(time.time())})
    _record(world, uid, guild_id, CONTRIBUTE_SAIL if levy else CONTRIBUTE_BELLY, num, tech)
    return "ok"


def explore_add_belly(world: World, uid: int, num: int) -> str:
    """``exploreAddBelly``: a share of sailing / exploring belly for the guild."""
    guild_id = guild_id_of(world, uid)
    return add_belly(world, uid, guild_id, num, True) if guild_id else "no_guild"


@rpc("guild.contributeBelly")
def contribute_belly(session: Session, num: Any) -> Any:
    from . import user

    world, uid, num = session.world, _uid(session), int(num)
    if num <= 0:
        raise RpcError("fake", "nothing given")
    guild_id = _own_guild(world, uid)
    guild = _guild(world, guild_id)
    tech = guild["default_tech"]
    if tech != TECH_GUILD:
        full = guild[TECH_COLUMNS[tech][0]] >= guild["guild_level"]
    else:
        full = guild["guild_level"] >= MAX_GUILD_LEVEL
    member = get_member(world, uid)
    assert member is not None
    day_belly = member["day_belly_num"] if is_same_day(member["last_belly_time"]) else 0
    if day_belly + num > user.master_level(world, uid) * 250:
        return "exceed"
    try:
        with world.database.transaction():  # a refused donation keeps nothing (rpcfw's rollback)
            if not user.add_resource(world, uid, "belly_num", -num):
                raise _Refused("lack_belly")
            if not full:
                ret = add_belly(world, uid, guild_id, num, False, day_belly)
                if ret != "ok":
                    raise _Refused(ret)
            else:
                _update_member(world, uid, {"day_belly_num": day_belly + num, "last_belly_time": int(time.time())})
            prestige = int(num / 62.5)
            user.add_resource(world, uid, "prestige_num", prestige)
            active.add_times(world, uid, active.DONATE)
    except _Refused as refused:
        return {"err": str(refused)}
    return {"err": "ok", "prestige": prestige}


class _Refused(Exception):
    pass


def add_reward_point(world: World, guild_id: int, points: int, vip: bool = False) -> None:
    """``addRewardPoint``: reward points and the week's contribution (VIP points once a day)."""
    from .jewelry import _same_week

    guild = _guild(world, guild_id)
    if vip and is_same_day(guild["vip_reward_time"]):
        return
    now = int(time.time())
    values: dict[str, Any] = {"reward_point": guild["reward_point"] + points, "last_contribute_time": now,
                              "week_contribute_data": (guild["week_contribute_data"] + points
                                                       if _same_week(guild["last_contribute_time"]) else points)}
    if vip:
        values["vip_reward_time"] = now
    _update_guild(world, guild_id, values)


@rpc("guild.contributeGold")
def contribute_gold(session: Session, num: Any) -> dict[str, Any]:
    from . import user

    world, uid, num = session.world, _uid(session), int(num)
    guild_id = _own_guild(world, uid)
    member = get_member(world, uid)
    assert member is not None
    if is_same_day(member["last_gold_time"]):
        return {"err": "exceed"}
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    donate = dict(world.table("VIP")[vip]["guild_donate"] or {})
    if num not in donate:
        raise RpcError("fake", f"cannot give {num} gold")
    if not user.add_resource(world, uid, "gold_num", -num):
        return {"err": "lack_gold"}
    points = num // 20
    if points:
        add_reward_point(world, guild_id, points)
        _record(world, uid, guild_id, CONTRIBUTE_GOLD, num, 0)
    level = user.master_level(world, uid)
    _add_contribution(world, uid, level * (25 + num // 5), {"last_gold_time": int(time.time())})
    prestige = int(donate[num]["prestige"])
    user.add_resource(world, uid, "prestige_num", prestige)
    active.add_times(world, uid, active.DONATE)
    from . import festival

    festival.add_ex_point(world, uid, festival.EX_DONATE)
    return {"err": "ok", "prestige": prestige}


# -- what reward points and gold buy ---------------------------------------------------------------------------------
@rpc("guild.upgradeBanquet")
def upgrade_banquet(session: Session) -> str:
    world, uid = session.world, _uid(session)
    guild_id = _own_guild(world, uid)
    _check_priv(world, uid, guild_id, PRIV_BOTH)
    guild = _guild(world, guild_id)
    if guild["banquet_level"] >= guild["guild_level"]:
        return "banquet_full"
    cost = int(world.table("EXP_TBL")[BANQUET_LEVEL_TABLE][guild["banquet_level"] + 1])
    if cost > guild["reward_point"]:
        return "lack_reward_point"
    _update_guild(world, guild_id, {"reward_point": guild["reward_point"] - cost,
                                    "banquet_level": guild["banquet_level"] + 1})
    return "ok"


@rpc("guild.buyMemberNum")
def buy_member_num(session: Session, gold: Any) -> str:
    from . import user

    world, uid = session.world, _uid(session)
    guild_id = _own_guild(world, uid)
    _check_priv(world, uid, guild_id, PRIV_PRESIDENT)
    bought = _guild(world, guild_id)["gold_member_num"]
    if bought >= MAX_GOLD_MEMBER_NUM or int(gold) != bought * 200 + 500:
        raise RpcError("fake", "bad purchase")
    if not user.add_resource(world, uid, "gold_num", -int(gold)):
        return "no_gold"
    _update_guild(world, guild_id, {"gold_member_num": bought + 1})
    return "ok"


def _emblem(world: World, emblem_id: int) -> dict[str, Any]:
    emblem = world.table("EMBLEM").get(emblem_id)
    if emblem is None:
        raise RpcError("fake", f"no emblem {emblem_id}")
    return dict(emblem)


@rpc("guild.buyEmblem")
def buy_emblem(session: Session, emblem_id: Any) -> str:
    world, uid, emblem_id = session.world, _uid(session), int(emblem_id)
    guild_id = _own_guild(world, uid)
    _check_priv(world, uid, guild_id, PRIV_PRESIDENT)
    emblem = _emblem(world, emblem_id)
    if int(emblem["type"]) != EMBLEM_GOLD:
        raise RpcError("fake", "not a bought emblem")
    guild = _guild(world, guild_id)
    if emblem_id in guild["va_info"]["arrEmblem"]:
        return "bought"
    if int(emblem["cost"]) > guild["reward_point"]:
        return "lack_reward_point"
    guild["va_info"]["arrEmblem"].append(emblem_id)
    _update_guild(world, guild_id, {"va_info": guild["va_info"],
                                    "reward_point": guild["reward_point"] - int(emblem["cost"])})
    return "ok"


@rpc("guild.setEmblem")
def set_emblem(session: Session, emblem_id: Any) -> str:
    world, uid, emblem_id = session.world, _uid(session), int(emblem_id)
    guild_id = _own_guild(world, uid)
    _check_priv(world, uid, guild_id, PRIV_PRESIDENT)
    emblem = _emblem(world, emblem_id)
    guild = _guild(world, guild_id)
    if int(emblem["type"]) == EMBLEM_NORMAL:
        if guild["guild_level"] < int(emblem["level"]):
            raise RpcError("fake", "guild level too low")
    elif emblem_id not in guild["va_info"]["arrEmblem"]:
        raise RpcError("fake", "emblem not bought")
    _update_guild(world, guild_id, {"current_emblem_id": emblem_id})
    for member in world.database.select(MEMBER_TABLE, ["uid"], [("guild_id", "=", guild_id),
                                                                 ("status", "=", MEMBER_OK)]):
        _town_update(world, int(member["uid"]))
    return "ok"


# -- the guild club --------------------------------------------------------------------------------------------------
@rpc("guild.enterClub")
def enter_club(session: Session, x: Any, y: Any) -> dict[str, Any]:
    """The guild's club: a town of its own (id: the guild id), entered from no town; with the banquet's gains so far
    while one is running."""
    from . import city

    world, uid = session.world, _uid(session)
    if city.current_town(session):
        raise RpcError("fake", "still in a town")
    guild_id = _own_guild(world, uid)
    guild = _guild(world, guild_id)
    city._join(session, guild_id, int(x), int(y))
    member = get_member(world, uid)
    assert member is not None
    start, now = guild["last_banquet_time"], time.time()
    gains = dict(member["va_info"].get("banquet_info") or {})
    if gains and start <= now <= start + BANQUET_TIME + 30:
        return {**gains, "last_banquet_time": start, "user_banquet_time": member["last_banquet_time"]}
    return {"last_banquet_time": start, "experience": 0, "user_banquet_time": member["last_banquet_time"]}


# -- banquets ---------------------------------------------------------------------------------------------------------
#: ``GuildConf``
MIN_BANQUET_LEVEL, BANQUET_TIME, BANQUET_REFRESH_TIME, MIN_BANQUET_TIME = 1, 300, 10, 600
MAX_FINAL_REWARD_OFFSET = 300
ARR_NOTIFY_TIME = (180, 120, 60, -60, -120, -180, -240)
PUSH_BANQUET_START = "guild.startBanquet"
#: ``ChatTemplateID::MSG_GUILD_BANQUET_*``
MSG_BEING_START, MSG_START, MSG_BEING_END, MSG_TIME = 608, 609, 610, 617
#: ``MailTemplateID::GUILD_BANQUET_SUCCESS`` / ``NOT_GUILD_BANQUET``
MAIL_BANQUET_JOINED, MAIL_BANQUET_ABSENT = 204, 205
_banquet_timers: dict[tuple[int, int], list[asyncio.TimerHandle]] = {}


def _guild_chat(world: World, guild_id: int, template_id: int, data: list[Any]) -> None:
    """``ChatLogic::sendSystemByGuild`` of a ``ChatTemplate`` message."""
    from . import chat

    chat.send_filtered(world, chat.SYS_UID, chat.SYSTEM, "guild", guild_id,
                       {"template_id": template_id, "template_data": data})


def _members_of(world: World, guild_id: int) -> list[int]:
    rows = world.database.select(MEMBER_TABLE, ["uid"], [("guild_id", "=", guild_id), ("status", "=", MEMBER_OK)])
    return [int(r["uid"]) for r in rows]


@rpc("guild.holdBanquet")
def hold_banquet(session: Session, start: Any) -> str:
    """``GuildLogic::holdBanquet``: a president or vice president sets today's banquet, at least 10 minutes on."""
    world, uid, start = session.world, _uid(session), int(start)
    guild_id = _own_guild(world, uid)
    _check_priv(world, uid, guild_id, PRIV_BOTH)
    guild = _guild(world, guild_id)
    if guild["guild_level"] < MIN_BANQUET_LEVEL:
        return "level_low"
    if is_same_day(guild["last_banquet_time"]):
        return "hold"
    if not is_same_day(start) or start - time.time() < MIN_BANQUET_TIME:
        raise RpcError("fake", f"bad banquet time {start}")
    _update_guild(world, guild_id, {"last_banquet_time": start})
    _schedule_banquet(world, guild_id, start)
    from datetime import datetime

    _guild_chat(world, guild_id, MSG_TIME, [datetime.fromtimestamp(start).strftime("%H:%M")])
    for member in _members_of(world, guild_id):
        _push(world, session, member, PUSH_BANQUET, start)
    return "ok"


def _schedule_banquet(world: World, guild_id: int, start: int) -> None:
    """rpcfw's timer tasks: the countdown lines, the start, and the rewards 31-300 s after the end."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    now = time.time()
    handles = [loop.call_later(max(0.0, start - offset - now), _notify_banquet, world, guild_id, offset)
               for offset in ARR_NOTIFY_TIME if start - offset >= now]
    handles.append(loop.call_later(max(0.0, start - now), _start_banquet, world, guild_id, start))
    reward_at = start + BANQUET_TIME + random.randint(31, MAX_FINAL_REWARD_OFFSET)
    handles.append(loop.call_later(max(0.0, reward_at - now), _timer_reward, world, guild_id, start))
    _banquet_timers[(id(world), guild_id)] = handles


def _notify_banquet(world: World, guild_id: int, offset: int) -> None:
    """``notifyBanquet``"""
    if offset > 0:
        _guild_chat(world, guild_id, MSG_BEING_START, [offset // 60])
    else:
        _guild_chat(world, guild_id, MSG_BEING_END, [(BANQUET_TIME + offset) // 60])


def _start_banquet(world: World, guild_id: int, start: int) -> None:
    """``startBanquet``: to everyone in the club, and the guild's chat line."""
    for presence in list(world.towns.get(guild_id, {}).values()):
        asyncio.ensure_future(presence.session.push(PUSH_BANQUET_START, [start]))
    _guild_chat(world, guild_id, MSG_START, [])


def _timer_reward(world: World, guild_id: int, start: int) -> None:
    _banquet_timers.pop((id(world), guild_id), None)
    try:
        final_reward(world, guild_id, start)
    except Exception:  # noqa: BLE001 - a timer must not take the loop down; the reward is paid on the next login
        logging.getLogger(__name__).exception("banquet reward of guild %s failed", guild_id)


def final_reward(world: World, guild_id: int, start: int) -> None:
    """``doFinalReward``: execution and prestige by banquet level, more for those who took part (mails 204 / 205;
    rpcfw put 0 for the experience in mail 204)."""
    from . import mail, user

    guild = get_guild(world, guild_id)
    if guild is None:
        return
    level = guild["banquet_level"]
    absent = (int(level / 10 + 1), int(level * 12.5 + 125))
    took = (int(level / 5) + 2, int(level * 25 + 250))
    with world.database.transaction():
        rows = world.database.select(MEMBER_TABLE, ["uid", "last_banquet_time", "va_info"],
                                     [("guild_id", "=", guild_id), ("status", "=", MEMBER_OK),
                                      ("last_banquet_time", "<", start)])
        for row in rows:
            uid = int(row["uid"])
            if is_same_day(int(row["last_banquet_time"]), now=start):
                continue
            va = dict(row["va_info"] or {})
            joined = bool(va.get("take_part"))
            va["take_part"] = False
            va["banquet_info"] = {}
            _update_member(world, uid, {"last_banquet_time": start, "va_info": va})
            execution, prestige = took if joined else absent
            user.add_execution(world, uid, execution)
            user.add_resource(world, uid, "prestige_num", prestige)
            if joined:
                mail.send_system(world, uid, MAIL_BANQUET_JOINED, [execution, prestige, 0])
            else:
                mail.send_system(world, uid, MAIL_BANQUET_ABSENT, [execution, prestige])


def banquet_due(world: World, uid: int) -> None:
    """🧪 A banquet whose reward timer was lost (server restart) pays its guild on the next login of a member."""
    guild_id = guild_id_of(world, uid)
    guild = get_guild(world, guild_id) if guild_id else None
    if guild is None or not guild["last_banquet_time"]:
        return
    start = guild["last_banquet_time"]
    if start + BANQUET_TIME + MAX_FINAL_REWARD_OFFSET < time.time() and (id(world), guild_id) not in _banquet_timers:
        final_reward(world, guild_id, start)


@rpc("guild.refreshBanquet")
def refresh_banquet(session: Session) -> dict[str, Any]:
    """``GuildLogic::refreshBanquet``: in the club during the banquet, every 10 s: ``banquet_level × 25``
    experience; the first one marks the member as taking part."""
    from . import city, user

    world, uid = session.world, _uid(session)
    guild_id = _own_guild(world, uid)
    if city.current_town(session) != guild_id:
        raise RpcError("fake", "not in the club")
    now = int(time.time())
    first = int(session.values.get("guild.refreshStartTime") or 0)
    count = int(session.values.get("guild.refreshCount") or 0)
    if now - first + 3 < count * BANQUET_REFRESH_TIME:
        raise RpcError("fake", "banquet refreshed too quickly")
    member = get_member(world, uid)
    assert member is not None
    if is_same_day(member["last_banquet_time"]):
        return {"err": "retake"}
    guild = _guild(world, guild_id)
    if not guild["last_banquet_time"] <= now <= guild["last_banquet_time"] + BANQUET_TIME:
        raise RpcError("fake", "no banquet running")
    if not first:
        session.values["guild.refreshStartTime"] = now
    session.values["guild.refreshCount"] = count + 1
    experience = guild["banquet_level"] * 25
    user.add_resource(world, uid, "experience_num", experience)
    va = member["va_info"]
    gains = dict(va.get("banquet_info") or {})
    gains["experience"] = int(gains.get("experience") or 0) + experience
    va["banquet_info"] = gains
    va["take_part"] = True
    _update_member(world, uid, {"va_info": va})
    return {**gains, "err": "ok"}


@rpc("guild.leaveClub")
def leave_club(session: Session) -> None:
    from . import city

    _uid(session)
    if city.is_guild_club(city.current_town(session)):
        city.leave(session)


@rpc("guild.holdBanquetGuildBoss")
def hold_banquet_guild_boss(session: Session) -> list[Any]:
    return []


def on_login(world: World, uid: int, session: Session, last_login: int = 0) -> None:
    """``initGuild``: a banquet's gains kept only while it runs, the guild post on the day's first login, the
    banquet notice (its start, or 0)."""
    member = get_member(world, uid)
    guild_id = guild_id_of(world, uid)
    if member is None or not guild_id:
        return
    session.values["global.guildId"] = guild_id
    guild = _guild(world, guild_id)
    start, now = int(guild["last_banquet_time"]), time.time()
    if member["va_info"].get("banquet_info") and not start <= now <= start + BANQUET_TIME + 30:
        _update_member(world, uid, {"va_info": {**member["va_info"], "banquet_info": {}}})
    if not is_same_day(last_login):
        _tell(world, uid, MSG_ME_FIRST_LOGIN, [str((guild["va_info"] or {}).get("post") or "")])
    _push(world, session, uid, PUSH_BANQUET, start if start + BANQUET_TIME >= now else 0)
