"""Jewelry (``rpcfw/module/jewelry``): enhancing with element stones and refreshing seal attributes.

* Enhancing (``strengthProperty``): each try costs the current level's element stones and succeeds with ``rate`` /
  10000, up to ``floor(character level / strengthSpace) × 2`` levels; up to 10 tries a call.
* Seal layers open at the enhancement levels in ``openSealNeedReinforce_lv`` (a layer needs the one below it to hold
  an attribute). Refreshing rolls new attributes for chosen layers (``JewelryItem::doLayersRefresh``) into the
  pending refresh, paid per layer in gold + belly, energy stones + belly, or refining stones; ``replace`` keeps the
  pending attribute of a layer (0: of every layer).

* ``sealTransfer`` moves every seal attribute of one jewelry onto another of the same kind and no lower quality, for
  the energy refresh price of those layers, plus a VIP free transfer (weekly), gold or an item.
* ``reBrith`` sets a jewelry back to enhancement 0 with no seals, for the element stones of its enhancements.

``emoyinzi`` is the demon kernels of the devil fruit factory. 🧪 Both take only the player's own jewelry (rpcfw
did not check the owner, nor that ``reBrith`` was given jewelry).
"""

from __future__ import annotations

import random
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import apple_factory, bag, daytask, forge, item, switch, task, user

TABLE = "t_jewelry"
FIELDS = ["element", "energy", "vip_free_num", "vip_time"]
#: ``SwitchDef::JEWELRY_REINFORCE``; ``TaskOperateType::JEWELRY_REINFORCE``
SWITCH_JEWELRY_REINFORCE = 46
OPERATE_JEWELRY_REINFORCE = 48
#: ``JewelryDef``
STATUS_SEAL, STATUS_UNSEAL, STATUS_OPEN = 0, 1, 2
REFRESH_GOLD, REFRESH_ENERGY, REFRESH_ITEM = 0, 1, 2
REINFORCE_FACTOR, REINFORCE_ROLL_MAX = 2, 10000
SEAL, FRESH = "seal", "seal_general_fixed"


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def load(world: World, uid: int) -> dict[str, Any]:
    """``JewelryLogic::getJewelryInfo``: the stones (row made on first use); used VIP free refreshes reset weekly."""
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        row = {"element": 0, "energy": 0, "vip_free_num": 0, "vip_time": 0}
        world.database.insert(TABLE, {"uid": uid, **row})
    row = {k: int(v) for k, v in row.items()}
    if row["vip_time"] > 0 and not _same_week(row["vip_time"]):
        row.update(vip_free_num=0, vip_time=0)
        world.database.update(TABLE, {"vip_free_num": 0, "vip_time": 0}, [("uid", "=", uid)])
    row["emoyinzi"] = apple_factory.load(world, uid)["demon_kernel"]
    return row


def _same_week(ts: int) -> bool:
    import datetime

    then, now = datetime.date.fromtimestamp(ts), datetime.date.today()
    return then.isocalendar()[:2] == now.isocalendar()[:2]


def add_stones(world: World, uid: int, energy: int = 0, element: int = 0) -> None:
    """``Jewelry::addEnergyElement`` / ``updateEnergyElement``: never below 0."""
    row = load(world, uid)
    world.database.update(TABLE, {"energy": max(row["energy"] + energy, 0),
                                  "element": max(row["element"] + element, 0)}, [("uid", "=", uid)])


def _jewelry(world: World, uid: int, item_id: int) -> dict[str, Any] | None:
    if not forge.item_belongs_to(world, uid, item_id):
        return None
    row = item.get(world, item_id)
    if row is None or item.item_type(world, int(row["item_template_id"])) != item.JEWELRY:
        return None
    return row


def _attr(world: World, row: dict[str, Any], name: str) -> Any:
    return item.attr(world, int(row["item_template_id"]), name)


def _text(row: dict[str, Any]) -> dict[str, Any]:
    text = dict(row["va_item_text"] or {})
    text["reinforce_level"] = int(text.get("reinforce_level") or 0)
    for key in (SEAL, FRESH):
        text[key] = {int(k): int(v) for k, v in dict(text.get(key) or {}).items()}
    return text


def _need_level(world: World, row: dict[str, Any], layer: int) -> int:
    return int(list(_attr(world, row, "openSealNeedReinforce_lv").values())[layer - 1])


def layer_status(world: World, row: dict[str, Any], text: dict[str, Any], layer: int) -> int:
    """``JewelryItem::getLayerSatatus``"""
    if text[SEAL].get(layer, 0) > 0:
        return STATUS_OPEN
    return STATUS_SEAL if text["reinforce_level"] < _need_level(world, row, layer) else STATUS_UNSEAL


# -- RPC methods ----------------------------------------------------------------------------------------------------
@rpc("jewelry.getStrengthInfo")
def get_strength_info(session: Session) -> int:
    return int(load(session.world, _uid(session))["element"])


@rpc("jewelry.refreshInfo")
def refresh_info(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    weekly = int((world.table("VIP")[vip].get("Seal_freeFreshNum") or {}).get("free_num") or 0)
    info["vip_free_num"] = max(weekly - info["vip_free_num"], 0) if weekly > 0 else 0
    del info["vip_time"]
    return info


@rpc("jewelry.reinforce")
def reinforce(session: Session, item_id: Any, count: Any) -> dict[str, Any]:
    world, uid, count = session.world, _uid(session), int(count)
    if not switch.is_open(world, uid, SWITCH_JEWELRY_REINFORCE):
        raise RpcError("fake", "jewelry enhancing is not open")
    result: dict[str, Any] = {"ret": "err", "elecost": 0, "reinforce_success": 0}
    row = _jewelry(world, uid, int(item_id))
    if not 0 < count <= 10 or row is None:
        return result
    text = _text(row)
    level = text["reinforce_level"]
    space = int(_attr(world, row, "strengthSpace") or 0)
    if space <= 0:
        raise RpcError("fake", "this jewelry cannot be enhanced")
    top = max(user.master_level(world, uid) // space * REINFORCE_FACTOR, 1)
    steps = list(dict(_attr(world, row, "strengthProperty") or {}).values())
    stones = load(world, uid)["element"]
    cost, success = 0, False
    for _ in range(count):
        if level >= top:
            break
        step: dict[str, Any] = {}
        for step in steps:  # getCurReinforceReq: the first step above the level, or the last
            if int(step["limit"]) > level:
                break
        if not step:
            raise RpcError("fake", "no enhancing cost")
        if int(step["costnum"]) > stones - cost:  # rpcfw compared each step with the stones before the call
            break
        cost += int(step["costnum"])
        if random.randint(1, REINFORCE_ROLL_MAX) <= int(step["rate"]):
            success = True
            level += 1
    if cost > 0:
        text["reinforce_level"] = level
        item.set_text(world, int(row["item_id"]), text)
        add_stones(world, uid, element=-cost)
        result.update(ret="ok", elecost=cost, rein_lvl=level, reinforce_success=int(success))
        task.notify_operate(world, uid, OPERATE_JEWELRY_REINFORCE)
    return result


@rpc("jewelry.refresh")
@bag._failing_returns(lambda: False)
def refresh(session: Session, item_id: Any, kind: Any, layers: Any) -> Any:
    world, uid, kind = session.world, _uid(session), int(kind)
    row = _jewelry(world, uid, int(item_id))
    chosen = [int(x) for x in (layers.values() if isinstance(layers, dict) else layers or [])]
    if row is None or kind not in (REFRESH_GOLD, REFRESH_ENERGY, REFRESH_ITEM) or not chosen:
        return False
    text = _text(row)
    max_layer = int(_attr(world, row, "max_sealLayer") or 0)
    for layer in chosen:
        if not 0 < layer <= max_layer:
            return False
        if layer_status(world, row, text, layer) == STATUS_SEAL:
            return False
        if layer > 1 and layer_status(world, row, text, layer - 1) != STATUS_OPEN:
            return False
    costs = {"gold": 0, "belly": 0, "energy": 0}
    items: dict[int, int] = {}
    tables = {k: dict(_attr(world, row, k) or {}) for k in ("goldSmithCost", "energySmithCost", "itemSmithCost")}
    for layer in chosen:
        if any(layer not in t for t in tables.values()):
            raise RpcError("fake", f"no refresh cost for layer {layer}")
        if kind == REFRESH_GOLD:
            costs["gold"] += int(tables["goldSmithCost"][layer]["gold"])
            costs["belly"] += int(tables["goldSmithCost"][layer]["belly"])
        elif kind == REFRESH_ENERGY:
            costs["energy"] += int(tables["energySmithCost"][layer]["energy"])
            costs["belly"] += int(tables["energySmithCost"][layer]["belly"])
        else:
            need = tables["itemSmithCost"][layer]
            items[int(need["itemid"])] = items.get(int(need["itemid"]), 0) + int(need["itemnum"])
    for column, key in (("gold_num", "gold"), ("belly_num", "belly")):
        if costs[key] > 0 and not user.add_resource(world, uid, column, -costs[key]):
            raise bag._Failed
    if costs["energy"] > load(world, uid)["energy"]:
        raise bag._Failed
    if costs["energy"]:
        add_stones(world, uid, energy=-costs["energy"])
    the_bag = bag.Bag(world, uid)
    for template_id, num in items.items():
        if template_id > 0 and num > 0 and not the_bag.delete_by_template(template_id, num):
            raise bag._Failed
    text[FRESH] = item._jewelry_layers_refresh(world, int(row["item_template_id"]), text[FRESH], chosen)
    item.set_text(world, int(row["item_id"]), text)
    daytask.notify(world, uid, daytask.REFRESH_EQUIP, 1)
    return {"fresh": text[FRESH], "baginfo": the_bag.update(), "costgold": costs["gold"],
            "costbelly": costs["belly"], "costenergy": costs["energy"]}


@rpc("jewelry.replace")
def replace(session: Session, item_id: Any, layer: Any) -> dict[str, Any]:
    """Keep the pending refresh of one layer (0: of all)."""
    world, uid, layer = session.world, _uid(session), int(layer)
    result: dict[str, Any] = {"success": False, "sealinfo": {}, "freshinfo": {}}
    row = _jewelry(world, uid, int(item_id))
    if row is None or not 0 <= layer <= int(_attr(world, row, "max_sealLayer") or 0):
        return result
    text = _text(row)
    fresh = text[FRESH]
    if layer > 0:
        if layer not in fresh:
            raise RpcError("fake", f"layer {layer} has no refresh")
        text[SEAL][layer] = fresh.pop(layer)
    else:
        text[SEAL].update(fresh)
        fresh.clear()
    item.set_text(world, int(row["item_id"]), text)
    return {"success": True, "sealinfo": text[SEAL], "freshinfo": fresh}


#: ``JewelryDef::JEWELRY_SEALTRANSFER_TYPE_*``
TRANSFER_FREE, TRANSFER_GOLD, TRANSFER_ITEM = 0, 1, 2


@rpc("jewelry.sealTransfer")
@bag._failing_returns(lambda: {"success": False})
def seal_transfer(session: Session, item_a: Any, item_b: Any, kind: Any) -> dict[str, Any]:
    world, uid, kind = session.world, _uid(session), int(kind)
    refused: dict[str, Any] = {"success": False}
    a, b = _jewelry(world, uid, int(item_a)), _jewelry(world, uid, int(item_b))
    if a is None or b is None or int(item_a) == int(item_b):
        return refused
    if _attr(world, a, "equipType") != _attr(world, b, "equipType"):
        return refused
    if int(_attr(world, b, "item_quality") or 0) < int(_attr(world, a, "item_quality") or 0):
        return refused
    text_a, text_b = _text(a), _text(b)
    if not text_a[SEAL]:
        return refused
    info = load(world, uid)
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    conf = world.table("VIP")[vip]["Seal_freeFreshNum"]
    gold = 0
    the_bag = bag.Bag(world, uid)
    if kind == TRANSFER_FREE:
        if int(conf["free_num"]) <= info["vip_free_num"]:
            return refused
        world.database.update(TABLE, {"vip_free_num": info["vip_free_num"] + 1, "vip_time": int(time.time())},
                              [("uid", "=", uid)])
    elif kind == TRANSFER_GOLD:
        gold = int(conf["gold"])
        if gold > 0 and not user.add_resource(world, uid, "gold_num", -gold):
            raise bag._Failed
    elif kind == TRANSFER_ITEM:
        if int(conf["itemid"]) > 0 and not the_bag.delete_by_template(int(conf["itemid"]), 1):
            raise bag._Failed
    else:
        return refused
    costs = dict(_attr(world, a, "energySmithCost") or {})
    belly = sum(int(costs[layer]["belly"]) for layer in text_a[SEAL] if layer in costs)
    energy = sum(int(costs[layer]["energy"]) for layer in text_a[SEAL] if layer in costs)
    if belly > 0 and not user.add_resource(world, uid, "belly_num", -belly):
        raise bag._Failed
    if energy > load(world, uid)["energy"]:
        raise bag._Failed
    if energy:
        add_stones(world, uid, energy=-energy)
    text_b[SEAL].update(text_a[SEAL])
    text_a[SEAL] = {}
    item.set_text(world, int(a["item_id"]), text_a)
    item.set_text(world, int(b["item_id"]), text_b)
    return {"success": True, "seal_info_a": {}, "seal_info_b": text_b[SEAL], "baginfo": the_bag.update(),
            "gold": gold, "belly": belly, "energy": energy}


def reborn_stones(world: World, row: dict[str, Any]) -> int:
    """``getRebornNum``: the element stones of every enhancement step reached."""
    level = _text(row)["reinforce_level"]
    total = 0
    for step in dict(_attr(world, row, "strengthProperty") or {}).values():
        if int(step["limit"]) > level:
            break
        total += int(step["costnum"])
    return total


@rpc("jewelry.reBrith")
def re_brith(session: Session, item_id: Any) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    row = _jewelry(world, uid, int(item_id))
    if row is None:
        return {"success": False, "elementsStone": 0}
    stones = reborn_stones(world, row)
    text = _text(row)
    text.update({"reinforce_level": 0, SEAL: {}, FRESH: {}})
    item.set_text(world, int(row["item_id"]), text)
    add_stones(world, uid, element=stones)
    new = item.get(world, int(row["item_id"]))
    assert new is not None
    return {"success": True, "elementsStone": stones, "item_text": item.info(world, new)}
