"""Formations (``rpcfw/module/formation``): where the heroes stand in a fight, and each formation's level bonus.

A formation has nine slots; ``FORMATION[fid].order`` lists the slots in the order they open and ``needScFmtLevel``
the formation level each one needs. The main character must stand in every formation, once.
"""

from __future__ import annotations

from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World

#: ``FormationConf::INIT_FOR_ID``
INIT_FORMATION_ID = 10001
TABLE = "t_hero_formation"
#: ``FormationDef::$HERO_FORMATION_FIELDS``
FIELDS = ["fid", "level", *(f"hid{i}" for i in range(1, 10)), "layer"]
KEYS = [f"hid{i}" for i in range(1, 10)]
#: ``SwitchDef::FOR_LV_UP`` / ``FORMATION_EVOLUTION``
SWITCH_LEVEL_UP, SWITCH_EVOLUTION = 38, 51
#: ``FormationDef::$EVOLUTION_ITEM_NEED_NUM`` / ``$EVOLUTION_EXPERIENCE_NEED_NUM`` (by current layer), and the item.
EVOLUTION_ITEMS = [1, 1, 2, 2, 2, 2, 2, 2, 2, 2, 3, 3, 3, 4, 4, 4, 5, 5, 6, 6, 7, 7, 7, 7, 7, 8, 8, 8, 9, 9, 9, 10, 10,
                   10, 10]
EVOLUTION_EXPERIENCE = [10000, 10000, *[20000] * 8, 30000, 30000, 30000, 40000, 40000, 40000, 50000, 50000, 60000,
                        60000, 70000, 70000, 70000, 80000, 80000, 80000, 90000, 90000, 90000, 100000, 100000, 100000,
                        110000, 110000, 110000]
EVOLUTION_ITEM_TID = 120018


def add_new_formation(world: World, uid: int, fid: int, hid: int) -> dict[str, Any]:
    """``FormationLogic::addNewFormation``: an empty formation with ``hid`` at the formation's start slot."""
    row: dict[str, Any] = {"uid": uid, "fid": fid, "level": 1}
    row.update({f"hid{i}": 0 for i in range(1, 10)})
    row[world.table("FORMATION")[fid]["init_pos"]] = hid
    world.database.insert(TABLE, row)
    return row


def all_formations(world: World, uid: int) -> dict[int, dict[str, Any]]:
    """``FormationLogic::getAllFormation`` (creates the first formation if there is none)."""
    from . import hero

    rows = world.database.select(TABLE, FIELDS, [("uid", "=", uid)])
    if not rows:
        add_new_formation(world, uid, INIT_FORMATION_ID, int(hero.master_row(world, uid)["hid"]))
        rows = world.database.select(TABLE, FIELDS, [("uid", "=", uid)])
    return {int(r["fid"]): r for r in rows}


def open_slots(world: World, fid: int, level: int) -> list[int]:
    """``getPosByFidLevel``: the slots open at a formation level."""
    data = world.table("FORMATION").get(fid)
    if data is None:
        raise RpcError("fake", f"no formation {fid}")
    count = 0
    for need in _values(data["needScFmtLevel"]):
        if level < int(need):
            break
        count += 1
    order = _values(data["order"])
    return [int(order[i]) for i in range(count)]


def open_new_formations(world: World, uid: int, boat_level: int) -> dict[int, dict[str, Any]]:
    """``openNewFormation``: the formations the main ship's level unlocks (called by the sailboat module)."""
    from . import hero

    have = all_formations(world, uid)
    master = int(hero.master_row(world, uid)["hid"])
    for fid, data in world.table("FORMATION").items():
        if "open_lv" in data and int(data["open_lv"]) <= boat_level and int(fid) not in have:
            add_new_formation(world, uid, int(fid), master)
    return all_formations(world, uid)


def _values(value: Any) -> list[Any]:
    return list(value.values()) if isinstance(value, dict) else list(value or [])


def change_formation(session: Session, fid: int, formation: Any) -> None:
    """``changeCurFormation``: place the heroes. Only open slots; recruited heroes; each hero once (the check skips
    the last slot, as in rpcfw); the main character exactly once."""
    from . import hero, task

    world, uid = session.world, session.uid
    assert uid is not None
    formations = all_formations(world, uid)
    if fid not in formations:
        raise RpcError("fake", f"formation {fid} not owned")
    slots = open_slots(world, fid, int(formations[fid]["level"]))
    hids = [int(h or 0) for h in _values(formation)] if isinstance(formation, (dict, list, tuple)) else []
    if len(hids) != 9:
        raise RpcError("fake", "a formation has nine slots")
    master = int(hero.master_row(world, uid)["hid"])
    count = masters = 0
    for slot, hid in enumerate(hids):
        if not hid:
            continue
        if slot not in slots:
            raise RpcError("fake", f"slot {slot} is not open")
        row = hero.get_row(world, hid)
        if row is None or int(row["uid"]) != uid or int(row["status"]) != hero.STATUS_RECRUIT:
            raise RpcError("fake", f"hero {hid} is not recruited")
        count += 1
        if any(hids[i] == hid and i != slot for i in range(8)):
            raise RpcError("fake", f"hero {hid} placed twice")
        if hid == master:
            masters += 1
    if count == 0 or masters != 1:
        raise RpcError("fake", "the main character must stand in the formation once")
    world.database.update(TABLE, dict(zip(KEYS, hids, strict=True)), [("uid", "=", uid), ("fid", "=", fid)])
    if count > 1:
        task.notify_operate(world, uid, task.OPERATE_FORMATION)


@rpc("formation.getAllFormation")
def get_all_formation(session: Session) -> dict[str, Any]:
    """``Formation::getAllFormation``: the formations twice (``bench_id`` and ``info``), as rpcfw answered."""
    assert session.uid is not None
    formations = all_formations(session.world, session.uid)
    return {"bench_id": formations, "info": formations, "attr": {"now": [], "add": []}}


@rpc("formation.getFormationInfoByID")
def get_formation_info_by_id(session: Session, fid: Any) -> dict[str, Any] | bool:
    assert session.uid is not None
    return all_formations(session.world, session.uid).get(int(fid), False)


@rpc("formation.changeCurFormation")
def change_cur_formation(session: Session, fid: Any, formation: Any) -> str:
    change_formation(session, int(fid), formation)
    return "ok"


@rpc("formation.setCurFormation")
def set_cur_formation(session: Session, fid: Any, formation: Any) -> str:
    """Place the heroes and fight with this formation from now on."""
    change_formation(session, int(fid), formation)
    session.world.database.update("t_user", {"cur_formation": int(fid)}, [("uid", "=", session.uid)])
    return "ok"


@rpc("formation.plusFormationLv")
def plus_formation_lv(session: Session, fid: Any) -> int | str:
    """Level a formation up with experience (``ST_LV`` of its ``cost_id``), up to the main character's level."""
    from . import switch, task, user

    world, uid = session.world, session.uid
    assert uid is not None
    fid = int(fid)
    if not switch.is_open(world, uid, SWITCH_LEVEL_UP):
        raise RpcError("fake", "formation levels are locked")
    formations = all_formations(world, uid)
    if fid not in formations:
        raise RpcError("fake", f"formation {fid} not owned")
    level = int(formations[fid]["level"]) + 1
    cost = world.table("ST_LV")[int(world.table("FORMATION")[fid]["cost_id"])][level]
    experience = int(user.get_fields(world, uid, ["experience_num"])["experience_num"])
    if user.master_level(world, uid) < int(cost["cabin_lv"]) or experience < int(cost["experience"]):
        return "err"
    world.database.update(TABLE, {"level": level}, [("uid", "=", uid), ("fid", "=", fid)])
    task.notify_operate(world, uid, task.OPERATE_FORMATION_LV)
    user.add_resource(world, uid, "experience_num", -int(cost["experience"]))
    from . import achievements

    achievements.notify(world, uid, achievements.FORMATION_LEVEL, level)
    return level


@rpc("formation.evolution")
def evolution(session: Session, fid: Any) -> Any:
    """Raise a formation's layer with experience and items 120018."""
    from . import bag, switch, user

    world, uid = session.world, session.uid
    assert uid is not None
    fid = int(fid)
    if not switch.is_open(world, uid, SWITCH_EVOLUTION):
        raise RpcError("fake", "formation evolution is locked")
    formations = all_formations(world, uid)
    if fid not in formations:
        raise RpcError("fake", f"formation {fid} not owned")
    layer = int(formations[fid]["layer"] or 0)
    the_bag = bag.Bag(world, uid)
    experience = int(user.get_fields(world, uid, ["experience_num"])["experience_num"])
    items = the_bag.item_num_by_template(EVOLUTION_ITEM_TID)
    if experience < EVOLUTION_EXPERIENCE[layer] or items < EVOLUTION_ITEMS[layer]:
        return "err"
    user.add_resource(world, uid, "experience_num", -EVOLUTION_EXPERIENCE[layer])
    the_bag.delete_by_template(EVOLUTION_ITEM_TID, EVOLUTION_ITEMS[layer])
    world.database.update(TABLE, {"layer": layer + 1}, [("uid", "=", uid), ("fid", "=", fid)])
    return the_bag.update()


@rpc("formation.refreshAttr")
def refresh_attr(session: Session, fid: Any) -> dict[Any, Any]:
    """A stub in rpcfw too: always the same answer."""
    return {"attr": {"add": [601, 701, 801]}, 0: "bag"}
