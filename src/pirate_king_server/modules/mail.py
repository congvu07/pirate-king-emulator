"""Mail (``rpcfw/module/mail``): player mail, system notices, battle reports and mail with items attached.

Mail lives in ``t_mail``. Mail without items is shown for 15 days; mail with items stays until its items are taken.
System mail carries a template id and its data (``MailTemplate``), which the client turns into text. Other modules
send mail with ``send_system`` / ``send_items``; the receiver, if online, is told with ``re.mail.newMail``.
"""

from __future__ import annotations

import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import bag, item, user

TABLE = "t_mail"
#: ``MailType``
PLAYER_MAIL, SYSTEM_MAIL, SYSTEM_ITEM_MAIL, ITEM_MAIL, BATTLE_MAIL = 1, 2, 3, 4, 5
#: ``MailConf``
MAIL_LIFE_TIME = 1296000
SUBJECT_MAX_LENGTH, CONTENT_MAX_LENGTH = 15, 160
MAX_LIMIT = 64
MAX_ITEMS = 5
SYSTEM_UID = 0
SYSTEM_UNAME = 0
DEFAULT_TEMPLATE_ID = 0
PUSH_NEW_MAIL = "re.mail.newMail"
#: ``MailTemplateID``
BOAT_BEING_ORDER_SUCCESS = 801

LIST_FIELDS = ["mid", "sender_uid", "read_time", "recv_time", "template_id", "subject", "mail_type"]
MAILBOX = (PLAYER_MAIL, BATTLE_MAIL, SYSTEM_MAIL, SYSTEM_ITEM_MAIL)


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _send(world: World, kind: int, sender: int, receiver: int, template_id: int, subject: str, content: str,
          extra: dict[str, Any]) -> int:
    """``_sendMail``"""
    mid = world.database.next_id("mid")
    world.database.insert(TABLE, {
        "mid": mid, "mail_type": kind, "sender_uid": sender, "reciever_uid": receiver, "template_id": template_id,
        "subject": subject, "content": content, "va_extra": extra, "recv_time": int(time.time()), "read_time": 0,
        "deleted": 0})
    session = world.session_of(receiver)
    if session is not None:
        pending = session.values.setdefault("push.pending", [])
        if not any(name == PUSH_NEW_MAIL for name, _ in pending):
            pending.append((PUSH_NEW_MAIL, []))
    return mid


def send_system(world: World, receiver: int, template_id: int, data: list[Any], subject: str = "") -> int:
    """``sendSysMail``: a notice drawn by the client from template ``template_id`` and ``data``."""
    return _send(world, SYSTEM_MAIL, SYSTEM_UID, receiver, template_id, subject, "", {"data": data})


def send_items(world: World, receiver: int, item_ids: list[int], template_id: int, data: list[Any],
               subject: str = "") -> int:
    """``sendSysMailIncludeItem``: a notice with up to five items attached."""
    if len(item_ids) > MAX_ITEMS:
        raise RpcError("sys", "too many items for one mail")
    return _send(world, SYSTEM_ITEM_MAIL, SYSTEM_UID, receiver, template_id, subject, "",
                 {"data": data, "items": list(item_ids)})


def template_user(world: World, uid: int) -> dict[str, Any]:
    """``getTemplateUserInfo``"""
    row = user.get_fields(world, uid, ["utid", "uname"])
    return {"uid": uid, "utid": int(row["utid"]), "uname": row["uname"]}


def _where(uid: int, kinds: tuple[int, ...] | list[int], expiring: bool) -> tuple[str, list[Any]]:
    marks = ",".join("?" * len(kinds))
    sql = f"reciever_uid = ? AND deleted = 0 AND mail_type IN ({marks})"
    params: list[Any] = [uid, *kinds]
    if expiring:
        sql += " AND recv_time > ?"
        params.append(int(time.time()) - MAIL_LIFE_TIME)
    return sql, params


def _rows(world: World, uid: int, kinds: tuple[int, ...]) -> list[dict[str, Any]]:
    """The mail of ``kinds`` in rpcfw's order: newest first, mail with items after the rest."""
    conn = world.database.conn
    result: list[dict[str, Any]] = []
    for group, expiring in ([k for k in kinds if k != SYSTEM_ITEM_MAIL], True), ([SYSTEM_ITEM_MAIL], False):
        group = [k for k in group if k in kinds]
        if not group:
            continue
        sql, params = _where(uid, group, expiring)
        cursor = conn.execute(f"SELECT {', '.join(LIST_FIELDS + ['reciever_uid'])} FROM {TABLE} WHERE {sql} "
                              "ORDER BY mid DESC", params)
        names = [d[0] for d in cursor.description]
        result.extend(dict(zip(names, row, strict=True)) for row in cursor.fetchall())
    return result


def _list(world: World, uid: int, kinds: tuple[int, ...], offset: Any, limit: Any,
          fields: list[str]) -> dict[str, Any]:
    offset, limit = int(offset), int(limit)
    if offset < 0 or limit <= 0 or limit > MAX_LIMIT:
        raise RpcError("fake", "bad range")
    rows = _rows(world, uid, kinds)
    page = rows[offset:offset + limit]
    uids = {int(r["sender_uid"]) for r in page} | {int(r["reciever_uid"]) for r in page}
    uids.discard(SYSTEM_UID)
    users = {int(r["uid"]): r for r in world.database.select(user.TABLE, ["uid", "uname", "utid"],
                                                             [("uid", "in", list(uids))])}
    result = []
    for row in page:
        entry = {k: row[k] for k in fields}
        sender = int(row["sender_uid"])
        if sender == SYSTEM_UID:
            entry["sender_uname"] = SYSTEM_UNAME
        else:
            entry["sender_uname"] = users.get(sender, {}).get("uname", "")
            entry["sender_utid"] = int(users.get(sender, {}).get("utid", 0))
        if "reciever_uid" in fields:
            entry["reciever_uname"] = users.get(uid, {}).get("uname", "")
            entry["reciever_utid"] = int(users.get(uid, {}).get("utid", 0))
        result.append(entry)
    return {"mail_number": len(rows), "lifetime": MAIL_LIFE_TIME, "list": result}


def _mail(world: World, uid: int, mid: Any, fields: list[str]) -> dict[str, Any]:
    row = world.database.select_one(TABLE, ["reciever_uid", *fields],
                                    [("mid", "=", int(mid)), ("reciever_uid", "=", uid), ("deleted", "=", 0)])
    if row is None:
        raise RpcError("fake", f"no mail {mid}")
    row["va_extra"] = dict(row.get("va_extra") or {})
    return row


def _items(extra: dict[str, Any]) -> list[int]:
    items = extra.get("items") or []
    return [int(i) for i in (items.values() if isinstance(items, dict) else items)]


# -- RPC methods ----------------------------------------------------------------------------------------------------
@rpc("mail.sendMail")
def send_mail(session: Session, receiver: Any, subject: Any, content: Any) -> bool:
    world, uid, receiver = session.world, _uid(session), int(receiver)
    subject, content = str(subject), str(content)
    if len(subject) > SUBJECT_MAX_LENGTH or len(content) > CONTENT_MAX_LENGTH:
        return False
    if world.database.select_one(user.TABLE, ["uid"], [("uid", "=", receiver)]) is None or receiver == uid:
        raise RpcError("fake", "no such receiver")
    _send(world, PLAYER_MAIL, uid, receiver, DEFAULT_TEMPLATE_ID, subject, content, {})
    return True


@rpc("mail.getMailBoxList")
def get_mail_box_list(session: Session, offset: Any, limit: Any) -> dict[str, Any]:
    return _list(session.world, _uid(session), MAILBOX, offset, limit, LIST_FIELDS)


@rpc("mail.getSysMailList")
def get_sys_mail_list(session: Session, offset: Any, limit: Any) -> dict[str, Any]:
    return _list(session.world, _uid(session), (BATTLE_MAIL, SYSTEM_MAIL), offset, limit, LIST_FIELDS)


@rpc("mail.getSysItemMailList")
def get_sys_item_mail_list(session: Session, offset: Any, limit: Any) -> dict[str, Any]:
    return _list(session.world, _uid(session), (SYSTEM_ITEM_MAIL,), offset, limit, LIST_FIELDS[:-1])


@rpc("mail.getPlayMailList")
def get_play_mail_list(session: Session, offset: Any, limit: Any) -> dict[str, Any]:
    fields = ["mid", "sender_uid", "reciever_uid", "read_time", "recv_time", "template_id", "subject"]
    return _list(session.world, _uid(session), (PLAYER_MAIL,), offset, limit, fields)


@rpc("mail.getBattleMailList")
def get_battle_mail_list(session: Session, offset: Any, limit: Any) -> dict[str, Any]:
    return _list(session.world, _uid(session), (BATTLE_MAIL,), offset, limit, LIST_FIELDS[:-1])


@rpc("mail.getMailDetail")
def get_mail_detail(session: Session, mid: Any) -> dict[str, Any]:
    """The mail's text and attachments; marks it read."""
    world, uid = session.world, _uid(session)
    row = _mail(world, uid, mid, ["content", "va_extra"])
    ids = _items(row["va_extra"])
    if ids:
        rows = item.get_many(world, ids)
        if any(i not in rows for i in ids):
            raise RpcError("fake", "an attached item is missing")
        row["va_extra"]["items"] = {i: item.info(world, rows[i]) for i in ids}
    world.database.update(TABLE, {"read_time": int(time.time())}, [("mid", "=", int(mid))])
    return row


def _item_mail(world: World, uid: int, mid: Any) -> dict[str, Any]:
    row = _mail(world, uid, mid, ["va_extra", "mail_type"])
    if int(row["mail_type"]) not in (SYSTEM_ITEM_MAIL, ITEM_MAIL):
        raise RpcError("fake", "no items in this mail")
    return row


@rpc("mail.fetchItem")
def fetch_item(session: Session, mid: Any, item_id: Any) -> dict[str, Any]:
    world, uid, item_id = session.world, _uid(session), int(item_id)
    row = _item_mail(world, uid, mid)
    items = _items(row["va_extra"])
    if item_id not in items:
        raise RpcError("fake", f"item {item_id} is not attached")
    the_bag = bag.Bag(world, uid)
    if not the_bag.add_item(item_id):
        return {"fetch_success": False}
    items = [i for i in items if i != item_id]
    row["va_extra"]["items"] = items
    world.database.update(TABLE, {"va_extra": row["va_extra"], "deleted": int(not items)}, [("mid", "=", int(mid))])
    return {"fetch_success": True, "bag_modify": the_bag.update()}


@rpc("mail.fetchAllItems")
def fetch_all_items(session: Session, mid: Any) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    row = _item_mail(world, uid, mid)
    the_bag = bag.Bag(world, uid)
    if not the_bag.add_items(_items(row["va_extra"])):
        return {"fetch_success": False}
    row["va_extra"]["items"] = []
    world.database.update(TABLE, {"va_extra": row["va_extra"], "deleted": 1}, [("mid", "=", int(mid))])
    return {"fetch_success": True, "bag_modify": the_bag.update()}


@rpc("mail.deleteMail")
def delete_mail(session: Session, mid: Any) -> bool:
    world, uid = session.world, _uid(session)
    where = [("mid", "=", int(mid)), ("reciever_uid", "=", uid), ("deleted", "=", 0)]
    if world.database.select_one(TABLE, ["mid"], where) is None:
        return False
    world.database.update(TABLE, {"deleted": 1}, where)
    return True


def _delete_kinds(session: Session, kinds: list[int]) -> bool:
    session.world.database.update(TABLE, {"deleted": 1}, [("reciever_uid", "=", _uid(session)),
                                                          ("mail_type", "in", kinds)])
    return True


@rpc("mail.deleteAllSystemMail")
def delete_all_system_mail(session: Session) -> bool:
    return _delete_kinds(session, [BATTLE_MAIL, SYSTEM_MAIL])


@rpc("mail.deleteAllBattleMail")
def delete_all_battle_mail(session: Session) -> bool:
    return _delete_kinds(session, [BATTLE_MAIL])


@rpc("mail.deleteAllPlayerMail")
def delete_all_player_mail(session: Session) -> bool:
    return _delete_kinds(session, [PLAYER_MAIL])


@rpc("mail.deleteAllMailBoxMail")
def delete_all_mail_box_mail(session: Session) -> bool:
    return _delete_kinds(session, [PLAYER_MAIL, BATTLE_MAIL, SYSTEM_MAIL])


@rpc("mail.getNoReadMailCount")
def get_no_read_mail_count(session: Session) -> int:
    return 0  # rpcfw's answer
