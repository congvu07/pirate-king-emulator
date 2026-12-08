"""Devil fruits on heroes and at the forge (``HeroObj::add/removeDaimonApple``, ``openDaimonAppleByItem``;
``Forge::daimonAppleFuse``, ``daimonAppleFuseAll``, ``daimonAppleLevelUpByExp``).

* A fruit goes from the bag into an open, empty slot. Taking it out is allowed if the fruit's ``daimonapple_erasure``
  says so, for its erasure items (1), belly (2) or gold (3). A slot opens with ``devilFruitPos`` × item 120017.
* Fusing feeds a fruit to another of no better quality (its template ``exp`` plus its gathered experience);
  ``daimonAppleFuseAll`` feeds every level-0 fruit in the bag of lower quality, below purple. Experience past the
  top level goes to the devil fruit factory's fruit experience, which ``daimonAppleLevelUpByExp`` pours back.

🧪 rpcfw took a fruit out for free for any other payment type, and its fusing overflow added an array to a number
(failing); here other types are refused and the overflow is added to the factory's experience. The top level's
experience leaves out the table's ``max`` entry.
"""

from __future__ import annotations

from typing import Any

from ..rpc import Session, rpc
from ..world import World
from . import apple_factory, bag, hero, item, user

#: ``CreatureInfoKey::devilFruitPos``; the item opening a slot
CREATURE_DEVIL_FRUIT_POS = 134
OPEN_SLOT_ITEM = 120017
QUALITY_PURPLE = 6
REMOVE_BY_ITEM, REMOVE_BY_BELLY, REMOVE_BY_GOLD = 1, 2, 3


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _fruit(world: World, item_id: Any) -> dict[str, Any] | None:
    row = item.get(world, int(item_id))
    if row is None or item.item_type(world, int(row["item_template_id"])) != item.DAIMONAPPLE:
        return None
    return row


def _attr(world: World, row: dict[str, Any], name: str) -> Any:
    return item.attr(world, int(row["item_template_id"]), name)


def _exp(row: dict[str, Any]) -> int:
    return int((row["va_item_text"] or {}).get("exp") or 0)


def _max_level(world: World, row: dict[str, Any]) -> int:
    return int(_attr(world, row, "max_level") or 0)


def max_level_exp(world: World, row: dict[str, Any]) -> int:
    """``DaimonApple::getMaxLevelExp``: the experience of the top level."""
    table = world.table("EXPERIENCE_LEVEL_UP")[int(_attr(world, row, "level_table"))]
    top = _max_level(world, row)
    return sum(int(v) for k, v in table.items() if isinstance(k, int) and k <= top)


def _set_exp(world: World, row: dict[str, Any], exp: int) -> None:
    text = dict(row["va_item_text"] or {})
    text["exp"] = exp
    row["va_item_text"] = text
    item.set_text(world, int(row["item_id"]), text)


def _feed(world: World, uid: int, row: dict[str, Any], exp: int) -> None:
    """Add experience up to the top level; the rest goes to the factory."""
    total, top = _exp(row) + exp, max_level_exp(world, row)
    if total > top:
        factory = apple_factory.load(world, uid)
        apple_factory.update(world, uid, exp=factory["apple_experience"] + total - top)
        total = top
    _set_exp(world, row, total)


def _fuse_exp(world: World, row: dict[str, Any]) -> int:
    return _exp(row) + int(_attr(world, row, "exp") or 0)


# -- hero slots -----------------------------------------------------------------------------------------------------
@rpc("hero.addDaimonApple")
def add_daimon_apple(session: Session, hid: Any, item_id: Any, pos: Any) -> bool:
    world, uid = session.world, _uid(session)
    row = hero.own_recruited(world, uid, int(hid))
    the_bag = bag.Bag(world, uid)
    if _fruit(world, item_id) is None or not the_bag.grid_id(int(item_id)):
        return False
    slots = {int(k): int(v) for k, v in dict(row["va_hero"].get("daimonApple") or {}).items()}
    if int(pos) not in slots or slots[int(pos)] != hero.NO_ITEM:
        return False
    the_bag.remove_item(int(item_id))
    the_bag.update()
    slots[int(pos)] = int(item_id)
    row["va_hero"]["daimonApple"] = slots
    hero.save(world, row)
    return True


@rpc("hero.removeDaimonApple")
@bag._failing_returns(lambda: {"remove_success": False})
def remove_daimon_apple(session: Session, hid: Any, pos: Any, kind: Any) -> dict[str, Any]:
    world, uid, pos, kind = session.world, _uid(session), int(pos), int(kind)
    refused: dict[str, Any] = {"remove_success": False}
    row = hero.own_recruited(world, uid, int(hid))
    slots = {int(k): int(v) for k, v in dict(row["va_hero"].get("daimonApple") or {}).items()}
    fruit = _fruit(world, slots.get(pos, hero.NO_ITEM)) if slots.get(pos) else None
    if fruit is None or not _attr(world, fruit, "daimonapple_erasure"):
        return refused
    the_bag = bag.Bag(world, uid)
    if kind == REMOVE_BY_ITEM:
        needs = dict(_attr(world, fruit, "daimonapple_erasure_items") or {})
        if not the_bag.delete_many_by_template(needs):
            raise bag._Failed
    elif kind == REMOVE_BY_BELLY:
        cost = int(_attr(world, fruit, "daimonapple_erasure_belly") or 0)
        if not user.add_resource(world, uid, "belly_num", -cost):
            raise bag._Failed
    elif kind == REMOVE_BY_GOLD:
        cost = int(_attr(world, fruit, "daimonapple_erasure_gold") or 0)
        if not user.add_resource(world, uid, "gold_num", -cost):
            raise bag._Failed
    else:
        return refused
    if not the_bag.add_item(int(fruit["item_id"])):
        raise bag._Failed
    slots[pos] = hero.NO_ITEM
    row["va_hero"]["daimonApple"] = slots
    hero.save(world, row)
    return {"remove_success": True, "bag_modify": the_bag.update()}


@rpc("hero.openDaimonAppleByItem")
def open_daimon_apple_by_item(session: Session, hid: Any, pos: Any) -> Any:
    world, uid, pos = session.world, _uid(session), int(pos)
    row = hero.own_recruited(world, uid, int(hid))
    need = (world.table("CREATURES")[int(row["htid"])].get(CREATURE_DEVIL_FRUIT_POS) or {}).get(pos)
    if not need:
        return None
    the_bag = bag.Bag(world, uid)
    if not the_bag.delete_by_template(OPEN_SLOT_ITEM, int(need[1])):
        return None
    slots = {int(k): int(v) for k, v in dict(row["va_hero"].get("daimonApple") or {}).items()}
    slots.setdefault(pos, hero.NO_ITEM)
    row["va_hero"]["daimonApple"] = slots
    hero.save(world, row)
    return {"ret": "ok", "grid": the_bag.update()}


# -- forge ----------------------------------------------------------------------------------------------------------
@rpc("forge.daimonAppleFuse")
def daimon_apple_fuse(session: Session, item_id: Any, fuse_item_id: Any) -> Any:
    world, uid = session.world, _uid(session)
    target, eaten = _fruit(world, item_id), _fruit(world, fuse_item_id)
    if target is None or eaten is None or int(item_id) == int(fuse_item_id):
        return False
    the_bag = bag.Bag(world, uid)
    if not the_bag.grid_id(int(fuse_item_id)):  # rpcfw did not check the target either
        return False
    if _max_level(world, target) <= item.daimonapple_level(world, target):
        return False
    if int(_attr(world, target, "item_quality")) < int(_attr(world, eaten, "item_quality")):
        return False
    exp = _fuse_exp(world, eaten)
    the_bag.delete_item(int(fuse_item_id))
    _feed(world, uid, target, exp)
    return {"fuse_success": "ok", "baginfo": the_bag.update()}


@rpc("forge.daimonAppleFuseAll")
def daimon_apple_fuse_all(session: Session, item_id: Any) -> Any:
    world, uid = session.world, _uid(session)
    target = _fruit(world, item_id)
    if target is None or item.daimonapple_level(world, target) >= _max_level(world, target):
        return False
    quality = int(_attr(world, target, "item_quality"))
    the_bag = bag.Bag(world, uid)
    exp = 0
    for fruit_id in the_bag.item_ids_by_type(item.DAIMONAPPLE):
        eaten = _fruit(world, fruit_id) if fruit_id != int(item_id) else None
        if eaten is None or item.daimonapple_level(world, eaten) > item.DAIMONAPPLE_MIN_LEVEL:
            continue
        eaten_quality = int(_attr(world, eaten, "item_quality"))
        if quality <= eaten_quality or eaten_quality >= QUALITY_PURPLE:
            continue
        exp += _fuse_exp(world, eaten)
        the_bag.delete_item(fruit_id)
    _feed(world, uid, target, exp)
    return {"fuse_success": True, "fuse_item": _exp(target), "bag_modify": the_bag.update()}


@rpc("forge.daimonAppleLevelUpByExp")
def daimon_apple_level_up_by_exp(session: Session, item_id: Any) -> Any:
    """Pour the factory's fruit experience into a fruit, up to its top level."""
    world, uid = session.world, _uid(session)
    target = _fruit(world, item_id)
    if target is None or item.daimonapple_level(world, target) >= _max_level(world, target):
        return False
    have = apple_factory.load(world, uid)["apple_experience"]
    cost = min(have, max_level_exp(world, target) - _exp(target))
    _set_exp(world, target, _exp(target) + cost)
    apple_factory.update(world, uid, exp=have - cost)
    return {"cost_exp": cost, "levelup_success": "ok", "baginfo": bag.Bag(world, uid).update()}


# -- the daimonApple module: fusing two fruits into a stronger one, splitting it back, moving experience ------------
#: ``DaimonApple::transfer``'s price; the item ``composite`` uses up (also bought with green souls)
TRANSFER_GOLD = 50
COMPOSITE_ITEM = 129305


def return_exp_kernel(world: World, uid: int, row: dict[str, Any]) -> None:
    """``DaimonApple::returnExpKernel``: a destroyed fruit's experience and gilding kernels go to the factory."""
    gild = int((row["va_item_text"] or {}).get("evo_level") or 0)
    kernels = sum(int(v) for k, v in dict(_attr(world, row, "fine_cost") or {}).items() if gild > int(k))
    factory = apple_factory.load(world, uid)
    apple_factory.update(world, uid, exp=factory["apple_experience"] + _fuse_exp(world, row),
                         kernel=factory["demon_kernel"] + kernels)


@rpc("daimonApple.getInfo")
def daimon_apple_info(session: Session) -> list[Any]:
    """rpcfw answered an empty array."""
    return []


@rpc("daimonApple.transfer")
@bag._failing_returns(lambda: {"transfer_success": "err"})
def transfer(session: Session, src: Any, des: Any) -> dict[str, Any]:
    """Move a fruit's experience to another for 50 gold (what passes the top level is lost, as in rpcfw)."""
    world, uid = session.world, _uid(session)
    source, target = _fruit(world, src), _fruit(world, des)
    if source is None or target is None or int(src) == int(des):
        return {"transfer_success": "err"}
    if not all(forge_belongs(world, uid, int(r["item_id"])) for r in (source, target)):
        return {"transfer_success": "err"}
    if not user.add_resource(world, uid, "gold_num", -TRANSFER_GOLD):
        raise bag._Failed
    _set_exp(world, target, min(_exp(target) + _exp(source), max_level_exp(world, target)))
    _set_exp(world, source, 0)
    return {"transfer_success": "ok", "olditeminfo": item.info(world, source), "newiteminfo": item.info(world, target)}


def forge_belongs(world: World, uid: int, item_id: int) -> bool:
    from . import forge

    return forge.item_belongs_to(world, uid, item_id)


@rpc("daimonApple.composite")
@bag._failing_returns(lambda: False)
def composite(session: Session, item_id1: Any, item_id2: Any, composite_id: Any) -> Any:
    """Two fruits (``DAIMONAPPLE_FUSE``'s ``apple1`` / ``apple2``), items 129305, belly and purple souls make
    ``fuseApple``. 🧪 The two fruits must be the recipe's and in the bag (rpcfw did not check)."""
    from . import soul

    world, uid = session.world, _uid(session)
    recipe = world.table("DAIMONAPPLE_FUSE").get(int(composite_id))
    first, second = _fruit(world, item_id1), _fruit(world, item_id2)
    if recipe is None or first is None or second is None or int(item_id1) == int(item_id2):
        return False
    if {int(first["item_template_id"]), int(second["item_template_id"])} != {int(recipe["apple1"]),
                                                                             int(recipe["apple2"])}:
        return False
    the_bag = bag.Bag(world, uid)
    if not (the_bag.delete_item(int(item_id1)) and the_bag.delete_item(int(item_id2))):
        raise bag._Failed
    (new_id,) = item.add(world, int(recipe["fuseApple"]))
    if not the_bag.add_item(new_id) or not the_bag.delete_by_template(COMPOSITE_ITEM, int(recipe["itemCost"])):
        raise bag._Failed
    if not user.add_resource(world, uid, "belly_num", -int(recipe["belly"])):
        raise bag._Failed
    souls = soul.load(world, uid)
    if souls["purple"] < int(recipe["soul"]):
        raise bag._Failed
    souls["purple"] -= int(recipe["soul"])
    soul.save(world, souls)
    row = item.get(world, new_id)
    assert row is not None
    return {"bag": the_bag.update(), "item": item.info(world, row)}


@rpc("daimonApple.split")
@bag._failing_returns(lambda: False)
def split(session: Session, item_id: Any) -> Any:
    """Split a fused fruit back into its two fruits (``DAIMONAPPLE_SPLIT``) for gold; its experience and gilding
    go to the factory. 🧪 rpcfw did not check that the gold was there or the fruit in the bag."""
    world, uid = session.world, _uid(session)
    row = _fruit(world, item_id)
    recipe = world.table("DAIMONAPPLE_SPLIT").get(int(row["item_template_id"])) if row else None
    the_bag = bag.Bag(world, uid)
    if row is None or recipe is None or not the_bag.grid_id(int(item_id)):
        return False
    if not user.add_resource(world, uid, "gold_num", -int(recipe[2])):
        raise bag._Failed
    return_exp_kernel(world, uid, row)
    if not the_bag.delete_item(int(item_id)):
        raise bag._Failed
    if not (the_bag.add_by_template(int(recipe[0]), 1) and the_bag.add_by_template(int(recipe[1]), 1)):
        raise bag._Failed
    return {"bag": the_bag.update()}
