"""Mount decorations (``rpcfw/module/horsedecoration``, ``t_horse_decoration``).

Decorations (``HORSE_DECORATION_ITEM``) are collected by using their items (``use_decoration``); decoration crystals
(``use_decoration_crystal``) add to ``resource``, which pays for levelling the six slots (rpcfw's fixed cost list)
and for drawing a decoration's extra attributes (``number`` of the 16 affixes, stars weighted by
``HORSE_DECORATION_STAR``, the first ``numberlimit`` stars only). Locked affixes are kept for a lock stone (120039)
each, or 20 gold. A draw waits in ``new_attr`` until ``replace`` keeps it; ``transfer`` moves the kept attributes to
another decoration for item 120042 or 150 gold. As in rpcfw, the server does not add decorations to battle stats.

🧪 Changed from rpcfw, which checked nothing: decorations must be collected to be worn, drawn, kept or moved;
``resource``, lock stones and gold must be there; slots stop at the cost list's end. rpcfw charged one lock when the
client sent no locks (``isset(FALSE)``); here nothing is charged then."""

from __future__ import annotations

import random
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import bag, user

TABLE = "t_horse_decoration"
POSITIONS = range(1, 7)
AFFIXES = list(range(1, 17))
LOCK_STONE, LOCK_GOLD = 120039, 20
TRANSFER_ITEM, TRANSFER_GOLD = 120042, 150
TRANSFER_BY_ITEM, TRANSFER_BY_GOLD = 1, 2
REINFORCE_COST = [151, 252, 353, 454, 555, 656, 757, 858, 959, 1060, 1161, 1262, 1363, 1464, 1565, 1666, 1767, 1915,
                  2288, 2695, 2826, 2964, 3116, 3282, 3462, 3657, 3868, 4095, 4338, 4600, 4879, 5176, 5493, 5830,
                  6187, 6565, 6965, 7387, 7831, 8300, 8794, 9314, 9860, 10433, 11033, 11661, 12317, 13002, 13716,
                  14460, 15234, 16042, 16884, 17764, 18682, 19642, 20644, 21692, 22786, 23930]


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _dict(value: Any) -> dict[Any, Any]:
    """PHP arrays: an empty one comes back as a list, number keys as text."""
    if isinstance(value, dict):
        return {int(k) if isinstance(k, str) and k.lstrip("-").isdigit() else k: v for k, v in value.items()}
    return dict(enumerate(value or []))


def load(world: World, uid: int) -> dict[str, Any]:
    """``getInfo``: six empty slots at first."""
    row = world.database.select_one(TABLE, ["uid", "resource", "va_info"], [("uid", "=", uid)])
    if row is None:
        row = {"uid": uid, "resource": 0, "va_info": {
            "collection": {}, "refreshinfo": {"old_attr": {}, "new_attr": {}},
            "suitposition": {pos: {"itemid": 0, "level": 0} for pos in POSITIONS}}}
        world.database.insert(TABLE, row)
    va: dict[str, Any] = dict(row["va_info"] or {})
    info: dict[str, Any] = {"uid": uid, "resource": int(row["resource"]), "va_info": va}
    va["collection"] = {int(s): [int(i) for i in _dict(ids).values()] for s, ids in _dict(va.get("collection")).items()}
    refresh = _dict(va.get("refreshinfo"))
    va["refreshinfo"] = {kind: {int(s): {int(d): list(_dict(a).values()) for d, a in _dict(per).items()}
                                for s, per in _dict(refresh.get(kind)).items()} for kind in ("old_attr", "new_attr")}
    slots = _dict(va.get("suitposition"))
    va["suitposition"] = {pos: {"itemid": int(_dict(slots.get(pos)).get("itemid") or 0),
                                "level": int(_dict(slots.get(pos)).get("level") or 0)} for pos in POSITIONS}
    return info


def _save(world: World, info: dict[str, Any]) -> None:
    world.database.update(TABLE, {"resource": info["resource"], "va_info": info["va_info"]},
                          [("uid", "=", info["uid"])])


def add_resource(world: World, uid: int, num: int) -> None:
    info = load(world, uid)
    info["resource"] += int(num)
    _save(world, info)


def add_decoration(world: World, uid: int, decoration_id: int) -> None:
    """``addDecorationId`` (using a decoration item)."""
    data = world.table("HORSE_DECORATION_ITEM").get(decoration_id)
    if data is None:
        raise RpcError("config", f"unknown decoration {decoration_id}")
    info = load(world, uid)
    va, suit = info["va_info"], int(data["suitid"])
    va["collection"].setdefault(suit, []).append(decoration_id)
    for kind in ("old_attr", "new_attr"):
        va["refreshinfo"][kind].setdefault(suit, {})[decoration_id] = []
    _save(world, info)


def _owned(world: World, info: dict[str, Any], decoration_id: Any) -> tuple[int, dict[str, Any]]:
    decoration_id = int(decoration_id)
    data = world.table("HORSE_DECORATION_ITEM").get(decoration_id)
    if data is None or decoration_id not in info["va_info"]["collection"].get(int(data["suitid"]), []):
        raise RpcError("fake", f"decoration {decoration_id} is not collected")
    return decoration_id, data


def _ids(value: Any) -> list[int]:
    if value is False or value is None:
        return []
    return [int(v) for v in _dict(value).values()]


@rpc("horsedecoration.getInfo")
def get_info(session: Session) -> dict[str, Any]:
    info = load(session.world, _uid(session))
    return {"resource": info["resource"], "va_info": info["va_info"]}


@rpc("horsedecoration.setSuit")
def set_suit(session: Session, decoration_id: Any) -> str:
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    decoration_id, data = _owned(world, info, decoration_id)
    info["va_info"]["suitposition"][int(data["position"])]["itemid"] = decoration_id
    _save(world, info)
    return "ok"


@rpc("horsedecoration.reinforce")
def reinforce(session: Session, pos: Any, *_: Any) -> str:
    """Level a slot (the client also sends the level it shows)."""
    world, uid, pos = session.world, _uid(session), int(pos)
    info = load(world, uid)
    if pos not in POSITIONS:
        raise RpcError("fake", f"no slot {pos}")
    slot = info["va_info"]["suitposition"][pos]
    if slot["level"] >= len(REINFORCE_COST) or info["resource"] < REINFORCE_COST[slot["level"]]:
        raise RpcError("fake", "cannot level this slot")
    info["resource"] -= REINFORCE_COST[slot["level"]]
    slot["level"] += 1
    _save(world, info)
    return "ok"


def _star(world: World, limit: int) -> int:
    weights = list(_dict(world.table("HORSE_DECORATION_STAR")["weight"]).values())[:limit]
    return int(random.choices(weights, [int(w["weight"]) for w in weights])[0]["key"])


@rpc("horsedecoration.refresh")
def refresh(session: Session, decoration_id: Any, lock_ids: Any = False) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    decoration_id, data = _owned(world, info, decoration_id)
    suit, locks = int(data["suitid"]), _ids(lock_ids)
    old = info["va_info"]["refreshinfo"]["old_attr"].get(suit, {}).get(decoration_id, [])
    if any(lock not in {int(a["id"]) for a in old} for lock in locks):
        raise RpcError("fake", "only kept attributes can be locked")
    if info["resource"] < int(data["expend"]):
        raise RpcError("fake", "not enough decoration crystals")
    free = [a for a in AFFIXES if a not in locks]
    drawn = []
    for _ in range(int(data["number"])):
        affix = random.choice(free)
        free.remove(affix)
        drawn.append({"id": affix, "star": _star(world, int(data["numberlimit"]))})
    the_bag = bag.Bag(world, uid)
    if locks:
        stones = min(the_bag.item_num_by_template(LOCK_STONE), len(locks))
        gold = (len(locks) - stones) * LOCK_GOLD
        if gold and not user.add_resource(world, uid, "gold_num", -gold):
            raise RpcError("fake", "not enough gold")
        if stones and not the_bag.delete_by_template(LOCK_STONE, stones):
            raise RpcError("fake", "lock stones missing")
        for index, attr in enumerate(old):
            if int(attr["id"]) in locks and index < len(drawn):
                drawn[index] = attr
    info["va_info"]["refreshinfo"]["new_attr"].setdefault(suit, {})[decoration_id] = drawn
    info["resource"] -= int(data["expend"])
    _save(world, info)
    return {"success": "ok", "curgold": int(user.get_fields(world, uid, ["gold_num"])["gold_num"]),
            "baginfo": the_bag.update(), "refreshinfo": drawn}


@rpc("horsedecoration.replace")
def replace(session: Session, decoration_id: Any) -> dict[str, str]:
    """Keep the last draw."""
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    decoration_id, data = _owned(world, info, decoration_id)
    attrs = info["va_info"]["refreshinfo"]
    suit = int(data["suitid"])
    drawn = attrs["new_attr"].get(suit, {}).get(decoration_id)
    if not drawn:
        raise RpcError("fake", "nothing drawn")
    attrs["old_attr"].setdefault(suit, {})[decoration_id] = drawn
    attrs["new_attr"][suit][decoration_id] = []
    _save(world, info)
    return {"success": "ok"}


@rpc("horsedecoration.transfer")
def transfer(session: Session, kind: Any, old_id: Any, new_id: Any) -> dict[str, Any]:
    """Move one decoration's kept attributes to another."""
    world, uid, kind = session.world, _uid(session), int(kind)
    info = load(world, uid)
    old_id, old_data = _owned(world, info, old_id)
    new_id, new_data = _owned(world, info, new_id)
    if old_id == new_id:
        raise RpcError("fake", "the same decoration")
    result: dict[str, Any] = {}
    if kind == TRANSFER_BY_ITEM:
        the_bag = bag.Bag(world, uid)
        if not the_bag.delete_by_template(TRANSFER_ITEM, 1):
            raise RpcError("fake", "no transfer item")
        result["baginfo"] = the_bag.update()
    elif kind == TRANSFER_BY_GOLD:
        if not user.add_resource(world, uid, "gold_num", -TRANSFER_GOLD):
            raise RpcError("fake", "not enough gold")
        result["curgold"] = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    else:
        raise RpcError("fake", f"unknown transfer {kind}")
    old = info["va_info"]["refreshinfo"]["old_attr"]
    old.setdefault(int(new_data["suitid"]), {})[new_id] = old.get(int(old_data["suitid"]), {}).get(old_id, [])
    old.setdefault(int(old_data["suitid"]), {})[old_id] = []
    _save(world, info)
    return result
