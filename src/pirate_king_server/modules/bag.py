"""The inventory (``rpcfw/module/bag``): four bags of grids holding item ids, stored in ``t_bag`` (uid, gid, item_id).

Grid ids say which bag a grid is in: user bag from 1 (300 grids open, up to 360 bought with gold), temporary bag
from 1000001 (overflow; items expire after 3 days), mission bag from 2000001 (quest items), depot from 3000001.

``Bag`` mirrors rpcfw's class: it loads the grids, changes them in memory, and ``update()`` writes the changed
grids and returns their new contents (``bag_modify``), which is what the client applies. Items themselves are
written by ``modules/item.py`` as they change. Every RPC runs in one transaction (``rpc/registry.py``); a method
that fails half-way raises ``_Failed`` inside a savepoint, which undoes its changes as rpcfw did by never calling
``update()``.
"""

from __future__ import annotations

import functools
import time
from collections.abc import Callable, Mapping
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import item, user

TABLE = "t_bag"
NO_ITEM = item.NO_ITEM

# BagDef
USER_BAG_GRID_START = 1
TMP_BAG_GRID_START = 1_000_001
MISSION_BAG_GRID_START = 2_000_001
DEPOT_BAG_GRID_START = 3_000_001
# BagConfig
USER_BAG_GRID_NUM = 360
TMP_BAG_GRID_NUM = 3600
MISSION_BAG_GRID_NUM = 360
DEPOT_BAG_GRID_NUM = 360
BAG_UNLOCK_GID_START = 300
BAG_UNLOCK_GOLD = 2
BAG_UNLOCK_GOLD_STEP = 1
BAG_UNLOCK_ITEM_ID = 120009
DEPOT_BAG_UNLOCK_GID_START = 300
DEPOT_BAG_UNLOCK_GOLD = 4
DEPOT_BAG_UNLOCK_GOLD_STEP = 2
DEPOT_BAG_UNLOCK_ITEM_ID = 120035
TMP_BAG_EXPIRE_TIME = 259_200

USER, TMP, MISSION, DEPOT = "user_bag", "tmp_bag", "mission_bag", "depot_bag"


class _Failed(Exception):
    """A bag operation gave up; its changes are rolled back."""


def bag_of(gid: int) -> str:
    """``gid2Bag``."""
    if gid < TMP_BAG_GRID_START:
        return USER
    if gid < MISSION_BAG_GRID_START:
        return TMP
    if gid < DEPOT_BAG_GRID_START:
        return MISSION
    return DEPOT


class Bag:
    def __init__(self, world: World, uid: int) -> None:
        self.world = world
        self.uid = uid
        self.bags: dict[str, dict[int, int]] = {USER: {}, TMP: {}, MISSION: {}, DEPOT: {}}
        for row in world.database.select(TABLE, ["gid", "item_id"], [("uid", "=", uid)]):
            self.bags[bag_of(int(row["gid"]))][int(row["gid"])] = int(row["item_id"])
        self.original = {k: dict(v) for k, v in self.bags.items()}
        self.modified: list[int] = []
        self._init_bag()
        self._expire()

    # -- properties ---------------------------------------------------------------------------------------------
    @property
    def user_max_grid(self) -> int:
        return len(self.bags[USER])

    @property
    def depot_max_grid(self) -> int:
        return len(self.bags[DEPOT])

    def set(self, gid: int, item_id: int) -> None:
        """``setBagData``."""
        self.bags[bag_of(gid)][gid] = item_id
        self.modified.append(gid)

    # -- setup -------------------------------------------------------------------------------------------------
    def _init_bag(self) -> None:
        """``initBag``: the first 300 grids of the user bag and of the depot always exist."""
        start = self.user_max_grid + USER_BAG_GRID_START if self.user_max_grid else USER_BAG_GRID_START
        for gid in range(start, USER_BAG_GRID_START + BAG_UNLOCK_GID_START):
            self.set(gid, NO_ITEM)
        start = self.depot_max_grid + DEPOT_BAG_GRID_START if self.depot_max_grid else DEPOT_BAG_GRID_START
        for gid in range(start, DEPOT_BAG_UNLOCK_GID_START + DEPOT_BAG_GRID_START):
            self.set(gid, NO_ITEM)

    def _expire(self) -> None:
        """``expire``: temporary-bag items older than three days disappear."""
        now = int(time.time())
        rows = item.get_many(self.world, self.bags[TMP].values())
        for gid, item_id in list(self.bags[TMP].items()):
            if item_id == NO_ITEM:
                continue
            row = rows.get(item_id)
            if row is None or now > int(row["item_time"]) + TMP_BAG_EXPIRE_TIME:
                self.set(gid, NO_ITEM)
                if row is not None:
                    item.delete(self.world, item_id)
        self.update()

    # -- reading -------------------------------------------------------------------------------------------------
    def grid_info(self, gid: int) -> dict[str, Any]:
        """``gridInfo``: the item in a grid, or ``{}``."""
        item_id = self.bags[bag_of(gid)].get(gid, NO_ITEM)
        if item_id == NO_ITEM:
            return {}
        row = item.get(self.world, item_id)
        if row is None:
            self.set(gid, NO_ITEM)
            return {}
        return item.info(self.world, row)

    def _info(self, name: str) -> dict[int, dict[str, Any]]:
        rows = item.get_many(self.world, self.bags[name].values())
        result: dict[int, dict[str, Any]] = {}
        for gid, item_id in self.bags[name].items():
            if item_id == NO_ITEM:
                continue
            if item_id in rows:
                result[gid] = item.info(self.world, rows[item_id])
            else:
                self.set(gid, NO_ITEM)
                result[gid] = {}
        return result

    def bag_info(self) -> dict[str, Any]:
        result: dict[str, Any] = {name: self._info(name) for name in (USER, TMP, MISSION, DEPOT)}
        result.update({
            "user_bag_grid_start": USER_BAG_GRID_START, "tmp_bag_grid_start": TMP_BAG_GRID_START,
            "mission_bag_grid_start": MISSION_BAG_GRID_START, "depot_bag_grid_start": DEPOT_BAG_GRID_START,
            "user_bag_max_grid": self.user_max_grid, "depot_bag_max_grid": self.depot_max_grid,
            "user_bag_grid_num": USER_BAG_GRID_NUM, "tmp_bag_grid_num": TMP_BAG_GRID_NUM,
            "mission_bag_grid_num": MISSION_BAG_GRID_NUM, "depot_bag_grid_num": DEPOT_BAG_GRID_NUM,
            "tmp_bag_expire_time": TMP_BAG_EXPIRE_TIME,
        })
        self.update()
        return result

    def grid_id(self, item_id: int, in_tmp_bag: bool = True) -> int:
        """``getGridID``: where an item is (user, mission, depot, then temporary bag); 0 if nowhere."""
        if item_id == NO_ITEM:
            return 0
        order = [USER, MISSION, DEPOT] + ([TMP] if in_tmp_bag else [])
        for name in order:
            for gid, value in self.bags[name].items():
                if value == item_id:
                    return gid
        return 0

    def _bag_for_template(self, template_id: int) -> str:
        return MISSION if item.item_type(self.world, template_id) == item.MISSION else USER

    def item_num_by_template(self, template_id: int) -> int:
        """``getItemNumByTemplateID``."""
        bag = self.bags[self._bag_for_template(template_id)]
        rows = item.get_many(self.world, bag.values())
        return sum(int(r["item_num"]) for r in rows.values() if r["item_template_id"] == template_id)

    def item_ids_by_type(self, kind: int) -> list[int]:
        """``getItemIdsByItemType``."""
        bag = self.bags[MISSION if kind == item.MISSION else USER]
        rows = item.get_many(self.world, bag.values())
        return [i for i in bag.values()
                if i in rows and item.item_type(self.world, rows[i]["item_template_id"]) == kind]

    # -- adding -----------------------------------------------------------------------------------------------
    def _add_to(self, item_id: int, name: str, start: int, end: int, insert: bool) -> bool:
        """``__addItem``: top up stacks of the same item first, then take the first free grid."""
        row = item.get(self.world, item_id)
        if row is None:
            return False
        bag = self.bags[name]
        template_id = int(row["item_template_id"])
        stack = item.stackable(self.world, template_id)

        def free_grid() -> int | None:
            for gid in range(start, end):
                if (insert and gid not in bag) or bag.get(gid, -1) == NO_ITEM:
                    return gid
            return None

        if stack == item.CAN_NOT_STACKABLE:
            gid = free_grid()
            if gid is None:
                return False
            self.set(gid, item_id)
            return True

        rows = item.get_many(self.world, bag.values())
        partial: list[int] = []
        remaining = int(row["item_num"])
        for gid in range(start, end):
            other = rows.get(bag.get(gid, NO_ITEM))
            if other is not None and other["item_template_id"] == template_id and int(other["item_num"]) < stack:
                partial.append(gid)
                remaining -= stack - int(other["item_num"])
            if remaining <= 0:
                break
        target = free_grid() if remaining > 0 else None
        if remaining > 0 and target is None:
            return False
        for gid in partial:
            item.union(self.world, item_id, bag[gid])
            self.modified.append(gid)
        if target is not None:
            item.set_num(self.world, item_id, remaining)
            self.set(target, item_id)
        return True

    def add_item(self, item_id: int, in_tmp_bag: bool = False) -> bool:
        """``addItem``: quest items go to the mission bag; the rest to the user bag, or the temporary bag if full."""
        row = item.get(self.world, item_id)
        if row is None:
            return False
        if item.item_type(self.world, row["item_template_id"]) == item.MISSION:
            return self._add_to(item_id, MISSION, MISSION_BAG_GRID_START,
                                MISSION_BAG_GRID_START + MISSION_BAG_GRID_NUM, True)
        if self._add_to(item_id, USER, USER_BAG_GRID_START, USER_BAG_GRID_START + USER_BAG_GRID_NUM, False):
            return True
        return in_tmp_bag and self._add_to_tmp(item_id)

    def _add_to_tmp(self, item_id: int) -> bool:
        for gid in range(TMP_BAG_GRID_START, TMP_BAG_GRID_START + TMP_BAG_GRID_NUM):
            if self.bags[TMP].get(gid, NO_ITEM) == NO_ITEM:
                self.set(gid, item_id)
                return True
        return False

    def add_items(self, item_ids: list[int], in_tmp_bag: bool = False) -> bool:
        return all(self.add_item(i, in_tmp_bag) for i in item_ids)

    def add_by_template(self, template_id: int, num: int, in_tmp_bag: bool = False) -> bool:
        """``addItemByTemplateID``."""
        return self.add_items(item.add(self.world, template_id, num, self.uid), in_tmp_bag)

    def add_many_by_template(self, templates: Mapping[Any, Any], in_tmp_bag: bool = False) -> bool:
        """``addItemsByTemplateID``."""
        return all(self.add_by_template(int(t), int(n), in_tmp_bag) for t, n in templates.items())

    def drop(self, drop_id: int, in_tmp_bag: bool = False) -> bool:
        """``dropItem``: roll a drop table into the bag."""
        ids = drop_items(self.world, drop_id, self.uid)
        for i, item_id in enumerate(ids):
            if not self.add_item(item_id, in_tmp_bag):
                for rest in ids[i:]:
                    item.delete(self.world, rest)
                return False
        return True

    # -- removing ---------------------------------------------------------------------------------------------
    def remove_item(self, item_id: int, in_tmp_bag: bool = False) -> bool:
        """``removeItem``: take an item out of its grid (it still exists, e.g. now worn by a hero)."""
        gid = self.grid_id(item_id, in_tmp_bag)
        if gid == 0:
            return False
        self.set(gid, NO_ITEM)
        return True

    def delete_item(self, item_id: int, in_tmp_bag: bool = False) -> bool:
        if not self.remove_item(item_id, in_tmp_bag):
            return False
        item.delete(self.world, item_id)
        return True

    def decrease_item(self, item_id: int, num: int) -> bool:
        """``decreaseItem``."""
        gid = self.grid_id(item_id)
        if gid == 0 or not item.decrease(self.world, item_id, num):
            return False
        if item.get(self.world, item_id) is None:
            self.set(gid, NO_ITEM)
        self.modified.append(gid)
        return True

    def delete_by_template(self, template_id: int, num: int) -> bool:
        """``deleteItembyTemplateID``: use up ``num`` of an item, from the first grids on."""
        if num <= 0:
            return False
        bag = self.bags[self._bag_for_template(template_id)]
        if self.item_num_by_template(template_id) < num:
            return False
        rows = item.get_many(self.world, bag.values())
        for item_id in list(bag.values()):
            if num <= 0:
                break
            row = rows.get(item_id)
            if row is None or row["item_template_id"] != template_id:
                continue
            have = int(row["item_num"])
            if have > num:
                self.decrease_item(item_id, num)
                num = 0
            else:
                self.delete_item(item_id)
                num -= have
        return num == 0

    def delete_many_by_template(self, templates: Mapping[Any, Any]) -> bool:
        return all(self.delete_by_template(int(t), int(n)) for t, n in templates.items())

    # -- saving -------------------------------------------------------------------------------------------------
    def update(self) -> dict[int, dict[str, Any]]:
        """Write the changed grids; returns ``{gid: gridInfo}`` for every grid touched since the last update."""
        changed = [
            (self.uid, gid, item_id)
            for name, bag in self.bags.items()
            for gid, item_id in bag.items()
            if self.original[name].get(gid) != item_id
        ]
        if changed:
            self.world.database.conn.executemany(
                "INSERT OR REPLACE INTO t_bag (uid, gid, item_id) VALUES (?, ?, ?)", changed
            )
        self.original = {k: dict(v) for k, v in self.bags.items()}
        touched = list(dict.fromkeys(self.modified))
        self.modified = []
        if touched or changed:  # Bag::update: TaskNotify::itemChange
            from . import task

            task.notify_item_change(self.world, self.uid)
        infos = {gid: self.grid_info(gid) for gid in touched}
        arms = [int(i["item_template_id"]) for i in infos.values()
                if i and item.item_type(self.world, int(i["item_template_id"])) == item.ARM]
        qualities = {int(item.attr(self.world, tid, "item_quality") or 0) for tid in arms}
        if qualities:  # Bag::update: the arms' colours (ITEM_COLOR)
            from . import achievements

            for quality in sorted(qualities):
                achievements.notify(self.world, self.uid, achievements.ITEM_COLOR, quality)
        return infos


def drop_templates(world: World, drop_id: int) -> list[tuple[int, int]]:
    """``Drop::dropItem``: roll a drop table; ``(template, count)`` pairs, no item made yet."""
    drops = world.table("DROPITEM")
    if drop_id not in drops:
        raise RpcError("fake", f"invalid drop table {drop_id}")
    return roll(drops[drop_id])


def roll(drop: Any) -> list[tuple[int, int]]:
    """One roll of a ``DROPITEM`` table: ``(template, count)`` pairs."""
    if not drop:
        return []
    key = item.weighted_sample(drop["drop_list_type_num_list"], 1, replace=True)[0]
    count = int(drop["drop_list_type_num_list"][key]["drop_list_type_num"])
    if count == 0:
        return []
    return [(int(drop["drop_list"][k]["item_template_id"]), int(drop["drop_list"][k]["item_num"]))
            for k in item.weighted_sample(drop["drop_list"], count, replace=False)]


def drop_items(world: World, drop_id: int, uid: int | None = None) -> list[int]:
    """``ItemManager::dropItem`` (``Drop::dropItem``): roll a drop table, creating the items."""
    ids: list[int] = []
    for template_id, num in drop_templates(world, drop_id):
        ids.extend(item.add(world, template_id, num, uid))
    return ids


def get_bag(session: Session) -> Bag:
    assert session.uid is not None
    return Bag(session.world, session.uid)


def _failing_returns(default: Callable[[], Any]) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Answer ``default()`` (rpcfw's ``return $return``/``FALSE``) when the handler raises ``_Failed``, after rolling
    back whatever it changed."""

    def wrap(handler: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(handler)
        def run(session: Session, *args: Any) -> Any:
            try:
                with session.world.database.transaction():
                    return handler(session, *args)
            except _Failed:
                return default()

        return run

    return wrap


def _check(ok: bool) -> None:
    if not ok:
        raise _Failed


# -- RPC methods (Bag implements IBag) ---------------------------------------------------------------------------------
@rpc("bag.bagInfo")
def bag_info(session: Session) -> dict[str, Any]:
    return get_bag(session).bag_info()


@rpc("bag.gridInfo")
def grid_info(session: Session, gid: Any) -> dict[str, Any]:
    return get_bag(session).grid_info(int(gid))


@rpc("bag.gridInfos")
def grid_infos(session: Session, gids: Any) -> dict[int, dict[str, Any]]:
    bag = get_bag(session)
    return {int(g): bag.grid_info(int(g)) for g in _as_list(gids)}


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, dict):
        return list(value.values())
    return list(value or [])


@rpc("bag.moveItem")
def move_item(session: Session, src_gid: Any, des_gid: Any) -> bool:
    """Swap two grids of the user bag/depot, or pour one stack into another of the same item."""
    bag = get_bag(session)
    src_gid, des_gid = int(src_gid), int(des_gid)
    if src_gid == des_gid:
        return False

    def content(gid: int) -> int | None:
        if gid >= DEPOT_BAG_GRID_START:
            return bag.bags[DEPOT].get(gid)
        return bag.bags[USER].get(gid) if bag_of(gid) == USER else None

    src_id, des_id = content(src_gid), content(des_gid)
    if src_id is None or des_id is None or src_id == NO_ITEM:
        return False
    src = item.get(session.world, src_id)
    des = item.get(session.world, des_id)
    if src is None:
        return False
    stack = des is not None and src["item_template_id"] == des["item_template_id"] and (
        item.stackable(session.world, src["item_template_id"]) != item.CAN_NOT_STACKABLE
    )
    if not stack:
        bag.set(src_gid, des_id)
        bag.set(des_gid, src_id)
    else:
        item.union(session.world, src_id, des_id)
        if item.get(session.world, src_id) is None:
            bag.set(src_gid, NO_ITEM)
    bag.update()
    return True


@rpc("bag.swapBagDepot")
def swap_bag_depot(session: Session, gid: Any) -> Any:
    """Move an item between the user bag and the depot."""
    bag = get_bag(session)
    gid = int(gid)
    if USER_BAG_GRID_START <= gid < TMP_BAG_GRID_START:
        if gid not in bag.bags[USER]:
            raise RpcError("fake", f"no grid {gid}")
        item_id = bag.bags[USER][gid]
        row = item.get(session.world, item_id)
        if row is None or item.item_type(session.world, row["item_template_id"]) == item.MISSION:
            return []
        if not bag._add_to(item_id, DEPOT, DEPOT_BAG_GRID_START, DEPOT_BAG_GRID_START + DEPOT_BAG_GRID_NUM, False):
            return []
    elif gid >= DEPOT_BAG_GRID_START:
        if gid not in bag.bags[DEPOT]:
            raise RpcError("fake", f"no grid {gid}")
        item_id = bag.bags[DEPOT][gid]
        if not bag.add_item(item_id):
            return []
    else:
        raise RpcError("fake", f"grid {gid} is not in the bag or the depot")
    bag.set(gid, NO_ITEM)
    return bag.update()


@rpc("bag.destoryItem")
def destroy_item(session: Session, gid: Any, item_id: Any) -> bool:
    bag = get_bag(session)
    gid, item_id = int(gid), int(item_id)
    if bag.bags[bag_of(gid)].get(gid) != item_id:
        return False
    row = item.get(session.world, item_id)
    if row is not None:
        if not item.can_destroy(session.world, row["item_template_id"]):
            return False
        item.delete(session.world, item_id)
    bag.set(gid, NO_ITEM)
    bag.update()
    return True


@rpc("bag.receiveItem")
def receive_item(session: Session, gid: Any, item_id: Any) -> dict[str, Any]:
    """Move an item from the temporary bag into the user bag."""
    bag = get_bag(session)
    gid, item_id = int(gid), int(item_id)
    if bag.bags[TMP].get(gid) != item_id:
        return {}
    if not bag._add_to(item_id, USER, USER_BAG_GRID_START, USER_BAG_GRID_START + USER_BAG_GRID_NUM, False):
        return {"receive_success": False}
    bag.set(gid, NO_ITEM)
    return {"receive_success": True, "bag_modify": bag.update()}


def _open_grids(session: Session, num: Any, depot: bool, by_item: bool) -> Any:
    bag = get_bag(session)
    num = int(num)
    name, start, total = (DEPOT, DEPOT_BAG_GRID_START, DEPOT_BAG_GRID_NUM) if depot else (USER, 1, USER_BAG_GRID_NUM)
    current = len(bag.bags[name])
    if num <= 0 or current > total or current + num > total:
        raise _Failed
    if by_item:
        _check(bag.delete_by_template(DEPOT_BAG_UNLOCK_ITEM_ID if depot else BAG_UNLOCK_ITEM_ID, num))
    for _ in range(num):
        bag.set(current + start, NO_ITEM)
        if not by_item:
            base, step, first = (
                (DEPOT_BAG_UNLOCK_GOLD, DEPOT_BAG_UNLOCK_GOLD_STEP, DEPOT_BAG_UNLOCK_GID_START) if depot
                else (BAG_UNLOCK_GOLD, BAG_UNLOCK_GOLD_STEP, BAG_UNLOCK_GID_START)
            )
            _check(user.add_resource(session.world, bag.uid, "gold_num", -(base + (current - first) * step)))
        current += 1
    modify = bag.update()
    if not depot:
        from . import achievements

        achievements.notify(session.world, bag.uid, achievements.BAG_GRID_NUM, len(bag.bags[USER]))
    return {"open_success": True, "bag_modify": modify} if by_item else True


@rpc("bag.openGrid")
@_failing_returns(lambda: False)
def open_grid(session: Session, num: Any) -> Any:
    """Buy user-bag grids with gold (2 gold for grid 301, one more for each next one)."""
    return _open_grids(session, num, depot=False, by_item=False)


@rpc("bag.openDepotGrid")
@_failing_returns(lambda: False)
def open_depot_grid(session: Session, num: Any) -> Any:
    return _open_grids(session, num, depot=True, by_item=False)


@rpc("bag.openGridByItem")
@_failing_returns(lambda: {"open_success": False})
def open_grid_by_item(session: Session, num: Any) -> Any:
    return _open_grids(session, num, depot=False, by_item=True)


@rpc("bag.openDepotGridByItem")
@_failing_returns(lambda: {"open_success": False})
def open_depot_grid_by_item(session: Session, num: Any) -> Any:
    return _open_grids(session, num, depot=True, by_item=True)


def _arrange(session: Session, name: str) -> dict[int, int]:
    """``__arrange``: sort by type, then quality (best first), then template id (highest first), then item id."""
    bag = get_bag(session)
    grids = bag.bags[name]
    rows = item.get_many(session.world, grids.values())
    world = session.world

    def key(item_id: int) -> tuple[int, int, int, int]:
        tid = int(rows[item_id]["item_template_id"])
        return (item.item_type(world, tid), -int(item.attr(world, tid, "item_quality")), -tid, item_id)

    ordered = sorted((i for i in grids.values() if i in rows), key=key)
    for index, gid in enumerate(sorted(grids)):
        grids[gid] = ordered[index] if index < len(ordered) else NO_ITEM
    bag.update()
    return dict(grids)


@rpc("bag.arrange")
def arrange(session: Session) -> dict[int, int]:
    return _arrange(session, USER)


@rpc("bag.arrangeDepot")
def arrange_depot(session: Session) -> dict[int, int]:
    return _arrange(session, DEPOT)


# -- using items -------------------------------------------------------------------------------------------------------
#: ``use_info`` effects that add to a ``t_user`` column.
_USE_RESOURCES = {
    "use_belly": "belly_num", "use_gold": "gold_num", "use_blood_package": "blood_package", "use_food": "food_num",
    "use_prestige": "prestige_num", "use_execution": "cur_execution", "use_exprience": "experience_num",
}
#: ``use_domineer``: ``{index: points}`` for ``HakiLogic::updateHakiInfo``
_HAKI_KEYS = (None, "attack", "defense", "hp", "master", "xiuluo")
#: Item classes whose ``useReqInfo`` / ``useInfo`` read the template (the base ``Item`` has neither).
#: Item classes with ``useReqInfo`` / ``useInfo`` (``RandGiftItem`` extends ``GiftItem``: random gifts use alike).
_REQ_TYPES = {item.DIRECT, item.FRAGMENT, item.GIFT, item.RANDGIFT, item.PETEGG}
_USE_TYPES = {item.DIRECT, item.FRAGMENT, item.GIFT, item.RANDGIFT, item.MOUNT, item.NORMAL, item.PETEGG}


@rpc("bag.useItem")
@_failing_returns(lambda: {"use_success": False})
def use_item(session: Session, gid: Any, item_id: Any, num: Any, choose: Any = False) -> dict[str, Any]:
    """``Bag::useItem``: open a gift box, drink a potion, read a hero card, hatch a pet, get a title... The effects
    of every ``use_info`` key the data has are applied."""
    world = session.world
    bag = get_bag(session)
    uid = bag.uid
    gid, item_id, num = int(gid), int(item_id), int(num)
    if bag.bags[USER].get(gid) != item_id or num <= 0:
        raise _Failed
    row = item.get(world, item_id)
    if row is None:
        raise _Failed
    template_id = int(row["item_template_id"])
    tpl = item.template(world, template_id)
    kind = int(tpl["type"])
    _check(bag.decrease_item(item_id, num))
    num_used = num
    chat_ids: list[int] = []  # what the chat announcement shows (the last drop, or the items given)
    if kind == item.FRAGMENT:
        stack = item.stackable(world, template_id)
        if num % stack:
            raise _Failed
        num //= stack
    req = tpl.get("use_req") if kind in _REQ_TYPES else None
    use = tpl.get("use_info") if kind in _USE_TYPES else None
    if not req and not use:
        raise RpcError("fake", f"item {template_id} cannot be used")
    req = req or {}
    use = use or {}

    if "use_req_belly" in req:
        _check(user.add_resource(world, uid, "belly_num", -int(req["use_req_belly"]) * num))
    if "use_req_gold" in req:
        _check(user.add_resource(world, uid, "gold_num", -int(req["use_req_gold"]) * num))
    if "use_req_delaytime" in req and time.time() - int(row["item_time"]) < int(req["use_req_delaytime"]):
        raise _Failed
    if "use_req_items" in req:
        _check(bag.delete_many_by_template({t: int(n) * num for t, n in req["use_req_items"].items()}))
    if "use_req_user_level" in req:
        low, high = int(req["use_req_user_level"][0]), int(req["use_req_user_level"][1])
        if not low <= user.master_level(world, uid) < high:
            raise _Failed

    if "use_items" in use:
        ids = item.add_many(world, {int(t): int(n) * num for t, n in use["use_items"].items()}, uid)
        _check(bag.add_items(ids))
        chat_ids = ids
    for key, column in _USE_RESOURCES.items():
        if key in use:
            _check(user.add_resource(world, uid, column, int(use[key]) * num))
    if "use_hero" in use:
        from . import hero

        _check(hero.add_new_hero_to_pub(world, uid, int(use["use_hero"])))
    pets: Any = []
    if "use_pet_template_id" in use:
        # petEggType 1 hatches a pet (EnPet::hatch), 0 a co-pet (EnCoPet::hatch)
        from . import copet, pet

        hatch = pet.hatch if int(tpl.get("petEggType") or 0) == 1 else copet.hatch
        for _ in range(num):
            pets = hatch(world, uid, int(use["use_pet_template_id"]))
            _check(pets is not None)
    if "use_drop_template_id" in use:
        drop_id = int(use["use_drop_template_id"])
        invented = None
        if drop_id not in world.table("DROPITEM"):  # 🧪 a bag whose table exists nowhere (content/bag_drops.py)
            from ..content import bag_drops

            invented = bag_drops.table(world, template_id)
        for _ in range(num):
            if invented is not None:
                chat_ids = [i for t, n in roll(invented) for i in item.add(world, t, n, uid)]
            else:
                chat_ids = drop_items(world, drop_id, uid)
            _check(bag.add_items(chat_ids))
    if "use_item_choose" in use:
        choices = use["use_item_choose"]
        if choose is False or int(choose) not in choices:
            raise _Failed
        _check(bag.add_by_template(int(choose), int(choices[int(choose)])))
    if "use_title" in use:
        # EnAchievements::addNewTitle: the title (a renewed one starts its time again, not shown), announced when
        # it has a ``msg``.
        from . import achievements

        title_id = int(use["use_title"])
        if title_id not in world.table("TITLE"):
            raise RpcError("fake", f"item {template_id} gives unknown title {title_id}")
        achievements.add_title(world, uid, title_id)
    if "use_star_stone" in use:
        from . import astrolabe

        astrolabe.add_stone(world, uid, int(use["use_star_stone"]) * num)
    if "use_treasure_purple" in use:
        # rpcfw named both treasure stars ``use_treasure_purple``: the item adds purple and red stars alike.
        from . import treasure

        stars = int(use["use_treasure_purple"]) * num
        treasure.add_score(world, uid, stars, stars)
    if "use_equip_purple" in use or "use_equip_red" in use:
        from . import smelting

        smelting.add_integral(world, uid, int(use.get("use_equip_red") or 0) * num,
                              int(use.get("use_equip_purple") or 0) * num, festival=False)
    if "use_gem_score" in use or "use_gem_essence" in use:  # rpcfw: once, whatever the number used
        from . import gem_matrix

        gem_matrix.add_score_elite(world, uid, int(use.get("use_gem_score") or 0), int(use.get("use_gem_essence") or 0))
    if "use_mount_template_id" in use:  # a new mount each; one already owned fails
        from . import ride

        for _ in range(num):
            _check(ride.add_ride(world, uid, int(use["use_mount_template_id"])))
    if "use_sea_soul" in use:  # rpcfw: once, whatever the number used
        from . import seasoul

        seasoul.add_points(world, uid, int(use["use_sea_soul"]))
    if "use_decoration" in use or "use_decoration_crystal" in use:
        from . import horsedecoration

        if "use_decoration" in use:  # rpcfw: once, whatever the number used
            horsedecoration.add_decoration(world, uid, int(use["use_decoration"]))
        if "use_decoration_crystal" in use:  # rpcfw: once, whatever the number used
            horsedecoration.add_resource(world, uid, int(use["use_decoration_crystal"]))
    if "use_daimonapple_exp" in use or "use_demon_kernel" in use:  # rpcfw: once, whatever the number used
        from . import apple_factory

        factory = apple_factory.load(world, uid)
        apple_factory.update(world, uid, factory["apple_experience"] + int(use.get("use_daimonapple_exp") or 0),
                             factory["demon_kernel"] + int(use.get("use_demon_kernel") or 0))
    if "use_domineer" in use:  # HakiLogic::updateHakiInfo; rpcfw: once, whatever the number used
        from . import haki

        haki_row = haki.load(world, uid)
        for index, points in dict(use["use_domineer"]).items():
            haki_key = _HAKI_KEYS[int(index)]
            if haki_key is None:
                raise RpcError("fake", f"item {template_id}: bad haki index {index}")
            haki_row["va_hakiInfo"][haki_key] = int(haki_row["va_hakiInfo"].get(haki_key, 0)) + int(points)
        haki._save(world, uid, haki_row)
    if "use_element" in use:  # Jewelry::addEnergyElement; rpcfw: once, whatever the number used
        from . import jewelry

        jewelry.add_stones(world, uid, element=int(use["use_element"]))
    if "use_htid_items" in use:
        # One item per master hero; rpcfw keeps the last pair listed.
        master_htid = user.USER_INFO[int(user.get_fields(world, uid, ["utid"])["utid"])][1]
        pairs = [(int(t), int(n)) for t, n in (use["use_htid_items"].get(master_htid) or {}).items()]
        _check(bool(pairs) and bag.add_by_template(*pairs[-1]))
    modified = bag.update()
    if chat_ids:
        from . import chat_template

        if kind == item.FRAGMENT:
            fragment = {"item_id": 0, "item_num": num_used, "item_template_id": template_id}
            chat_template.fragment_item(world, uid, fragment, chat_ids)
        else:
            chat_template.items_gained(world, uid, chat_ids)
    return {"use_success": True, "bag_modify": modified, "pet_modify": pets}


# -- exp pills (``rpcfw/module/expdrugs``) and composing (``bag.compositeItem``) -------------------------------------
@rpc("expdrugs.addExpbyDrugs")
def add_exp_by_drugs(session: Session, gid: Any, hid: Any) -> dict[str, Any]:
    """``ExpDrugs::addExpbyDrugs``: one experience pill (``use_info.use_pill_exp``) from a grid to a hero."""
    from . import hero

    world, uid = session.world, session.uid
    assert uid is not None
    the_bag = get_bag(session)
    info = the_bag.grid_info(int(gid))
    if not info:
        raise RpcError("fake", f"grid {gid} is empty")
    exp = int((item.template(world, int(info["item_template_id"])).get("use_info") or {}).get("use_pill_exp") or 0)
    if exp <= 0 or not the_bag.decrease_item(int(info["item_id"]), 1):
        raise RpcError("fake", "not an experience pill")
    row = hero.own_recruited(world, uid, int(hid))
    hero.add_exp(world, row, exp, user.master_level(world, uid))
    return {"hid": int(hid), "exp": exp, "lv": int(row["level"]), "baginfo": the_bag.update()}


#: 🧪 ``composite_item.xml`` of the client (rpcfw's ``compositeItem`` was an unfinished stub that always failed):
#: recipe id -> (main character level, prestige, items needed, items made); ``Can_Composite`` of the items.
COMPOSITE_RECIPES = {1: (125, 0, {129102: 1, 129103: 1}, {70617: 1}),
                     2: (125, 0, {129104: 1, 129105: 1, 129106: 1}, {70623: 1})}
COMPOSITE_OF = {129102: 1, 129103: 1, 129104: 2, 129105: 2, 129106: 2}


@rpc("bag.compositeItem")
def composite_item(session: Session, gid: Any, item_id: Any) -> dict[str, Any]:
    """Combine an item with the rest of its recipe into a new one (the bag's "compose" menu)."""
    world, uid = session.world, session.uid
    assert uid is not None
    the_bag = get_bag(session)
    info = the_bag.grid_info(int(gid))
    error = {"composite_success": "error"}
    if not info or int(info["item_id"]) != int(item_id):
        return error
    recipe = COMPOSITE_RECIPES.get(COMPOSITE_OF.get(int(info["item_template_id"]), 0))
    if recipe is None:
        return error
    level, prestige, needs, makes = recipe
    fields = user.get_fields(world, uid, ["prestige_num"])
    if user.master_level(world, uid) < level or int(fields["prestige_num"]) < prestige:
        return error
    if any(the_bag.item_num_by_template(t) < n for t, n in needs.items()):
        return error
    try:
        with world.database.transaction():
            _check(the_bag.delete_many_by_template(needs))
            if not the_bag.add_many_by_template(makes):
                raise _Failed
    except _Failed:
        return {"composite_success": "bagfull"}
    return {"composite_success": "ok", "bag_modify": the_bag.update(), "item_get": dict(makes)}
