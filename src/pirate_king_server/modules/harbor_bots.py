"""🧪 Harbour bots: computer-run captains moored in the harbours, so that a solo player has ships to deal with.

Invented (nothing like it in rpcfw): on a server with one player the berths are empty, so harbour attacks
(``user.attack``, quests 124 and 1029) and conquering vassals (``vassal.conquer``, quest 14102) had nobody to target.
The bots are ordinary characters (``t_user`` + heroes + formation + berth, like the arena guards of
``init_user.sql``), each on its own negative account id (``t_user.pid`` is unique), which no login can reach
(``user.login`` refuses every id up to ``PID_MAX_RETAIN``). Every harbour call works on them
unchanged: attacking, conquering, training vassals, viewing their crew, befriending them, mail.

* When a harbour of a town is looked at (``port.portBerthInfo`` / ``selfBerthInfo``), each harbour of that town gets
  ``BOTS_PER_PORT`` bots if it has fewer. A camp's harbour holds bots of that camp; a neutral one bots of the three
  camps in turn, so that attacks (another camp) and conquests (the same harbour) both have targets.
* A bot's level is set around the looking character's level (``LEVEL_OFFSETS``); bots that fell more than
  ``RELEVEL_GAP`` levels behind are raised again, so the harbour keeps up with the player.
* Bots mend at the dock: each look restores their heroes' hp, so they always fight at full strength.
* Bots cook: each has a ship whose kitchen cabin, and a cook whose level, match the bot's level, so dishes can be
  ordered from them (``kitchen.placeOrder``, from the ship's window in the harbour) up to that level.
* The crew is the main character and 1 to 4 tavern heroes of the same level (more with the level), with the formation
  level opening their slots. Bots carry no equipment except the starting clothes.
* Bots are left out of camp populations (``profile.setGroup``'s least-populated camp), the server level
  (``npcresource``) and the Olympics' top level, which rpcfw computed from real players.
"""

from __future__ import annotations

import random
import time
from typing import Any

from ..world import World
from . import formation, hero, item, kitchen, port, sailboat, switch, task, user, vassal
from .user_attack import SWITCH_PORT_ATTACK

#: SQL condition leaving the bots (negative account ids) out; ``u`` is ``t_user``.
NOT_BOT_SQL = "u.pid >= 0"
BOTS_PER_PORT = 6
#: Levels around the looking character's, one per bot of a harbour.
LEVEL_OFFSETS = (-4, -2, -1, 0, 1, 3)
RELEVEL_GAP = 6
CAMPS = (1, 2, 3)
#: Tavern heroes the crews are drawn from (``UserConf::INIT_ALL_HERO``)
CREW_HEROES = tuple(user.INIT_ALL_HERO)
#: crew size -> formation level that opens that many slots beside the main character (``FORMATION.needScFmtLevel``)
CREW_BY_LEVEL = ((40, 4), (20, 2), (0, 1))

_FIRST = ("Red", "Black", "Iron", "Storm", "Sea", "Gold", "Silver", "Salt", "Grim", "Mad", "Wild", "Old", "Blue",
          "Bloody", "Lucky", "Cold", "Dark", "Swift", "Rusty", "Grey")
_SECOND = ("Shark", "Beard", "Hook", "Anchor", "Kraken", "Gull", "Cutlass", "Tide", "Wave", "Reef", "Fang", "Jack",
           "Bones", "Eye", "Wolf", "Rook", "Hawk", "Marlin", "Squall", "Pike")


def is_bot(world: World, uid: int) -> bool:
    row = world.database.select_one(user.TABLE, ["pid"], [("uid", "=", uid)])
    return row is not None and int(row["pid"]) < 0


def _bots_in(world: World, port_id: int) -> list[int]:
    rows = world.database.select(port.BERTH_TABLE, ["uid"], [("port_id", "=", port_id), ("deleted", "=", 0)])
    uids = [int(r["uid"]) for r in rows]
    if not uids:
        return []
    bots = world.database.select(user.TABLE, ["uid"], [("uid", "IN", uids), ("pid", "<", 0)])
    return sorted(int(r["uid"]) for r in bots)


def _ports_of_town(world: World, town_id: int) -> list[int]:
    return sorted(int(pid) for pid, data in world.table("PORT").items() if int(data["town_id"]) == town_id)


def _camp(world: World, port_id: int, index: int) -> int:
    port_type = int(world.table("PORT")[port_id]["port_type"])
    return port_type if port_type in CAMPS else CAMPS[index % len(CAMPS)]


def _name(world: World) -> str:
    """An unused name of two words (no spaces: ``user.check_name`` refuses them), a number added if need be."""
    rng = random.Random()
    for attempt in range(200):
        name = rng.choice(_FIRST) + rng.choice(_SECOND)
        if attempt >= 50:
            name = f"{name}{rng.randint(1, 99)}"
        name = name[:user.MAX_USER_NAME_LEN]
        if world.database.select_one(user.TABLE, ["uid"], [("uname", "==", name)]) is None:
            return name
    raise RuntimeError("no free bot name")


def _crew_size(level: int) -> int:
    return next(size for need, size in CREW_BY_LEVEL if level >= need)


def _create(world: World, port_id: int, camp: int, level: int) -> int:
    """A bot character moored in ``port_id`` (none for 0): its rows, crew, formation, open harbour switches and
    berth."""
    rng = random.Random()
    utid = rng.choice(sorted(user.USER_INFO))
    values = {"group_id": camp, "vip": 0, "belly_num": 0, "gold_num": 0, "prestige_num": 0, "experience_num": 0,
              "atk_value": user.INIT_ATK_VALUE, "msg": ""}
    lowest = world.database.conn.execute("SELECT MIN(pid) FROM t_user").fetchone()[0] or 0
    uid = user.insert_character(world, min(int(lowest), 0) - 1, utid, _name(world), values, master_level=level)
    if uid is None:
        raise RuntimeError("bot character refused")
    db = world.database
    master = hero.master_row(world, uid)
    (clothes,) = item.add(world, task.INIT_CLOTHING_TID)
    hero._set_slot(world, master, "arming", hero.ARMING_CLOTHING_POSITION, clothes)
    hero.save(world, master)
    order = list(hero.recruit_order(world, uid))
    crew = rng.sample(CREW_HEROES, _crew_size(level))
    hids = [hero.recruit_for_init(world, uid, htid, {"level": level}) for htid in crew]
    va_user = user._va_user(world, uid)
    va_user["recruit_hero_order"] = order + hids
    db.update(user.TABLE, {"va_user": va_user}, [("uid", "=", uid)])
    _arrange(world, uid, hids, level)
    switch.open_switches(world, uid, [SWITCH_PORT_ATTACK, vassal.SWITCH_VASSAL])
    _stock_kitchen(world, uid, level)
    if port_id:
        db.insert(port.BERTH_TABLE, {"uid": uid, "port_id": port_id, "move_cd": 0, "deleted": 0, "plunder_time": 0,
                                     "last_plunder_time": 0, "plunder_cd": 0})
    return uid


def _arrange(world: World, uid: int, crew: list[int], level: int) -> None:
    """Put the crew in the first formation's open slots after the main character's."""
    fid = formation.INIT_FORMATION_ID
    data = world.table("FORMATION")[fid]
    needs = formation._values(data["needScFmtLevel"])
    fmt_level = max(1, int(needs[min(len(crew), len(needs) - 1)]))
    master_key = data["init_pos"]
    slots = [f"hid{s + 1}" for s in formation.open_slots(world, fid, fmt_level) if f"hid{s + 1}" != master_key]
    values: dict[str, Any] = {"level": fmt_level, **dict.fromkeys(formation.KEYS, 0)}
    values[master_key] = int(hero.master_row(world, uid)["hid"])
    for key, hid in zip(slots, crew, strict=False):
        values[key] = hid
    world.database.update(formation.TABLE, values, [("uid", "=", uid), ("fid", "=", fid)])


KITCHEN_SWITCHES = [kitchen.SWITCH_KITCHEN, kitchen.SWITCH_ORDER_LIST]


def _stock_kitchen(world: World, uid: int, level: int) -> None:
    """Give the bot a ship whose kitchen cabin is at ``level`` and a cook of that level (made when missing, raised
    when behind), and its kitchen and order switches open (the ship window shows the order button only for a
    character whose ``order_list`` is open), so that players can order its dishes."""
    now = int(time.time())
    db = world.database
    if not all(switch.is_open(world, uid, s) for s in KITCHEN_SWITCHES):
        switch.open_switches(world, uid, KITCHEN_SWITCHES)
    ship = sailboat.stored_boat(world, uid)
    if ship is None:
        ship = sailboat._normalise({
            "uid": uid, "boat_type": sailboat.REFIT_ID_01, "wallpiece_item_id": 0, "cannon_item_id": 0,
            "figurehead_item_id": 0, "sails_item_id": 0, "armour_item_id": 0,
            "va_boat_info": {"cabin_id_lv": {}, "list_info": [], "all_design": {}, "now_design": {},
                             "now_skill": []},
            "status": sailboat.NORMAL})
        db.insert(sailboat.TABLE, ship)
    cabins = ship["va_boat_info"]["cabin_id_lv"]
    if int(cabins.get(sailboat.KITCHEN, {}).get("level", 0)) < level:
        cabins[sailboat.KITCHEN] = {"level": level}
        sailboat.save(world, ship)
    cook = db.select_one(kitchen.TABLE, ["lv"], [("uid", "=", uid)])
    if cook is None:
        db.insert(kitchen.TABLE, {
            "uid": uid, "cook_cd_time": 0, "order_cd_time": 0, "lv": level, "exp": 0, "gold_cook_times": 0,
            "gold_cook_date": now, "cook_times": 0, "cook_date": now, "cook_accumulate": 0, "be_order_times": 0,
            "order_times": 0, "order_date": now, "order_accumulate": 0, "va_kitchen_info": {"stock": {}},
            "status": 1})
    elif int(cook["lv"]) < level:
        db.update(kitchen.TABLE, {"lv": level}, [("uid", "=", uid)])


def _refresh(world: World, uid: int, level: int | None) -> None:
    """Mend the bot's crew; raise it to ``level`` first if given. Its kitchen keeps up with its level."""
    for row in hero.recruited(world, uid).values():
        if level is not None and int(row["level"]) < level:
            row["level"] = level
        row["curHp"] = hero.max_hp(world, row)
        hero.save(world, row)
    _stock_kitchen(world, uid, user.master_level(world, uid))


def ensure_town(world: World, town_id: int, uid: int) -> None:
    """Fill every harbour of ``town_id`` with bots near ``uid``'s level, raise the ones left behind and mend all."""
    level = user.master_level(world, uid)
    for port_id in _ports_of_town(world, town_id):
        bots = _bots_in(world, port_id)
        for index in range(len(bots), BOTS_PER_PORT):
            offset = LEVEL_OFFSETS[index % len(LEVEL_OFFSETS)]
            bots.append(_create(world, port_id, _camp(world, port_id, index), max(1, level + offset)))
        for index, bot in enumerate(bots):
            target = max(1, level + LEVEL_OFFSETS[index % len(LEVEL_OFFSETS)])
            behind = user.master_level(world, bot) < level - RELEVEL_GAP
            _refresh(world, bot, target if behind else None)


def ensure_for_port(world: World, port_id: int, uid: int) -> None:
    """``ensure_town`` for the town of a harbour (nothing for harbour 0 or a player that is a bot)."""
    if port_id and port_id in world.table("PORT") and not is_bot(world, uid):
        ensure_town(world, port.town_of_port(world, port_id), uid)


def war_bots(world: World, count: int, level: int) -> list[int]:
    """``count`` bots kept off the harbours (no berth) for the camp war (``groupwar``), made when missing, near
    ``level`` (raised when left behind) and mended."""
    rows = world.database.conn.execute(
        f"SELECT u.uid FROM t_user u WHERE NOT ({NOT_BOT_SQL}) AND NOT EXISTS "
        f"(SELECT 1 FROM {port.BERTH_TABLE} b WHERE b.uid = u.uid) ORDER BY u.uid").fetchall()
    bots = [int(r[0]) for r in rows][:count]
    for index in range(len(bots), count):
        offset = LEVEL_OFFSETS[index % len(LEVEL_OFFSETS)]
        bots.append(_create(world, 0, CAMPS[index % len(CAMPS)], max(1, level + offset)))
    for index, bot in enumerate(bots):
        target = max(1, level + LEVEL_OFFSETS[index % len(LEVEL_OFFSETS)])
        _refresh(world, bot, target if user.master_level(world, bot) < level - RELEVEL_GAP else None)
    return bots
