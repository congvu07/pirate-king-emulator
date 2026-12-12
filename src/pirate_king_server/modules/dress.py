"""Fashion (``rpcfw/module/dress``): the collection (which ``user.getUser`` reports), the look shown
(``changeFigure``), reinforcing fashion items and splitting them back into fashion stones.

* ``reinforce``: the next level costs ``DRESS_STRENGTH``'s ``itemNum`` fashion stones (``itemID``) and
  ``strengthBelly`` belly. The highest level is the first ``levelLimit`` entry above the character's level (so one
  level past those it has reached, as rpcfw counted); at that level rpcfw crashed the request (``break`` outside a
  loop), here it answers ``success`` false.
* ``split``: the item leaves the bag for ``experience`` experience; it pays its sell price plus ``returnBelly``
  belly and leaves ``returnNum`` fashion stones (120013) to collect through ``exchange.recieveItem``, like an
  exchanged item. Refused while such items wait. rpcfw answered nothing (null) when refused; here ``success`` false.
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import bag

#: the fashion stone split items give (``DressLogic::split``)
FASHION_STONE = 120013
SELL_TYPE_BELLY = 1
OPERATE_GIFT_EXCHANGE = 44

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


@rpc("dress.compose")
def compose(session: Session, compose_id: Any) -> dict[str, str]:
    """``Dress::compose``: never written in rpcfw; it answers ``ok`` and does nothing."""
    return {"error": "ok"}


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _refused() -> dict[str, bool]:
    return {"success": False}


def _check(ok: bool) -> None:
    if not ok:
        raise bag._Failed


def _refusing(handler: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """``bag._failing_returns(_refused)``, resolved at call time (``bag`` imports this module through ``user``)."""

    @functools.wraps(handler)
    def run(session: Session, *args: Any) -> dict[str, Any]:
        try:
            with session.world.database.transaction():
                return handler(session, *args)
        except bag._Failed:
            return _refused()

    return run


@rpc("dress.changeFigure")
def change_figure(session: Session, dress_id: Any) -> None:
    """``Dress::changeFigure``: the look shown (not checked against the collection, as in rpcfw)."""
    world, uid = session.world, _uid(session)
    get_room_info(world, uid)
    world.database.update(TABLE, {"cur_dress": int(dress_id)}, [("uid", "=", uid)])


def _strength(world: World, template_id: int) -> dict[str, Any] | None:
    from . import item

    strength_id = int(item.attr(world, template_id, "strengthId") or 0)
    row = world.table("DRESS_STRENGTH").get(strength_id) if strength_id else None
    return dict(row) if row else None


@rpc("dress.reinforce")
@_refusing
def reinforce(session: Session, item_id: Any) -> dict[str, Any]:
    """``DressLogic::reinforce``"""
    from . import forge, item, user

    world, uid, item_id = session.world, _uid(session), int(item_id)
    _check(forge.item_belongs_to(world, uid, item_id))
    row = item.get(world, item_id)
    _check(row is not None and item.item_type(world, int(row["item_template_id"])) == item.FASHION_DRESS)
    assert row is not None
    text = dict(row["va_item_text"] or {})
    level = int(text.get("reinforce_level") or 0)
    strength = _strength(world, int(row["item_template_id"]))
    if strength is None:
        raise RpcError("config", f"fashion item {row['item_template_id']} has no reinforce table")
    master_level = user.master_level(world, uid)
    highest = 0
    for key in sorted(strength["levelLimit"]):
        highest = int(key)
        if master_level < int(strength["levelLimit"][key]):
            break
    _check(level < highest)
    the_bag = bag.Bag(world, uid)
    _check(the_bag.delete_by_template(int(strength["itemID"]), int(strength["itemNum"][level + 1])))
    _check(user.add_resource(world, uid, "belly_num", -int(strength["strengthBelly"][level + 1])))
    text["reinforce_level"] = level + 1
    item.set_text(world, item_id, text)
    return {"success": True, "level": level + 1,
            "curbelly": int(user.get_fields(world, uid, ["belly_num"])["belly_num"]), "baginfo": the_bag.update()}


@rpc("dress.split")
@_refusing
def split(session: Session, item_id: Any) -> dict[str, Any]:
    """``DressLogic::split``"""
    from . import exchange, item, task, user

    world, uid, item_id = session.world, _uid(session), int(item_id)
    row = item.get(world, item_id) if item_id > item.NO_ITEM else None
    _check(row is not None)
    assert row is not None
    template_id = int(row["item_template_id"])
    strength = _strength(world, template_id)
    _check(item.item_type(world, template_id) == item.FASHION_DRESS and strength is not None)
    assert strength is not None
    _check(not exchange.load(world, uid)["va_items"])
    the_bag = bag.Bag(world, uid)
    _check(the_bag.grid_id(item_id) != 0 and the_bag.remove_item(item_id))
    level = int(dict(row["va_item_text"] or {}).get("reinforce_level") or 0)
    _check(user.add_resource(world, uid, "experience_num", -int(strength["experience"][level])))
    if int(item.attr(world, template_id, "sell_type") or 0) != SELL_TYPE_BELLY:
        raise RpcError("config", f"item {template_id} does not sell for belly")
    belly = int(strength["returnBelly"][level]) + int(item.attr(world, template_id, "sell_price") or 0)
    _check(user.add_resource(world, uid, "belly_num", belly))
    items = {FASHION_STONE: int(strength["returnNum"][level])}
    exchange._set(world, uid, item_id, items)
    the_bag.update()
    task.notify_operate(world, uid, OPERATE_GIFT_EXCHANGE)
    fields = user.get_fields(world, uid, ["belly_num", "experience_num"])
    return {"success": True, "curbelly": int(fields["belly_num"]), "curexperience": int(fields["experience_num"]),
            "va_items": items}
