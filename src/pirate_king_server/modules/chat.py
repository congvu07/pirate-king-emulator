"""Chat (``rpcfw/module/chat``) and item links (``rpcfw/module/itemInfo``).

Every message reaches its readers as a ``re.chat.getMsg`` push, the sender included: the client shows its own
channel messages only when the server echoes them back. Private messages are the exception: the sender's client
shows the answer of ``sendPersonal``.

rpcfw handed channel messages to lcserver with a filter (``sendFilterMessage``: guild, group, town, harbor, copy,
resource) and lcserver sent them to the connections matching it. Here the filter is checked against each
logged-in connection: its town, harbour, campaign or resource point (session values) or its character's camp or
guild (database).

Kept from rpcfw: world and private chat need level 15 (refused silently, ``null``), muted characters
(``ban_chat_time`` in the future) send nothing, the message goes through the sensitive-word filter unless the
client asks to skip it (``ignoreFilter``, used for item links), and the 60-character limit is never applied
(``validateMessage``'s condition cannot be true).
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import bag, guild, item, user

PUSH_MSG = "re.chat.getMsg"
SYS_UID = 0

# ChatChannel
WORLD, SYSTEM, GUILD, GROUP, PERSONAL, HORN = 1, 2, 3, 4, 5, 6
BROADCAST, TOWN, PORT, RESOURCE, COPY = 100, 101, 102, 103, 104

# ChatConfig
WORLD_MIN_LEVEL = 15
PERSONAL_MIN_LEVEL = 15

# ChatDef error codes (sendPersonal)
ERROR_CODE = "error_code"
OK = 10000
USER_OFFLINE = 10001
INVALID_REQUEST = 10100

HORN_BY_GOLD, HORN_BY_ITEM = 1, 2

# Session values the filters read (set by city, port and copy).
SESSION_TOWN = "global.townId"
SESSION_PORT = "global.haborId"
SESSION_RESOURCE = "global.resourceId"
SESSION_COPY = "global.copyId"


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def filter_message(world: World, message: Any) -> Any:
    """``ChatLogic::filterMessage``: sensitive words become ``*``; non-strings pass unchanged."""
    if isinstance(message, str) and world.word_filter is not None:
        return world.word_filter.replace(message)
    return message


def _is_banned(world: World, uid: int) -> bool:
    """``isBanChat``"""
    return int(user.get_fields(world, uid, ["ban_chat_time"])["ban_chat_time"]) > int(time.time())


def _payload(world: World, sender: int, channel: int, message: Any, ignore_filter: bool) -> dict[str, Any]:
    """``prepareCallBackArgs``"""
    uname, utid, utype = "", 0, 0
    if sender != SYS_UID:
        row = user.get_fields(world, sender, ["uname", "utid"])
        uname, utid = row["uname"], int(row["utid"])
        session = world.session_of(sender)  # getUserType: the platform account type, kept in the session
        utype = int(session.values.get("global.userType") or 0) if session is not None else 0
        if not ignore_filter:
            message = filter_message(world, message)
    return {"message_text": message, "sender_uid": sender, "sender_uname": uname, "sender_utid": utid,
            "sender_utype": utype, "send_time": int(time.time()), "channel": channel}


def _deliver(current: Session | None, targets: list[Session], payload: dict[str, Any]) -> None:
    """Queue the push for the requester (sent after its answer), send it at once to the others."""
    for target in targets:
        if target is current:
            target.values.setdefault("push.pending", []).append((PUSH_MSG, payload))
        else:
            asyncio.ensure_future(target.push(PUSH_MSG, payload))


def _online(world: World) -> list[Session]:
    return [s for s in world.sessions if s.uid is not None]


def _matches(world: World, session: Session, kind: str, value: int) -> bool:
    """lcserver's filter test for one connection."""
    uid = _uid(session)
    if kind == "group":
        return int(user.get_fields(world, uid, ["group_id"])["group_id"]) == value
    if kind == "guild":
        return guild.guild_id_of(world, uid) == value
    key = {"town": SESSION_TOWN, "harbor": SESSION_PORT, "resource": SESSION_RESOURCE, "copy": SESSION_COPY}[kind]
    return int(session.values.get(key) or 0) == value


def send_all(world: World, sender: int, channel: int, message: Any, ignore_filter: bool = False,
             current: Session | None = None) -> bool:
    """``ChatLogic::sendMessage``: to every connection (``sendMsg(array(0))``)."""
    _deliver(current, _online(world), _payload(world, sender, channel, message, ignore_filter))
    return True


def send_filtered(world: World, sender: int, channel: int, kind: str, value: int, message: Any,
                  ignore_filter: bool = False, current: Session | None = None) -> bool:
    """``ChatLogic::sendFilterMessage`` (and ``sendSysMessage`` with the system sender)."""
    targets = [s for s in _online(world) if _matches(world, s, kind, int(value))]
    _deliver(current, targets, _payload(world, sender, channel, message, ignore_filter))
    return True


def send_system(world: World, message: Any) -> bool:
    """``ChatLogic::sendSystem``: a system-channel line for everybody."""
    return send_all(world, SYS_UID, SYSTEM, message)


def send_system_to(world: World, uids: list[int], message: Any) -> bool:
    """``ChatLogic::sendSystemByPersonal``"""
    targets = [s for s in _online(world) if s.uid in set(uids)]
    _deliver(None, targets, _payload(world, SYS_UID, SYSTEM, message, False))
    return True


def _filtered_channel(session: Session, channel: int, kind: str, value: Any, message: Any,
                      ignore_filter: Any) -> bool | None:
    world, uid = session.world, _uid(session)
    if _is_banned(world, uid):
        return None
    if not value:
        raise RpcError("fake", f"no {kind} to talk in")
    return send_filtered(world, uid, channel, kind, int(value), message, bool(ignore_filter), session)


@rpc("chat.sendWorld")
def send_world(session: Session, message: Any, ignore_filter: Any = False) -> bool | None:
    world, uid = session.world, _uid(session)
    if _is_banned(world, uid) or user.master_level(world, uid) < WORLD_MIN_LEVEL:
        return None
    return send_all(world, uid, WORLD, message, bool(ignore_filter), session)


@rpc("chat.sendGroup")
def send_group(session: Session, message: Any, ignore_filter: Any = False) -> bool | None:
    group_id = user.get_fields(session.world, _uid(session), ["group_id"])["group_id"]
    return _filtered_channel(session, GROUP, "group", group_id, message, ignore_filter)


@rpc("chat.sendGuild")
def send_guild(session: Session, message: Any, ignore_filter: Any = False) -> bool | None:
    guild_id = guild.guild_id_of(session.world, _uid(session))
    return _filtered_channel(session, GUILD, "guild", guild_id, message, ignore_filter)


@rpc("chat.sendHarbor")
def send_harbor(session: Session, message: Any, ignore_filter: Any = False) -> bool | None:
    # rpcfw read 'global.harborId' while the port module wrote 'global.haborId', so harbour chat always failed;
    # this reads the key the port module sets.
    return _filtered_channel(session, PORT, "harbor", session.values.get(SESSION_PORT), message, ignore_filter)


@rpc("chat.sendResource")
def send_resource(session: Session, message: Any, ignore_filter: Any = False) -> bool | None:
    # Invented: listed in Framework.cfg.php's access table but missing from rpcfw's Chat class.
    value = session.values.get(SESSION_RESOURCE)
    return _filtered_channel(session, RESOURCE, "resource", value, message, ignore_filter)


@rpc("chat.sendTown")
def send_town(session: Session, message: Any, ignore_filter: Any = False) -> bool | None:
    return _filtered_channel(session, TOWN, "town", session.values.get(SESSION_TOWN), message, ignore_filter)


@rpc("chat.sendCopy")
def send_copy(session: Session, message: Any, ignore_filter: Any = False) -> bool | None:
    return _filtered_channel(session, COPY, "copy", session.values.get(SESSION_COPY), message, ignore_filter)


@rpc("chat.sendPersonal")
def send_personal(session: Session, target_uid: Any, message: Any,
                  ignore_filter: Any = False) -> dict[str, Any] | None:
    world, uid = session.world, _uid(session)
    result: dict[str, Any] = {ERROR_CODE: INVALID_REQUEST}
    if user.master_level(world, uid) < PERSONAL_MIN_LEVEL:
        return None
    if _is_banned(world, uid):
        return result
    target = int(target_uid)
    if target == uid:
        return result
    row = world.database.select_one(user.TABLE, ["utid"], [("uid", "=", target)])
    if row is None:
        raise RpcError("close", f"no user {target}")
    other = world.session_of(target)
    if other is None:
        result[ERROR_CODE] = USER_OFFLINE
        return result
    _deliver(session, [other], _payload(world, uid, PERSONAL, message, bool(ignore_filter)))
    result.update({ERROR_CODE: OK, "message": filter_message(world, message), "utid": int(row["utid"])})
    return result


@rpc("chat.sendBroadCast")
def send_broadcast(session: Session, message: Any, kind: Any) -> Any:
    """The loudspeaker: a horn line on everyone's screen plus the same text in world chat. Paid with gold
    (VIP levels with ``limit_speaker``) or a loudspeaker item; answers the changed bag grids."""
    world, uid = session.world, _uid(session)
    if _is_banned(world, uid):
        return "err"
    speaker = world.table("SPEAKER")
    the_bag = bag.Bag(world, uid)
    kind = int(kind)
    if kind == HORN_BY_GOLD:
        vip = int(user.get_fields(world, uid, ["vip"])["vip"])
        if int(world.table("VIP")[vip].get("limit_speaker", 0)) != 1:
            return "vipNotEnough"
        cost = int(speaker["cost_gold"])
        if int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) < cost:
            return "noGold"
        if not user.add_resource(world, uid, "gold_num", -cost):
            return "err"
    elif kind == HORN_BY_ITEM:
        if not the_bag.delete_many_by_template(dict(speaker["cost_item"])):
            return "noItem"
    else:
        return "err"
    send_all(world, uid, HORN, message, current=session)
    send_all(world, uid, WORLD, message, current=session)
    return the_bag.update()


@rpc("chat.sendBroadCastInCardServer")
def send_broadcast_in_card_server(session: Session, *_: Any) -> None:
    """rpcfw: does nothing (the card server's own horn)."""
    return None


@rpc("itemInfo.getItemInfo")
def get_item_info(session: Session, item_id: Any) -> dict[str, Any]:
    """An item linked in chat: anyone's item, by id; ``[]`` (empty) when it is gone."""
    row = item.get(session.world, int(item_id))
    return {} if row is None else item.info(session.world, row)
