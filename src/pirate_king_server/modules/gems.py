"""Gems at the forge (``rpcfw/module/forge``: ``fuse``, ``fuseAll``, ``gemLevelUpByExp``, ``enchase``, ``split``,
``compose``).

* Fusing: a gem eats another of no better quality, gaining its experience (its template's ``exp`` plus what it had
  gathered); levels follow the gem's experience table (``item.gem_level``). ``fuseAll`` eats every level-1 gem in the
  bag below purple quality that the target may eat.
* Gem experience (``user.gem_exp``, from exploring and purchases) can be poured into a gem, up to its next level.
* Inlaying puts a gem in an equipment's hole (``enchase_req``: the hole opens at that enhancement level) if the gem
  fits the equipment's type, for the gem's ``gem_enchase_belly`` / ``gem_enchase_gold``; removing it costs its
  ``gem_split_*`` and puts it back in the bag.
* Composing (``COMPOSECONDITION``) turns items into others with a probability; the cost is paid even on failure.
"""

from __future__ import annotations

import random
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import bag, forge, item, switch, task, user

#: ``SwitchDef::GEM_FUSE``; ``TaskOperateType::GEM_FUSE`` / ``GEM_ENCHASE``
SWITCH_GEM_FUSE = 25
OPERATE_GEM_FUSE, OPERATE_GEM_ENCHASE = 28, 17
#: ``ItemDef``
QUALITY_PURPLE = 6
GEM_ALL_ARM_TYPE = 10
COMPOSE_MAX_PROBABILITY = 10000


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _gem(world: World, item_id: Any) -> dict[str, Any] | None:
    row = item.get(world, int(item_id))
    if row is None or item.item_type(world, int(row["item_template_id"])) != item.GEM:
        return None
    return row


def _attr(world: World, row: dict[str, Any], name: str) -> int:
    return int(item.attr(world, int(row["item_template_id"]), name) or 0)


def _exp(row: dict[str, Any]) -> int:
    return int((row["va_item_text"] or {}).get("exp") or 0)


def _add_exp(world: World, row: dict[str, Any], exp: int) -> None:
    text = dict(row["va_item_text"] or {})
    text["exp"] = int(text.get("exp") or 0) + exp
    row["va_item_text"] = text
    item.set_text(world, int(row["item_id"]), text)


def _max_level(world: World, row: dict[str, Any]) -> int:
    return _attr(world, row, "gem_max_level")


def _fuse_exp(world: World, row: dict[str, Any]) -> int:
    """``GemItem::getFuseExp``"""
    return _exp(row) + _attr(world, row, "exp")


def next_level_exp(world: World, row: dict[str, Any]) -> int:
    """``GemItem::getNextLevelExp``: the experience still missing for the next level (-1 at the top)."""
    level = item.gem_level(world, row)
    if level >= _max_level(world, row):
        return -1
    table = world.table("EXP_TBL")[_attr(world, row, "gem_level_table")]
    spent = sum(int(table[i]) for i in range(item.GEM_MIN_LEVEL + 1, level + 1))
    return int(table[level + 1]) - (_exp(row) - spent)


@rpc("forge.fuse")
def fuse(session: Session, item_id: Any, fuse_item_id: Any) -> bool:
    world, uid = session.world, _uid(session)
    if not switch.is_open(world, uid, SWITCH_GEM_FUSE):
        return False
    target, eaten = _gem(world, item_id), _gem(world, fuse_item_id)
    if target is None or eaten is None or int(item_id) == int(fuse_item_id):
        return False
    the_bag = bag.Bag(world, uid)
    if not the_bag.grid_id(int(fuse_item_id)):  # rpcfw did not check that the target is the character's
        return False
    if _max_level(world, target) <= item.gem_level(world, target):
        return False
    if _attr(world, target, "item_quality") < _attr(world, eaten, "item_quality"):
        return False
    _add_exp(world, target, _fuse_exp(world, eaten))
    the_bag.delete_item(int(fuse_item_id))
    the_bag.update()
    task.notify_operate(world, uid, OPERATE_GEM_FUSE)
    return True


@rpc("forge.fuseAll")
def fuse_all(session: Session, item_id: Any) -> Any:
    world, uid = session.world, _uid(session)
    if not switch.is_open(world, uid, SWITCH_GEM_FUSE):
        return False
    target = _gem(world, item_id)
    if target is None:
        return {"fuse_success": False}
    the_bag = bag.Bag(world, uid)
    quality = _attr(world, target, "item_quality")
    for gem_id in the_bag.item_ids_by_type(item.GEM):
        if gem_id == int(item_id):
            continue
        if item.gem_level(world, target) >= _max_level(world, target):
            break
        eaten = item.get(world, gem_id)
        if eaten is None or item.gem_level(world, eaten) > item.GEM_MIN_LEVEL:
            continue
        eaten_quality = _attr(world, eaten, "item_quality")
        if quality < eaten_quality or eaten_quality >= QUALITY_PURPLE:
            continue
        _add_exp(world, target, _fuse_exp(world, eaten))
        the_bag.delete_item(gem_id)
    modified = the_bag.update()
    task.notify_operate(world, uid, OPERATE_GEM_FUSE)
    return {"fuse_success": True, "fuse_item": _exp(target), "bag_modify": modified}


@rpc("forge.gemLevelUpByExp")
def gem_level_up_by_exp(session: Session, item_id: Any) -> dict[str, Any]:
    """Pour gem experience into a gem, up to its next level (or all there is)."""
    world, uid = session.world, _uid(session)
    refused = {"levelup_success": False, "cost_exp": 0}
    target = _gem(world, item_id)
    if target is None or item.gem_level(world, target) >= _max_level(world, target):
        return refused
    cost = next_level_exp(world, target)
    if cost < 0:
        return refused
    cost = min(cost, int(user.get_fields(world, uid, ["gem_exp"])["gem_exp"]))
    if not user.add_resource(world, uid, "gem_exp", -cost):
        return refused
    _add_exp(world, target, cost)
    return {"levelup_success": True, "cost_exp": cost}


def _hole_open(world: World, arm: dict[str, Any], hole: int) -> bool:
    """``ArmItem::canEnchase``: the hole exists, is open at the enhancement level, and holds no gem."""
    req = item.attr(world, int(arm["item_template_id"]), "enchase_req") or {}
    text = arm["va_item_text"] or {}
    if hole not in req or int(req[hole]) > int(text.get("reinforce_level") or 0):
        return False
    held = {int(k): v for k, v in (text.get("arm_enchanse") or {}).items()}.get(hole)
    return not held or item.get(world, int(held)) is None


@rpc("forge.enchase")
@bag._failing_returns(lambda: False)
def enchase(session: Session, item_id: Any, gem_item_id: Any, hole_id: Any) -> bool:
    world, uid, hole = session.world, _uid(session), int(hole_id)
    arm = forge._arm(world, uid, int(item_id))
    gem = _gem(world, gem_item_id)
    if arm is None or gem is None:
        return False
    for column, name in (("belly_num", "gem_enchase_belly"), ("gold_num", "gem_enchase_gold")):
        cost = _attr(world, gem, name)
        if cost and not user.add_resource(world, uid, column, -cost):
            raise bag._Failed
    if not _hole_open(world, arm, hole):
        raise bag._Failed
    fits = [int(t) for t in (item.attr(world, int(gem["item_template_id"]), "gem_arm_type") or {}).values()]
    if _attr(world, arm, "arm_type") not in fits and GEM_ALL_ARM_TYPE not in fits:
        raise bag._Failed
    the_bag = bag.Bag(world, uid)
    if not the_bag.remove_item(int(gem_item_id)):
        raise bag._Failed
    text = dict(arm["va_item_text"] or {})
    holes = {int(k): v for k, v in (text.get("arm_enchanse") or {}).items()}
    holes[hole] = int(gem_item_id)
    text["arm_enchanse"] = holes
    item.set_text(world, int(arm["item_id"]), text)
    the_bag.update()
    task.notify_operate(world, uid, OPERATE_GEM_ENCHASE)
    return True


@rpc("forge.split")
@bag._failing_returns(list)
def split(session: Session, item_id: Any, hole_id: Any) -> Any:
    """Take the gem out of a hole into the bag; answers the changed bag grids, or ``[]``."""
    world, uid, hole = session.world, _uid(session), int(hole_id)
    arm = forge._arm(world, uid, int(item_id))
    if arm is None:
        return []
    text = dict(arm["va_item_text"] or {})
    holes = {int(k): v for k, v in (text.get("arm_enchanse") or {}).items()}
    gem_id = int(holes.pop(hole, 0) or 0)
    if not gem_id:
        return []
    gem = _gem(world, gem_id)
    if gem is None:
        return []
    text["arm_enchanse"] = holes
    item.set_text(world, int(arm["item_id"]), text)
    for column, name in (("belly_num", "gem_split_belly"), ("gold_num", "gem_split_gold")):
        cost = _attr(world, gem, name)
        if cost and not user.add_resource(world, uid, column, -cost):
            raise bag._Failed
    the_bag = bag.Bag(world, uid)
    if not the_bag.add_item(gem_id):
        raise bag._Failed
    return the_bag.update()


@rpc("forge.compose")
@bag._failing_returns(list)
def compose(session: Session, compose_id: Any, number: Any = 1, items: Any = None) -> Any:
    world, uid, number = session.world, _uid(session), int(number)
    condition = world.table("COMPOSECONDITION").get(int(compose_id))
    if condition is None or number <= 0:
        raise RpcError("fake", f"no compose {compose_id}")
    for column, key in (("belly_num", "compose_condition_req_belly"), ("gold_num", "compose_condition_req_gold")):
        cost = int(condition[key] or 0)
        if cost and not user.add_resource(world, uid, column, -cost):
            raise bag._Failed
    the_bag = bag.Bag(world, uid)
    needed = {int(t): int(n) * number for t, n in condition["compose_condition_req_items"].items()}
    if not items:
        for template_id, num in needed.items():
            if not the_bag.delete_by_template(template_id, num):
                raise bag._Failed
    else:
        chosen = {int(i): int(n) for i, n in dict(items).items()}
        given: dict[int, int] = {}
        for item_id, num in chosen.items():
            row = item.get(world, item_id)
            if row is None:
                raise RpcError("fake", f"no item {item_id}")
            given[int(row["item_template_id"])] = given.get(int(row["item_template_id"]), 0) + num
        if any(given.get(t, 0) != n for t, n in needed.items()):
            raise bag._Failed
        for item_id, num in chosen.items():
            if not the_bag.decrease_item(item_id, num * number):
                raise bag._Failed
    success = random.randint(0, COMPOSE_MAX_PROBABILITY) <= int(condition["compose_condition_probability"])
    if success:
        for template_id, num in condition["compose_condition_gen_items"].items():
            if not the_bag.add_by_template(int(template_id), int(num) * number):
                raise bag._Failed
    return {"compose_items": the_bag.update(), "compose_success": success}


# -- element stones (``Forge::elementFuse``, ``elementFuseAll``) ------------------------------------------------------
#: ``elementFuseAll`` only eats this level-1 stone
ELEMENT_FUSE_ALL_TEMPLATE = 91011


def _element(world: World, item_id: Any) -> dict[str, Any] | None:
    row = item.get(world, int(item_id))
    if row is None or item.item_type(world, int(row["item_template_id"])) != item.ELEMENT:
        return None
    return row


@rpc("forge.elementFuse")
def element_fuse(session: Session, item_id: Any, fuse_item_id: Any) -> bool:
    """Feed an element stone from the bag to another (its template ``exp`` plus its gathered experience)."""
    world, uid = session.world, _uid(session)
    target, eaten = _element(world, item_id), _element(world, fuse_item_id)
    if target is None or eaten is None or int(item_id) == int(fuse_item_id):
        return False
    the_bag = bag.Bag(world, uid)
    if not the_bag.grid_id(int(fuse_item_id)):
        return False
    if _attr(world, target, "max_level") <= item.element_level(world, target):
        return False
    _add_exp(world, target, _fuse_exp(world, eaten))
    the_bag.delete_item(int(fuse_item_id))
    the_bag.update()
    return True


@rpc("forge.elementFuseAll")
def element_fuse_all(session: Session, item_id: Any) -> dict[str, Any]:
    """Feed every level-1 stone 91011 in the bag to an element stone, until it reaches its top level."""
    world, uid = session.world, _uid(session)
    target = _element(world, item_id)
    if target is None:
        return {"fuse_success": False}
    the_bag = bag.Bag(world, uid)
    for stone_id in the_bag.item_ids_by_type(item.ELEMENT):
        if stone_id == int(item_id):
            continue
        if item.element_level(world, target) >= _attr(world, target, "max_level"):
            break
        eaten = item.get(world, stone_id)
        if (eaten is None or item.element_level(world, eaten) > item.ELEMENT_MIN_LEVEL
                or int(eaten["item_template_id"]) != ELEMENT_FUSE_ALL_TEMPLATE):
            continue
        _add_exp(world, target, _fuse_exp(world, eaten))
        the_bag.delete_item(stone_id)
    return {"fuse_success": True, "fuse_item": _exp(target), "bag_modify": the_bag.update()}
