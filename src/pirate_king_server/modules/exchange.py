"""Item exchanges (``rpcfw/module/exchange``, ``t_exchange``).

* ``exchangeItem``: break a piece of equipment (or a fragment) with an ``exchange_id`` into goodwill gifts, for
  ``EXCHANGE.exchange_req_experience`` experience each; it also sells for its price (and its reinforcing belly). The
  gifts wait (``getExchangeInfo``) until ``recieveItem`` puts them in the bag; one break at a time.
* ``exchangeGemItem``: ``GEMEXCHANGE``: so many gems (their experience carried over) and gem-board score and elite
  points for a new gem.
* ``exchangeArmItem``: ``ARMEXCHANGE``: upgrade equipment into its next one for belly, experience, purple souls and
  items; the reinforcing and gilding belly spent is spent again on the new one, the gems move over, and so does the
  potential.
* ``exchangeDirectItem``: ``DIRECTEXCHANGE``: so many of one item for another.
* ``exchangeJewelryItem``: break jewelry (for its ``yueli`` experience) into element stones (its reinforcing) and
  energy stones (its open seal layers).
* ``exchangeHorseDecorationItem``: break a mount or a mount decoration into belly and decoration crystals.
* ``exchangeDaimonAppleItem``: break a devil fruit (for experience) into its ``decompose_item`` items, received like
  ``exchangeItem``'s; its experience and gilding kernels go to the fruit factory.

🧪 Changed from rpcfw: a devil fruit is not broken while other gifts wait (rpcfw overwrote them); a mount or decoration
break needs an item that has a break price (rpcfw failed on others); ``exchangePartnerDressItem`` (no rpcfw code) is
not ported."""

from __future__ import annotations

import random
from collections.abc import Mapping
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import bag, daimon_apple, forge, gem_matrix, horsedecoration, item, jewelry, soul, task, user

TABLE = "t_exchange"
MODULUS = 10000
ARM_MAX_REINFORCE_LEVEL = 200
OPERATE_GIFT_EXCHANGE = 44
SELL_TYPE_BELLY = 1
SUCCESS = "exchange_success"


def _refused() -> dict[str, bool]:
    return {SUCCESS: False}


def _check(ok: bool) -> None:
    if not ok:
        raise bag._Failed


def _uid(session: Session) -> int:
    if session.uid is None:
        raise RpcError("fake", "not logged in")
    return session.uid


# -- the waiting gifts -------------------------------------------------------------------------------------------------
def load(world: World, uid: int) -> dict[str, Any]:
    row = world.database.select_one(TABLE, ["item_id", "va_items"], [("uid", "=", uid)])
    if row is None:
        world.database.insert(TABLE, {"uid": uid, "item_id": item.NO_ITEM, "va_items": {}})
        return {"item_id": item.NO_ITEM, "va_items": {}}
    return {"item_id": int(row["item_id"]),
            "va_items": {int(k): int(v) for k, v in dict(row["va_items"] or {}).items()}}


def _set(world: World, uid: int, item_id: int, items: Mapping[int, int]) -> None:
    load(world, uid)
    world.database.update(TABLE, {"item_id": item_id, "va_items": dict(items)}, [("uid", "=", uid)])


def _sub_experience(world: World, uid: int, num: int) -> None:
    _check(num <= 0 or user.add_resource(world, uid, "experience_num", -num))


def _bag_item(world: World, the_bag: bag.Bag, item_id: int) -> dict[str, Any]:
    row = item.get(world, item_id) if item_id > item.NO_ITEM else None
    _check(row is not None and the_bag.grid_id(item_id) != 0)
    assert row is not None
    return row


def value_list(args: Mapping[Any, Any]) -> list[int]:
    """``getExchangeValueList``: four shares of 10,000 between the first two arguments, and a fifth of the rest."""
    current, values = MODULUS, []
    low, high = int(args[0]), int(args[1])
    for _ in range(4):
        a, b = min(low, current), min(high, current)
        value = max(random.randint(min(a, b), max(a, b)), 0)
        current -= value
        values.append(value)
    values.append(random.randint(min(max(current - int(args[2]), 0), current), current))
    return values


def _gems(text: Mapping[str, Any]) -> dict[int, int]:
    return {int(k): int(v or 0) for k, v in dict(text.get("arm_enchanse") or {}).items()}


def _arm_sell_price(world: World, row: Mapping[str, Any]) -> int:
    """``ArmItem::sellInfo``: the price and the belly its reinforcing cost."""
    tid = int(row["item_template_id"])
    price = int(item.attr(world, tid, "sell_price") or 0)
    level = int((row["va_item_text"] or {}).get("reinforce_level") or 0)
    if level:
        fees = forge._fees(world, tid)
        price += sum(int(fees[lv]["reinforce_fee_belly"]) for lv in range(1, level + 1))
    return price


# -- RPC methods ---------------------------------------------------------------------------------------------------
@rpc("exchange.getExchangeInfo")
def get_exchange_info(session: Session) -> dict[str, Any]:
    world = session.world
    info = load(world, _uid(session))
    row = item.get(world, info["item_id"]) if info["item_id"] else None
    return {"exchange_item": item.info(world, row) if row else [], "va_items": info["va_items"]}


@rpc("exchange.exchangeItem")
@bag._failing_returns(_refused)
def exchange_item(session: Session, item_id: Any) -> dict[str, Any]:
    world, uid, item_id = session.world, _uid(session), int(item_id)
    the_bag = bag.Bag(world, uid)
    row = _bag_item(world, the_bag, item_id)
    tid, num = int(row["item_template_id"]), int(row["item_num"])
    kind = item.item_type(world, tid)
    exchange_id = int(item.attr(world, tid, "exchange_id") or 0)
    _check(kind in (item.ARM, item.FRAGMENT) and exchange_id != 0)
    _check(not load(world, uid)["va_items"])
    _check(kind != item.ARM or not any(_gems(row["va_item_text"] or {}).values()))
    _check(the_bag.remove_item(item_id))
    data = world.table("EXCHANGE").get(exchange_id)
    if data is None:
        raise RpcError("config", f"no exchange {exchange_id}")
    _sub_experience(world, uid, int(data["exchange_req_experience"]) * num)
    if int(item.attr(world, tid, "sell_type") or 0) != SELL_TYPE_BELLY:
        raise RpcError("config", f"item {tid} does not sell for belly")
    price = _arm_sell_price(world, row) if kind == item.ARM else int(item.attr(world, tid, "sell_price") or 0)
    user.add_resource(world, uid, "belly_num", price * num)
    drops = [int(d) for d in dict(data["drop_list"]).values()]
    random.shuffle(drops)
    values = value_list(data["exchange_args"])
    worth = int(data["exchange_value"]) * num
    items: dict[int, int] = {}
    for share, drop_id in zip(values, drops, strict=False):
        dropped = bag.drop_templates(world, drop_id)
        if len(dropped) != 1 or dropped[0][1] != 1:
            raise RpcError("config", f"drop {drop_id} is not one item")
        gift = dropped[0][0]
        number = int(worth * share / MODULUS / int(item.attr(world, gift, "good_will")))
        if number:
            items[gift] = number
    if not items:
        raise RpcError("config", f"exchange {exchange_id} gave nothing")
    _set(world, uid, item_id, items)
    the_bag.update()
    task.notify_operate(world, uid, OPERATE_GIFT_EXCHANGE)
    return {SUCCESS: True, "va_items": items}


@rpc("exchange.recieveItem")
@bag._failing_returns(list)
def recieve_item(session: Session) -> Any:
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    if not info["va_items"]:
        return []
    the_bag = bag.Bag(world, uid)
    _check(the_bag.add_many_by_template(info["va_items"]))
    modified = the_bag.update()
    _set(world, uid, item.NO_ITEM, {})
    return modified


@rpc("exchange.exchangeGemItem")
@bag._failing_returns(_refused)
def exchange_gem_item(session: Session, src_item_ids: Any, target_template_id: Any) -> dict[str, Any]:
    world, uid, target = session.world, _uid(session), int(target_template_id)
    if not isinstance(src_item_ids, (list, dict)):
        raise RpcError("fake", "the gems are not a list")
    ids = [int(i) for i in (src_item_ids.values() if isinstance(src_item_ids, dict) else src_item_ids)]
    data = world.table("GEMEXCHANGE").get(target)
    if data is None:
        raise RpcError("config", f"no gem exchange {target}")
    the_bag = bag.Bag(world, uid)
    fuse_exp = 0
    for gem_id in ids:
        row = _bag_item(world, the_bag, gem_id)
        _check(item.item_type(world, int(row["item_template_id"])) == item.GEM)
        fuse_exp += int((row["va_item_text"] or {}).get("exp") or 0)  # rpcfw: the gem's own experience
        the_bag.delete_item(gem_id)
    _check(len(ids) == int(data["req_item_num"]))
    board = gem_matrix.get_info(world, uid)
    need_score, need_elite = int(data["req_item_need_point"]), int(data["req_item_need_essence"])
    _check(board["score"] >= need_score and board["elite"] >= need_elite)
    gem_matrix.add_score_elite(world, uid, -need_score, -need_elite)
    new_ids = item.add(world, target)
    _check(len(new_ids) == 1)
    new = item.get(world, new_ids[0])
    assert new is not None
    text = dict(new["va_item_text"] or {})
    text["exp"] = int(text.get("exp") or 0) + fuse_exp
    item.set_text(world, new_ids[0], text)
    _check(the_bag.add_item(new_ids[0]))
    return {SUCCESS: True, "bag_modify": the_bag.update()}


def _transfer_potential(world: World, src_tpl: int, target_tpl: int, potential: Mapping[Any, Any]) -> dict[int, Any]:
    """``Potentiality::transferPotentiality``: each attribute the new item's potential also has keeps its value."""
    pots = world.table("POTENTIALITY")
    src_id = int(item.attr(world, src_tpl, "random_potentiality_id") or 0)
    target_id = int(item.attr(world, target_tpl, "random_potentiality_id") or 0)
    if not potential or target_id not in pots:
        return {}
    src_list, target_list = pots[src_id]["potentiality_list"], pots[target_id]["potentiality_list"]
    moved: dict[int, Any] = {}
    for attr_id, value in potential.items():
        attr_id = int(attr_id)
        if attr_id in target_list:
            if src_list[attr_id]["potentiality_attr_value"] != target_list[attr_id]["potentiality_attr_value"]:
                raise RpcError("config", f"potential attribute {attr_id} differs between {src_tpl} and {target_tpl}")
            moved[attr_id] = value
    return moved


def _reinforce_level(world: World, src: Mapping[str, Any], target_tpl: int, master_level: int) -> int:
    """The new item's reinforcing: as high as the belly spent on the old one pays, up to the master's level."""
    text = src["va_item_text"] or {}
    fees = forge._fees(world, int(src["item_template_id"]))
    belly = sum(int(fees[lv]["reinforce_fee_belly"]) for lv in range(1, int(text.get("reinforce_level") or 0) + 1))
    target_fees = forge._fees(world, target_tpl)
    level = 0
    for _ in range(ARM_MAX_REINFORCE_LEVEL):
        belly -= int((target_fees.get(level + 1) or {}).get("reinforce_fee_belly") or 0)
        if level >= ARM_MAX_REINFORCE_LEVEL or level >= master_level or belly < 0:
            break
        level += 1
    return level


def _gild_level(world: World, src: Mapping[str, Any], target_tpl: int) -> int:
    """The same for gilding, up to the old item's gilding cap."""
    src_tpl = int(src["item_template_id"])
    gild = int((src["va_item_text"] or {}).get("gildlevel") or 0)
    costs = world.table("EQUIP_GILD_COST")
    src_costs = costs[int(item.attr(world, src_tpl, "gilding_id"))]
    belly = sum(int(src_costs[lv][1]) for lv in range(1, gild + 1))
    target_costs = costs[int(item.attr(world, target_tpl, "gilding_id"))]
    cap = int(item.attr(world, src_tpl, "max_gilding_lv") or 0)
    level = 0
    for _ in range(cap):
        belly -= int((target_costs.get(level + 1) or {1: 0})[1])
        if level >= cap or belly < 0:
            break
        level += 1
    return level


def _enchase(world: World, target_tpl: int, text: dict[str, Any], gem_ids: list[int]) -> None:
    """``ArmItem::enchaseGems``: each gem in the first open empty hole."""
    holes = _gems(text)
    req = {int(k): int(v) for k, v in dict(item.attr(world, target_tpl, "enchase_req") or {}).items()}
    for gem_id in gem_ids:
        if not gem_id:
            continue
        gem = item.get(world, gem_id)
        if gem is None or item.item_type(world, int(gem["item_template_id"])) != item.GEM:
            raise RpcError("fake", f"{gem_id} is not a gem")
        hole = next((h for h, lv in req.items() if lv <= int(text.get("reinforce_level") or 0) and not holes.get(h)),
                    None)
        if hole is None:
            raise RpcError("fake", "the new item has no hole for a gem")
        holes[hole] = gem_id
    text["arm_enchanse"] = holes


@rpc("exchange.exchangeArmItem")
@bag._failing_returns(_refused)
def exchange_arm_item(session: Session, exchange_id: Any, src_item_id: Any) -> dict[str, Any]:
    world, uid, src_id = session.world, _uid(session), int(src_item_id)
    src = item.get(world, src_id)
    data = world.table("ARMEXCHANGE").get(int(exchange_id))
    the_bag = bag.Bag(world, uid)
    if src is None or data is None or the_bag.grid_id(src_id) == 0:
        raise RpcError("fake", "no such item or exchange")
    if int(data["exchange_item_id"]) != int(src["item_template_id"]):
        raise RpcError("fake", "the item does not fit the exchange")
    if int(data["exchange_req_belly"] or 0):
        _check(user.add_resource(world, uid, "belly_num", -int(data["exchange_req_belly"])))
    _sub_experience(world, uid, int(data["exchange_req_experience"] or 0))
    purple = int(data["exchange_req_purple_soul"] or 0)
    if purple:
        souls = soul.load(world, uid)
        if int(souls["purple"]) < purple:
            raise RpcError("fake", "not enough purple souls")
        souls["purple"] = int(souls["purple"]) - purple
        soul.save(world, souls)
    if data["exchange_req_items"]:
        _check(the_bag.delete_many_by_template(data["exchange_req_items"]))
    target_tpl = int(data["target_item_id"])
    if item.item_type(world, target_tpl) != item.ARM:
        raise RpcError("config", f"{target_tpl} is not equipment")
    target_id = item.add(world, target_tpl)[0]
    target = item.get(world, target_id)
    assert target is not None
    text = dict(target["va_item_text"] or {})
    text["reinforce_level"] = _reinforce_level(world, src, target_tpl, user.master_level(world, uid))
    if int((src["va_item_text"] or {}).get("gildlevel") or 0) > 0:
        text["gildlevel"] = _gild_level(world, src, target_tpl)
    src_text = src["va_item_text"] or {}
    _enchase(world, target_tpl, text, list(_gems(src_text).values()))
    text[forge.POTENTIAL] = _transfer_potential(world, int(src["item_template_id"]), target_tpl,
                                                dict(src_text.get(forge.POTENTIAL) or {}))
    text.pop(forge.RAND_REFRESH, None)
    text.pop(forge.FIXED_REFRESH, None)
    item.set_text(world, target_id, text)
    the_bag.remove_item(src_id)
    item.delete(world, src_id)
    _check(the_bag.add_item(target_id))
    upgraded = item.get(world, target_id)
    assert upgraded is not None
    from . import chat_template

    chat_template.upgrade_item(world, uid, src, upgraded)  # ChatTemplate::sendUpgradeItem
    return {SUCCESS: True, "target_item_id": target_id, "bag_modify": the_bag.update()}


@rpc("exchange.exchangeDirectItem")
@bag._failing_returns(_refused)
def exchange_direct_item(session: Session, exchange_id: Any, number: Any) -> dict[str, Any]:
    world, uid, number = session.world, _uid(session), int(number)
    if number <= 0:
        raise RpcError("fake", f"bad number {number}")
    data = world.table("DIRECTEXCHANGE").get(int(exchange_id))
    if data is None:
        raise RpcError("config", f"no direct exchange {exchange_id}")
    the_bag = bag.Bag(world, uid)
    _check(the_bag.delete_by_template(int(data["exchange_item_id"]), int(data["item_num"]) * number))
    _check(the_bag.add_by_template(int(data["target_item_id"]), int(data["target_item_num"]) * number))
    return {SUCCESS: True, "bag_modify": the_bag.update()}


def jewelry_stones(world: World, row: Mapping[str, Any]) -> tuple[int, int]:
    """(element stones, energy stones) from breaking a jewelry."""
    tpl = item.template(world, int(row["item_template_id"]))
    text = row["va_item_text"] or {}
    level = int(text.get("reinforce_level") or 0)
    value, before = 0.0, 0
    for step in dict(tpl["strengthProperty"]).values():
        limit, cost, rate = int(step["limit"]), int(step["costnum"]), int(step["rate"])
        if level >= limit:
            value += (limit - before) * cost * 10000 / rate
            before = limit
        else:
            value += (level - before) * cost * 10000 / rate
            break
    elements = int((value + int(tpl["base_decom_val"])) * int(tpl["reinforce_val_rate"]) / 10000)
    seals = world.table("JEWELRY_SEAL")
    seal = sum(int(seals[int(a)]["decom_val"]) for a in dict(text.get(jewelry.SEAL) or {}).values()
               if int(a) in seals)
    energy = int((seal + int(tpl["base_seal_val"])) * int(tpl["seal_val_rate"]) / 10000)
    return elements, energy


@rpc("exchange.exchangeJewelryItem")
@bag._failing_returns(_refused)
def exchange_jewelry_item(session: Session, item_id: Any) -> dict[str, Any]:
    world, uid, item_id = session.world, _uid(session), int(item_id)
    the_bag = bag.Bag(world, uid)
    row = _bag_item(world, the_bag, item_id)
    tid = int(row["item_template_id"])
    _check(item.item_type(world, tid) == item.JEWELRY)
    _check(bool(item.attr(world, tid, "canSplit")) and bool(item.attr(world, tid, "strengthProperty")))
    elements, energy = jewelry_stones(world, row)
    _sub_experience(world, uid, int(item.attr(world, tid, "yueli") or 0))
    the_bag.delete_item(item_id)
    jewelry.add_stones(world, uid, energy=energy, element=elements)
    the_bag.update()
    return {SUCCESS: True, "items": {"elementsStone": elements, "energyStone": energy}}


@rpc("exchange.exchangeHorseDecorationItem")
@bag._failing_returns(_refused)
def exchange_horse_decoration_item(session: Session, item_id: Any) -> dict[str, Any]:
    world, uid, item_id = session.world, _uid(session), int(item_id)
    the_bag = bag.Bag(world, uid)
    row = _bag_item(world, the_bag, item_id)
    tid, num = int(row["item_template_id"]), int(row["item_num"])
    name = "split_cost" if item.item_type(world, tid) == item.MOUNT else "decoration_split_code"
    cost = item.attr(world, tid, name)
    _check(bool(cost))
    the_bag.delete_item(item_id)
    _sub_experience(world, uid, int(cost[0]) * num)
    user.add_resource(world, uid, "belly_num", int(cost[1]) * num)
    horsedecoration.add_resource(world, uid, int(cost[2]) * num)
    the_bag.update()
    return {SUCCESS: True}


@rpc("exchange.exchangeDaimonAppleItem")
@bag._failing_returns(_refused)
def exchange_daimon_apple_item(session: Session, item_id: Any) -> dict[str, Any]:
    world, uid, item_id = session.world, _uid(session), int(item_id)
    the_bag = bag.Bag(world, uid)
    row = _bag_item(world, the_bag, item_id)
    tid = int(row["item_template_id"])
    _check(item.item_type(world, tid) == item.DAIMONAPPLE)
    _check(not load(world, uid)["va_items"])
    _check(the_bag.remove_item(item_id))
    _sub_experience(world, uid, int(item.attr(world, tid, "decompose_need_prestige") or 0))
    daimon_apple.return_exp_kernel(world, uid, row)
    items = {int(k): int(v) for k, v in dict(item.attr(world, tid, "decompose_item") or {}).items()}
    _set(world, uid, item_id, items)
    the_bag.update()
    return {SUCCESS: True, "va_items": items}
