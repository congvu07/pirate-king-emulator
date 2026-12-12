"""Hero campaign (``rpcfw/module/herocopy``): a crewmate's own story, 10 armies a stage, 14 stages.

* The feature opens once the character has entered Water Seven (town 8): the first stage (300001) is then added on
  the first call; before that every call is refused, as in rpcfw. Each other stage opens when the character owns
  its hero (``HERO_COPY.htid``, recruited, in the tavern or converted).
* A run (``enterHeroCopy``) starts at the stage's first army with 3 lives; won fights move on to the army's
  ``next_enemies``, lost ones cost a life (``byCoin`` buys one back for 10 + 5 × bought gold; lives are not
  checked before a fight, as in rpcfw). The stage's hero (``fight_htid``) must be in the formation. Beating
  ``enemy_num`` different armies marks the stage over (``is_over``).
* The fights themselves give nothing (rpcfw's ``calculateFightRet``: no experience, belly or items); first wins
  are kept as replays like campaign ones.

🧪 Lives never go below 0 (rpcfw stored them in an unsigned column).
"""

from __future__ import annotations

import time
from typing import Any

from ..battle import creature
from ..battle.hero import HeroCreature, user_formation
from ..rpc import RpcError, Session, rpc
from ..world import World
from . import battle, city, copy, hero, user

TABLE = "t_hero_copy"
FIELDS = ["uid", "copy_id", "is_over", "coins", "buy_coin_times", "va_copy_info"]

# HeroCopyConf
COINS = 3
COIN_INIT_GOLD = 10
COIN_UP_GOLD = 5
FIRST_COPY_ID = 300001
WATER_TOWN_ID = 8

SESSION_COPY_ID = "global.copyId"


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _normalise(row: dict[str, Any]) -> dict[str, Any]:
    va = dict(row["va_copy_info"] or {})
    return {"uid": int(row["uid"]), "copy_id": int(row["copy_id"]), "is_over": int(row["is_over"]),
            "coins": int(row["coins"]), "buy_coin_times": int(row["buy_coin_times"]),
            "va_copy_info": {"progress": va.get("progress") or [],
                             "defeat_id_times": {int(k): int(v) for k, v in
                                                 dict(va.get("defeat_id_times") or {}).items()}}}


def save(world: World, row: dict[str, Any]) -> None:
    """``HeroCopyDao::updateCopyInfo`` (insert or update)."""
    values = {k: row[k] for k in FIELDS[2:]}
    values["coins"] = max(0, values["coins"])
    where = [("uid", "=", row["uid"]), ("copy_id", "=", row["copy_id"])]
    if world.database.select_one(TABLE, ["uid"], where) is None:
        world.database.insert(TABLE, {"uid": row["uid"], "copy_id": row["copy_id"], **values, "status": 1})
    else:
        world.database.update(TABLE, values, where)


def _add_copy(world: World, uid: int, copies: dict[int, dict[str, Any]], copy_id: int) -> None:
    """``addNewCopy``"""
    if copy_id in copies:
        return
    copies[copy_id] = {"uid": uid, "copy_id": copy_id, "is_over": 0, "coins": 0, "buy_coin_times": 0,
                       "va_copy_info": {"progress": [], "defeat_id_times": {}}}
    save(world, copies[copy_id])


def load(world: World, uid: int) -> dict[int, dict[str, Any]]:
    """``MyHeroCopy::__construct``: the stages, keyed by id; the first one is added once Water Seven was entered."""
    rows = world.database.select(TABLE, FIELDS, [("uid", "=", uid), ("status", "!=", 0)])
    copies = {int(r["copy_id"]): _normalise(r) for r in rows}
    if not copies:
        if WATER_TOWN_ID not in city.enter_town_list(world, uid):
            raise RpcError("fake", "the hero campaign opens in Water Seven")
        _add_copy(world, uid, copies, FIRST_COPY_ID)
    return copies


def is_copy_over(world: World, uid: int, copy_id: int) -> bool:
    """``HeroCopyLogic::isCopyOver`` (not ``no``): the stage has been cleared."""
    copies = {int(r["copy_id"]): _normalise(r) for r in world.database.select(
        TABLE, FIELDS, [("uid", "=", uid), ("copy_id", "=", copy_id), ("status", "!=", 0)])}
    row = copies.get(copy_id)
    if row is None:
        return False
    enemy_num = int(world.table("HERO_COPY")[copy_id]["enemy_num"])
    return row["is_over"] > 0 or len(row["va_copy_info"]["defeat_id_times"]) >= enemy_num


def _owns_hero(world: World, uid: int, htid: int) -> bool:
    """``hasHero``: owned, or converted into another form."""
    if htid in hero.all_htids(world, uid):
        return True
    return htid in [int(h) for h in user._va_user(world, uid).get("convert_heroes") or []]


def _can_enter(world: World, uid: int, copies: dict[int, dict[str, Any]], copy_id: int) -> bool:
    """``canEnterCopy`` (adding the stage when its hero is owned)."""
    if copy_id == FIRST_COPY_ID:
        return True
    stage = world.table("HERO_COPY").get(copy_id)
    if not stage or not _owns_hero(world, uid, int(stage["htid"])):
        return False
    _add_copy(world, uid, copies, copy_id)
    return True


def _start(world: World, row: dict[str, Any]) -> None:
    """``startFight``"""
    row["coins"], row["buy_coin_times"] = COINS, 0
    row["va_copy_info"] = {"progress": int(world.table("HERO_COPY")[row["copy_id"]]["army_id_01"]),
                           "defeat_id_times": {}}


@rpc("herocopy.getHeroCopyInfo")
def get_hero_copy_info(session: Session) -> dict[int, dict[str, Any]]:
    return load(session.world, _uid(session))


@rpc("herocopy.getHeroCopyInfoByID")
def get_hero_copy_info_by_id(session: Session, copy_id: Any) -> Any:
    return load(session.world, _uid(session)).get(int(copy_id), [])


@rpc("herocopy.getAllCopiesID")
def get_all_copies_id(session: Session) -> list[int]:
    return list(load(session.world, _uid(session)))


@rpc("herocopy.enterHeroCopy")
def enter_hero_copy(session: Session, copy_id: Any) -> str:
    world, uid, copy_id = session.world, _uid(session), int(copy_id)
    if copy_id <= 0:
        raise RpcError("fake", f"bad copy id {copy_id}")
    copies = load(world, uid)
    if not _can_enter(world, uid, copies, copy_id) or copy_id not in copies:
        raise RpcError("fake", f"cannot enter hero copy {copy_id}")
    session.values[SESSION_COPY_ID] = copy_id
    _start(world, copies[copy_id])
    save(world, copies[copy_id])
    return "ok"


@rpc("herocopy.leaveHeroCopy")
def leave_hero_copy(session: Session) -> str:
    """``resetCopyInfo``: the run starts over from the first army."""
    world, uid = session.world, _uid(session)
    copy_id = int(session.values.pop(SESSION_COPY_ID, 0) or 0)
    copies = load(world, uid)
    if copy_id in copies:
        _start(world, copies[copy_id])
        save(world, copies[copy_id])
    return "ok"


@rpc("herocopy.attack")
def attack(session: Session, enemy_id: Any) -> Any:
    world, uid, enemy_id = session.world, _uid(session), int(enemy_id)
    if enemy_id <= 0:
        raise RpcError("fake", f"bad army id {enemy_id}")
    army = world.table("ARMY").get(enemy_id)
    if army is None:
        raise RpcError("fake", f"no army {enemy_id}")
    fields = user.get_fields(world, uid, ["uname", "group_id", "fight_cdtime", "cur_formation"])
    if int(time.time()) < int(fields["fight_cdtime"]):
        return "cd"
    copy_id = int(army["copy_id"])
    copies = load(world, uid)
    if not _can_enter(world, uid, copies, copy_id) or copy_id not in copies:
        raise RpcError("fake", f"cannot enter hero copy {copy_id}")
    row = copies[copy_id]
    va = row["va_copy_info"]
    if va["progress"] != enemy_id and enemy_id not in va["defeat_id_times"]:
        raise RpcError("fake", f"army {enemy_id} is not next in the run")
    team_id = int(army["monster_list_id"])
    fighters: list[creature.Creature | None] = list(user_formation(world, uid))
    copy._check_formation(world, fighters, copy.ARMY_TYPE_NML, 0)  # rpcfw ignored the answer
    fight_htid = int(world.table("HERO_COPY")[copy_id]["fight_htid"])
    if not any(isinstance(f, HeroCreature) and int(f.hero["htid"]) == fight_htid for f in fighters):
        raise RpcError("fake", f"hero {fight_htid} must be in the formation")
    enemy = creature.boss_formation(world.store, team_id)

    def calculate(result: dict[str, Any]) -> dict[str, Any]:
        """``calculateFightRet``: nothing is earned."""
        return {"arrHero": copy._add_exp(world, uid, result["team1"], 0), "belly": 0, "exp": 0, "experience": 0,
                "prestige": 0}

    result = battle.do_hero(
        world,
        {"name": fields["uname"], "level": user.master_level(world, uid), "isPlayer": True, "flag": 0,
         "formation": int(fields["cur_formation"]), "uid": uid, "arrHero": creature.formation_info(fighters)},
        {"name": army["name"], "level": army["lv"], "isPlayer": False, "flag": 0,
         "formation": int(world.table("TEAM")[team_id]["fid"]), "uid": enemy_id,
         "arrHero": creature.formation_info(enemy)},
        battle.ROUND_NORMAL, calculate, copy.victory_conditions(world, enemy_id),
        {"bgid": int(army["background_id"]), "musicId": army["music_path"], "type": copy.BATTLE_TYPE_COPY})
    server = result["server"]
    if battle.APPRAISAL[server["appraisal"]] <= battle.APPRAISAL["D"]:
        if enemy_id not in va["defeat_id_times"]:
            copy._save_replay(world, uid, enemy_id, int(fields["group_id"]), int(server["brid"]))
            va["defeat_id_times"][enemy_id] = 1
            va["progress"] = copy.next_enemy(army)
        else:
            va["defeat_id_times"][enemy_id] += 1
        # isCopyOver
        enemy_num = int(world.table("HERO_COPY")[copy_id]["enemy_num"])
        if row["is_over"] == 0 and len(va["defeat_id_times"]) >= enemy_num:
            row["is_over"] += 1
    else:
        row["coins"] = max(0, row["coins"] - 1)
    save(world, row)
    cd = int(user.get_fields(world, uid, ["fight_cdtime"])["fight_cdtime"])
    return {"fightRet": result["client"], "cd": cd, "appraisal": battle.APPRAISAL[server["appraisal"]]}


@rpc("herocopy.byCoin")
def by_coin(session: Session, copy_id: Any) -> Any:
    """Buy back a life in a stage's run: 10 gold, 5 more for each one bought."""
    world, uid, copy_id = session.world, _uid(session), int(copy_id)
    copies = load(world, uid)
    row = copies.get(copy_id)
    if row is None or row["coins"] >= COINS:
        raise RpcError("fake", "lives are full")
    gold = row["buy_coin_times"] * COIN_UP_GOLD + COIN_INIT_GOLD
    if gold > int(user.get_fields(world, uid, ["gold_num"])["gold_num"]):
        return "err"
    row["coins"] += 1
    row["buy_coin_times"] += 1
    user.add_resource(world, uid, "gold_num", -gold)
    save(world, row)
    return gold
