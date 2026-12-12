"""Friends and the block list (``rpcfw/module/friend``; client ``FriendData``, switch 8).

``t_friend`` holds one row per (uid, fuid): ``friend_type`` 1 friend / 2 blocked, ``status`` 1 kept / 2 deleted.
Adding someone mails them a notice (template 401). The town toolbar waits for ``getFriendList`` once switch 8 is
open, so without this module the toolbar (bag, crew, idle training) never appeared.

``friend.notify`` (``[uid, status]``) tells the online players who listed someone that they logged in or off.
"""

from __future__ import annotations

from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import hero, mail, user

TABLE = "t_friend"
#: ``FriendType``, ``FriendStatus``, ``FriendConf``
FRIEND, BLACK_LIST = 1, 2
OK, DEL = 1, 2
MAX_FRIEND_COUNT = 100
#: ``MailTemplateID::ADD_FRIEND``
MAIL_ADD_FRIEND = 401
#: ``FriendConf::NOTIFY_CALLBACK``
PUSH_NOTIFY = "friend.notify"


def notify(session: Session, status: int) -> None:
    """``FriendLogic::loginNotify`` / ``logoffNotify``: to each online player whose list holds the character (as
    rpcfw, the blocked list too)."""
    from . import city

    world, uid = session.world, session.uid
    rows = world.database.select(TABLE, ["uid"], [("fuid", "=", uid), ("status", "=", OK)])
    for row in rows:
        target = world.session_of(int(row["uid"]))
        if target is not None and target is not session:
            city._send(session, target, PUSH_NOTIFY, [uid, status])


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _users(world: World, uids: list[int]) -> dict[int, dict[str, Any]]:
    """``Util::getArrUser`` with the master hero's level."""
    if not uids:
        return {}
    rows = world.database.select(user.TABLE, ["uid", "uname", "status", "utid", "group_id", "master_hid"],
                                 [("uid", "IN", uids), ("status", "!=", user.Status.DELETED)])
    levels = hero.get_heroes(world, [r["master_hid"] for r in rows], ["level"])
    return {int(r["uid"]): {**r, "level": int(levels.get(r["master_hid"], {}).get("level", 1))} for r in rows}


def _count(world: World, uid: int, friend_type: int) -> int:
    return world.database.count(TABLE, [("uid", "=", uid), ("status", "=", OK), ("friend_type", "=", friend_type)])


def _store(world: World, uid: int, fuid: int, friend_type: int) -> None:
    """``FriendDao::addFriend`` (insert or update)."""
    values = {"uid": uid, "fuid": fuid, "friend_type": friend_type, "status": OK}
    if not world.database.insert(TABLE, values, ignore=True):
        where = [("uid", "=", uid), ("fuid", "=", fuid)]
        world.database.update(TABLE, {"friend_type": friend_type, "status": OK}, where)


def _info(world: World, fuid: int, friend_type: int) -> dict[str, Any]:
    """``getFriendInfo``"""
    row = _users(world, [fuid]).get(fuid)
    if row is None:
        raise RpcError("fake", f"user {fuid} not found")
    return {"err": "ok", "fuid": fuid, "funame": row["uname"], "utid": int(row["utid"]), "status": int(row["status"]),
            "group": int(row["group_id"]), "friend_type": friend_type, "level": row["level"]}


def _add(world: World, uid: int, fuid: int, friend_type: int) -> dict[str, Any]:
    if uid == fuid:
        raise RpcError("fake", "cannot add oneself")
    if _count(world, uid, friend_type) >= MAX_FRIEND_COUNT:
        return {"err": "exceed_max"}
    info = _info(world, fuid, friend_type)
    _store(world, uid, fuid, friend_type)
    if friend_type == FRIEND:
        mail.send_system(world, fuid, MAIL_ADD_FRIEND, [mail.template_user(world, uid)])
        from . import achievements

        achievements.notify(world, uid, achievements.MAX_FRIENDS, _count(world, uid, FRIEND))
    return info


@rpc("friend.addFriend")
def add_friend(session: Session, fuid: Any) -> dict[str, Any]:
    return _add(session.world, _uid(session), int(fuid), FRIEND)


@rpc("friend.addBlackList")
def add_black_list(session: Session, buid: Any) -> dict[str, Any]:
    return _add(session.world, _uid(session), int(buid), BLACK_LIST)


@rpc("friend.getFriendList")
def get_friend_list(session: Session) -> list[dict[str, Any]]:
    world = session.world
    rows = world.database.select(TABLE, ["fuid", "friend_type"], [("uid", "=", _uid(session)), ("status", "=", OK)],
                                 order_by=[("fuid", True)])
    users = _users(world, [int(r["fuid"]) for r in rows])
    result = []
    for row in rows:
        other = users.get(int(row["fuid"]))
        if other is None:
            continue
        result.append({"fuid": int(row["fuid"]), "friend_type": int(row["friend_type"]), "funame": other["uname"],
                       "status": int(other["status"]), "utid": int(other["utid"]), "level": other["level"],
                       "group": int(other["group_id"])})
    return result


@rpc("friend.delFriend")
def del_friend(session: Session, fuid: Any) -> None:
    session.world.database.update(TABLE, {"status": DEL}, [("uid", "=", _uid(session)), ("fuid", "=", int(fuid))])


def _friend_uids(world: World, uid: int, added_me: bool = False) -> list[int]:
    """``_getFriendList``: whom ``uid`` befriended, or (``added_me``) who befriended ``uid``."""
    mine, other = ("fuid", "uid") if added_me else ("uid", "fuid")
    rows = world.database.select(TABLE, [other], [(mine, "=", uid), ("status", "=", OK), ("friend_type", "=", FRIEND)],
                                 order_by=[(other, True)])
    return [int(r[other]) for r in rows]


def _page(world: World, uids: list[int], offset: int, limit: int) -> dict[str, Any]:
    if offset <= 0 or limit <= 0:
        return {"userinfo": [], "pagenum": 0}
    pagenum = max(1, -(-len(uids) // limit))
    page = uids[(offset - 1) * limit:offset * limit]
    users = _users(world, page)
    info = {u: {"uid": u, "uname": users[u]["uname"], "utid": int(users[u]["utid"]), "level": users[u]["level"]}
            for u in page if u in users}
    return {"userinfo": info, "pagenum": pagenum}


def best_friend_uids(world: World, uid: int) -> list[int]:
    """``_getBestFriend``: friends both ways. 🧪 Other characters cannot add you back on a server with one player,
    so every friend of yours counts (they are the team battle's robots, see group_battle.py)."""
    return _friend_uids(world, uid)


@rpc("friend.getBestFriend")
def get_best_friend(session: Session, offset: Any, limit: Any) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    return _page(world, best_friend_uids(world, uid), int(offset), int(limit))


def friend_page(world: World, uid: int, offset: int, limit: int) -> dict[str, Any]:
    """``EnFriend::getFriendList``"""
    return _page(world, _friend_uids(world, uid), offset, limit)


@rpc("friend.recommendFriendList")
def recommend_friend_list(session: Session, offset: Any, limit: Any) -> dict[str, Any]:
    """Characters from 10 levels below to 5 above (from your own level up to 10), not yet friends."""
    world, uid = session.world, _uid(session)
    offset, limit = int(offset), int(limit)
    if offset < 0:
        return {"userinfo": [], "pagenum": 0}
    level = user.master_level(world, uid)
    low, high = (level if level <= 10 else level - 10), level + 5
    rows = world.database.select(user.TABLE, ["uid"], [("status", "!=", user.Status.DELETED)], order_by=[("uid", True)])
    users = _users(world, [int(r["uid"]) for r in rows])
    friends = set(_friend_uids(world, uid))
    found = [u for u, row in users.items() if u != uid and u not in friends and low <= row["level"] <= high]
    page = found[offset:offset + limit] if limit > 0 else []
    info = [{"uid": u, "uname": users[u]["uname"], "utid": int(users[u]["utid"]), "level": users[u]["level"],
             "status": int(users[u]["status"])} for u in page]
    return {"userinfo": info, "count": len(found)}


@rpc("friend.addRecommendFriendList")
def add_recommend_friend_list(session: Session, fuids: Any) -> list[dict[str, Any]] | dict[str, str] | None:
    world, uid = session.world, _uid(session)
    targets = [int(f) for f in (fuids.values() if isinstance(fuids, dict) else fuids or [])]
    if not targets:
        return None
    count = _count(world, uid, FRIEND)
    if count >= MAX_FRIEND_COUNT:
        return {"err": "exceed_max"}
    return [_add(world, uid, fuid, FRIEND) for fuid in targets[:MAX_FRIEND_COUNT - count]]


def is_my_friend(world: World, uid: int, other: int) -> bool:
    """``EnFriend::isMyFriend``"""
    return uid != other and world.database.count(
        TABLE, [("uid", "=", uid), ("fuid", "=", other), ("status", "=", OK), ("friend_type", "=", FRIEND)]) > 0
