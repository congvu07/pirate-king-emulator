"""Gem exploring (``rpcfw/module/explore``): the explore NPC of a town (``TOWN.town_services.town_discovery``).

An explore site (``EXPLORE``) has 2 to 5 spots; the first is always open. Exploring an open spot rolls its drop table
(``droptableId``) and may open the next spot (``rate`` in 10 000); every spot but the first closes once explored.
The first exploring of the game day is free, later ones cost the spot's ``spend`` belly. Finds wait in the site's
store (up to 200) until moved to the bag (gems only) or sold. With ``retainQuality`` set, finds that are not gems are
sold at once and gems below that quality become gem experience. Opening spots 3 and 4 earns points; with 250 points
the fourth spot rolls a better table (220011). VIPs may explore quickly (repeat until a belly budget is spent) and
open a closed spot for gold.

Explores count for activity points; each find is announced (``MSG_EXPLORE_ITEM``).
"""

from __future__ import annotations

import random
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import active, bag, city, daytask, gem_matrix, item, switch, task, trade, user

TABLE = "t_explore"
#: ``SwitchDef::EXPLORE``; ``TaskOperateType::EXPLORE``
SWITCH_EXPLORE, OPERATE_EXPLORE = 24, 16
#: ``ExploreConf``
NEXT_PROB_BASE = 10000
ITEM_NUM = 200
DROP_ID_OPEN_BOX = 210001
POS_INTEGRAL = [0, 0, 0, 2, 5]
POS_CHANGE_DROPID = 4
INTEGRAL_CHANGE_DROPID = 250
CHANGED_DROPID = 220011
QUICK_EXPLORE_ARR = [500000, 1000000, 2000000, 5000000, 10000000, 100000000, 200000000]
DEFAULT_QUICK_EXPLORE = 500000
#: ``ItemDef::ITEM_GEM``
ITEM_GEM = 2


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _check(session: Session, explore_id: int) -> None:
    """``Explore::__construct`` and ``checkTownExploreService``: open, and offered by the current town."""
    if not switch.is_open(session.world, _uid(session), SWITCH_EXPLORE):
        raise RpcError("fake", "exploring is not open")
    town = session.world.table("TOWN").get(city.current_town(session)) or {}
    offered = (town.get("town_services") or {}).get("town_discovery") or {}
    if explore_id not in {int(v) for v in offered.values()}:
        raise RpcError("fake", f"explore site {explore_id} is not in this town")


class Site:
    """``ExploreObj``: one character's explore site."""

    def __init__(self, world: World, uid: int, explore_id: int) -> None:
        self.world, self.uid, self.id = world, uid, explore_id
        config = world.table("EXPLORE").get(explore_id)
        if config is None:
            raise RpcError("fake", f"no explore site {explore_id}")
        self.spots = {int(k): v for k, v in config["pos"].items()}
        where = [("uid", "=", uid), ("exploreId", "=", explore_id)]
        row = world.database.select_one(TABLE, ["explore_time", "integral", "va_explore"], where)
        if row is None:
            row = {"explore_time": 0, "integral": 0,
                   "va_explore": {"pos": [1] + [0] * (len(self.spots) - 1), "items": []}}
            world.database.insert(TABLE, {"uid": uid, "exploreId": explore_id, **row})
        va = row["va_explore"] or {}
        pos = va.get("pos") or []
        self.pos = [int(v) for v in (pos.values() if isinstance(pos, dict) else pos)]
        items = va.get("items") or []
        self.items = [int(v) for v in (items.values() if isinstance(items, dict) else items)]
        self.explore_time = int(row["explore_time"])
        self.integral = int(row["integral"])
        self.first_new = len(self.items)

    def save(self) -> None:
        self.world.database.update(TABLE, {"explore_time": self.explore_time, "integral": self.integral,
                                           "va_explore": {"pos": self.pos, "items": self.items}},
                                   [("uid", "=", self.uid), ("exploreId", "=", self.id)])
        if len(self.items) > self.first_new:  # ExploreObj::save: each new find is announced (red / purple)
            from . import chat_template

            for item_id in self.new_items():
                chat_template.items_gained(self.world, self.uid, [item_id], chat_template.MSG_EXPLORE_ITEM)

    def new_items(self) -> list[int]:
        return self.items[self.first_new:]

    def _find(self, template_id: int, retain_quality: int) -> tuple[int, int, int]:
        """Keep a find in the store, or turn it into belly (not a gem) or gem experience (below the quality kept).
        Returns (belly, gem experience, template of the gem turned into experience)."""
        is_gem = item.item_type(self.world, template_id) == ITEM_GEM
        quality = int(item.attr(self.world, template_id, "item_quality") or 0)
        if retain_quality == 0 or (is_gem and quality >= retain_quality):
            self.items.extend(item.add(self.world, template_id, 1))
            return 0, 0, 0
        if not is_gem:
            return int(item.attr(self.world, template_id, "sell_price") or 0), 0, 0
        return 0, int(item.attr(self.world, template_id, "exp") or 0), template_id

    def explore(self, spot: int, retain_quality: int) -> tuple[int, int, int]:
        """``ExploreObj::explore``"""
        if spot == POS_CHANGE_DROPID and self.integral >= INTEGRAL_CHANGE_DROPID:
            self.integral -= INTEGRAL_CHANGE_DROPID
            drop_id = CHANGED_DROPID
        else:
            drop_id = int(self.spots[spot]["droptableId"])
        templates = bag.drop_templates(self.world, drop_id)
        if spot + 1 in self.spots and random.randint(1, NEXT_PROB_BASE) <= int(self.spots[spot + 1]["rate"]):
            self.pos[spot + 1] = 1
            self.integral += POS_INTEGRAL[spot + 1]
        if spot != 0:
            self.pos[spot] = 0
        self.explore_time = int(time.time())
        if not templates:
            return 0, 0, 0
        return self._find(templates[0][0], retain_quality)

    def spend(self, spot: int) -> int:
        """The belly a spot costs now: nothing for the day's first exploring."""
        return int(self.spots[spot]["spend"]) if is_same_day(self.explore_time) else 0

    def best_open_spot(self) -> int:
        return max((k for k, v in enumerate(self.pos) if v), default=0)


def _item_info(world: World, item_id: int) -> Any:
    row = item.get(world, item_id)
    return item.info(world, row) if row else 0


@rpc("explore.getExplore")
def get_explore(session: Session, explore_id: Any, conf_key: Any = 0) -> dict[str, Any]:
    world, uid, explore_id = session.world, _uid(session), int(explore_id)
    _check(session, explore_id)
    site = Site(world, uid, explore_id)
    rows = item.get_many(world, site.items)
    if any(i not in rows for i in site.items):
        site.items = [i for i in site.items if i in rows]
        site.save()
    result: dict[str, Any] = {
        "explore_time": site.explore_time, "pos": site.pos,
        "config": {"quick_explore_arr": QUICK_EXPLORE_ARR, "default_quick_explore": DEFAULT_QUICK_EXPLORE},
        "items": [item.info(world, rows[i]) for i in site.items],
    }
    if conf_key not in (0, "0", None):
        va_user = user.get_fields(world, uid, ["va_user"])["va_user"] or {}
        arr = va_user.get("arr_config") or {}
        if conf_key in arr:
            result[conf_key] = arr[conf_key]
    board = gem_matrix.get_info(world, uid)
    result.update(matrix_score=board["score"], matrix_elite=board["elite"])
    return result


@rpc("explore.explorePos")
def explore_pos(session: Session, explore_id: Any, sn_pos: Any, retain_quality: Any) -> dict[str, Any]:
    """Explore one open spot."""
    world, uid, explore_id = session.world, _uid(session), int(explore_id)
    spot, retain = int(sn_pos), int(retain_quality)
    _check(session, explore_id)
    site = Site(world, uid, explore_id)
    if not 0 <= spot < len(site.pos) or site.pos[spot] == 0:
        raise RpcError("fake", f"spot {spot} is not open")
    if not user.add_resource(world, uid, "belly_num", -site.spend(spot)):
        raise RpcError("fake", "not enough belly")
    if len(site.items) >= ITEM_NUM:
        raise RpcError("fake", "the store is full")
    belly, gem_exp, gem_tpl = site.explore(spot, retain)
    user.add_resource(world, uid, "belly_num", belly)
    user.add_resource(world, uid, "gem_exp", gem_exp)
    site.save()
    task.notify_operate(world, uid, OPERATE_EXPLORE)
    active.add_times(world, uid, active.EXPLORE)
    daytask.notify(world, uid, daytask.TREASURE)
    new = site.new_items()
    return {"trash_belly": belly, "gem_exp": gem_exp, "item_tpl_id": gem_tpl,
            "item": _item_info(world, new[0]) if new else 0, "ret": "ok", "pos": site.pos,
            "newPos": spot + 1 if spot + 1 < len(site.pos) and site.pos[spot + 1] == 1 else -1}


@rpc("explore.quickExplore")
def quick_explore(session: Session, explore_id: Any, total_belly: Any, retain_quality: Any) -> dict[str, Any]:
    """VIP quick exploring: always the best open spot, until ``total_belly`` is spent or the store is full."""
    world, uid, explore_id = session.world, _uid(session), int(explore_id)
    budget, retain = int(total_belly), int(retain_quality)
    _check(session, explore_id)
    if budget not in QUICK_EXPLORE_ARR:
        raise RpcError("fake", f"budget {budget} is not offered")
    fields = user.get_fields(world, uid, ["belly_num", "vip"])
    if int(fields["belly_num"]) < budget or not int(world.table("VIP")[int(fields["vip"])].get("quick_explore") or 0):
        raise RpcError("fake", "quick exploring needs the belly and a VIP level")
    site = Site(world, uid, explore_id)
    result = {"cost_belly": 0, "explore_num": 0, "trash_num": 0, "trash_belly": 0, "gem_exp": 0}
    for _ in range(9999):
        if len(site.items) >= ITEM_NUM:
            break
        spot = site.best_open_spot()
        need = site.spend(spot)
        if result["cost_belly"] + need > budget:
            break
        result["cost_belly"] += need
        belly, gem_exp, _tpl = site.explore(spot, retain)
        if belly:
            result["trash_num"] += 1
            result["trash_belly"] += belly
        result["gem_exp"] += gem_exp
        result["explore_num"] += 1
    user.add_resource(world, uid, "belly_num", result["trash_belly"] - result["cost_belly"])
    user.add_resource(world, uid, "gem_exp", result["gem_exp"])
    site.save()
    task.notify_operate(world, uid, OPERATE_EXPLORE)
    active.add_times(world, uid, active.EXPLORE)
    daytask.notify(world, uid, daytask.TREASURE, 10)
    infos = item.infos(world, site.new_items())
    return {**result, "items": list(infos.values()), "pos": site.pos, "ret": "ok"}


@rpc("explore.sell")
def sell(session: Session, explore_id: Any, item_ids: Any) -> str:
    world, uid, explore_id = session.world, _uid(session), int(explore_id)
    ids = [int(i) for i in (item_ids.values() if isinstance(item_ids, dict) else item_ids or [])]
    if not ids:
        raise RpcError("fake", "nothing to sell")
    _check(session, explore_id)
    site = Site(world, uid, explore_id)
    for item_id in ids:
        if item_id not in site.items:
            raise RpcError("fake", f"item {item_id} is not in the store")
        if not trade.sell_no_update(world, uid, item_id, 1):
            raise RpcError("sys", f"item {item_id} cannot be sold")
        item.delete(world, item_id)
        site.items.remove(item_id)
    site.save()
    return "ok"


@rpc("explore.moveToBag")
def move_to_bag(session: Session, explore_id: Any, item_ids: Any = None) -> dict[str, Any]:
    """Move the gems of the store (or of ``item_ids``) to the bag; ``ret`` is ``bag`` when it filled up."""
    world, uid, explore_id = session.world, _uid(session), int(explore_id)
    _check(session, explore_id)
    wanted = None if item_ids is None else {int(i) for i in (item_ids.values() if isinstance(item_ids, dict)
                                                              else item_ids)}
    site = Site(world, uid, explore_id)
    the_bag = bag.Bag(world, uid)
    rows = item.get_many(world, site.items)
    ret, kept = "ok", []
    for item_id in site.items:
        if wanted is not None and item_id not in wanted:
            kept.append(item_id)
            continue
        row = rows.get(item_id)
        if row is None:
            continue
        if item.item_type(world, int(row["item_template_id"])) != ITEM_GEM:
            kept.append(item_id)
        elif not the_bag.add_item(item_id):
            kept.append(item_id)
            ret = "bag"
    site.items = kept
    grid = the_bag.update()
    site.save()
    return {"ret": ret, "grid": grid, "items": list(item.infos(world, kept).values())}


@rpc("explore.getBoxByGold")
def get_box_by_gold(session: Session, explore_id: Any, sn_pos: Any, retain_quality: Any) -> dict[str, Any]:
    """VIP: open the site's gold spot (``VIP.explore_vip``) and take a find from the box table (210001)."""
    world, uid, explore_id = session.world, _uid(session), int(explore_id)
    spot, retain = int(sn_pos), int(retain_quality)
    _check(session, explore_id)
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    offer = (world.table("VIP")[vip].get("explore_vip") or {}).get(explore_id)
    if not offer or int(offer["pos"]) != spot:
        raise RpcError("fake", "this spot cannot be opened for gold")
    site = Site(world, uid, explore_id)
    if site.pos[spot] == 1:
        raise RpcError("fake", "the spot is open")
    if len(site.items) >= ITEM_NUM:
        raise RpcError("fake", "the store is full")
    if not user.add_resource(world, uid, "gold_num", -int(offer["gold"])):
        raise RpcError("fake", "not enough gold")
    site.pos[spot] = 1
    site.integral += POS_INTEGRAL[spot]
    templates = bag.drop_templates(world, DROP_ID_OPEN_BOX)
    belly, gem_exp, gem_tpl = site._find(templates[0][0], retain) if templates else (0, 0, 0)
    # rpcfw credited only the gem experience here, not the belly of a find sold at once; kept.
    user.add_resource(world, uid, "gem_exp", gem_exp)
    site.save()
    new = site.new_items()
    result: dict[str, Any] = {"ret": "ok", "item": _item_info(world, new[0]) if new else 0, "trash_belly": belly,
                              "gem_exp": gem_exp}
    if gem_tpl:
        result["item_tpl_id"] = gem_tpl
    return result
