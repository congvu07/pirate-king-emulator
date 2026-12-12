"""The main ship (``rpcfw/module/sailboat``): its cabins, the building queues that upgrade them, refits and
ship equipment.

The ship is created the first time it is asked for once switch 6 (BOAT) is open: refit 1, no cabin, one free
building queue; the captain's room row (``t_captain``) is created with it. Cabins open one by one
(``openNewCabin``, each behind its own switch) and are upgraded (``upgradeCabinLv``) up to the main character's
level for ``CABIN_LV[cabin][level]``'s belly, gold and experience. An upgrade puts its ``time`` on the first free
building queue; a queue busy with 24 hours or more (🧪 4 hours in rpcfw) is closed until its time runs out (or one
gold per started 10 minutes clears it). 🧪 A queue's wait never goes past 24 hours.
More queues cost gold (``VIP.builder_open_gold``).

Opening the research room opens its first technologies (``sci_tech.open_new``); ship skills need the main
character's level for their number and technology 10001's level for each (``BOAT.skill_num``, ``skill_lv``).
The pet cabin's upgrades open pet training slots (``pet.open_train_slot``).
"""

from __future__ import annotations

import math
import time
from typing import Any

from ..protocol.amf3 import PhpArray
from ..rpc import RpcError, Session, rpc
from ..world import World
from . import bag, item, switch, task, user

TABLE = "t_sailboat"
FIELDS = ["uid", "boat_type", "cannon_item_id", "wallpiece_item_id", "figurehead_item_id", "sails_item_id",
          "armour_item_id", "va_boat_info", "status"]
NORMAL = 1

#: ``SailboatDef``: cabins
CAPTAIN_ROOM, KITCHEN, TRAIN_ROOM, PET_ROOM, TRADE_ROOM, SCI_TECH_ROOM, MEDICAL_ROOM, CASH_ROOM = range(1, 9)
SAILOR_01, SAILOR_02, SAILOR_03 = 9, 10, 11
#: ``SailboatDef``: equipment slots, the boat column each fills and the item ``arm_type`` it takes
CANNON_SLOT, WALLPIECE_SLOT, ARMOUR_SLOT, SAILS_SLOT, FIGUREHEAD_SLOT = 101, 102, 103, 104, 105
EQUIP_COLUMNS = {WALLPIECE_SLOT: "wallpiece_item_id", CANNON_SLOT: "cannon_item_id",
                 FIGUREHEAD_SLOT: "figurehead_item_id", SAILS_SLOT: "sails_item_id", ARMOUR_SLOT: "armour_item_id"}
EQUIP_ARM_TYPES = {CANNON_SLOT: 101, WALLPIECE_SLOT: 102, ARMOUR_SLOT: 103, SAILS_SLOT: 104, FIGUREHEAD_SLOT: 105}

#: ``SailboatConf``
BUILD_INIT_NUM = 1
REFIT_ID_01, REFIT_ID_04 = 1, 4
#: 🧪 rpcfw closed a queue once its wait reached 4 hours (14400), so at high levels every queue took one upgrade and
#: locked. Asked for: a queue takes upgrades until it is 24 hours ahead.
BUILDING_MAX_TIME = 86400
BUILDING_BUSY, BUILDING_FREE = "B", "F"
COIN_TIME = 600
#: 🧪 Not in rpcfw: a queue's wait never goes past 24 hours (the upgrade that fills it is shortened to fit).
BUILDING_CAP = 86400
#: ``BagDef::BAG_INVALID_BAG_ID``
INVALID_GID = 0
SKILL_TECH = 10001

#: ``SwitchDef``
SWITCH_BOAT, SWITCH_TRAIN, SWITCH_MEDICAL, SWITCH_RESEARCH, SWITCH_PET = 6, 9, 10, 12, 16
SWITCH_SECOND_BOAT, SWITCH_GOLD_BARN, SWITCH_THIRD_BOAT, SWITCH_FORTH_BOAT, SWITCH_KITCHEN = 30, 32, 33, 34, 36

#: ``TaskOperateType``
OPERATE_UPGRADE_BUILDING, OPERATE_BOAT_UPGRADE = 5, 22
#: ``openNewCabin``: the switch each cabin needs, and the quest operation opening it reports.
CABIN_OPENING = {
    CAPTAIN_ROOM: (SWITCH_BOAT, 29), KITCHEN: (SWITCH_KITCHEN, 34), TRAIN_ROOM: (SWITCH_TRAIN, 36),
    PET_ROOM: (SWITCH_PET, 33), TRADE_ROOM: (SWITCH_THIRD_BOAT, 37), SCI_TECH_ROOM: (SWITCH_RESEARCH, 32),
    MEDICAL_ROOM: (SWITCH_MEDICAL, 31), CASH_ROOM: (SWITCH_GOLD_BARN, 35), SAILOR_01: (SWITCH_BOAT, 30),
    SAILOR_02: (SWITCH_SECOND_BOAT, None), SAILOR_03: (SWITCH_THIRD_BOAT, None),
}
#: ``refittingSailboat``: the switch the next refit needs.
REFIT_SWITCHES = {2: SWITCH_SECOND_BOAT, 3: SWITCH_THIRD_BOAT, 4: SWITCH_FORTH_BOAT}
#: ``CompleteCondition::$specialFunc``: quest operations that count as done while the cabin is open.
OPERATE_CABINS = {32: SCI_TECH_ROOM, 33: PET_ROOM, 34: KITCHEN, 35: CASH_ROOM, 36: TRAIN_ROOM, 37: TRADE_ROOM,
                  29: CAPTAIN_ROOM, 30: SAILOR_01, 31: MEDICAL_ROOM}


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _adjust_builders(boat: dict[str, Any], now: int) -> None:
    """``MyBoat::adjustBuilderTime``: a queue whose time has run out is free again."""
    for builder in boat["va_boat_info"]["list_info"]:
        builder["endtime"] = min(int(builder["endtime"]), now + BUILDING_CAP)  # stored waits too (🧪 cap)
        if builder["endtime"] <= now and builder["state"] != BUILDING_FREE:
            builder["state"], builder["endtime"] = BUILDING_FREE, now


def _normalise(boat: dict[str, Any]) -> dict[str, Any]:
    va = dict(boat["va_boat_info"] or {})
    cabins = va.get("cabin_id_lv") or {}
    va["cabin_id_lv"] = {int(k): dict(v) for k, v in cabins.items()} if isinstance(cabins, dict) else {}
    builders = va.get("list_info") or []
    va["list_info"] = [dict(b) for b in (builders.values() if isinstance(builders, dict) else builders)]
    for key in ("all_design", "now_design"):
        value = va.get(key) or {}
        va[key] = {int(k): v for k, v in value.items()} if isinstance(value, dict) else {}
    skills = va.get("now_skill") or []
    va["now_skill"] = list(skills.values()) if isinstance(skills, dict) else list(skills)
    boat["va_boat_info"] = va
    return boat


def stored_boat(world: World, uid: int) -> dict[str, Any] | None:
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid), ("status", "!=", 0)])
    return _normalise(row) if row else None


def boat(world: World, uid: int, now: int | None = None) -> dict[str, Any]:
    """``SailboatInfo::getInstance()->getBoatInfo()``: the ship, created when switch 6 is open (``addNewBoat``,
    which also creates the captain's room row); refused before that."""
    now = int(time.time()) if now is None else now
    row = stored_boat(world, uid)
    if row is None:
        if not switch.is_open(world, uid, SWITCH_BOAT):
            raise RpcError("fake", "the ship is not open yet")
        row = {
            "uid": uid, "boat_type": REFIT_ID_01, "wallpiece_item_id": 0, "cannon_item_id": 0,
            "figurehead_item_id": 0, "sails_item_id": 0, "armour_item_id": 0,
            "va_boat_info": {"cabin_id_lv": {}, "list_info": [{"state": BUILDING_FREE, "endtime": now}
                                                              for _ in range(BUILD_INIT_NUM)],
                             "all_design": {}, "now_design": {}, "now_skill": []},
            "status": NORMAL,
        }
        world.database.insert(TABLE, row)
        add_captain(world, uid, now)
        row = _normalise(row)
    _adjust_builders(row, now)
    return row


def add_captain(world: World, uid: int, now: int) -> None:
    """``CaptainDao::addNewCaptainInfo``: the captain's room starts with a full day of sailing."""
    if world.database.select_one("t_captain", ["uid"], [("uid", "=", uid)]) is not None:
        return
    world.database.insert("t_captain", {
        "uid": uid, "sail_times": int(world.table("CAPTAIN_ROOM")["sail_times_max"]), "sail_date": now,
        "cd_time": 0, "fatigue": 0, "gold_sail_times": 0, "gold_sail_date": 0, "question_id": 0,
        "va_sail_info": {"question_ids": []}, "status": NORMAL})


def save(world: World, row: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: v for k, v in row.items() if k != "uid"}, [("uid", "=", row["uid"])])


def cabin_level(world: World, uid: int, cabin: int) -> int:
    """``Sailboat::getCabinLv``: 0 for a closed cabin (and when there is no ship yet)."""
    row = stored_boat(world, uid)
    if row is None:
        return 0
    return int(row["va_boat_info"]["cabin_id_lv"].get(cabin, {}).get("level", 0))


def is_cabin_open(world: World, uid: int, cabin: int) -> bool:
    """``EnSailboat::isCabinOpen``"""
    row = stored_boat(world, uid)
    return row is not None and cabin in row["va_boat_info"]["cabin_id_lv"]


def all_item_info(world: World, row: dict[str, Any]) -> dict[str, Any]:
    """``SailboatLogic::getAllItemInfo``: each equipment column's item (an empty list for an empty slot)."""
    result: dict[str, Any] = {}
    for column in EQUIP_COLUMNS.values():
        item_id = int(row[column])
        stored = item.get(world, item_id) if item_id else None
        result[column] = item.info(world, stored) if stored else []
    return result


def _builder_free(row: dict[str, Any]) -> bool:
    return any(b["state"] == BUILDING_FREE for b in row["va_boat_info"]["list_info"])


def _add_build_time(row: dict[str, Any], seconds: int, now: int) -> None:
    """``SailboatInfo::updateBuilderInfo``: the first free queue takes the time; it closes at 24 hours ahead (🧪)."""
    for builder in row["va_boat_info"]["list_info"]:
        if builder["state"] == BUILDING_FREE:
            builder["endtime"] = min(max(int(builder["endtime"]), now) + seconds, now + BUILDING_CAP)
            if builder["endtime"] >= now + BUILDING_MAX_TIME:
                builder["state"] = BUILDING_BUSY
            return
        if builder["state"] != BUILDING_BUSY:
            raise RpcError("fake", f"bad building queue state {builder['state']!r}")


def _pay(world: World, uid: int, belly: int, gold: int, experience: int) -> None:
    for column, amount in (("belly_num", belly), ("gold_num", gold), ("experience_num", experience)):
        if amount and not user.add_resource(world, uid, column, -amount):
            raise RpcError("fake", f"not enough {column}")


def _reply(world: World, row: dict[str, Any]) -> dict[str, Any]:
    """The ship as the client reads it. ``ShipData`` stores ``all_design``, ``now_design`` and ``now_skill`` in
    ``Array`` fields: they must be AMF arrays (rpcfw's PHP arrays), never objects, or the ship data fails to load
    and the ship screen stays black."""
    va = dict(row["va_boat_info"])
    for key in ("all_design", "now_design", "now_skill"):
        value = va[key]
        va[key] = PhpArray(value if isinstance(value, dict) else enumerate(value))
    return {"boat": {**row, "va_boat_info": va}, "item": all_item_info(world, row)}


# -- RPC methods ----------------------------------------------------------------------------------------------------
@rpc("sailboat.getBoatInfo")
def get_boat_info(session: Session) -> dict[str, Any]:
    row = boat(session.world, _uid(session))
    save(session.world, row)
    return _reply(session.world, row)


@rpc("sailboat.getBoatInfoByID")
def get_boat_info_by_id(session: Session, uid: Any) -> dict[str, Any]:
    """Another character's ship (``EnSailboat::getUserBoat``); one's own is empty until switch 6 opens."""
    world, target = session.world, int(uid)
    if target == _uid(session):
        row: dict[str, Any] | None = boat(world, target) if switch.is_open(world, target, SWITCH_BOAT) else None
    else:
        row = stored_boat(world, target)
    if not row:
        raise RpcError("fake", f"user {target} has no ship")
    return _reply(world, row)


@rpc("sailboat.getBuildListStatus")
def get_build_list_status(session: Session) -> list[dict[str, Any]]:
    row = boat(session.world, _uid(session))
    save(session.world, row)
    return list(row["va_boat_info"]["list_info"])


@rpc("sailboat.upgradeCabinLv")
def upgrade_cabin_lv(session: Session, room_id: Any) -> Any:
    """One level more for an open cabin, below the main character's level, on a free building queue."""
    world, uid = session.world, _uid(session)
    room, now = int(room_id), int(time.time())
    row = boat(world, uid, now)
    cabins = row["va_boat_info"]["cabin_id_lv"]
    if room not in cabins:
        raise RpcError("fake", f"cabin {room} is not open")
    level = int(cabins[room]["level"])
    if user.master_level(world, uid) <= level or not _builder_free(row):
        return "err"
    # Past the table's last level rpcfw read nothing, which cost nothing.
    cost = (world.table("CABIN_LV").get(room) or {}).get(level + 1) or {}
    have = user.get_fields(world, uid, ["belly_num", "experience_num", "gold_num"])
    belly, experience, gold = (int(cost.get(k) or 0) for k in ("belly", "experience", "gold"))
    if int(have["belly_num"]) < belly or int(have["experience_num"]) < experience or int(have["gold_num"]) < gold:
        return "err"
    cabins[room]["level"] = level + 1
    _add_build_time(row, int(cost.get("time") or 0), now)
    _pay(world, uid, belly, gold, experience)
    if room == PET_ROOM:
        from . import pet

        pet.open_train_slot(world, uid, level + 1)
    task.notify_operate(world, uid, OPERATE_UPGRADE_BUILDING)
    save(world, row)
    from . import achievements

    achievements.notify(world, uid, achievements.CABIN_LEVEL, level + 1)
    return list(row["va_boat_info"]["list_info"])


@rpc("sailboat.clearCDByGold")
def clear_cd_by_gold(session: Session, list_id: Any) -> Any:
    """Finish a building queue's wait: one gold per started 10 minutes."""
    world, uid = session.world, _uid(session)
    now = int(time.time())
    row = boat(world, uid, now)
    builders = row["va_boat_info"]["list_info"]
    index = int(list_id)
    if not 0 <= index < len(builders):
        raise RpcError("fake", f"no building queue {list_id}")
    gold = math.ceil((int(builders[index]["endtime"]) - now) / COIN_TIME)
    if gold <= 0:
        return 0
    if not user.add_resource(world, uid, "gold_num", -gold):
        return "err"
    builders[index].update(endtime=now, state=BUILDING_FREE)
    save(world, row)
    return gold


@rpc("sailboat.addNewBuildList")
def add_new_build_list(session: Session) -> str:
    """Buy one more building queue, at the VIP level's price."""
    world, uid = session.world, _uid(session)
    row = boat(world, uid)
    builders = row["va_boat_info"]["list_info"]
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    price = (world.table("VIP")[vip].get("builder_open_gold") or {}).get(len(builders) + 1)
    if not price:
        return "err"
    if not user.add_resource(world, uid, "gold_num", -int(price["gold"])):
        return "err"
    builders.append({"state": BUILDING_FREE, "endtime": 0})
    save(world, row)
    return "ok"


@rpc("sailboat.openNewCabin")
def open_new_cabin(session: Session, cabin_id: Any) -> str:
    """Open a cabin at level 1 once its switch is open."""
    world, uid = session.world, _uid(session)
    cabin = int(cabin_id)
    row = boat(world, uid)
    cabins = row["va_boat_info"]["cabin_id_lv"]
    if cabins.get(cabin) or cabin not in CABIN_OPENING:
        raise RpcError("fake", f"cabin {cabin} cannot be opened")
    needed, operate = CABIN_OPENING[cabin]
    if not switch.is_open(world, uid, needed):
        raise RpcError("fake", f"cabin {cabin} needs switch {needed}")
    if operate is not None:
        task.notify_operate(world, uid, operate)
    cabins[cabin] = {"level": 1}
    save(world, row)
    if cabin == SCI_TECH_ROOM:
        from . import sci_tech

        sci_tech.open_new(world, uid, int(world.table("SCITECH_ROOM")["init_lv"]))
    return "ok"


@rpc("sailboat.refittingSailboat")
def refitting_sailboat(session: Session, refit_id: Any) -> str:
    """Refit the ship into the next model (1 to 4, each behind its switch), for the model's ``worth`` price."""
    world, uid = session.world, _uid(session)
    refit = int(refit_id)
    model = world.table("BOAT").get(refit)
    if not model:
        raise RpcError("fake", f"no ship model {refit}")
    row = boat(world, uid)
    current = int(row["boat_type"])
    if current == refit or (refit <= REFIT_ID_04 and current != refit - 1):
        raise RpcError("fake", f"cannot refit ship {current} into {refit}")
    if refit in REFIT_SWITCHES and current == refit - 1 and not switch.is_open(world, uid, REFIT_SWITCHES[refit]):
        raise RpcError("fake", f"refit {refit} is not open")
    row["boat_type"] = refit
    _pay(world, uid, int(model.get("worth_belly") or 0), int(model.get("worth_gold") or 0), 0)
    save(world, row)
    task.notify_operate(world, uid, OPERATE_BOAT_UPGRADE)
    return "ok"


@rpc("sailboat.openRefitAbility")
def open_refit_ability(session: Session, refit_id: Any) -> str:
    """Learn a ship design (rpcfw's level, gold and prestige checks were commented out)."""
    world, uid = session.world, _uid(session)
    refit = int(refit_id)
    model = world.table("BOAT").get(refit)
    if not model:
        raise RpcError("fake", f"no ship model {refit}")
    row = boat(world, uid)
    row["va_boat_info"]["all_design"][refit] = True
    row["va_boat_info"]["now_design"][refit] = True
    _pay(world, uid, int(model.get("worth_belly") or 0), int(model.get("worth_gold") or 0), 0)
    save(world, row)
    return "ok"


@rpc("sailboat.equipItem")
def equip_item(session: Session, item_id: Any, place_id: Any) -> dict[str, Any]:
    """Fit a ship equipment item from the bag; what was in the slot goes back to the bag."""
    world, uid = session.world, _uid(session)
    place, new_id = int(place_id), int(item_id)
    failed = {"add_success": False, "gid": INVALID_GID}
    if place not in EQUIP_COLUMNS:
        raise RpcError("fake", f"bad ship slot {place}")
    the_bag = bag.Bag(world, uid)
    if not the_bag.grid_id(new_id):
        return failed
    stored = item.get(world, new_id)
    if stored is None or item.item_type(world, stored["item_template_id"]) != item.BOATARM:
        return failed
    if int(item.attr(world, stored["item_template_id"], "arm_type") or 0) != EQUIP_ARM_TYPES[place]:
        return failed
    if not the_bag.remove_item(new_id):
        return failed
    row = boat(world, uid)
    old_id = int(row[EQUIP_COLUMNS[place]])
    if old_id and not the_bag.add_item(old_id):
        return failed
    row[EQUIP_COLUMNS[place]] = new_id
    save(world, row)
    changed = the_bag.update()
    return {"add_success": True, "gid": int(min(changed)) if changed else INVALID_GID}


@rpc("sailboat.removeItem")
def remove_item(session: Session, place_id: Any) -> dict[str, Any]:
    """Take a ship equipment item back into the bag."""
    world, uid = session.world, _uid(session)
    place = int(place_id)
    row = boat(world, uid)
    column = EQUIP_COLUMNS.get(place)
    if column is None or not int(row[column]):
        return {"remove_success": False}
    the_bag = bag.Bag(world, uid)
    if not the_bag.add_item(int(row[column])):
        return {"remove_success": False}
    row[column] = item.NO_ITEM
    save(world, row)
    changed = the_bag.update()
    return {"remove_success": True, "gid": int(next(iter(changed))) if changed else INVALID_GID}


@rpc("sailboat.equipSkill")
def equip_skill(session: Session, skill_ids: Any) -> str:
    """Equip the ship's skills: as many as the main character's level allows (``BOAT.skill_num``), each needing
    technology 10001 at its ``skill_lv``. 🧪 rpcfw let a skill missing from ``skill_lv`` through; refused here."""
    from . import sci_tech

    world, uid = session.world, _uid(session)
    skills = [int(s) for s in (skill_ids.values() if isinstance(skill_ids, dict) else skill_ids or [])]
    row = boat(world, uid)
    model = world.table("BOAT")[int(row["boat_type"])]
    need = (model.get("skill_num") or {}).get(len(skills))
    if need is None or user.master_level(world, uid) < int(need):
        raise RpcError("fake", f"{len(skills)} ship skills need a higher level")
    level = sci_tech.tech_level(world, uid, SKILL_TECH)
    if level is None:
        raise RpcError("fake", f"technology {SKILL_TECH} is not open")
    skill_lv = {int(k): int(v) for k, v in (model.get("skill_lv") or {}).items()}
    for skill in skills:
        if skill not in skill_lv or level < skill_lv[skill]:
            raise RpcError("fake", f"ship skill {skill} needs technology level {skill_lv.get(skill)}")
    row["va_boat_info"]["now_skill"] = skills
    save(world, row)
    return "ok"
