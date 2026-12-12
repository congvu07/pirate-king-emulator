"""Star charts (``rpcfw/module/astrolabe``, "星盘"): the main chart levelled with star stones, and talent charts.

* The main chart (``t_astrolabe_info`` row ``ast_id`` 1, type 0) climbs star by star (``ASTROLABE_TRAYMAIN``, 10
  stars a stage); each star costs stones and needs a character level (``ASTROLABE_EXP``). Its stars' attributes go
  into battle (``battle/bonuses.py``). Once a day it gives experience by its level (``askObtainTodayExp``).
* Talent charts (``ASTROLABE_TRAYDOWNER``: one per class, type 1) open when their first star can be lit; lighting a
  chart costs its first star's ``costitems``. Their stars (``t_constellation_info``) open by main chart level,
  transfers, character level and the levels of other stars (``astOpenPremiss``), and level up to ``astLevelLimit``
  with stones. One talent chart is worn at a time: its gift ratios and stars count in battle.
* Star stones (``t_astrolabe_stone``) are bought with belly (1 a day, saved up to 5), gold, VIP chances (0 at every
  VIP level here), or come from elite stages and items. ``resetTalentAst`` gives back a chart's stones.

Statuses: stars -1 unknown, 0 locked, 1 can be lit, 2 lit; charts also 3 worn.
"""

from __future__ import annotations

import math
import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..util import days_between, is_same_day
from ..world import World
from . import active, bag, hero, switch, task, user

AST_TABLE, CONS_TABLE, STONE_TABLE = "t_astrolabe_info", "t_constellation_info", "t_astrolabe_stone"
SWITCH_ASTROLABE = 40
OPERATE_AST_LEVELUP = 46
MAIN_ID, MAIN_STAGE = 1, 10
TYPE_MAIN, TYPE_TALENT = 0, 1
SPECIAL_CONS_ID = -1  # astOpenPremiss on the main chart's level
UNKNOWN, NOT_ACTIVE, CAN_ACTIVE, OK_ACTIVE, EQUIPPED = -1, 0, 1, 2, 3
SKILL_NOT_ACTIVE, SKILL_OK_ACTIVE = 0, 1
CONS_TYPE_TALENT = 0
BUY_BELLY, BUY_GOLD, BUY_VIP, BUY_ADV, BUY_BAIJIN = 0, 1, 2, 3, 4
MAX_SAVED_BUYS = 5
_GOLD_BUYS = {BUY_GOLD: ("goldCost", "goldStone"), BUY_ADV: ("advCost", "advStone"),
              BUY_BAIJIN: ("baijinCost", "baijinStone")}


def _uid(session: Session) -> int:
    assert session.uid is not None
    if not switch.is_open(session.world, session.uid, SWITCH_ASTROLABE):
        raise RpcError("fake", "the star chart is not open")
    return session.uid


def _star(world: World, cons_id: int) -> Any:
    stars = world.table("ASTROLABE_STARS")
    if cons_id not in stars:
        raise RpcError("fake", f"no star {cons_id}")
    return stars[cons_id]


def _tray(world: World, ast_id: int) -> list[int]:
    trays = world.table("ASTROLABE_TRAYDOWNER")
    if ast_id not in trays:
        raise RpcError("fake", f"no talent chart {ast_id}")
    return [int(i) for i in trays[ast_id].values()]


def _first_stars(world: World) -> list[int]:
    return [int(t[0]) for t in world.table("ASTROLABE_TRAYDOWNER").values() if 0 in t and int(t[0]) > 0]


# -- rows ------------------------------------------------------------------------------------------------------------
def _main(world: World, uid: int) -> dict[str, Any] | None:
    return world.database.select_one(AST_TABLE, ["ast_lev", "exp_time", "all_levlup_exp"],
                                     [("uid", "=", uid), ("ast_type", "=", TYPE_MAIN)])


def _talent(world: World, uid: int, ast_id: int) -> dict[str, int]:
    """``getTalentAstInfo``"""
    row = world.database.select_one(AST_TABLE, ["ast_stat", "skill_stat"], [
        ("uid", "=", uid), ("ast_id", "=", ast_id), ("ast_type", "=", TYPE_TALENT)])
    return {"ast_stat": int(row["ast_stat"]), "skill_stat": int(row["skill_stat"])} if row else \
        {"ast_stat": 0, "skill_stat": 0}


def _set_talent(world: World, uid: int, ast_id: int, values: dict[str, Any]) -> None:
    world.database.update(AST_TABLE, values, [("uid", "=", uid), ("ast_id", "=", ast_id),
                                              ("ast_type", "=", TYPE_TALENT)])


def _worn(world: World, uid: int) -> dict[str, int]:
    """``getCurTalentAstInfo``: the worn talent chart (0 for none) and its skill status."""
    row = world.database.select_one(AST_TABLE, ["ast_id", "skill_stat"], [
        ("uid", "=", uid), ("ast_type", "=", TYPE_TALENT), ("ast_stat", "=", EQUIPPED)])
    return {"ast_id": int(row["ast_id"]), "skill_stat": int(row["skill_stat"])} if row else \
        {"ast_id": 0, "skill_stat": 0}


def current_talent_id(world: World, uid: int) -> int:
    """``Astrolabe::getCurTalentAstId``"""
    if not switch.is_open(world, uid, SWITCH_ASTROLABE):
        return 0
    return _worn(world, uid)["ast_id"]


def _insert_ast(world: World, uid: int, ast_id: int, ast_type: int, stat: int) -> None:
    world.database.insert(AST_TABLE, {"uid": uid, "ast_id": ast_id, "ast_type": ast_type, "ast_lev": 0,
                                      "ast_stat": stat, "skill_stat": SKILL_NOT_ACTIVE, "exp_time": 0,
                                      "all_levlup_exp": 0})


def _cons_rows(world: World, uid: int, ids: list[int]) -> dict[int, dict[str, Any]]:
    if not ids:
        return {}
    rows = world.database.select(CONS_TABLE, ["cons_id", "cons_lev", "cons_stat", "all_levlup_exp"],
                                 [("uid", "=", uid), ("cons_id", "IN", ids)])
    return {int(r["cons_id"]): r for r in rows}


def cons_levels(world: World, uid: int, ids: list[int]) -> dict[int, int]:
    """``getConsLevel``"""
    rows = _cons_rows(world, uid, ids)
    return {i: int(rows[i]["cons_lev"]) if i in rows else 0 for i in ids}


def _check_cons(world: World, uid: int, cons_id: int) -> int:
    """``checkConsStatus``: whether a talent star can be lit (level, transfers, other stars)."""
    if not cons_id:
        return UNKNOWN
    star = _star(world, cons_id)
    if int(star["isMain"]) > 0:
        return UNKNOWN
    need_level = int(star["astOpenUserLevel"])
    if need_level and user.master_level(world, uid) < need_level:
        return NOT_ACTIVE
    master = hero.master_row(world, uid)
    if int(star["astOpenUserOcc"]) > int(master["va_hero"].get("master", {}).get("transfer_num", 0)):
        return NOT_ACTIVE
    needs = {int(k): int(v) for k, v in star["astOpenPremiss"].items()}
    main_level = needs.pop(SPECIAL_CONS_ID, -1)
    needs = {k: v for k, v in needs.items() if k > 0}
    if main_level > 0:
        row = _main(world, uid)
        if row is None or int(row["ast_lev"]) < main_level:
            return NOT_ACTIVE
    if needs:
        rows = _cons_rows(world, uid, list(needs))
        if len(rows) != len(needs) or any(needs[i] > int(r["cons_lev"]) for i, r in rows.items()):
            return NOT_ACTIVE
    return CAN_ACTIVE


def cons_status(world: World, uid: int, ids: list[int]) -> dict[int, int]:
    """``getConsStatus``: stored statuses, checking (and saving) the unknown and locked ones."""
    rows = _cons_rows(world, uid, ids)
    result: dict[int, int] = {}
    for cons_id in ids:
        stored = int(rows[cons_id]["cons_stat"]) if cons_id in rows else UNKNOWN
        if stored == UNKNOWN:
            status = _check_cons(world, uid, cons_id)
            world.database.insert(CONS_TABLE, {
                "uid": uid, "cons_id": cons_id, "cons_lev": 0, "cons_stat": status,
                "cons_type": int(_star(world, cons_id)["isMain"]), "all_levlup_exp": 0})
        elif stored == NOT_ACTIVE:
            status = _check_cons(world, uid, cons_id)
            if status > stored:
                world.database.update(CONS_TABLE, {"cons_stat": status},
                                      [("uid", "=", uid), ("cons_id", "=", cons_id)])
        else:
            status = stored
        result[cons_id] = status
    return result


def _light_cons(world: World, uid: int, cons_id: int) -> None:
    """``activeTalentCons``"""
    world.database.update(CONS_TABLE, {"cons_stat": OK_ACTIVE}, [("uid", "=", uid), ("cons_id", "=", cons_id)])


def _tray_statuses(world: World, uid: int) -> dict[int, int]:
    """``getcurAllAstStatus``: each talent chart by its first star's status."""
    stars = world.table("ASTROLABE_STARS")
    return {int(stars[i]["trayId"]): s for i, s in cons_status(world, uid, _first_stars(world)).items()}


def _after_level_up(world: World, uid: int, cons_id: int) -> dict[str, Any]:
    """``getAstConsStatusByLevulUp``: the charts and the stars that depend on what was levelled."""
    firsts = _first_stars(world)
    if cons_id > 0:
        depend = world.table("ASTROLABE_DEPEND").get(cons_id) or {}
        talents = [int(i) for i in depend.values() if int(i) > 0]
    else:
        talents = [int(i) for i, kind in world.table("ASTROLABE_DEPEND_MAIN").items()
                   if int(kind) == CONS_TYPE_TALENT and int(i) > 0]
    status = cons_status(world, uid, talents + [i for i in firsts if i not in talents])
    stars = world.table("ASTROLABE_STARS")
    return {"activeTray": {int(stars[i]["trayId"]): s for i, s in status.items() if i in firsts},
            "activeStart": {i: s for i, s in status.items() if i in talents}}


def _level_up_cost(world: World, cons_id: int, stones: int, level: int, master_level: int) -> int | None:
    """``checkLevelUpCondition``: the stones the level costs, or None if not affordable / too low a level."""
    star = _star(world, cons_id)
    exp_id = int(star["astExpId"])
    need = 0
    if exp_id > 0:
        if int(star["isMain"]) > 0:
            level = 1
        steps = world.table("ASTROLABE_EXP")[exp_id]
        if level <= len(steps):
            for exp, need_level in steps[level].items():
                need += int(exp)
                if stones - need < 0 or master_level < int(need_level):
                    return None
    return need


# -- stones ----------------------------------------------------------------------------------------------------------
def stones(world: World, uid: int, now: int | None = None) -> dict[str, int]:
    """``updateStoneCountInfo``: the stone row, with the day's belly / VIP buys added (saved up to 5)."""
    now = int(time.time()) if now is None else now
    conf = world.table("ASTROLABE_STONE")
    belly_daily = int(conf["dailyBelly"])
    vip = int(user.get_fields(world, uid, ["vip"])["vip"])
    vip_daily = int(dict(conf["vip"]).get(vip - 1, 0))
    db = world.database
    row = db.select_one(STONE_TABLE, ["stone_num", "belly_count", "vip_count", "belly_time", "vip_time"],
                        [("uid", "=", uid)])
    if row is None:
        info = {"stone_num": 0, "belly_count": belly_daily, "vip_count": vip_daily, "belly_time": now, "vip_time": 0}
        db.insert(STONE_TABLE, {"uid": uid, **info})
        return info
    info = {k: int(v) for k, v in row.items()}
    changes: dict[str, int] = {}
    for count, stamp, daily in (("belly_count", "belly_time", belly_daily), ("vip_count", "vip_time", vip_daily)):
        if info[stamp] > 0 and not is_same_day(info[stamp], now=now):
            new = min(info[count] + daily * days_between(info[stamp], now=now), MAX_SAVED_BUYS)
            if new != info[count]:
                changes.update({count: new, stamp: now})
        if info[stamp] == 0:
            changes[stamp] = now
    if changes:
        db.update(STONE_TABLE, changes, [("uid", "=", uid)])
        info.update(changes)
    return info


def _set_stones(world: World, uid: int, values: dict[str, int]) -> None:
    world.database.update(STONE_TABLE, values, [("uid", "=", uid)])


def add_stone(world: World, uid: int, num: int) -> None:
    """``Astrolabe::addStone``"""
    if not num:
        return
    _set_stones(world, uid, {"stone_num": max(stones(world, uid)["stone_num"] + int(num), 0)})


def _can_get_exp(row: dict[str, Any]) -> int:
    exp_time = int(row["exp_time"])
    return int(exp_time == 0 or not is_same_day(exp_time))


# -- calls -----------------------------------------------------------------------------------------------------------
@rpc("astrolabe.askInitInfo")
def ask_init_info(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    result: dict[str, Any] = {}
    main = _main(world, uid)
    if main is None:  # initAstInfo
        _insert_ast(world, uid, MAIN_ID, TYPE_MAIN, NOT_ACTIVE)
        main = {"ast_lev": 0, "exp_time": 0, "all_levlup_exp": 0}
    trays = _tray_statuses(world, uid)
    # checkIsUpdateTalentAstTable: a row for every talent chart
    have = {int(r["ast_id"]) for r in world.database.select(AST_TABLE, ["ast_id"], [
        ("uid", "=", uid), ("ast_type", "=", TYPE_TALENT)])}
    for ast_id in world.table("ASTROLABE_TRAYDOWNER"):
        if int(ast_id) not in have:
            _insert_ast(world, uid, int(ast_id), TYPE_TALENT, trays.get(int(ast_id), NOT_ACTIVE))
    result["basic_ast_lev"] = int(main["ast_lev"])
    result["ast_status"] = trays
    worn = _worn(world, uid)
    result["skill_stat"] = worn["skill_stat"]
    result["talent_ast_id"] = worn["ast_id"]
    ids = _tray(world, worn["ast_id"]) if worn["ast_id"] in world.table("ASTROLABE_TRAYDOWNER") else []
    result["cons_status"] = cons_status(world, uid, ids)
    result["cons_lev"] = cons_levels(world, uid, ids)
    stone = stones(world, uid)
    result.update(stone_num=stone["stone_num"], belly_count=stone["belly_count"], vip_count=stone["vip_count"])
    result["can_get_exp"] = _can_get_exp(main)
    return result


@rpc("astrolabe.askLevelUpMain")
def ask_level_up_main(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    main = _main(world, uid)
    if main is None:
        raise RpcError("fake", "the star chart was never opened")
    stone = stones(world, uid)["stone_num"]
    level = int(main["ast_lev"])
    stage, index = math.ceil((level + 1) / MAIN_STAGE), level % MAIN_STAGE
    trays = world.table("ASTROLABE_TRAYMAIN")
    if stage not in trays or index not in trays[stage] or not int(trays[stage][index]):
        return {}
    cons_id = int(trays[stage][index])
    level += 1
    need = _level_up_cost(world, cons_id, stone, level, user.master_level(world, uid))
    if need is None:
        return {}
    left = max(stone - need, 0)
    _set_stones(world, uid, {"stone_num": left})
    world.database.update(AST_TABLE, {"ast_lev": level, "all_levlup_exp": int(main["all_levlup_exp"]) + need},
                          [("uid", "=", uid), ("ast_type", "=", TYPE_MAIN)])
    result: dict[str, Any] = {"stone_num": left, "basic_ast_lev": level, **_after_level_up(world, uid, 0),
                              "can_get_exp": _can_get_exp(main)}
    task.notify_operate(world, uid, OPERATE_AST_LEVELUP)
    return result


@rpc("astrolabe.askLevelUpCons")
def ask_level_up_cons(session: Session, cons_id: Any) -> dict[str, Any]:
    world, uid, cons_id = session.world, _uid(session), int(cons_id)
    star = _star(world, cons_id)
    if int(star["isMain"]):
        return {}
    status = cons_status(world, uid, [cons_id])[cons_id]
    if status == CAN_ACTIVE:
        _light_cons(world, uid, cons_id)
        status = OK_ACTIVE
    if status != OK_ACTIVE:
        return {}
    level = cons_levels(world, uid, [cons_id])[cons_id]
    if level >= int(star["astLevelLimit"]):
        return {}
    stone = stones(world, uid)["stone_num"]
    level += 1
    need = _level_up_cost(world, cons_id, stone, level, user.master_level(world, uid))
    if need is None:
        return {}
    spent = int(_cons_rows(world, uid, [cons_id])[cons_id]["all_levlup_exp"])
    left = max(stone - need, 0)
    _set_stones(world, uid, {"stone_num": left})
    world.database.update(CONS_TABLE, {"cons_lev": level, "all_levlup_exp": spent + need},
                          [("uid", "=", uid), ("cons_id", "=", cons_id)])
    result: dict[str, Any] = {"stone_num": left, "newLevel": level, **_after_level_up(world, uid, cons_id)}
    # checkSkillStatusByLevulUp: a chart's skill lights at a star's level ("star|level")
    skills: dict[int, int] = {}
    for ast_id, gift in world.table("ASTROLABE_STARGIFT").items():
        parts = str(gift["norattneed"]).split("|")
        need_id = int(parts[0] or 0)
        need_level = int(parts[1] or 0) if len(parts) > 1 else 0
        if need_id == cons_id and level >= need_level:
            _set_talent(world, uid, int(ast_id), {"skill_stat": SKILL_OK_ACTIVE})
            skills[int(ast_id)] = SKILL_OK_ACTIVE
    result["skill_stat"] = skills
    return result


@rpc("astrolabe.askSwitchTalentAst")
def ask_switch_talent_ast(session: Session, ast_id: Any) -> dict[str, Any]:
    """Open a talent chart's page; lighting it the first time costs its first star's items."""
    world, uid, ast_id = session.world, _uid(session), int(ast_id)
    talent = _talent(world, uid, ast_id)
    status = talent["ast_stat"]
    ids = _tray(world, ast_id)
    if status == CAN_ACTIVE:
        _set_talent(world, uid, ast_id, {"ast_stat": OK_ACTIVE, "ast_lev": 1})
    statuses = cons_status(world, uid, ids)
    levels = cons_levels(world, uid, ids)
    bag_info: Any = []
    first = ids[0]
    if statuses[first] >= CAN_ACTIVE and status <= CAN_ACTIVE:
        costs = {int(t): int(n) for t, n in _star(world, first)["costitems"].items() if int(t) > 0 and int(n) > 0}
        the_bag = bag.Bag(world, uid)
        if costs:
            if not the_bag.delete_many_by_template(costs):
                raise RpcError("fake", "missing the items to light the chart")
            bag_info = the_bag.update()
        _set_talent(world, uid, ast_id, {"ast_stat": OK_ACTIVE, "ast_lev": 1})
    if statuses[first] == CAN_ACTIVE:
        _light_cons(world, uid, first)
        statuses[first] = OK_ACTIVE
    return {"cons_status": statuses, "cons_lev": levels, "skill_stat": talent["skill_stat"], "baginfo": bag_info}


@rpc("astrolabe.askEquipTalentAst")
def ask_equip_talent_ast(session: Session, ast_id: Any) -> dict[str, Any]:
    world, uid, ast_id = session.world, _uid(session), int(ast_id)
    talent = _talent(world, uid, ast_id)
    if talent["ast_stat"] != OK_ACTIVE:
        return {}
    current = _worn(world, uid)["ast_id"]
    if current == ast_id:
        return {}
    if current > 0:
        _set_talent(world, uid, current, {"ast_stat": OK_ACTIVE, "ast_lev": 1})
    _set_talent(world, uid, ast_id, {"ast_stat": EQUIPPED, "ast_lev": 1})
    return {"talent_ast_id": ast_id, "skill_stat": talent["skill_stat"]}


@rpc("astrolabe.askUnEquipTalentAst")
def ask_unequip_talent_ast(session: Session, ast_id: Any) -> None:
    world, uid, ast_id = session.world, _uid(session), int(ast_id)
    if _talent(world, uid, ast_id)["ast_stat"] == EQUIPPED:
        _set_talent(world, uid, ast_id, {"ast_stat": OK_ACTIVE, "ast_lev": 1})


@rpc("astrolabe.askBuyStone")
def ask_buy_stone(session: Session, kind: Any) -> dict[str, int] | None:
    world, uid, kind = session.world, _uid(session), int(kind)
    conf = world.table("ASTROLABE_STONE")
    info = stones(world, uid)
    now = int(time.time())
    if kind == BUY_BELLY:
        cost = int(conf["bellyCost"])
        if info["belly_count"] <= 0 or not user.add_resource(world, uid, "belly_num", -cost):
            return None
        info["stone_num"] += int(conf["bellyStone"])
        info["belly_count"] -= 1
        _set_stones(world, uid, {"stone_num": info["stone_num"], "belly_count": info["belly_count"],
                                 "belly_time": now})
    elif kind in _GOLD_BUYS:
        cost_key, stone_key = _GOLD_BUYS[kind]
        if not user.add_resource(world, uid, "gold_num", -int(conf[cost_key])):
            return None
        info["stone_num"] += int(conf[stone_key])
        _set_stones(world, uid, {"stone_num": info["stone_num"]})
    elif kind == BUY_VIP:
        if info["vip_count"] <= 0:
            return None
        info["stone_num"] += int(conf["goldStone"])
        info["vip_count"] -= 1
        _set_stones(world, uid, {"stone_num": info["stone_num"], "vip_count": info["vip_count"], "vip_time": now})
    else:
        return None
    return {"stone_num": info["stone_num"], "belly_count": info["belly_count"], "vip_count": info["vip_count"]}


def daily_exp(main_level: int) -> int:
    """``askObtainTodayExp``'s experience by the main chart's level."""
    if main_level >= 200:
        return 253200 + (main_level - 200) * 80
    value = (1228000 * math.log(200 + main_level) - 2990 * (200 + main_level) + 604140 - 1228000 * math.log(201)) / 10
    return max(int(value) * 10, 0)


@rpc("astrolabe.askObtainTodayExp")
def ask_obtain_today_exp(session: Session) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    main = _main(world, uid)
    if main is None or not _can_get_exp(main):
        return {}
    exp = daily_exp(int(main["ast_lev"]))
    world.database.update(AST_TABLE, {"exp_time": int(time.time())}, [
        ("uid", "=", uid), ("ast_type", "=", TYPE_MAIN), ("ast_id", "=", MAIN_ID)])
    master = hero.master_row(world, uid)
    hero.add_exp(world, master, exp, int(master["level"]))
    active.add_times(world, uid, active.ASTRO_EXP)
    from . import festival

    festival.add_ex_point(world, uid, festival.EX_ASTRO)
    master = hero.master_row(world, uid)
    return {"curuserlevel": int(master["level"]), "add_exp": exp, "cur_exp": int(master["exp"])}


@rpc("astrolabe.resetTalentAst")
def reset_talent_ast(session: Session, ast_id: Any, cost_id: Any) -> dict[str, Any]:
    """Unlearn a talent chart's stars for the stones spent on them (an item, gold, or free by ``cost_id``)."""
    assert session.uid is not None
    world, uid, ast_id, cost_id = session.world, session.uid, int(ast_id), int(cost_id)
    if ast_id not in world.table("ASTROLABE_TRAYDOWNER") or cost_id not in (1, 2, 3):
        return {}
    cost = world.table("ASTROLABE_STONE").get(f"reset_cost{cost_id}")
    if not cost:
        return {}
    gold = int(cost["gold"])
    if gold > 0 and gold > int(user.get_fields(world, uid, ["gold_num"])["gold_num"]):
        return {}
    ids = _tray(world, ast_id)
    lit = {i: r for i, r in _cons_rows(world, uid, ids).items() if int(r["cons_stat"]) > 0}
    spent = sum(int(r["all_levlup_exp"]) for r in lit.values())
    if spent == 0 or sum(int(r["cons_lev"]) for r in lit.values()) == 0:
        return {}
    item_id, item_num = int(cost["item"]), int(cost["itemnum"])
    the_bag = bag.Bag(world, uid)
    bag_info: Any = []
    if item_id > 0 and item_num > 0:
        if not the_bag.delete_by_template(item_id, item_num):
            return {}
        bag_info = the_bag.update()
    if gold > 0:
        user.add_resource(world, uid, "gold_num", -gold)
    for cons_id, row in lit.items():
        status = int(row["cons_stat"]) if cons_id == ids[0] else NOT_ACTIVE
        world.database.update(CONS_TABLE, {"cons_lev": 0, "cons_stat": status, "all_levlup_exp": 0},
                              [("uid", "=", uid), ("cons_id", "=", cons_id)])
    total = max(stones(world, uid)["stone_num"] + spent, 0)
    _set_stones(world, uid, {"stone_num": total})
    return {"addstone": spent, "curstone": total, "baginfo": bag_info, "consstatus": cons_status(world, uid, ids)}
