"""The account-wide stat bonuses a hero fights with, read from each feature's stored state.

The features themselves (star charts, research, pets, titles...) are separate modules; these are only the getters
``OtherHeroObj`` calls, ported from them. Keys: ``astrolabe_*`` give CREATURES columns; ``science``, ``pet``,
``formation`` and ``title`` give ``MapSciHero`` attribute ids; ``goodwill`` gives ``GoodwillAttr`` ids.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

from ..world import World
from .creature import formation_attribute, num

#: ``SwitchDef``
SWITCH_FORMATION, SWITCH_RESEARCH, SWITCH_PET, SWITCH_ASTROLABE = 4, 12, 16, 40
#: ``AstrolabeDef``
AST_TYPE_MAIN, AST_TYPE_TALENT, AST_STATUS_EQUIPPED, AST_MAIN_STAGE = 0, 1, 3, 10
#: ``PetDef``: final hp, physical/kill/magic attack, physical/kill/magic defence (``MapSciHero`` ids).
PET_HP, ATK_PHY, ATK_SPE, ATK_MGC, DEF_PHY, DEF_SPE, DEF_MGC = 46, 47, 48, 49, 50, 51, 52
#: ``DataDef::DELETED``
DELETED = 0

Attrs = dict[int, float]


def _add(into: Attrs, key: int, value: float) -> None:
    into[key] = into.get(key, 0.0) + value


def _switch(world: World, uid: int, switch_id: int) -> bool:
    from ..modules import switch

    return switch.is_open(world, uid, switch_id)


def _int_map(value: Any) -> dict[int, Any]:
    if isinstance(value, Mapping):
        return {int(k): v for k, v in value.items()}
    if isinstance(value, list):
        return dict(enumerate(value))
    return {}


def _star_attrs(star: Mapping[str, Any], level: int, into: Attrs) -> None:
    """``astAttr1..5`` of one star, times ``level``."""
    for i in range(1, 6):
        attr, value = int(num(star.get(f"astAttr{i}", 0))), num(star.get(f"astAttr{i}Value", 0))
        if attr > 0:
            into.setdefault(attr, 0.0)
            if value > 0:
                into[attr] += level * value


def astrolabe_main(world: World, uid: int) -> Attrs:
    """``Astrolabe::getCurMainAstAttr``: every star of the main chart up to its level."""
    if not _switch(world, uid, SWITCH_ASTROLABE):
        return {}
    row = world.database.select_one("t_astrolabe_info", ["ast_lev"],
                                    [("uid", "=", uid), ("ast_type", "=", AST_TYPE_MAIN)])
    if row is None or int(row["ast_lev"]) < 1:
        return {}
    level = int(row["ast_lev"])
    tray = world.table("ASTROLABE_TRAYMAIN")
    stage, rest = divmod(level, AST_MAIN_STAGE)
    stars = [int(num(s)) for i in range(1, stage + 1) for s in _int_map(tray[i]).values()]
    if rest:
        following = _int_map(tray[stage + 1])
        stars += [int(num(following[i])) for i in range(rest)]
    result: Attrs = {}
    for star in stars:
        _star_attrs(world.table("ASTROLABE_STARS")[star], 1, result)
    return result


def astrolabe_talent(world: World, uid: int) -> Attrs:
    """``Astrolabe::getCurTalentAstAttr``: the equipped talent chart's gift ratios and its stars by level."""
    if not _switch(world, uid, SWITCH_ASTROLABE):
        return {}
    row = world.database.select_one("t_astrolabe_info", ["ast_id"], [
        ("uid", "=", uid), ("ast_type", "=", AST_TYPE_TALENT), ("ast_stat", "=", AST_STATUS_EQUIPPED)])
    talent = int(row["ast_id"]) if row is not None else 0
    trays = world.table("ASTROLABE_TRAYDOWNER")
    if talent < 1 or talent not in trays:
        return {}
    result: Attrs = {}
    gift = world.table("ASTROLABE_STARGIFT").get(talent)
    if gift is not None:
        for column, key in ((45, "phyFDmgRatio"), (48, "phyFEptRatio"), (46, "killFDmgRatio"),
                            (49, "killFEptRatio"), (47, "mgcFDmgRatio"), (50, "mgcFEptRatio")):
            result[column] = num(gift[key])
    stars = [int(num(s)) for s in _int_map(trays[talent]).values()]
    if not stars:
        return result
    levels = {s: 0 for s in stars}
    for cons in world.database.select("t_constellation_info", ["cons_id", "cons_lev"],
                                      [("uid", "=", uid), ("cons_id", "IN", stars)]):
        levels[int(cons["cons_id"])] = int(cons["cons_lev"])
    for star, level in levels.items():
        if level >= 1:
            _star_attrs(world.table("ASTROLABE_STARS")[star], level, result)
    return result


def goodwill(world: World, hero_row: Mapping[str, Any]) -> Attrs:
    """``OtherHeroObj::getGoodwillAttr``: the GOODWILL row of the hero's goodwill level."""
    level = int(num((hero_row["va_hero"].get("goodwill") or {}).get("level", 0)))
    row = world.table("GOODWILL").get(level)
    return {} if row is None else {int(k): num(v) for k, v in _int_map(row["info"]).items()}


def science(world: World, uid: int) -> Attrs:
    """``SciTechLogic::getAllSciTechAttrByUid``: ``level × attrLv`` per researched technology."""
    row = world.database.select_one("t_sci_tech", ["va_st_info"], [("uid", "=", uid), ("status", "!=", DELETED)])
    if row is None:
        return {}
    techs = world.table("TECH")
    result: Attrs = {}
    for st in _int_map((row["va_st_info"] or {}).get("st_id_lv")).values():
        tech = techs[int(num(st["id"]))]
        attr = int(num(tech["attrID"]))
        if attr in result:
            result[attr] += int(num(st["lv"])) * num(tech["attrLv"])
        elif attr:
            result[attr] = int(num(st["lv"])) * num(tech["attrLv"])
    return result


def pet(world: World, uid: int, table: str) -> Attrs | None:
    """``EnPet::getUserCurPetAllAttr`` (``t_pet``) / ``EnCoPet`` (``t_copet``): the current pet's innate and
    learned skills, plus its aptitudes (``qualifications``) times the pet's coefficients."""
    row = world.database.select_one(table, ["cur_pet", "va_pet_info"], [("uid", "=", uid), ("status", "!=", DELETED)])
    if row is None or not row["cur_pet"]:
        return None
    info = _int_map(row["va_pet_info"]).get(int(row["cur_pet"]))
    if info is None:
        return None
    tid = int(num(info["tid"]))
    template = world.table("PET")[tid]
    skills = world.table("PET_SKILL")
    result: Attrs = {}
    innate, innate_level = int(num(template.get("innate_skill_id"))), int(num(template.get("innate_skill_lv")))
    if innate:
        growth = _int_map(skills[innate]["attrLv"])
        for index, attr in _int_map(skills[innate]["attrID"]).items():
            result[int(num(attr))] = innate_level * num(growth[index])
    for skill in _int_map(info.get("skill_info")).values():
        data = skills.get(int(num(skill["id"])))
        if not data:
            continue
        growth = _int_map(data["attrLv"])
        for index, attr in _int_map(data["attrID"]).items():
            _add(result, int(num(attr)), int(num(skill["lv"])) * num(growth[index]))
    for key in range(PET_HP, DEF_MGC + 1):
        result.setdefault(key, 0.0)
    apt = info.get("qualifications") or {}

    def aptitude(name: str) -> float:
        return num((apt.get(name) or {}).get("cur", 0))

    atk, dfn, hp = int(num(template["atk"])), int(num(template["def"])), int(num(template["hp"]))
    result[ATK_PHY] += aptitude("pow") * atk / 10000
    result[DEF_PHY] += aptitude("pow") * dfn / 10000
    result[ATK_SPE] += aptitude("sen") * atk / 10000
    result[DEF_SPE] += aptitude("sen") * dfn / 10000
    result[ATK_MGC] += aptitude("int") * atk / 10000
    result[DEF_MGC] += aptitude("int") * dfn / 10000
    result[PET_HP] += aptitude("phy") * hp / 10000
    return result


def formation(world: World, uid: int) -> Attrs:
    """``EnFormation::getUserCurFormationAttr``."""
    from ..modules import user

    fid = int(user.get_fields(world, uid, ["cur_formation"])["cur_formation"])
    row = world.database.select_one("t_hero_formation", ["level"], [("uid", "=", uid), ("fid", "=", fid)])
    if row is None:
        return {}
    return dict(formation_attribute(world.store, fid, int(row["level"])) or {})


def sci_and_pet(world: World, uid: int) -> Attrs:
    """``OtherHeroObj::getSciAndPet``: research, pet, second pet and formation, each when its switch is open."""
    result: Attrs = {}
    parts: list[Attrs | None] = []
    if _switch(world, uid, SWITCH_RESEARCH):
        result = science(world, uid)
    if _switch(world, uid, SWITCH_FORMATION):
        parts.append(formation(world, uid))
    if _switch(world, uid, SWITCH_PET):
        parts[:0] = [pet(world, uid, "t_pet"), pet(world, uid, "t_copet")]
    for part in parts:
        for key, value in (part or {}).items():
            _add(result, key, value)
    return result


def title(world: World, uid: int) -> Attrs:
    """``EnAchievements::getCurrentTitleAttr``: the shown title's attributes, unless it has expired."""
    now = int(time.time())
    titles = world.table("TITLE")
    for row in world.database.select("t_user_title", ["title_id", "is_show", "get_time"],
                                     [("uid", "=", uid), ("is_show", "=", 1), ("status", "=", 1)]):
        data = titles.get(int(row["title_id"]))
        if data is None:
            continue
        last = int(num(data["last_time"]))
        if last != 0 and int(row["get_time"]) + last < now:
            continue  # expired
        ids, attrs = _int_map(data["ids"]), _int_map(data["attrs"])
        if not ids or not attrs:
            return {}
        return {int(num(attr)): num(attrs[i]) for i, attr in ids.items()}
    return {}
