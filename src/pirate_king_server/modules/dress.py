"""Fashion (``rpcfw/module/dress``). Only the stored state, which ``user.getUser`` reports."""

from __future__ import annotations

from typing import Any

from ..rpc import Session, rpc
from ..world import World

TABLE = "t_user_dress"


def get_room_info(world: World, uid: int) -> dict[str, Any]:
    """``DressLogic::getDressRommInfo``."""
    db = world.database
    row = db.select_one(TABLE, None, [("uid", "=", uid)])
    if row is None:
        db.insert(TABLE, {"uid": uid, "cur_dress": 0, "va_collect_ids": [], "va_info": []}, ignore=True)
        row = db.select_one(TABLE, None, [("uid", "=", uid)])
        assert row is not None
    return row


def fashion_templates(master_htid: int) -> list[int]:
    """``DressLogic::gethtid``: the fashion items made for a master hero (2100001 + slot offsets per hero)."""
    if not 11001 <= master_htid <= 11006:
        return []
    index = master_htid - 11000
    return [2_100_000 + index + offset for offset in (0, *range(20, 190, 10))]


def add_to_room(world: World, uid: int, template_id: int) -> None:
    """``DressLogic::addDressRoom``: a new fashion item for the character's own master hero joins the collection."""
    from . import user

    utid = int(user.get_fields(world, uid, ["utid"])["utid"])
    if template_id not in fashion_templates(user.USER_INFO[utid][1]):
        return
    info = get_room_info(world, uid)
    collected = list(info["va_collect_ids"] or [])
    if template_id in collected:
        return
    slots = dict(info["va_info"]) if isinstance(info["va_info"], dict) else dict(enumerate(info["va_info"] or []))
    # PHP array_merge renumbers integer keys from 0, so the entries end up as a plain list.
    entries = [*slots.values(), {"itemid": template_id}]
    collected.append(template_id)
    world.database.update(TABLE, {"va_info": entries, "va_collect_ids": collected}, [("uid", "=", uid)])


@rpc("dress.getDressRommInfo")
def get_dress_room_info(session: Session) -> dict[str, Any]:
    """``Dress::getDressRommInfo`` (sic): the fashion collection."""
    assert session.uid is not None
    info = get_room_info(session.world, session.uid)
    return {"cur_collect_id": info["cur_dress"], "collect_ids": info["va_collect_ids"] or [],
            "info": info["va_info"] or []}
