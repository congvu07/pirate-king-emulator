"""All Blue (``rpcfw/module/allblue``; client ``AllBlueModule``): gathering grounds, sea monsters and the fish farm.

Gathering (switch 41, ``SwitchDef::ALLBLUE``)
  Five grounds, each gathered 5 times a day for belly (``allblue_collect_basebelly`` × level) or gold (two grades,
  20 / 50 gold); unused times carry over to later days, up to ``TOP_LIMIT`` 7 (15) a ground. Each gathering rolls
  the ground's drop tables into the bag (the temporary bag when full), and has a 150 / 10000 chance to bring up a
  sea monster (``allblue_collect_monsters``, weighted). A monster can be fought until it is beaten or the player
  lost to it 3 times (``allblue_monster_fail_times``).

Fish farm (switch 41 or 43, ``SwitchDef::FISH``)
  Three ponds; the first is open, the second costs 5 gold (free once a day from the VIP level with
  ``free_open_fishqueie``), the third 10 gold (both free while the fish elf, elf 2, is rented). In a pond you
  draw 5 fry from the 10 sea fish (``rand_qualification_weight``), catch one of them (``fishing_weight``; 0 gold for
  the first try, 10 more for each fry already caught, VIP ``free_fishing_times`` cheaper) and breed it: after its
  ``ripe_time`` you harvest ``get_fish_count`` fish, less 10 % for each time a friend stole from the pond. Breeding
  takes one of the day's breedings (3 + VIP ``free_farmfish_times`` a day, saved up to ``TOP_LIMIT`` 10, 14). A
  protective shield (10 gold) stops theft.

🧪 Invented:
* ``monster_ary``. The client draws the sea monsters from ``monster_ary`` (``[{monsterid, times}]``), which the
  original never filled (``getAllBlueInfo`` sent a fixed test list, gathering always an empty one), so no monster
  ever showed. Here it is the monster met while gathering with the fights left (``aliveTimes``), sent on entering,
  when one comes up while gathering, and after each fight.
* A sea monster can only be fought while it is the one met (the original took any army id).
* The fight's reward shows the belly, experience points, prestige and exp it added (the original sent 0s, so the
  client's counters stayed behind until the next refresh).
* ``getAllBlueInfo`` also sends ``points`` (the client reads ``points``, the original sent ``point``).

The friends' ponds: friends here never farm, so stealing and blessing always answer "no fish"; the stealing and
blessing themselves (``modifyStealFishInfoByOther`` / ``modifyWishFishInfoByOther``) are not ported. Not ported
either: vassals' ponds (vassals are not ported: none), the market, the "fish.subordinateBreed" push, the gathering
achievement statistics. The All Blue levels, donations and fishing game were unfinished in the original, which
answered them with fixed values; so does this port.
"""

from __future__ import annotations

import math
import random
import time
from typing import Any

from ..battle import creature
from ..battle.hero import user_formation
from ..rpc import RpcError, Session, rpc
from ..util import days_between, is_same_day
from ..world import World
from . import bag, battle, copy, elves, friend, item, port, switch, task, user

TABLE = "t_allblue"
#: ``AllBlueConf``
REFRESH_TIME = 14400
#: ``AllBlueDef``
GROUNDS = (1, 2, 3, 4, 5)
GOLD_GRADES = 2
QUEUE_CLOSED, QUEUE_OPEN = 0, 1
FISH_FREE, FISH_FARM, FISH_RIPE = 0, 1, 2
#: ``TopLimitDef::ALLBULE_COLLECT_MAX_TIME`` / ``ALLBLUE_FEED_MAX_TIME``
LIMIT_COLLECT, LIMIT_FARM = 7, 10
#: ``SwitchDef::FISH``, ``ElvesDef::FISH_ID``, ``TaskOperateType::ALLBLUE_HARVEST``
SWITCH_FISH, FISH_ELF, OPERATE_HARVEST = 43, 2, 47
BATTLE_TYPE_COPY = copy.BATTLE_TYPE_COPY
WEIGHT_BASE = 10000


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def _conf(world: World) -> dict[str, Any]:
    conf: dict[str, Any] = world.table("ALLBLUE")
    return conf


def _int(value: Any) -> int:
    return copy._int(value)


def _queue() -> dict[str, Any]:
    return {"qstatus": QUEUE_CLOSED, "qopentimes": 0, "fstatus": FISH_FREE, "btime": 0, "etime": 0, "fishid": 0,
            "isboot": 0, "tfcount": 0, "wfcount": 0, "krillid": 0, "krillinfo": [], "thief": [], "wisher": []}


def init_fish_queue() -> dict[int, dict[str, Any]]:
    """``AllBlueDao::initFishQueue``: the first pond open."""
    queues = {i: _queue() for i in range(3)}
    queues[0]["qstatus"] = QUEUE_OPEN
    return queues


def _zeros() -> dict[int, int]:
    return {g: 0 for g in GROUNDS}


def _vip(world: World, uid: int) -> dict[str, Any]:
    vip: dict[str, Any] = world.table("VIP")[int(user.get_fields(world, uid, ["vip"])["vip"])]
    return vip


def _normalize(row: dict[str, Any]) -> dict[str, Any]:
    belly = dict(row["va_belly_times"] or {})
    if belly and "times" not in belly:  # ``changeCollectTimesVa``: the old layout held the used times only
        belly = {"times": belly}
    belly["times"] = {int(k): int(v) for k, v in dict(belly.get("times") or _zeros()).items()}
    belly["maxtimes"] = {int(k): int(v) for k, v in dict(belly.get("maxtimes") or _zeros()).items()}
    row["va_belly_times"] = belly
    queues = dict(row["va_farmfish_queueInfo"] or {})
    row["va_farmfish_queueInfo"] = {int(k): {**_queue(), **dict(v),
                                             "krillinfo": [int(f) for f in copy._values(dict(v).get("krillinfo"))],
                                             "thief": [int(u) for u in copy._values(dict(v).get("thief"))],
                                             "wisher": [int(u) for u in copy._values(dict(v).get("wisher"))]}
                                    for k, v in queues.items()}
    for key in ("gold_times", "collect_time", "monster_id", "atkmonster_fail_times", "farmfish_times",
                "farmfish_tftimes", "farmfish_wftimes", "farmfish_wdftimes", "farmfish_time",
                "farmfish_times_changeflg", "before_vip"):
        row[key] = int(row[key] or 0)
    return row


def _select(world: World, uid: int) -> dict[str, Any] | None:
    row = world.database.select_one(TABLE, None, [("uid", "=", uid), ("status", "!=", 0)])
    return None if row is None else _normalize(dict(row))


def save(world: World, row: dict[str, Any]) -> None:
    world.database.update(TABLE, {k: v for k, v in row.items() if k not in ("uid", "status")},
                          [("uid", "=", row["uid"])])


def _max_collect_times(world: World, row: dict[str, Any]) -> dict[int, int]:
    """``MyAllBlue::maxCollectTimes``: the times saved up from the days since the last gathering day."""
    per_day = _int(_conf(world)["allblue_collect_bellycount"])
    top = _int(world.table("TOP_LIMIT")[LIMIT_COLLECT]) - per_day
    days = days_between(row["collect_time"], REFRESH_TIME) or 1
    belly = row["va_belly_times"]
    return {g: min(belly["maxtimes"].get(g, 0) + per_day * days - used, top) for g, used in belly["times"].items()}


def _max_farm_times(world: World, row: dict[str, Any], uid: int) -> int:
    """``MyAllBlue::maxfarmFishTimes``: the breedings of the days since the last breeding day, saved up."""
    top = _int(world.table("TOP_LIMIT")[LIMIT_FARM])
    if int(row["farmfish_times"]) >= top:
        return top
    per_day = _int(_conf(world)["allblue_farmfish_times"]) + _int(_vip(world, uid)["free_farmfish_times"])
    days = days_between(row["farmfish_time"] or time.time(), REFRESH_TIME) or 1
    return min(int(row["farmfish_times"]) + per_day * days, top)


def _reset_farm_day(row: dict[str, Any]) -> None:
    """``initAllBlueFarmFishInfo``"""
    row["farmfish_tftimes"] = row["farmfish_wftimes"] = row["farmfish_wdftimes"] = 0
    if 1 in row["va_farmfish_queueInfo"]:
        row["va_farmfish_queueInfo"][1]["qopentimes"] = 0


def load(world: World, uid: int) -> dict[str, Any]:
    """``AllBlueLogic::getUserInfo`` for oneself: the row (made on first use) brought to today."""
    row = _select(world, uid)
    now = int(time.time())
    if row is None:
        row = {"uid": uid, "va_belly_times": {"times": _zeros(), "maxtimes": _zeros()}, "gold_times": 0,
               "collect_time": 0, "monster_id": 0, "atkmonster_fail_times": 0, "status": 1, "farmfish_times": 0,
               "farmfish_tftimes": 0, "farmfish_wftimes": 0, "farmfish_wdftimes": 0,
               "va_farmfish_queueInfo": init_fish_queue(), "farmfish_time": now, "farmfish_times_changeflg": 0,
               "before_vip": int(user.get_fields(world, uid, ["vip"])["vip"])}
        world.database.insert(TABLE, row)
    if not row["va_farmfish_queueInfo"]:
        row["va_farmfish_queueInfo"] = init_fish_queue()
    if not row["before_vip"]:
        row["before_vip"] = int(user.get_fields(world, uid, ["vip"])["vip"])
    if not is_same_day(row["collect_time"], REFRESH_TIME) and switch.is_open(world, uid, switch.ALLBLUE):
        if row["collect_time"] != 0:
            row["va_belly_times"]["maxtimes"] = _max_collect_times(world, row)
        row["va_belly_times"]["times"] = _zeros()
        row["gold_times"] = 0
        row["collect_time"] = now
    if not row["farmfish_times_changeflg"]:  # ``updateFarmFishTimesColMean``: once, from the old meaning
        row["farmfish_times_changeflg"] = 1
        used = row["farmfish_times"]
        if not is_same_day(row["farmfish_time"], REFRESH_TIME):
            _reset_farm_day(row)
            used = 0
        total = _int(_conf(world)["allblue_farmfish_times"]) + _int(_vip(world, uid)["free_farmfish_times"])
        row["farmfish_times"] = max(total - used, 0)
    if not is_same_day(row["farmfish_time"], REFRESH_TIME):
        _reset_farm_day(row)
        row["farmfish_times"] = _max_farm_times(world, row, uid)
        row["farmfish_time"] = now
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    if vip > row["before_vip"]:  # ``updateMaxFarmFishTimesByVip``: a new VIP level's extra breedings at once
        vips = world.table("VIP")
        row["farmfish_times"] += max(0, _int(vips[vip]["free_farmfish_times"]) -
                                     _int(vips[row["before_vip"]]["free_farmfish_times"]))
        row["before_vip"] = vip
    save(world, row)
    return row


def _check_enter(world: World, uid: int) -> None:
    if not switch.is_open(world, uid, switch.ALLBLUE):
        raise RpcError("fake", "All Blue is not open")


def _check_enter_fish(world: World, uid: int) -> None:
    if not (switch.is_open(world, uid, switch.ALLBLUE) or switch.is_open(world, uid, SWITCH_FISH)):
        raise RpcError("fake", "the fish farm is not open")


# -- gathering and sea monsters ---------------------------------------------------------------------------------------
def _collect_times(world: World, row: dict[str, Any]) -> dict[int, int]:
    """``getCollectTimes``: gatherings left on each ground."""
    per_day = _int(_conf(world)["allblue_collect_bellycount"])
    top = _int(world.table("TOP_LIMIT")[LIMIT_COLLECT])
    belly = row["va_belly_times"]
    result = {}
    for ground, used in belly["times"].items():
        can = belly["maxtimes"].get(ground, 0) + per_day
        result[ground] = 0 if can <= used else (top - used if can >= top else can - used)
    return result


def _alive_times(world: World, row: dict[str, Any]) -> int:
    """``getAtkMonsterTimes``"""
    return max(0, _int(_conf(world)["allblue_monster_fail_times"]) - int(row["atkmonster_fail_times"]))


def _monster_ary(world: World, row: dict[str, Any]) -> list[dict[str, int]]:
    """🧪 the monster met, for the client (see the module doc)."""
    return [{"monsterid": row["monster_id"], "times": _alive_times(world, row)}] if row["monster_id"] else []


@rpc("allblue.getAllBlueInfo")
def get_all_blue_info(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    _check_enter(world, uid)
    row = load(world, uid)
    return {"ret": "ok", "bellyTimes": _collect_times(world, row), "aliveTimes": _alive_times(world, row),
            "monster_id": row["monster_id"], "monster_ary": _monster_ary(world, row), "level": 1, "point": 100,
            "points": 100}


def _drop(world: World, drop_ids: Any) -> list[dict[str, int]]:
    """``dropItem``: roll drop tables; the templates and counts, no item made yet."""
    result = []
    for drop_id in copy._values(drop_ids):
        if _int(drop_id):
            result += [{"item_template_id": t, "item_num": n} for t, n in bag.drop_templates(world, _int(drop_id))]
    return result


def _give(world: World, uid: int, items: list[dict[str, int]]) -> tuple[list[int], dict[int, dict[str, Any]]]:
    """The items into the bag (the temporary bag when full); their ids and the changed grids."""
    the_bag = bag.Bag(world, uid)
    ids: list[int] = []
    for entry in items:
        ids += item.add(world, entry["item_template_id"], entry["item_num"], uid)
    for item_id in ids:
        if not the_bag.add_item(item_id, True):
            item.delete(world, item_id)
    return ids, the_bag.update()


@rpc("allblue.collectAllBule")
def collect_all_bule(session: Session, ground: Any, is_gold: Any, grade: Any = 0) -> dict[str, Any]:
    """``collectAllBule`` / ``collect``"""
    world, uid = session.world, _uid(session)
    _check_enter(world, uid)
    ground, grade, is_gold = _int(ground), _int(grade), bool(is_gold)
    if ground not in GROUNDS or (is_gold and not 1 <= grade <= GOLD_GRADES):
        raise RpcError("fake", f"bad gathering {ground} / {grade}")
    row = load(world, uid)
    belly = row["va_belly_times"]
    used = belly["times"].get(ground, 0)
    if used >= belly["maxtimes"].get(ground, 0) + _int(_conf(world)["allblue_collect_bellycount"]):
        return {"ret": "noTimes", "res": {"monster_ary": [], "bag": ""}}
    conf = _conf(world)
    if is_gold:
        cost = (_int(conf[f"allblue_collect_gold_level{grade}"]) +
                used * _int(conf[f"allblue_collect_addgold_level{grade}"]))
        goods = conf[f"allblue_collect_goods_level{grade}"].get(ground)
        if not user.add_resource(world, uid, "gold_num", -cost):
            return {"ret": "noGold", "res": {}}
    else:
        cost = _int(conf["allblue_collect_basebelly"]) * user.master_level(world, uid)
        goods = conf["allblue_collect_goods"].get(ground)
        if not user.add_resource(world, uid, "belly_num", -cost):
            return {"ret": "noBelly", "res": {}}
    items = _drop(world, goods) if goods else []
    _, bag_info = _give(world, uid, items)
    belly["times"][ground] = used + 1
    task.notify_operate(world, uid, OPERATE_HARVEST)
    met: list[dict[str, int]] = []
    if random.randint(0, WEIGHT_BASE) < _int(conf["allblue_collect_getmonsterweight"]):
        monsters = conf["allblue_collect_monsters"]
        key = item.weighted_sample(monsters, 1, replace=True, weight="allblue_collect_monsteridweight")[0]
        row["monster_id"] = _int(monsters[key]["allblue_collect_monsterid"])
        row["atkmonster_fail_times"] = 0
        met = _monster_ary(world, row)
    save(world, row)
    return {"ret": "ok", "res": {"items": items, "monster_ary": met, "bag": bag_info}}


@rpc("allblue.atkSeaMonster")
def atk_sea_monster(session: Session, monster_id: Any) -> Any:
    world, uid = session.world, _uid(session)
    _check_enter(world, uid)
    monster_id = _int(monster_id)
    if monster_id <= 0:
        raise RpcError("fake", "no monster")
    row = load(world, uid)
    if _alive_times(world, row) <= 0:
        row["atkmonster_fail_times"] = 0
        save(world, row)
        return "noTimes"
    if monster_id != row["monster_id"]:
        return {"ret": "err"}
    army = world.table("ARMY").get(monster_id)
    if army is None:
        raise RpcError("fake", f"no army {monster_id}")
    team_id = _int(army["monster_list_id"])
    fighters = list(user_formation(world, uid))
    fields = user.get_fields(world, uid, ["uname", "cur_formation"])

    def reward(server: dict[str, Any]) -> dict[str, Any]:
        """``atkSeaMonsterCallback``"""
        items: list[dict[str, int]] = []
        belly = experience = prestige = 0
        if battle.APPRAISAL[server["appraisal"]] <= battle.APPRAISAL["D"]:
            items = _drop(world, army["drop_ids"])
            row["monster_id"] = 0
            belly, prestige = _int(army["init_belly"]), _int(army["init_prestige"])
            exp_add, experience_add = copy._guild_buffer(world, uid)
            experience = math.floor(_int(army["init_experience"]) * (1 + experience_add / WEIGHT_BASE) *
                                    copy._festival_override(world, copy.FESTIVAL_COPY))
            exp = math.floor(_int(army["init_exp"]) * (1 + exp_add / WEIGHT_BASE) *
                             copy._festival_override(world, copy.FESTIVAL_BATTLE))
        else:
            row["atkmonster_fail_times"] += 1
            exp = _int(army["lose_exp"])
        alive = _alive_times(world, row)
        if alive <= 0:
            row["monster_id"] = 0
        save(world, row)
        ids, bag_info = _give(world, uid, items)
        infos = [item.info(world, r) for i in ids if (r := item.get(world, i)) is not None]
        for column, amount in (("belly_num", belly), ("experience_num", experience), ("prestige_num", prestige)):
            if amount:
                user.add_resource(world, uid, column, amount)
        heroes = copy._add_exp(world, uid, list(server["team1"]), exp)
        return {"arrHero": heroes, "belly": belly, "exp": exp, "experience": experience, "prestige": prestige,
                "equip": {"item": infos, "bag": bag_info, "heroID": 0}, "bag": bag_info, "aliveTimes": alive,
                "monster_ary": _monster_ary(world, row)}

    result = battle.do_hero(
        world,
        {"name": fields["uname"], "level": user.master_level(world, uid), "isPlayer": True, "flag": 0,
         "formation": int(fields["cur_formation"]), "uid": uid, "arrHero": creature.formation_info(fighters)},
        {"name": army["name"], "level": _int(army["lv"]), "isPlayer": False, "flag": 0,
         "formation": _int(world.table("TEAM")[team_id]["fid"]), "uid": monster_id,
         "arrHero": creature.formation_info(creature.boss_formation(world.store, team_id))},
        battle.ROUND_NORMAL, reward, None,
        {"bgid": _int(army["background_id"]), "musicId": army["music_path"], "type": BATTLE_TYPE_COPY})
    server = result["server"]
    return {"ret": "ok", "fightRet": result["client"],
            "cd": int(user.get_fields(world, uid, ["fight_cdtime"])["fight_cdtime"]), "reward": server["reward"],
            "appraisal": battle.APPRAISAL[server["appraisal"]]}


# -- the fish farm ----------------------------------------------------------------------------------------------------
def _fish(world: World) -> dict[int, dict[str, Any]]:
    fish: dict[int, dict[str, Any]] = world.table("FISH")
    return fish


def _update_status(queues: dict[int, dict[str, Any]], now: float | None = None) -> dict[int, dict[str, Any]]:
    """``updateFishStatus``: ripe fish lose their times."""
    now = time.time() if now is None else now
    for queue in queues.values():
        if queue["qstatus"] != QUEUE_OPEN or not queue["fishid"]:
            continue
        if queue["etime"] <= now:
            queue.update(fstatus=FISH_RIPE, btime=0, etime=0)
        elif queue["btime"] <= now:
            queue["fstatus"] = FISH_FARM
        else:
            queue.update(fstatus=FISH_FREE, btime=0, etime=0)
    return queues


def _fishing_count(world: World, queue: dict[str, Any]) -> int:
    """``fishingCount``: the harvest, less what was stolen."""
    count = _int(_fish(world)[queue["fishid"]]["get_fish_count"])
    stolen = math.ceil(count * _int(_conf(world)["allblue_farmfish_thieffishcount"]) / WEIGHT_BASE)
    return int(count - stolen * queue["tfcount"])


def _with_counts(world: World, queues: dict[int, dict[str, Any]]) -> dict[int, dict[str, Any]]:
    shown = {k: dict(v) for k, v in queues.items()}
    for queue in shown.values():
        if queue["qstatus"] == QUEUE_OPEN and queue["fstatus"] != FISH_FREE and queue["fishid"]:
            queue["fishnum"] = _fishing_count(world, queue)
    return shown


def _fish_info(world: World, uid: int) -> dict[str, Any]:
    """``farmFishInfo``"""
    _check_enter_fish(world, uid)
    row = load(world, uid)
    conf = _conf(world)
    row["va_farmfish_queueInfo"] = _update_status(row["va_farmfish_queueInfo"])
    save(world, row)
    queues = row["va_farmfish_queueInfo"]
    return {"ret": "ok", "fftimes": row["farmfish_times"],
            "maxfftimes": _int(world.table("TOP_LIMIT")[LIMIT_FARM]),
            "tftimes": max(0, _int(conf["allblue_farmfish_dailythiefcount"]) - row["farmfish_tftimes"]),
            "wftimes": max(0, _int(conf["allblue_farmfish_dailywishcount"]) - row["farmfish_wftimes"]),
            "wfdtimes": max(0, _int(conf["allblue_farmfish_queuewishcount"]) * len(queues) - row["farmfish_wdftimes"]),
            "fishqueue": _with_counts(world, queues)}


@rpc("allblue.farmFishInfo")
def farm_fish_info(session: Session) -> dict[str, Any]:
    return _fish_info(session.world, _uid(session))


@rpc("allblue.getFarmFishInfo")
def get_farm_fish_info(session: Session) -> dict[str, Any]:
    return _fish_info(session.world, _uid(session))


def _queue_id(value: Any) -> int:
    queue_id = _int(value)
    if queue_id < 0:
        raise RpcError("fake", "bad pond")
    return queue_id


@rpc("allblue.openBoot")
def open_boot(session: Session, queue_id: Any) -> str:
    """The protective shield."""
    world, uid = session.world, _uid(session)
    _check_enter_fish(world, uid)
    queue_id = _queue_id(queue_id)
    if _int(_vip(world, uid)["is_open_fish_boot"]) != 1:
        return "noPermission"
    row = load(world, uid)
    queue = row["va_farmfish_queueInfo"].get(queue_id)
    if queue is None:
        return "noQueue"
    if queue["isboot"] == 1 or not queue["fishid"]:
        return "ok"
    if not user.add_resource(world, uid, "gold_num", -_int(_conf(world)["allblue_farmfish_openbootgold"])):
        return "noGold"
    queue["isboot"] = 1
    save(world, row)
    return "ok"


@rpc("allblue.fishing")
def fishing(session: Session, queue_id: Any) -> dict[str, Any]:
    """The harvest."""
    world, uid = session.world, _uid(session)
    _check_enter_fish(world, uid)
    queue_id = _queue_id(queue_id)
    row = load(world, uid)
    queue = row["va_farmfish_queueInfo"].get(queue_id)
    if not queue or not queue["fishid"]:
        return {"ret": "noFish"}
    if time.time() < queue["etime"]:
        return {"ret": "noRipe"}
    fish_id = int(queue["fishid"])
    if fish_id not in _fish(world):
        return {"ret": "err"}
    count = _fishing_count(world, queue)

    class _Full(Exception):
        pass

    try:
        with world.database.transaction():
            the_bag = bag.Bag(world, uid)
            if not the_bag.add_by_template(fish_id, count):
                raise _Full
            bag_info = the_bag.update()
    except _Full:
        return {"ret": "noBag"}
    row["va_farmfish_queueInfo"][queue_id] = init_fish_queue()[queue_id]
    save(world, row)
    return {"ret": "ok", "item": {"item_template_id": fish_id, "item_num": count}, "bag": bag_info}


@rpc("allblue.openFishQueue")
def open_fish_queue(session: Session, queue_id: Any) -> str:
    world, uid = session.world, _uid(session)
    _check_enter_fish(world, uid)
    queue_id = _queue_id(queue_id)
    row = load(world, uid)
    queue = row["va_farmfish_queueInfo"].get(queue_id)
    if queue is None:
        return "noQueue"
    if queue["qstatus"] == QUEUE_OPEN:
        return "opended"
    conf = _conf(world)
    if queue_id == 1:
        free = not queue["qopentimes"] and _int(_vip(world, uid)["free_open_fishqueie"]) == 1
        gold = 0 if free else _int(conf["allblue_farmfish_queue1gold"])
    elif queue_id == 2:
        gold = _int(conf["allblue_farmfish_queue2gold"])
    else:
        return "err"
    has_elf = elves.load(world, uid)["va_elves"].get(FISH_ELF, 0) > time.time()
    if not has_elf and gold and not user.add_resource(world, uid, "gold_num", -gold):
        return "noGold"
    queue["qstatus"] = QUEUE_OPEN
    queue["qopentimes"] = int(queue["qopentimes"] or 0) + 1
    save(world, row)
    return "ok"


def _free_queue(world: World, uid: int, queue_id: Any) -> tuple[dict[str, Any] | None, str]:
    """``checkQueue``: an open pond without fish."""
    queue_id = _queue_id(queue_id)
    row = load(world, uid)
    queue = row["va_farmfish_queueInfo"].get(queue_id)
    if queue is None:
        return None, "noQueue"
    if queue["qstatus"] != QUEUE_OPEN or queue["fishid"]:
        return None, "noPermission"
    return row, "ok"


def _five_fry(world: World) -> list[int]:
    """``randFiveKrill``: 5 of the sea fish, by ``rand_qualification_weight``, all different."""
    conf, fish = _conf(world), _fish(world)
    pool = {int(f): fish[int(f)] for f in copy._values(conf["allblue_farmfish_groupseafish"]) if int(f) in fish}
    if not pool:
        return []
    return [int(f) for f in item.weighted_sample(pool, min(len(pool), _int(conf["allblue_farmfish_krillcount"])),
                                                 replace=False, weight="rand_qualification_weight")]


@rpc("allblue.krillInfo")
def krill_info(session: Session, queue_id: Any) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    _check_enter_fish(world, uid)
    row, ret = _free_queue(world, uid, queue_id)
    if row is None:
        return {"ret": ret}
    queue = row["va_farmfish_queueInfo"][_int(queue_id)]
    count = _int(_conf(world)["allblue_farmfish_krillcount"])
    fry, caught = queue["krillinfo"], queue["krillid"]
    re_times = 0 if not fry and not caught else count if not fry else max(0, count - len(fry))
    return {"ret": "ok", "krillinfo": {"reTimes": re_times, "fish": caught, "fishinfo": fry}}


@rpc("allblue.catchKrills")
def catch_krills(session: Session, queue_id: Any) -> dict[str, Any]:
    """Draw the 5 fry (kept until caught or redrawn)."""
    world, uid = session.world, _uid(session)
    _check_enter_fish(world, uid)
    row, ret = _free_queue(world, uid, queue_id)
    if row is None:
        return {"ret": ret}
    queue = row["va_farmfish_queueInfo"][_int(queue_id)]
    if not queue["krillinfo"]:
        queue["krillinfo"] = _five_fry(world)
        save(world, row)
    return {"ret": "ok", "fish": queue["krillinfo"]}


@rpc("allblue.catchKrill")
def catch_krill(session: Session, queue_id: Any) -> dict[str, Any]:
    """Catch one of the fry: the first try is free, each later one costs 10 gold more."""
    world, uid = session.world, _uid(session)
    _check_enter_fish(world, uid)
    conf, fish = _conf(world), _fish(world)
    row, ret = _free_queue(world, uid, queue_id)
    if row is None:
        return {"ret": ret}
    queue = row["va_farmfish_queueInfo"][_int(queue_id)]
    fry = queue["krillinfo"]
    if not fry:
        return {"ret": "noFish"}
    total = _int(conf["allblue_farmfish_krillcount"])
    count = min(_int(_vip(world, uid)["free_fishing_times"]) + len(fry), total)
    gold = _int(conf["allblue_farmfish_krillgold"]) + _int(conf["allblue_farmfish_krilladdgold"]) * (total - count)
    if int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) < gold:
        return {"ret": "noGold"}
    caught = int(item.weighted_sample({f: fish[f] for f in fry}, 1, replace=True, weight="fishing_weight")[0])
    fry.remove(caught)
    queue["krillid"] = caught
    if gold:
        user.add_resource(world, uid, "gold_num", -gold)
    save(world, row)
    return {"ret": "ok", "fish": caught, "fishinfo": fry}


@rpc("allblue.refreshKrill")
def refresh_krill(session: Session, queue_id: Any) -> dict[str, Any]:
    """Draw 5 new fry for 10 gold."""
    world, uid = session.world, _uid(session)
    _check_enter_fish(world, uid)
    row, ret = _free_queue(world, uid, queue_id)
    if row is None:
        return {"ret": ret}
    if not user.add_resource(world, uid, "gold_num", -_int(_conf(world)["allblue_farmfish_krillinitgold"])):
        return {"ret": "noGold"}
    fry = _five_fry(world)
    row["va_farmfish_queueInfo"][_int(queue_id)]["krillinfo"] = fry
    save(world, row)
    return {"ret": "ok", "fish": fry}


@rpc("allblue.farmFish")
def farm_fish(session: Session, queue_id: Any) -> Any:
    """Breed the caught fry."""
    world, uid = session.world, _uid(session)
    _check_enter_fish(world, uid)
    row, ret = _free_queue(world, uid, queue_id)
    if row is None:
        return ret  # a bare string here, as in the original
    if row["farmfish_times"] <= 0:
        return {"ret": "noTimes"}
    queue = row["va_farmfish_queueInfo"][_int(queue_id)]
    if not queue["krillid"]:
        return {"ret": "noKrill"}
    now = int(time.time())
    fish_id = int(queue["krillid"])
    queue.update(krillid=0, krillinfo=[], fstatus=FISH_FARM, fishid=fish_id, btime=now,
                 etime=now + _int(_fish(world)[fish_id]["ripe_time"]))
    row["farmfish_time"] = now
    row["farmfish_times"] = max(0, row["farmfish_times"] - 1)
    save(world, row)
    return {"ret": "ok", "fishqueue": _with_counts(world, row["va_farmfish_queueInfo"])}


# -- friends' ponds ---------------------------------------------------------------------------------------------------
def _can_steal(world: World, uid: int, queue: dict[str, Any], vassal: bool = False) -> str:
    """``isThief``"""
    if not queue["fishid"]:
        return "noFish"
    if queue["isboot"] == 1:
        return "booting"
    if not vassal and queue["etime"] > time.time():
        return "noRipe"
    if queue["tfcount"] >= _int(_conf(world)["allblue_farmfish_queuethiefcount"]):
        return "fNoTfTimes"
    return "qStolen" if uid in queue["thief"] else "ok"


def _can_bless(world: World, uid: int, queue: dict[str, Any]) -> str:
    """``isWish``"""
    if queue["wfcount"] >= _int(_conf(world)["allblue_farmfish_queuewishcount"]):
        return "fNoWfTimes"
    if not queue["fishid"]:
        return "noFish"
    if queue["etime"] <= time.time():
        return "ripe"
    return "qWished" if uid in queue["wisher"] else "ok"


def _ponds_of(world: World, fuid: int) -> dict[int, dict[str, Any]]:
    """``getFriendInfo``: someone else's ponds (empty ones if they never farmed)."""
    row = _select(world, fuid)
    return (row["va_farmfish_queueInfo"] if row and row["va_farmfish_queueInfo"] else init_fish_queue())


def _as_seen_by(uid: int, queues: dict[int, dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """``isStolenWish``: whether ``uid`` already stole from / blessed each pond."""
    return {k: {**v, "wisher": int(uid in v["wisher"]), "thief": int(uid in v["thief"])} for k, v in queues.items()}


@rpc("allblue.getFriendList")
def get_friend_list(session: Session, offset: Any, limit: Any) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    _check_enter_fish(world, uid)
    page = friend.friend_page(world, uid, _int(offset), _int(limit))
    mine = port.port_of(world, uid)
    for fuid, info in page["userinfo"].items():
        queues = _update_status(_ponds_of(world, fuid))
        info["htid"] = user.USER_INFO[int(info.pop("utid"))][1]
        info["isthief"] = int(any(_can_steal(world, uid, q) == "ok" for q in queues.values()))
        info["iswish"] = int(any(_can_bless(world, uid, q) == "ok" for q in queues.values()))
        info["isconquer"] = 1 if port.port_of(world, fuid) == mine else 2  # 0 (a vassal) never: no vassals
    return page


def _my_times(world: World, row: dict[str, Any]) -> dict[str, int]:
    conf = _conf(world)
    return {"tftimes": max(0, _int(conf["allblue_farmfish_dailythiefcount"]) - row["farmfish_tftimes"]),
            "wftimes": max(0, _int(conf["allblue_farmfish_dailywishcount"]) - row["farmfish_wftimes"]),
            "wdftimes": max(0, _int(conf["allblue_farmfish_queuewishcount"]) * len(row["va_farmfish_queueInfo"]) -
                            row["farmfish_wdftimes"])}


@rpc("allblue.goFriendFishpond")
def go_friend_fishpond(session: Session, fuid: Any) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    _check_enter_fish(world, uid)
    fuid = _int(fuid)
    if fuid == uid:
        return {"ret": "err"}
    row = load(world, uid)
    return {"ret": "ok", "myself": _my_times(world, row),
            "myfrend": _as_seen_by(uid, _update_status(_ponds_of(world, fuid))), "issubord": False}


def _visit(world: World, uid: int, fuid: Any, queue_id: Any, steal: bool) -> dict[str, Any]:
    """``thiefFish`` / ``wishFish`` up to the change itself, which is not ported (see the module doc)."""
    _check_enter_fish(world, uid)
    fuid, queue_id = _int(fuid), _int(queue_id)
    if fuid == uid or not friend.is_my_friend(world, uid, fuid):
        return {"ret": "err"}
    row = load(world, uid)
    queues = _update_status(_ponds_of(world, fuid))
    queue = queues.get(queue_id)
    if queue is None:
        return {"ret": "err"}
    times = _my_times(world, row)
    if steal and times["tftimes"] == 0:
        return {"ret": "noTfTimes", "queueInfo": queues}
    if not steal and times["wftimes"] == 0:
        return {"ret": "noWfTimes", "queueInfo": _as_seen_by(uid, queues)}
    ret = _can_steal(world, uid, queue) if steal else _can_bless(world, uid, queue)
    if ret == "ok":  # only reachable if another character farms fish, which none does here
        raise RpcError("fake", "stealing / blessing fish is not ported")
    return {"ret": ret, "queueInfo": _as_seen_by(uid, queues)}


@rpc("allblue.thiefFish")
def thief_fish(session: Session, fuid: Any, queue_id: Any) -> dict[str, Any]:
    return _visit(session.world, _uid(session), fuid, queue_id, steal=True)


@rpc("allblue.wishFish")
def wish_fish(session: Session, fuid: Any, queue_id: Any) -> dict[str, Any]:
    return _visit(session.world, _uid(session), fuid, queue_id, steal=False)


@rpc("allblue.getSubordinateList")
def get_subordinate_list(session: Session) -> None:
    """Vassals are not ported: none (the original answered nothing as well then)."""
    _check_enter_fish(session.world, _uid(session))
    return None


@rpc("allblue.getSubordinateFishList")
def get_subordinate_fish_list(session: Session) -> None:
    _check_enter_fish(session.world, _uid(session))
    return None


# -- unfinished in the original: fixed answers ------------------------------------------------------------------------
@rpc("allblue.getAllBlueLevelInfo")
def get_all_blue_level_info(session: Session) -> dict[str, Any]:
    return {"err": "ok", "level": 50, "points": 100000, "donate_gold_times": 0, "donate_item_times": 0,
            "fishing_times": 0, "donate_item_buy_times": 0}


@rpc("allblue.donateByItem")
def donate_by_item(session: Session, *args: Any) -> dict[str, Any]:
    return {"err": "ok", "baginfo": [], "donate_gold_times": 1000}


@rpc("allblue.donateByGold")
def donate_by_gold(session: Session, *args: Any) -> dict[str, Any]:
    return {"err": "ok", "addPoints": 1000, "points": 100, "donate_item_times": 0}


@rpc("allblue.buyDonateItemTimes")
def buy_donate_item_times(session: Session, *args: Any) -> None:
    return None


@rpc("allblue.catchFish")
def catch_fish(session: Session, *args: Any) -> None:
    return None


