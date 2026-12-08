"""Items (``rpcfw/module/item``): creating, stacking, splitting and deleting item instances.

An item instance is a ``t_item`` row: ``item_id``, ``item_template_id`` (a key of btstore ``ITEMS``), ``item_num``
(stack size), ``item_time`` and ``va_item_text`` (per-instance state: equipment potential rolls, reinforce level,
gem experience...). Rows are never removed: deleting sets ``item_deleted``.

rpcfw's ``ItemManager`` buffered changes and wrote them in ``update()``; here each change is written at once, inside
the caller's transaction, which gives the same result per RPC.
"""

from __future__ import annotations

import random
import time
from collections.abc import Iterable, Mapping
from typing import Any

from ..rpc import RpcError
from ..world import World

TABLE = "t_item"
NO_ITEM = 0

# ItemDef types
ARM = 1
GEM = 2
CARD = 3
GIFT = 4
RANDGIFT = 5
DAIMONAPPLE = 6
SHIPBLUEPRINT = 7
MISSION = 8
DIRECT = 9
BOATARM = 10
PETEGG = 11
NORMAL = 12
FRAGMENT = 13
GOODWILL = 14
FISH = 15
FASHION_DRESS = 16
JEWELRY = 17
MOUNT = 18
ELEMENT = 20

CAN_NOT_STACKABLE = 1
CAN_DESTROY = 1
CAN_NOT_SELL = 0
CAN_USE = 1
INVALID_POTENTIALITY_ID = 0

_COLUMNS = ["item_id", "item_template_id", "item_num", "item_time", "va_item_text"]


# -- templates (ItemAttr) ----------------------------------------------------------------------------------------------
def template(world: World, template_id: int) -> Mapping[str, Any]:
    items = world.table("ITEMS")
    if template_id not in items:
        raise RpcError("config", f"invalid item template {template_id}")
    result: Mapping[str, Any] = items[template_id]
    return result


def attr(world: World, template_id: int, name: str) -> Any:
    """``ItemAttr::getItemAttr``."""
    tpl = template(world, template_id)
    if name not in tpl:
        raise RpcError("fake", f"item template {template_id} has no attribute {name!r}")
    return tpl[name]


def item_type(world: World, template_id: int) -> int:
    return int(attr(world, template_id, "type"))


def stackable(world: World, template_id: int) -> int:
    """Maximum stack size; 1 (``ITEM_CAN_NOT_STACKABLE``) for unique items."""
    return max(int(attr(world, template_id, "stackable")), 1)


# -- sampling (Util::backSample / noBackSample) ------------------------------------------------------------------------
def weighted_sample(samples: Mapping[Any, Mapping[str, Any]], number: int, *, replace: bool,
                    weight: str = "weight") -> list[Any]:
    pool = {k: int(v[weight]) for k, v in samples.items()}
    if len(pool) < number:
        raise RpcError("inter", "sample larger than population")
    keys: list[Any] = []
    for _ in range(number):
        total = sum(pool.values())
        roll = random.randint(0, total - 1) if total > 0 else 0
        for key, w in pool.items():
            if roll < w:
                keys.append(key)
                if not replace:
                    del pool[key]
                break
            roll -= w
    return keys


# -- creating per-instance state (the createItem() of each item class) -------------------------------------------------
def _rand_potentiality(world: World, potentiality_id: int) -> dict[int, int]:
    """``Potentiality::randPotentiality``."""
    pot = world.table("POTENTIALITY").get(potentiality_id)
    if not pot:
        raise RpcError("fake", f"invalid potentiality {potentiality_id}")
    num_list = pot["potentiality_type_num_list"]
    key = weighted_sample(num_list, 1, replace=True)[0]
    count = int(num_list[key]["potentiality_type_num"])
    result: dict[int, int] = {}
    if count == 0:
        return result
    for k in weighted_sample(pot["potentiality_list"], count, replace=False):
        entry = pot["potentiality_list"][k]
        value = random.randint(int(pot["potentiality_init_value_lower"]), int(pot["potentiality_init_value_upper"]))
        result[int(entry["potentiality_attr_id"])] = max(value, int(pot["potentiality_value_lower"]))
    return result


def _jewelry_layers_refresh(
    world: World, template_id: int, old: Mapping[Any, Any], layers: Iterable[int]
) -> dict[Any, Any]:
    """``JewelryItem::doLayersRefresh``: roll one seal attribute per layer."""
    tpl = template(world, template_id)
    result = dict(old)
    for layer in layers:
        rates = tpl.get(f"xilian_rates_{layer}")
        if not rates:
            continue
        group = weighted_sample({i: {"weight": r} for i, r in enumerate(rates.values())}, 1, replace=False)[0]
        groups = list(tpl[f"xilian_ids_{layer}"].values())
        if group >= len(groups):
            raise RpcError("fake", f"jewelry {template_id}: bad seal group {group}")
        seals = world.table("JEWELRY_SEAL")
        ids = {int(i): {"weight": seals[int(i)]["property_rate"]} for i in groups[group].values()}
        result[layer] = weighted_sample(ids, 1, replace=False)[0]
    return result


def create_text(world: World, template_id: int) -> dict[str, Any]:
    """The initial ``va_item_text`` of a unique item."""
    tpl = template(world, template_id)
    kind = int(tpl["type"])
    text: dict[str, Any] = {}
    if kind == ARM:
        pot_id = int(tpl.get("random_potentiality_id", 0))
        if pot_id != INVALID_POTENTIALITY_ID:
            text["potentiality"] = _rand_potentiality(world, pot_id)
        text["reinforce_level"] = int(tpl.get("init_reinforce_level") or 0)
        text["gildlevel"] = 0
    elif kind == GEM:
        text.update({"exp": 0, "gem_imprint_lv": 0})
    elif kind == JEWELRY:
        text.update({"reinforce_level": 0, "seal": {}, "seal_general_fixed": {}})
        rates = tpl.get("initattrrates") or {}
        weights = {i: {"weight": v["rate"]} for i, v in rates.items() if int(v["rate"]) > 0}
        if weights:
            index = weighted_sample(weights, 1, replace=False)[0]
            layers = min(int(rates[index]["num"]), int(tpl["initmaxrandsealattrnum"]))
            text["seal"] = _jewelry_layers_refresh(world, template_id, {}, range(1, layers + 1))
    elif kind == FASHION_DRESS:
        text["reinforce_level"] = 0
    elif kind == DAIMONAPPLE:
        text.update({"evo_level": 0, "exp": 0})
    elif kind == ELEMENT:
        text["exp"] = 0
    return text


# -- instances ---------------------------------------------------------------------------------------------------------
def get(world: World, item_id: int) -> dict[str, Any] | None:
    if item_id <= NO_ITEM:
        return None
    return world.database.select_one(TABLE, _COLUMNS, [("item_id", "=", item_id), ("item_deleted", "=", 0)])


def get_many(world: World, item_ids: Iterable[int]) -> dict[int, dict[str, Any]]:
    ids = sorted({int(i) for i in item_ids if int(i) > NO_ITEM})
    if not ids:
        return {}
    rows = world.database.select(TABLE, _COLUMNS, [("item_id", "IN", ids), ("item_deleted", "=", 0)])
    return {int(r["item_id"]): r for r in rows}


def _insert(world: World, template_id: int, num: int, text: dict[str, Any]) -> int:
    item_id = world.database.next_id("item_id")
    world.database.insert(TABLE, {
        "item_id": item_id, "item_template_id": template_id, "item_num": num, "item_time": int(time.time()),
        "item_deleted": 0, "va_item_text": text,
    })
    return item_id


def add(world: World, template_id: int, num: int = 1, uid: int | None = None) -> list[int]:
    """``ItemManager::addItem``: new instances, split into full stacks. Not yet in any bag."""
    stack = stackable(world, template_id)
    ids: list[int] = []
    if stack == CAN_NOT_STACKABLE:
        for _ in range(num):
            ids.append(_insert(world, template_id, 1, create_text(world, template_id)))
            if item_type(world, template_id) == FASHION_DRESS and uid is not None:
                from . import dress  # DressLogic::addDressRoom
                dress.add_to_room(world, uid, template_id)
    else:
        full, rest = divmod(num, stack)
        ids.extend(_insert(world, template_id, stack, {}) for _ in range(full))
        if rest:
            ids.append(_insert(world, template_id, rest, {}))
    return ids


def add_many(world: World, templates: Mapping[int, int], uid: int | None = None) -> list[int]:
    """``ItemManager::addItems``: ``{template_id: num}``."""
    ids: list[int] = []
    for template_id, num in templates.items():
        ids.extend(add(world, int(template_id), int(num), uid))
    return ids


def set_num(world: World, item_id: int, num: int) -> None:
    world.database.update(TABLE, {"item_num": num}, [("item_id", "=", item_id)])


def set_text(world: World, item_id: int, text: Mapping[str, Any]) -> None:
    world.database.update(TABLE, {"va_item_text": dict(text)}, [("item_id", "=", item_id)])


def delete(world: World, item_id: int) -> None:
    """``ItemStore::deleteItem``."""
    world.database.update(TABLE, {"item_deleted": 1}, [("item_id", "=", item_id)])


def decrease(world: World, item_id: int, num: int) -> bool:
    """``ItemManager::decreaseItem``: take ``num`` from a stack, deleting it when emptied."""
    item = get(world, item_id)
    if item is None:
        return False
    have = int(item["item_num"])
    if stackable(world, item["item_template_id"]) == CAN_NOT_STACKABLE:
        if num != 1:
            return False
        delete(world, item_id)
        return True
    if have < num:
        return False
    if have == num:
        delete(world, item_id)
    else:
        set_num(world, item_id, have - num)
    return True


def union(world: World, src_id: int, dst_id: int) -> bool:
    """``ItemManager::unionItem``: pour the ``src`` stack into ``dst`` (what does not fit stays in ``src``)."""
    src, dst = get(world, src_id), get(world, dst_id)
    if src is None or dst is None or src["item_template_id"] != dst["item_template_id"]:
        return False
    stack = stackable(world, src["item_template_id"])
    total = int(src["item_num"]) + int(dst["item_num"])
    if total > stack:
        set_num(world, dst_id, stack)
        set_num(world, src_id, total - stack)
    else:
        set_num(world, dst_id, total)
        delete(world, src_id)
    return True


def split(world: World, item_id: int, num: int) -> int:
    """``ItemManager::splitItem``: a stack of ``num`` taken from ``item_id``; the same id if it is all of it."""
    item = get(world, item_id)
    if item is None or int(item["item_num"]) < num:
        return NO_ITEM
    if int(item["item_num"]) == num:
        return item_id
    (new_id,) = add(world, item["item_template_id"], num)
    set_num(world, item_id, int(item["item_num"]) - num)
    return new_id


def can_destroy(world: World, template_id: int) -> bool:
    return int(attr(world, template_id, "destory")) == CAN_DESTROY


# -- what the client sees (itemInfo) -----------------------------------------------------------------------------------
def _potentiality_value(world: World, potentiality_id: int, attr_id: int, raw: int) -> int:
    """``ArmItem::getPotentialityValue``: stored rolls are scaled by the attribute's unit."""
    pot = world.table("POTENTIALITY")[potentiality_id]
    unit = int(pot["potentiality_list"][attr_id]["potentiality_attr_value"])
    return max(raw // unit, 1)


def info(world: World, item: Mapping[str, Any]) -> dict[str, Any]:
    """``Item::itemInfo`` (with ``ArmItem``'s override: inlaid gems expanded, potentials scaled)."""
    result = {k: item[k] for k in _COLUMNS}
    text = item["va_item_text"]
    if item_type(world, item["item_template_id"]) == ARM and isinstance(text, dict):
        text = dict(text)
        enchase = text.get("arm_enchanse")
        if enchase:
            gems = get_many(world, enchase.values() if isinstance(enchase, dict) else enchase)
            pairs = enchase.items() if isinstance(enchase, dict) else enumerate(enchase)
            text["arm_enchanse"] = {
                hole: (info(world, gems[int(gid)]) if int(gid) in gems else gid) for hole, gid in pairs
            }
        pot_id = int(template(world, item["item_template_id"]).get("random_potentiality_id", 0))
        for key in ("potentiality", "potentiality_fixed_refresh", "potentiality_rand_refresh"):
            if text.get(key):
                text[key] = {
                    int(a): _potentiality_value(world, pot_id, int(a), int(v)) for a, v in text[key].items()
                }
        result["va_item_text"] = text
    return result


def infos(world: World, item_ids: Iterable[int]) -> dict[int, dict[str, Any]]:
    """``ItemManager::itemInfos``."""
    rows = get_many(world, item_ids)
    return {item_id: info(world, row) for item_id, row in rows.items()}


#: ``ItemDef::$ITEM_ATTR_IDS``: attribute id (potentials, gems) -> attribute name.
ATTR_IDS = {
    1: "hp", 2: "hp_percent", 3: "strength", 4: "agility", 5: "intelligence", 6: "physical_attack",
    7: "kill_attack", 8: "magic_attack", 9: "physical_defence", 10: "kill_defence", 11: "magic_defence",
    13: "hit_rating", 14: "fatal", 15: "dodge", 16: "parry", 17: "wind_attack", 18: "thunder_attack",
    19: "water_attack", 20: "fire_attack", 21: "wind_resistance", 22: "thunder_resistance", 23: "water_resistance",
    24: "fire_resistance", 25: "physical_attack_percent", 26: "physical_defence_percent", 27: "kill_attack_percent",
    28: "kill_defence_percent", 29: "magic_attack_percent", 30: "magic_defence_percent", 35: "phyAttgift",
    36: "phyDefgift", 37: "kilAttgift", 38: "kilDefgift", 39: "magAttgift", 40: "magDefgift", 41: "damage",
    42: "avoid_damage", 43: "strength_percent", 44: "agility_percent", 45: "intelligence_percent",
    53: "normalAttRatio", 54: "normalDefRatio", 55: "ragerAttRatio", 56: "ragerDefRatio", 57: "treatRatio",
    58: "treatedRatio", 59: "rage",
}
#: ``ItemDef::$ITEM_ARM_ATTRS_CALC``: name -> (base, per reinforce level); gilding adds the base once per level.
ARM_ATTRS_CALC = {
    "physical_attack": ("physical_attack_basic", "reinforce_physical_attack"),
    "kill_attack": ("kill_attack_basic", "reinforce_kill_attack"),
    "magic_attack": ("magic_attack_basic", "reinforce_magic_attack"),
    "physical_defence": ("physical_defence_basic", "reinforce_physical_defence"),
    "kill_defence": ("kill_defence_basic", "reinforce_kill_defence"),
    "magic_defence": ("magic_defence_basic", "reinforce_magic_defence"),
    "hp": ("hp_basic", "reinforce_hp"),
}
#: ``ItemDef::$ITEM_ARM_ATTRS_NO_CALC``: taken from the template as they are.
ARM_ATTRS_NO_CALC = (
    "strength", "agility", "intelligence", "hit_rating", "fatal", "parry", "dodge", "wind_attack", "thunder_attack",
    "water_attack", "fire_attack", "wind_resistance", "thunder_resistance", "water_resistance", "fire_resistance",
)
#: ``ItemDef::ITEM_GEM_MIN_LEVEL``
GEM_MIN_LEVEL = 1


def _num(value: Any) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def _add(stats: dict[str, int], name: str, value: int) -> None:
    stats[name] = stats.get(name, 0) + value


def gem_level(world: World, row: Mapping[str, Any]) -> int:
    """``GemItem::getLevel``: walk the gem's experience table."""
    text = row["va_item_text"] if isinstance(row["va_item_text"], dict) else {}
    exp = _num(text.get("exp"))
    if not exp:
        return GEM_MIN_LEVEL
    tpl = template(world, int(row["item_template_id"]))
    table = world.table("EXP_TBL")[_num(tpl.get("gem_level_table"))]
    level = GEM_MIN_LEVEL
    for i in range(GEM_MIN_LEVEL + 1, _num(tpl.get("gem_max_level")) + 1):
        need = _num(table[i])
        if exp < need:
            break
        exp -= need
        level += 1
    return level


def gem_stats(world: World, row: Mapping[str, Any]) -> dict[int, int]:
    """``GemItem::info``: ``{attribute id: value}``, each attribute growing per level above 1."""
    tpl = template(world, int(row["item_template_id"]))
    base, growth = tpl.get("gem_attr") or {}, tpl.get("gem_attr_reinforce") or {}
    level = gem_level(world, row)
    return {int(k): _num(v) + _num(growth.get(k, 0)) * (level - GEM_MIN_LEVEL) for k, v in base.items()}


def arm_stats(world: World, row: Mapping[str, Any]) -> dict[str, int]:
    """``ArmItem::info``: the template's stats (``base + reinforce_level * reinforce + gildlevel * base`` for the
    growing ones), plus fixed potentials (``FIXEDPOTENTIALITY``) or else the rolled ones, plus the inlaid gems."""
    tpl = template(world, int(row["item_template_id"]))
    if int(tpl["type"]) != ARM:
        return {}
    text = row["va_item_text"] if isinstance(row["va_item_text"], dict) else {}
    reinforce, gild = _num(text.get("reinforce_level")), _num(text.get("gildlevel"))
    stats: dict[str, int] = {}
    for name, (base_key, reinforce_key) in ARM_ATTRS_CALC.items():
        base = _num(tpl.get(base_key))
        stats[name] = base + reinforce * _num(tpl.get(reinforce_key)) + gild * base
    for name in ARM_ATTRS_NO_CALC:
        stats[name] = _num(tpl.get(name))
    fixed_id = _num(tpl.get("fixed_potentiality_id"))
    if fixed_id:
        fixed = world.table("FIXEDPOTENTIALITY")[fixed_id]["potentiality_list"]
        potentials = {int(k): _num(v) for k, v in fixed.items()}
    else:
        pot_id = _num(tpl.get("random_potentiality_id"))
        rolled = text.get("potentiality") or {}
        potentials = {int(k): _potentiality_value(world, pot_id, int(k), int(v)) for k, v in rolled.items()}
    for attr_id, value in potentials.items():
        _add(stats, ATTR_IDS[attr_id], value)
    enchase = text.get("arm_enchanse") or {}
    gem_ids = [_num(g) for g in (enchase.values() if isinstance(enchase, dict) else enchase)]
    gems = get_many(world, [g for g in gem_ids if g])
    for gem_id in gem_ids:
        if gem_id in gems:
            for attr_id, value in gem_stats(world, gems[gem_id]).items():
                _add(stats, ATTR_IDS[attr_id], value)
    return stats


#: ``ITEM_DAIMONAPPLE_MIN_LEVEL``, ``ITEM_ELEMENT_MIN_LEVEL``
DAIMONAPPLE_MIN_LEVEL, ELEMENT_MIN_LEVEL = 0, 1
#: ``JewelryDef::JEWELRY_STATUS_OPEN`` is "the seal layer holds an attribute".
_JEWELRY_BASES = (
    ("hp", "baseLife", "lifePL"), ("physical_attack", "basePhyAtt", "phyAttPL"),
    ("kill_attack", "baseKilAtt", "kilAttPL"), ("magic_attack", "baseMagAtt", "magAttPL"),
    ("physical_defence", "basePhyDef", "phyDefPL"), ("kill_defence", "baseKilDef", "kilDefPL"),
    ("magic_defence", "baseMagDef", "magDefPL"),
)


def _text(row: Mapping[str, Any]) -> dict[str, Any]:
    return row["va_item_text"] if isinstance(row["va_item_text"], dict) else {}


def _int_map(value: Any) -> dict[int, Any]:
    if isinstance(value, Mapping):
        return {int(k): v for k, v in value.items()}
    if isinstance(value, list):
        return dict(enumerate(value))
    return {}


def _exp_level(world: World, row: Mapping[str, Any], table_name: str, min_level: int) -> int:
    """``DaimonApple::getLevel`` / ``ElementItem::getLevel``: walk the experience table up to ``max_level``."""
    exp = _num(_text(row).get("exp"))
    if not exp:
        return min_level
    tpl = template(world, int(row["item_template_id"]))
    table = world.table(table_name)[_num(tpl.get("level_table"))]  # also holds a "max" key
    level = min_level
    for i in range(min_level + 1, _num(tpl.get("max_level")) + 1):
        need = _num(table.get(i))
        if exp < need:
            break
        exp -= need
        level += 1
    return level


def daimonapple_level(world: World, row: Mapping[str, Any]) -> int:
    return _exp_level(world, row, "EXPERIENCE_LEVEL_UP", DAIMONAPPLE_MIN_LEVEL)


def element_level(world: World, row: Mapping[str, Any]) -> int:
    return _exp_level(world, row, "EXP_TBL", ELEMENT_MIN_LEVEL)


def _levelled_attrs(attrs: Any, growth: Any, level: int) -> dict[str, int]:
    """``DaimonApple::info`` / ``ElementItem::info``: ``value + growth × level`` per attribute (element attribute 63
    is skipped, as in the original)."""
    growth = _int_map(growth)
    stats: dict[str, int] = {}
    for attr_id, value in _int_map(attrs).items():
        if attr_id not in ATTR_IDS:
            continue
        _add(stats, ATTR_IDS[attr_id], _num(value) + _num(growth.get(attr_id)) * level)
    return stats


def _fashion_stats(tpl: Mapping[str, Any], text: Mapping[str, Any]) -> dict[str, int]:
    """``FashionDressItem::info``: ``value + reinforce_level × grownUp`` (only for an attribute's first id)."""
    growth = _int_map(tpl.get("grownUp"))
    reinforce = _num(text.get("reinforce_level"))
    stats: dict[str, int] = {}
    for attr_id, value in _int_map(tpl.get("improveProperty")).items():
        name = ATTR_IDS[attr_id]
        if name in stats:
            stats[name] += _num(value)
        else:
            stats[name] = _num(value) + reinforce * _num(growth.get(attr_id))
    return stats


def _jewelry_stats(world: World, tpl: Mapping[str, Any], text: Mapping[str, Any]) -> dict[str, float]:
    """``JewelryItem::info``: base + growth × reinforce level, raised by the seal layers' ``noun_addRate``; plus each
    open seal layer's attribute and the awakened attributes."""
    seals = world.table("JEWELRY_SEAL")
    layers = {int(k): _num(v) for k, v in _int_map(text.get("seal")).items()}
    rate = sum(_num(seals[s]["noun_addRate"]) for s in layers.values() if s in seals)
    reinforce = _num(text.get("reinforce_level"))
    woken = []
    need = _int_map(tpl.get("wakeNeedSealOpenNum "))  # the key has a trailing space in the data
    for index, seal_id in _int_map(tpl.get("wakeProperties")).items():
        seal_id = _num(seal_id)
        if layers.get(_num(need.get(index)), 0) > 0 and seal_id > 0 and seal_id in seals:
            woken.append(seal_id)
            rate += _num(seals[seal_id]["noun_addRate"])
    stats: dict[str, float] = {}
    for name, base, growth in _JEWELRY_BASES:
        stats[name] = (_num(tpl.get(base)) + _num(tpl.get(growth)) * reinforce) * (1 + rate / 10000)
    for seal_id in [*layers.values(), *woken]:
        seal = seals.get(seal_id)
        if seal is None:
            continue
        attr_id = _num(seal["affixID"])
        if attr_id in ATTR_IDS:
            name = ATTR_IDS[attr_id]
            stats[name] = stats.get(name, 0) + _num(seal["affixValue "])
    return stats


def item_stats(world: World, row: Mapping[str, Any]) -> Mapping[str, float]:
    """``$item->info()`` for the items a hero wears: arms, devil fruits, fashion, jewelry, elements."""
    tpl = template(world, int(row["item_template_id"]))
    kind = int(tpl["type"])
    if kind == ARM:
        return arm_stats(world, row)
    if kind == DAIMONAPPLE:
        return _levelled_attrs(tpl.get("daimonapple_attrs"), tpl.get("daimonapple_attr_reinforce"),
                               daimonapple_level(world, row))
    if kind == ELEMENT:
        return _levelled_attrs(tpl.get("element_attr"), tpl.get("element_attr_reinforce"), element_level(world, row))
    if kind == FASHION_DRESS:
        return _fashion_stats(tpl, _text(row))
    if kind == JEWELRY:
        return _jewelry_stats(world, tpl, _text(row))
    return {}


def item_skills(world: World, row: Mapping[str, Any]) -> list[int]:
    """``getSkills`` of a devil fruit (skill per level) or an element (per level − 1)."""
    tpl = template(world, int(row["item_template_id"]))
    kind = int(tpl["type"])
    if kind == DAIMONAPPLE:
        skills, index = _int_map(tpl.get("daimonapple_skills")), daimonapple_level(world, row)
    elif kind == ELEMENT:
        skills, index = _int_map(tpl.get("element_skill")), element_level(world, row) - 1
    else:
        return []
    if not skills:
        return []
    chosen = skills.get(index)
    if isinstance(chosen, (Mapping, list)):
        return [_num(s) for s in _int_map(chosen).values()]
    return [_num(chosen)]
