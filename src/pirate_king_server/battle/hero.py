"""Player heroes as fighters: ``OtherHeroObj`` (``rpcfw/module/hero``), which extends ``Creature``.

``getInfo_`` builds the hero's stat row in this order: the template (master heroes: transfer stats, talent gifts),
star charts, goodwill, worn items (arms, devil fruits, fashion, jewelry, elements), then research + pets +
formation, then the shown title. ``max_hp`` is ``OtherHeroObj::getMaxHp``.
"""

from __future__ import annotations

from typing import Any

from ..world import World
from . import bonuses
from .creature import AGILE, HP, INTELLIGENCE, MAP_SCI_HERO, STRENGTH, Creature, num

#: ``MapItemHeroDef::$ItemHero``: item attribute name -> CREATURES column.
MAP_ITEM_HERO = {
    "physical_attack": 29, "kill_attack": 30, "magic_attack": 31, "physical_defence": 32, "kill_defence": 33,
    "magic_defence": 34, "hp": HP, "physical_attack_percent": 39, "kill_attack_percent": 40,
    "magic_attack_percent": 41, "physical_defence_percent": 42, "kill_defence_percent": 43,
    "magic_defence_percent": 44, "hp_percent": 204, "strength": STRENGTH, "strength_percent": 205,
    "agility": AGILE, "agility_percent": 206, "intelligence": INTELLIGENCE, "intelligence_percent": 207,
    "hit_rating": 36, "fatal": 35, "parry": 38, "dodge": 37, "wind_attack": 51, "thunder_attack": 52,
    "water_attack": 53, "fire_attack": 54, "wind_resistance": 59, "thunder_resistance": 60, "water_resistance": 61,
    "fire_resistance": 62, "damage": 63, "avoid_damage": 64, "rage": 25, "phyAttgift": 45, "phyDefgift": 48,
    "kilAttgift": 46, "kilDefgift": 49, "magAttgift": 47, "magDefgift": 50, "normalAttRatio": 215,
    "normalDefRatio": 216, "ragerAttRatio": 217, "ragerDefRatio": 218, "treatRatio": 219, "treatedRatio": 220,
}
#: ``GoodwillAttr::$arrAttrGwMap``: goodwill attribute -> CREATURES column (10 is magic defence and 11 kill
#: defence here, the other way round from ``MapSciHero``: as in the original).
GOODWILL_MAP = {1: HP, 6: 29, 7: 30, 8: 31, 9: 32, 10: 34, 11: 33}
GOODWILL_HP_FINAL = 46
#: ``HeroDef::$AST_EXPT``: star-chart columns ``getInfo_`` does not add (the damage ratios, final hp, hp %).
AST_EXCEPT = frozenset({45, 48, 46, 49, 47, 50, 208, 204})
#: CREATURES columns of hp, final hp and hp % (``getMaxHp``).
HP_FINAL, HP_RATIO = 208, 204
#: The transfer columns of a master hero (``getStrengthBase``... ``getMgcFEptRatio``).
_TRANSFER_SANWEI = {STRENGTH: "transfer_baseStr", AGILE: "transfer_baseAgi", INTELLIGENCE: "transfer_baseInt"}
_TRANSFER_RATIOS = {45: "transfer_phyAtt", 48: "transfer_phyDef", 46: "transfer_kilAtt", 49: "transfer_kilDef",
                    47: "transfer_magAtt", 50: "transfer_magDef"}
EQUIP_KINDS = ("arming", "dress", "daimonApple", "jewelry", "element")


def _is_master(htid: int) -> bool:
    from ..modules import hero

    return hero.is_master_hero(htid)


def _worn_items(world: World, row: dict[str, Any], kinds: tuple[str, ...] = EQUIP_KINDS) -> list[dict[str, Any]]:
    from ..modules import hero, item

    found: list[dict[str, Any]] = []
    for kind in kinds:
        slots = hero._int_keys(row["va_hero"].get(kind, {}))
        rows = item.get_many(world, slots.values())
        found += [rows[i] for i in slots.values() if i in rows]
    return found


def worn_stats(world: World, row: dict[str, Any]) -> dict[str, float]:
    """``getArmingAndDmApple``: the summed ``info()`` of every worn item."""
    from ..modules import item

    total: dict[str, float] = {}
    for it in _worn_items(world, row):
        for name, value in item.item_stats(world, it).items():
            total[name] = total.get(name, 0.0) + value
    return total


def max_hp(world: World, row: dict[str, Any]) -> int:
    """``OtherHeroObj::getMaxHp``."""
    creature = world.table("CREATURES")[int(row["htid"])]
    uid = int(row["uid"])
    hp_base = num(creature[HP])
    hp_percent = 0.0
    hp = 0
    asts = [bonuses.astrolabe_main(world, uid)]
    if _is_master(int(row["htid"])):
        asts.insert(0, bonuses.astrolabe_talent(world, uid))
    for ast in asts:
        hp_base += ast.get(HP, 0.0)
        hp += int(ast.get(HP_FINAL, 0.0))
        hp_percent += ast.get(HP_RATIO, 0.0)
    worn = worn_stats(world, row)
    hp_base += worn.get("hp", 0.0)
    hp_percent += worn.get("hp_percent", 0.0)
    sci = bonuses.sci_and_pet(world, uid)
    hp_base += sci.get(1, 0.0)
    hp_percent += sci.get(2, 0.0)
    gw = bonuses.goodwill(world, row)
    hp_base += gw.get(1, 0.0)
    title = bonuses.title(world, uid)
    hp_base += title.get(1, 0.0)
    hp_percent += title.get(2, 0.0)
    hp_base += int(row["level"]) * num(creature[82])
    hp += int(hp_base * (1 + hp_percent / 10000))
    hp += int(gw.get(GOODWILL_HP_FINAL, 0.0))
    hp += int(sci.get(GOODWILL_HP_FINAL, 0.0))
    # A title's final hp went into the percentage after it was used (original bug): no effect.
    return int(hp)


class HeroCreature(Creature):
    """``OtherHeroObj``: a hero row of ``t_hero``."""

    def __init__(self, world: World, row: dict[str, Any]) -> None:
        super().__init__(world.store, int(row["htid"]))
        self.world = world
        self.hero = row
        self.va: dict[str, Any] = row["va_hero"]
        self.uid = int(row["uid"])
        self._talent: dict[int, float] | None = None

    def is_master(self) -> bool:
        return _is_master(self.id)

    def talent(self) -> dict[int, float]:
        if self._talent is None:
            self._talent = bonuses.astrolabe_talent(self.world, self.uid)
        return self._talent

    def hid(self) -> int:
        return int(self.hero["hid"])

    def get_level(self) -> int:
        return int(self.hero["level"])

    def max_hp(self) -> float:
        return float(max_hp(self.world, self.hero))

    def _transfer(self) -> Any:
        transfer_num = int(self.va.get("master", {}).get("transfer_num", 0))
        return self.world.table("MASTER_HEROES_TRANSFER")[self.id][transfer_num]

    def normal_skills(self) -> list[int]:
        if self.is_master():
            master = self.va.get("master", {})
            using = int(master.get("using_normal_skill", 0))
            if using in [int(s) for s in master.get("learned_normal_skills", [])]:
                return [using]
        return super().normal_skills()

    def _rage_skill(self) -> int:
        if self.is_master():
            master = self.va.get("master", {})
            using = int(master.get("using_skill", 0))
            if using in [int(s) for s in master.get("learned_rage_skills", [])]:
                return using
        return super()._rage_skill()

    def extra_skills(self) -> list[int]:
        """``getDaSkills`` + ``getElementSkills``."""
        from ..modules import item

        skills: list[int] = []
        for kind in ("daimonApple", "element"):
            for it in _worn_items(self.world, self.hero, (kind,)):
                skills += item.item_skills(self.world, it)
        return skills

    def base_overrides(self) -> dict[int, float]:
        overrides = {200: num(self.hero.get("curHp")), 202: num(self.hero.get("rebirthNum"))}
        if self.is_master():
            transfer = self._transfer()
            overrides.update({column: num(transfer[key]) for column, key in _TRANSFER_SANWEI.items()})
            talent = self.talent()
            for column, key in _TRANSFER_RATIOS.items():
                overrides[column] = talent[column] if column in talent else num(transfer[key])
        return overrides

    def add_bonuses(self, row: dict[int, float]) -> None:
        asts = [bonuses.astrolabe_main(self.world, self.uid)]
        if self.is_master():
            asts.insert(0, self.talent())
        for ast in asts:
            for column, value in ast.items():
                if column not in AST_EXCEPT:
                    row[column] = row.get(column, 0.0) + value
        for attr, value in bonuses.goodwill(self.world, self.hero).items():
            if attr in GOODWILL_MAP:
                row[GOODWILL_MAP[attr]] = row.get(GOODWILL_MAP[attr], 0.0) + value
        for name, stat in worn_stats(self.world, self.hero).items():
            column = MAP_ITEM_HERO[name]
            row[column] = row.get(column, 0.0) + stat
        for part in (bonuses.sci_and_pet(self.world, self.uid), bonuses.title(self.world, self.uid)):
            for attr, value in part.items():
                column = MAP_SCI_HERO[attr]
                row[column] = row.get(column, 0.0) + value

    def display(self) -> dict[str, Any]:
        from ..modules import dress, hero, user

        return {
            "equipInfo": hero._item_infos(self.world, hero._int_keys(self.va.get("arming", {}))),
            "daimonApple": hero._item_infos(self.world, hero._int_keys(self.va.get("daimonApple", {}))),
            "dress": hero._item_infos(self.world, hero._int_keys(self.va.get("dress", {}))),
            "imageDress": [{"template_id": dress.get_room_info(self.world, self.uid)["cur_dress"]}],
            "show_dress": user.get_fields(self.world, self.uid, ["show_dress"])["show_dress"],
        }


def fight_force(world: World, uid: int) -> int:
    """``OtherUserObj::getFightForce``: the current formation's heroes' fight force, added up."""
    return sum(f.fight_force() for f in user_formation(world, uid) if f is not None)


def user_formation(world: World, uid: int) -> list[HeroCreature | None]:
    """``EnFormation::getFormationInfo``: the character's current formation, slot by slot."""
    from ..modules import hero, user

    fid = int(user.get_fields(world, uid, ["cur_formation"])["cur_formation"])
    row = world.database.select_one("t_hero_formation", None, [("uid", "=", uid), ("fid", "=", fid)])
    if row is None:
        raise ValueError(f"user {uid} has no formation {fid}")
    result: list[HeroCreature | None] = []
    for key in hero.FORMATION_KEYS:
        hid = int(row[key] or 0)
        hero_row = hero.get_row(world, hid) if hid else None
        result.append(HeroCreature(world, hero_row) if hero_row is not None else None)
    return result
