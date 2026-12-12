"""Impel Down (``rpcfw/module/impeldown``, "推进城"): a tower of prison floors fought army by army to save Ace.

* Big floors (``FLOOR_L``) hold small floors (``FLOOR_S``, one army each). ``va_impel_info.progress`` keeps, per big
  floor, the next small floor to fight (0: all beaten); ``end`` marks big floors beaten once. Beating the last army of
  a big floor opens the next one (by ``open_lv``). ``floor`` is the best small floor reached, for the ranking.
* A lost fight costs one of the day's tries (``IMPEL.challange_times`` 5, more bought with gold). The first time an
  army falls it gives its floor's drops, stones, demon kernels, experience and belly.
* Some floors are fought with prison NPCs instead of the character's heroes (``need_npc``): the day's NPCs and their
  skills are drawn from the floor's lists (``refreshNpcList``, again for gold), take the enemy's first monster's level
  and its attributes scaled by ``IMPEL.power_radio``, and may stand beside the character's own heroes. Heroes fight
  with the main character's best goodwill level and rebirths.
* Once or twice a day (VIP free prizes, then gold ones costing by stones) ``getPrize`` gives every beaten floor's
  rewards again and may open a hidden floor for the day (3 % x the floor's weight).
"""

from __future__ import annotations

import copy as copy_module
import math
import random
import time
from typing import Any

from ..battle import creature
from ..battle.hero import HeroCreature, user_formation
from ..rpc import RpcError, Session, rpc
from ..util import is_same_day
from ..world import World
from . import apple_factory, bag, battle, copy, hero, jewelry, switch, task, user

TABLE = "t_impel"
FIELDS = ["uid", "challenge_time", "coins", "buy_coin_times", "floor", "floor_time", "prize_times", "prize_time",
          "gold_prize_times", "gold_prize_time", "hidden_floor_id", "hidden_floor_time", "va_impel_info"]
SWITCH_IMPEL_DOWN = 44
OPERATE_IMPEL_DEFEAT = 49
BATTLE_TYPE_IMPEL_DOWN = 16
REFRESH_TIME = 14400
HIDE_FLOOR = 1
FIRST_FLOOR = 1
LITTLE_WHITE_PERCENT = 10000
#: ``FormationConf::$EXT_ATTR_PARA``: CREATURES column -> ``Creature`` extra attribute
EXT_ATTR_PARA = {29: 6, 30: 7, 31: 8, 32: 9, 33: 10, 34: 11, 24: 1, 26: 3, 27: 4, 28: 5}
FORMATION_SLOTS = 9


def _conf(world: World) -> Any:
    return world.table("IMPEL")


def _big(world: World, floor_id: int) -> Any:
    return world.table("FLOOR_L")[floor_id]


def _small(world: World, floor_id: int) -> Any:
    floors = world.table("FLOOR_S")
    if floor_id not in floors:
        raise RpcError("fake", f"no floor {floor_id}")
    return floors[floor_id]


def _list(value: Any) -> list[int]:
    return [int(v) for v in (value.values() if isinstance(value, dict) else value)]


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _vip_prizes(world: World, uid: int) -> tuple[int, int]:
    vip = world.table("VIP")[int(user.get_fields(world, uid, ["vip"])["vip"])]
    return int(vip["impel_down_free_prize_times"]), int(vip["impel_down_gold_prize_times"])


def _intkeys(value: Any) -> dict[int, Any]:
    return {int(k): v for k, v in dict(value or {}).items()}


def load(world: World, uid: int, now: int | None = None) -> dict[str, Any]:
    """``MyImpelDown::getImpelDownInfo``: the row (made once open) with the day's resets and newly opened floors,
    saved."""
    now = int(time.time()) if now is None else now
    db = world.database
    row = db.select_one(TABLE, FIELDS, [("uid", "=", uid), ("status", "!=", 0)])
    if row is None:
        if not switch.is_open(world, uid, SWITCH_IMPEL_DOWN):
            raise RpcError("fake", "Impel Down is not open")
        first = _list(_big(world, FIRST_FLOOR)["s_floor_list"])[0]
        row = {"uid": uid, "challenge_time": 0, "coins": 0, "buy_coin_times": 0, "floor": first, "floor_time": now,
               "prize_times": 0, "prize_time": 0, "gold_prize_times": 0, "gold_prize_time": 0,
               "hidden_floor_id": 0, "hidden_floor_time": now,
               "va_impel_info": {"npc_info": {}, "end": {}, "progress": {FIRST_FLOOR: first}}}
        db.insert(TABLE, {**row, "status": 1})
    info: dict[str, Any] = {k: int(v) for k, v in row.items() if k != "va_impel_info"}
    va = dict(row["va_impel_info"] or {})
    info["va_impel_info"] = va = {"npc_info": _intkeys(va.get("npc_info")), "end": _intkeys(va.get("end")),
                                  "progress": {k: int(v) for k, v in _intkeys(va.get("progress")).items()}}
    # checkHiddenFloor
    if not is_same_day(info["hidden_floor_time"], REFRESH_TIME, now):
        va["progress"].pop(info["hidden_floor_id"], None)
        info.update(hidden_floor_time=now, hidden_floor_id=0)
    # needOpenNewFloor
    level = user.master_level(world, uid)
    for floor in world.table("FLOOR_L").values():
        floor_id = int(floor["id"])
        if int(floor["type"]) == HIDE_FLOOR or floor_id == FIRST_FLOOR or floor_id in va["progress"]:
            continue
        before = int(floor["before_id"])
        if before not in va["progress"]:
            break
        if va["end"].get(before) and level >= int(floor["open_lv"]):
            va["progress"][floor_id] = _list(floor["s_floor_list"])[0]
    # clearNpcList
    va["npc_info"] = {k: {"npc_time": int(v["npc_time"]), "npc_list": _intkeys(v.get("npc_list"))}
                      for k, v in va["npc_info"].items() if is_same_day(int(v["npc_time"]), REFRESH_TIME, now)}
    # getTodayChallengeTimes
    if not is_same_day(info["challenge_time"], REFRESH_TIME, now):
        info.update(challenge_time=now, coins=int(_conf(world)["challange_times"]), buy_coin_times=0)
    # getCurPrizeTimes
    free, gold = _vip_prizes(world, uid)
    if not is_same_day(info["prize_time"], REFRESH_TIME, now):
        info.update(prize_time=now, prize_times=free)
    if not is_same_day(info["gold_prize_time"], REFRESH_TIME, now):
        info.update(gold_prize_time=now, gold_prize_times=gold)
    save(world, info)
    return info


def save(world: World, info: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: info[k] for k in FIELDS[1:]}, [("uid", "=", info["uid"])])


@rpc("impeldown.getImpelDownInfo")
def get_impel_down_info(session: Session) -> dict[str, Any]:
    return load(session.world, _uid(session))


# -- NPC helpers -----------------------------------------------------------------------------------------------------
def _draw_npcs(world: World, floor_id: int) -> dict[int, dict[str, int]]:
    """``ImpelDownUtil::refreshNpcList``: the floor's ``npc_num`` NPCs, each with a drawn skill."""
    from . import item

    floor = _small(world, floor_id)
    count = int(floor["npc_num"])
    npcs, weights = _list(floor["npc_list"]), _list(floor["npc_weight"])
    skills, skill_weights = _list(floor["skill_list"]), _list(floor["skill_weight"])
    if count <= 0 or not any(npcs):
        raise RpcError("fake", f"floor {floor_id} has no NPCs")
    chosen = item.weighted_sample({i: {"weight": w} for i, w in enumerate(weights)}, count, replace=False)
    drawn = item.weighted_sample({i: {"weight": w} for i, w in enumerate(skill_weights)}, count, replace=False)
    return {npcs[i]: {"id": npcs[i], "skill": skills[s]} for i, s in zip(chosen, drawn, strict=True)}


def _refresh(world: World, info: dict[str, Any], floor_id: int) -> dict[int, dict[str, int]]:
    npcs = _draw_npcs(world, floor_id)
    info["va_impel_info"]["npc_info"][floor_id] = {"npc_list": npcs, "npc_time": int(time.time())}
    save(world, info)
    return npcs


@rpc("impeldown.refreshNpcList")
def refresh_npc_list(session: Session, floor_id: Any) -> dict[int, dict[str, int]]:
    """The day's free draw of a floor's NPCs."""
    world, uid, floor_id = session.world, _uid(session), int(floor_id)
    info = load(world, uid)
    if info["va_impel_info"]["npc_info"].get(floor_id, {}).get("npc_list"):
        raise RpcError("fake", "already drawn today")
    return _refresh(world, info, floor_id)


@rpc("impeldown.refreshNpcListByGold")
def refresh_npc_list_by_gold(session: Session, floor_id: Any) -> Any:
    world, uid, floor_id = session.world, _uid(session), int(floor_id)
    cost = _conf(world)["npc_cost"]
    gold, belly = int(cost[0]), int(cost[1])
    fields = user.get_fields(world, uid, ["gold_num", "belly_num"])
    if gold > int(fields["gold_num"]) or belly > int(fields["belly_num"]):
        return "err"
    npcs = _refresh(world, load(world, uid), floor_id)
    user.add_resource(world, uid, "gold_num", -gold)
    user.add_resource(world, uid, "belly_num", -belly)
    return npcs


def _boost(world: World, uid: int, fighters: list[Any]) -> list[Any]:
    """``setMaxGwLevelRebirthByMaster``: heroes fight with the main character's best goodwill level and rebirths."""
    master = hero.master_row(world, uid)
    level = int(master["level"])
    goodwill = 0
    for gw_level, cfg in world.table("GOODWILL").items():
        if level < int(cfg["master_need_level"]):
            break
        goodwill = int(gw_level)
    rebirth = 0
    for num, cfg in world.table("HERO_REBIRTH").items():
        if level < int(cfg["need_level"]):
            break
        rebirth = int(num)
    result: list[Any] = []
    for fighter in fighters:
        if isinstance(fighter, HeroCreature):
            row = copy_module.deepcopy(fighter.hero)
            if goodwill:
                row["va_hero"].setdefault("goodwill", {})["level"] = goodwill
            if rebirth:
                row["rebirthNum"] = rebirth
            fighter = HeroCreature(world, row)
        result.append(fighter)
    return result


def _npc_formation(world: World, uid: int, chosen: dict[int, dict[str, Any]], fid: int,
                   team_id: int) -> list[Any]:
    """``EnFormation::getCreatureFormation``: NPCs (with the enemy's level and scaled attributes) and heroes."""
    team = world.table("TEAM")[team_id]
    first = next(int(c) for c in _list(team["fmt"]) if int(c) != 0)
    template = creature.Creature(world.store, first)
    ratio = int(_conf(world)["power_radio"]) / LITTLE_WHITE_PERCENT
    ext = {para: creature.num(template.row[column]) * ratio for column, para in EXT_ATTR_PARA.items()}
    formations = world.table("FORMATION")
    if fid not in formations:
        raise RpcError("fake", f"no formation {fid}")
    places = {int(i) for i in _list(formations[fid]["order"])}
    result: list[Any] = []
    for slot in range(FORMATION_SLOTS):
        entry = chosen.get(slot)
        npc_id = int(entry["id"]) if entry else 0
        if npc_id and slot not in places:
            raise RpcError("fake", f"slot {slot} is not in formation {fid}")
        if not npc_id:
            result.append(None)
        elif copy.is_hero(npc_id):
            row = hero.get_row(world, npc_id)
            if row is None or int(row["uid"]) != uid:
                raise RpcError("fake", f"hero {npc_id} is not yours")
            result.append(HeroCreature(world, row))
        else:
            skill = int(entry["skill"]) if entry else 0
            result.append(creature.Creature(world.store, npc_id, template.get_level(), ext, skill))
    return result


# -- rewards ---------------------------------------------------------------------------------------------------------
def _drop_items(world: World, uid: int, drop_ids: list[int]) -> dict[str, Any]:
    """``__dropItems``: items into the bag (the temporary bag when full); a drop's rest is lost once it is full."""
    from . import item

    the_bag = bag.Bag(world, uid)
    items: list[Any] = []
    for drop_id in drop_ids:
        if not drop_id:
            continue
        full = False
        for item_id in bag.drop_items(world, drop_id, uid):
            row = item.get(world, item_id)
            if full or row is None or not the_bag.add_item(item_id, True):
                item.delete(world, item_id)
                full = True
            else:
                items.append(item.info(world, row))
    return {"item": items, "bag": the_bag.update()}


def _give_stones(world: World, uid: int, elements: int, energy: int, kernel: int) -> None:
    if elements or energy:
        jewelry.add_stones(world, uid, energy=energy, element=elements)
    if kernel:
        apple_factory.update(world, uid, kernel=apple_factory.load(world, uid)["demon_kernel"] + kernel)


# -- fighting --------------------------------------------------------------------------------------------------------
@rpc("impeldown.savingAce")
def saving_ace(session: Session, floor_id: Any, heroes: Any = None, fmt_id: Any = 0) -> dict[str, Any]:
    """Fight a small floor's army: with the current formation, or prison NPCs on ``need_npc`` floors."""
    world, uid, floor_id, fmt_id = session.world, _uid(session), int(floor_id), int(fmt_id or 0)
    floor = _small(world, floor_id)
    enemy_id, big_id = int(floor["army_id"]), int(floor["l_id"])
    army = world.table("ARMY").get(enemy_id)
    if army is None:
        raise RpcError("config", f"no army {enemy_id}")
    info = load(world, uid)
    va = info["va_impel_info"]
    chosen: dict[int, dict[str, Any]] = {}
    if fmt_id:
        drawn = va["npc_info"].get(floor_id)
        if not drawn or not heroes:
            raise RpcError("fake", "no NPCs drawn for this floor")
        npc_list = {int(k): v for k, v in dict(drawn["npc_list"]).items()}
        allowed = set(_list(floor["npc_list"]))
        for index, hero_id in dict(heroes if isinstance(heroes, dict) else enumerate(heroes)).items():
            hero_id = int(hero_id or 0)
            if hero_id and not copy.is_hero(hero_id):
                if hero_id not in npc_list or hero_id not in allowed:
                    raise RpcError("fake", f"NPC {hero_id} was not drawn")
                chosen[int(index)] = dict(npc_list[hero_id])
            else:
                chosen[int(index)] = {"id": hero_id}
    # __canAttack
    if info["coins"] <= 0:
        raise RpcError("fake", "no tries left today")
    level = user.master_level(world, uid)
    if int(_big(world, big_id)["open_lv"]) > level:
        raise RpcError("fake", "the floor needs a higher level")
    if big_id not in va["progress"]:
        raise RpcError("fake", f"big floor {big_id} is not open")
    progress = va["progress"][big_id]
    if progress != 0 and progress < floor_id:
        raise RpcError("fake", f"floor {floor_id} is not reached yet")

    team_id = int(army["monster_list_id"])
    fields = user.get_fields(world, uid, ["uname", "group_id", "cur_formation"])
    if int(floor["need_npc"]):
        if not chosen:
            raise RpcError("fake", "this floor is fought with NPCs")
        fighters = _boost(world, uid, _npc_formation(world, uid, chosen, fmt_id, team_id))
        formation_id = fmt_id
    else:
        fighters = _boost(world, uid, list(user_formation(world, uid)))
        formation_id = int(fields["cur_formation"])
    enemy = creature.boss_formation(world.store, team_id)

    def calculate(result: dict[str, Any]) -> dict[str, Any]:
        """``calculateFightRet``: the first win over the floor's army pays its rewards."""
        reward: dict[str, Any] = {"arrHero": copy._add_exp(world, uid, result["team1"], 0), "belly": 0,
                                  "experience": 0, "equip": [], "stone": [], "kernel": 0}
        if battle.APPRAISAL[result["appraisal"]] <= battle.APPRAISAL["D"] and progress == floor_id:
            brid = int(result["brid"])
            copy._save_replay(world, uid, enemy_id, int(fields["group_id"]), brid)
            if copy._first_down(world, uid, enemy_id, brid):
                battle.set_permanent(world, brid)
            reward["equip"] = _drop_items(world, uid, _list(floor["drop_ids"]))
            elements, energy = int(floor["elements_stone"]), int(floor["energy_stone"])
            _give_stones(world, uid, elements, energy, int(floor["demon_kernel"]))
            reward["stone"] = {"elements": elements, "energy": energy}
            reward["kernel"] = int(floor["demon_kernel"])
            user.add_resource(world, uid, "experience_num", int(floor["experience"]))
            user.add_resource(world, uid, "belly_num", int(floor["belly"]))
            reward["experience"], reward["belly"] = int(floor["experience"]), int(floor["belly"])
        return reward

    result = battle.do_hero(
        world,
        {"name": fields["uname"], "level": level, "isPlayer": True, "flag": 0, "formation": formation_id,
         "uid": uid, "arrHero": creature.formation_info(fighters)},
        {"name": army["name"], "level": army["lv"], "isPlayer": False, "flag": 0,
         "formation": int(world.table("TEAM")[team_id]["fid"]), "uid": enemy_id,
         "arrHero": creature.formation_info(enemy)},
        battle.ROUND_NORMAL, calculate, copy.victory_conditions(world, enemy_id),
        {"bgid": int(army["background_id"]), "musicId": army["music_path"], "type": BATTLE_TYPE_IMPEL_DOWN})
    server = result["server"]
    info = load(world, uid)
    va = info["va_impel_info"]
    if battle.APPRAISAL[server["appraisal"]] <= battle.APPRAISAL["D"]:
        task.notify_beat_army(world, uid, enemy_id, server["appraisal"])
        task.notify_operate(world, uid, OPERATE_IMPEL_DEFEAT)
        big = _big(world, big_id)
        smalls = _list(big["s_floor_list"])
        hidden = int(big["type"]) == HIDE_FLOOR
        if smalls[-1] == floor_id and not hidden:
            after = int(big["after_id"] or 0)
            if after and big_id not in va["end"] and level >= int(_big(world, after)["open_lv"]):
                va["progress"][after] = _list(_big(world, after)["s_floor_list"])[0]
            _upgrade_rank(info, floor_id)
            va["progress"][big_id] = 0
            va["end"][big_id] = True
        elif smalls[-1] == floor_id:
            va["progress"].pop(big_id, None)
        else:
            next_id = int(floor["next_id"])
            if va["progress"][big_id] != 0 and va["progress"][big_id] < next_id:  # upgradeArmyProgress
                va["progress"][big_id] = next_id
            if not hidden:
                _upgrade_rank(info, floor_id)
    else:
        info["challenge_time"] = int(time.time())
        info["coins"] -= 1
    save(world, info)
    return {"fightRet": result["client"], "reward": server.get("reward", []),
            "appraisal": battle.APPRAISAL[server["appraisal"]]}


def _upgrade_rank(info: dict[str, Any], floor_id: int) -> None:
    if floor_id > info["floor"]:
        info["floor"] = floor_id
        info["floor_time"] = int(time.time())


@rpc("impeldown.buyChallengeTime")
def buy_challenge_time(session: Session) -> str:
    world, uid = session.world, _uid(session)
    conf = _conf(world)
    info = load(world, uid)
    if info["buy_coin_times"] >= int(conf["coins"]):
        raise RpcError("fake", "no more tries to buy today")
    cap = int(conf["max_value"])
    gold = min(info["buy_coin_times"] * int(conf["times_cost_up"][0]) + int(conf["times_cost"][0]), cap)
    belly = min(info["buy_coin_times"] * int(conf["times_cost_up"][1]) + int(conf["times_cost"][1]), cap)
    fields = user.get_fields(world, uid, ["gold_num", "belly_num"])
    if gold > int(fields["gold_num"]) or belly > int(fields["belly_num"]):
        return "err"
    info["challenge_time"] = int(time.time())
    info["coins"] += 1
    info["buy_coin_times"] += 1
    user.add_resource(world, uid, "gold_num", -gold)
    user.add_resource(world, uid, "belly_num", -belly)
    save(world, info)
    return "ok"


def _roll() -> int:
    """``rand(0, LITTLE_WHITE_PERCENT)``"""
    return random.randint(0, LITTLE_WHITE_PERCENT)


@rpc("impeldown.getPrize")
def get_prize(session: Session) -> dict[str, Any]:
    """Every beaten floor's rewards again: free prizes first, then gold ones priced by the stones."""
    world, uid = session.world, _uid(session)
    info = load(world, uid)
    if info["prize_times"] <= 0 and info["gold_prize_times"] <= 0:
        raise RpcError("fake", "no prize left today")
    va = info["va_impel_info"]
    conf = _conf(world)
    level = user.master_level(world, uid)
    experience = belly = elements = energy = kernel = 0
    drop_ids: list[int] = []
    for big_id, reached in list(va["progress"].items()):
        big = _big(world, big_id)
        if int(big["type"]) == HIDE_FLOOR:
            continue
        for small_id in _list(big["s_floor_list"]):
            if reached == 0 or small_id < reached:
                small = _small(world, small_id)
                drop_ids += [d for d in _list(small["drop_ids"]) if d]
                experience += int(small["experience"])
                belly += int(small["belly"])
                elements += int(small["elements_stone"])
                energy += int(small["energy_stone"])
                kernel += int(small["demon_kernel"])
        if (info["hidden_floor_id"] == 0 and big_id in va["end"]
                and _roll() <= int(conf["hidden_floor_weight"]) and _roll() <= int(big["hiden_floor_wight"])
                and level >= int(big["open_lv"])):
            hidden_id = int(big["hiden_floor_id"])
            va["progress"][hidden_id] = _list(_big(world, hidden_id)["s_floor_list"])[0]
            info.update(hidden_floor_id=hidden_id, hidden_floor_time=int(time.time()))
    if info["prize_times"] <= 0:
        gold = math.floor(energy * int(conf["prize_energy_stone_radio"]) / LITTLE_WHITE_PERCENT
                          + elements * int(conf["prize_elements_stone_radio"]) / LITTLE_WHITE_PERCENT)
        if not user.add_resource(world, uid, "gold_num", -gold):
            raise RpcError("fake", "not enough gold")
    reward = _drop_items(world, uid, drop_ids)
    _give_stones(world, uid, elements, energy, kernel)
    user.add_resource(world, uid, "experience_num", experience)
    user.add_resource(world, uid, "belly_num", belly)
    now = int(time.time())
    if info["prize_times"] > 0:
        info.update(prize_times=info["prize_times"] - 1, prize_time=now)
    else:
        info.update(gold_prize_times=info["gold_prize_times"] - 1, gold_prize_time=now)
    save(world, info)
    return {"reward": reward, "info": load(world, uid)}


def self_order(world: World, uid: int) -> int:
    """``getUserImpelRank``: the character's place (0 when it has no floor)."""
    row = world.database.select_one(TABLE, ["floor", "floor_time"], [("uid", "=", uid)])
    if row is None:
        raise RpcError("fake", "Impel Down never visited")
    floor = int(row["floor"])
    if floor == 0:
        return 0
    return (world.database.count(TABLE, [("floor", ">", floor)])
            + world.database.count(TABLE, [("floor", "=", floor), ("floor_time", "<=", int(row["floor_time"]))]))


@rpc("impeldown.getTop")
def get_top(session: Session, start: Any, offset: Any) -> Any:
    world, uid = session.world, _uid(session)
    start, offset = int(start or 0), int(offset or 0)
    if not offset:
        return "err"
    rows = world.database.select(TABLE, ["uid", "floor", "floor_time"], [("uid", ">", 0), ("floor", ">", 1)])
    rows.sort(key=lambda r: (-int(r["floor"]), int(r["floor_time"]), int(r["uid"])))
    top = []
    for row in rows[start:start + offset]:
        fields = user.get_fields(world, int(row["uid"]), ["uname", "utid"])
        top.append({"uid": int(row["uid"]), "floor": int(row["floor"]), "floor_time": int(row["floor_time"]),
                    "level": user.master_level(world, int(row["uid"])), "uname": fields["uname"],
                    "utid": int(fields["utid"])})
    return {"top": top, "self": self_order(world, uid)}
