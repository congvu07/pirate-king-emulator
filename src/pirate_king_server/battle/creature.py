"""Monster fighters: ``rpcfw/module/creature/Creature.class.php`` and ``EnFormation::getBossFormationInfo``.

``creature_info`` builds what ``Creature::getInfo`` returns: the stats ``BattleUtil::prepareBattleFormation`` hands to
the battle server, plus the client's display keys. Numbers stay floats, as PHP computes them; ``prepare_formation``
applies the ``intval``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

#: ``CreatureInfoKey`` (``def/Creature.def.php``): the CREATURES columns used here.
HTID, LEVEL = 0, 3
RAGE_GET_BASE, RAGE_GET_AMEND, RAGE_GET_RATIO = 13, 14, 15
PARRY_ID, CHARM_ID, CHAOS_ID, IMMUNE_BUFFER_ID = 16, 17, 18, 19
NORMAL_ATK, RAGE_ATK_SKILL = 20, 21
HP, RAGE, STRENGTH, AGILE, INTELLIGENCE = 24, 25, 26, 27, 28
HP_ICS, STG_ICS, AGL_ICS, ITG_ICS = 82, 83, 84, 85
STG_REBIRTH, AGL_REBIRTH, ITG_REBIRTH = 77, 78, 79
HP_RATIO, STG_RATIO, AGL_RATIO, ITG_RATIO = 204, 205, 206, 207

#: ``MapSciHero::$mapSciHero``: attribute id (formation, science...) -> CREATURES column.
MAP_SCI_HERO = {
    1: 24, 2: 204, 3: 26, 4: 27, 5: 28, 6: 29, 7: 30, 8: 31, 9: 32, 10: 33, 11: 34, 12: 25, 13: 36, 14: 35, 15: 38,
    16: 37, 17: 51, 18: 52, 19: 53, 20: 54, 21: 59, 22: 60, 23: 61, 24: 62, 25: 39, 26: 42, 27: 40, 28: 43, 29: 41,
    30: 44, 31: 55, 32: 56, 33: 57, 34: 58, 35: 45, 36: 48, 37: 46, 38: 49, 39: 47, 40: 50, 41: 63, 42: 64, 43: 205,
    44: 206, 45: 207, 46: 208, 47: 209, 48: 210, 49: 211, 50: 212, 51: 213, 52: 214,
}

#: (key, sanwei index, sanwei conversion column, base column, per-level column), ``calculateFightForceAtkDefBase``.
_ATK_DEF_BASE = (
    ("physicalAttackBase", 0, 65, 29, 90), ("killAttackBase", 1, 67, 30, 91), ("magicAttackBase", 2, 69, 31, 92),
    ("physicalDefendBase", 0, 71, 32, 93), ("killDefendBase", 1, 73, 33, 94), ("magicDefendBase", 2, 75, 34, 95),
)
#: (key, base column, per-level column), ``calculateFightForceAtkDefRatio``.
_ATK_DEF_ADDITION = (
    ("physicalAttackAddition", 39, 96), ("killAttackAddition", 40, 97), ("magicAttackAddition", 41, 98),
    ("physicalDefendAddition", 42, 99), ("killDefendAddition", 43, 100), ("magicDefendAddition", 44, 101),
)
#: ``getFightForceAtkFinal``: key -> column (only present when a bonus set it).
_FINAL = {"absolutePhysicalAttack": 209, "absoluteKillAttack": 210, "absoluteMagicAttack": 211,
          "absolutePhysicalDefend": 212, "absoluteKillDefend": 213, "absoluteMagicDefend": 214}
#: (key, base column, per-level column): the plain "base + level * growth" stats.
_LEVELLED = (
    ("hit", 36, 87), ("fatal", 35, 86), ("parry", 38, 89), ("dodge", 37, 88),
    ("windAttackBase", 51, 108), ("thunderAttackBase", 52, 109), ("waterAttackBase", 53, 110),
    ("fireAttackBase", 54, 111), ("windDefendBase", 59, 116), ("thunderDefendBase", 60, 117),
    ("waterDefendBase", 61, 118), ("fireDefendBase", 62, 119), ("windAttackAddition", 55, 112),
    ("thunderAttackAddition", 56, 113), ("waterAttackAddition", 57, 114), ("fireAttackAddition", 58, 115),
)
#: (key, base column, per-level column, sanwei index, sanwei column). magicAttackRatio and magicDamageIgnoreRatio
#: read the same growth and sanwei columns (104, 76) as in the original.
_RATIOS = (
    ("physicalAttackRatio", 45, 102, 0, 66), ("killAttackRatio", 46, 103, 1, 68), ("magicAttackRatio", 47, 104, 2, 76),
    ("killDamageIgnoreRatio", 49, 106, 1, 74), ("magicDamageIgnoreRatio", 50, 104, 2, 76),
    ("physicalDamageIgnoreRatio", 48, 105, 0, 72),
)
#: ``getTalentFightForce``: phyFDmgRatio ... mgcFEptRatio; ``FightforceConf``
TALENT_COLUMNS, TALENT_FIX, SAN_WEI_FIX = range(45, 51), -37500, -15000
#: ``modify*`` keys -> columns (normalAttRatio ... treatedRatio).
_MODIFY = {"modifyPhysicalAttack": 215, "modifyPhysicalDefend": 216, "modifyRageAttack": 217,
           "modifyRageDefend": 218, "modifyCureRatio": 219, "modifyBeCuredRatio": 220}


def num(value: Any) -> float:
    """A btstore cell as PHP arithmetic reads it (numeric strings; anything else is 0)."""
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip() or 0)
        except ValueError:
            return 0.0
    return 0.0


def _ids(value: Any) -> list[int]:
    if isinstance(value, Mapping):
        return [int(num(v)) for _, v in sorted(value.items())]
    if isinstance(value, list):
        return [int(num(v)) for v in value]
    return []


class Creature:
    """``Creature``: a monster of the CREATURES table, optionally levelled and with extra attributes."""

    def __init__(self, store: Any, creature_id: int, level: int = 0, ext_attr: Mapping[int, float] | None = None,
                 rage_skill: int = 0) -> None:
        creatures = store["CREATURES"]
        if creature_id not in creatures:
            raise KeyError(f"fail to get creature {creature_id} from btstore")
        self.id = creature_id
        self.row: Mapping[int, Any] = creatures[creature_id]
        self.level = level
        self.ext_attr = dict(ext_attr or {})
        self.rage_skill = rage_skill
        #: 🧪 A multiplier on the maximum hp (1 in the original); campaign giants use it (``copy.GIANT_HP_SCALE``).
        self.hp_scale = 1.0

    def get_level(self) -> int:
        return self.level if self.level != 0 else int(num(self.row[LEVEL]))

    def hp_base(self) -> float:
        if 1 in self.ext_attr:
            return float(self.ext_attr[1])
        return num(self.row[HP])

    def max_hp(self) -> float:
        """``getMaxHp``: the hp bonus ratio is not applied (``* (1 + 0)`` in the original)."""
        return (self.hp_base() + self.get_level() * num(self.row[HP_ICS])) * self.hp_scale

    def hid(self) -> int:
        return self.id

    def normal_skills(self) -> list[int]:
        """``getNormalAtkSkills``"""
        return _ids(self.row[NORMAL_ATK])

    def extra_skills(self) -> list[int]:
        """The ``arrSkill`` of ``getNude``/``getInfo_`` (heroes: devil fruit and element skills)."""
        return []

    def base_overrides(self) -> dict[int, float]:
        """Columns ``getNude`` replaces (master heroes take strength... from their transfer)."""
        return {}

    def add_bonuses(self, row: dict[int, float]) -> None:
        """``OtherHeroObj::getInfo_`` adds equipment, formation... here."""

    def display(self) -> dict[str, Any]:
        """The client-only keys (equipment, fruit, dress)."""
        return {"equipInfo": {}, "daimonApple": {}}

    def _rage_skill(self) -> int:
        if self.rage_skill != 0:
            return self.rage_skill
        skills = _ids(self.row[RAGE_ATK_SKILL])
        return skills[0] if skills else 0

    def _nude(self) -> dict[int, float]:
        """``getInfo_``: the numeric columns, with the extra attributes added."""
        row: dict[int, float] = {k: num(v) for k, v in self.row.items() if not isinstance(v, (Mapping, list))}
        row[LEVEL] = float(self.get_level())
        row[202] = 0.0
        for ratio in (HP_RATIO, STG_RATIO, ITG_RATIO, AGL_RATIO):
            row[ratio] = 0.0
        row.update(self.base_overrides())
        for attr, value in self.ext_attr.items():
            column = MAP_SCI_HERO[attr]
            row[column] = row.get(column, 0.0) + float(value)
        self.add_bonuses(row)
        return row

    @staticmethod
    def sanwei(row: Mapping[int, float]) -> tuple[float, float, float]:
        """``calculateSanWeiBase``: strength, agility, intelligence (not divided by 100)."""
        level, rebirth = row[LEVEL], row.get(202, 0.0)
        result = []
        for base, rebirth_col, ics, ratio in ((STRENGTH, STG_REBIRTH, STG_ICS, STG_RATIO),
                                              (AGILE, AGL_REBIRTH, AGL_ICS, AGL_RATIO),
                                              (INTELLIGENCE, ITG_REBIRTH, ITG_ICS, ITG_RATIO)):
            value = row.get(base, 0.0) + rebirth * row.get(rebirth_col, 0.0) + level * row.get(ics, 0.0)
            value += value * (row.get(ratio, 0.0) / 10000)
            result.append(value)
        return result[0], result[1], result[2]

    def fight_force(self) -> int:
        """``Creature::getFightForce``: each attack / defence (with its ratio), a tenth of the health, the absolute
        stats, the talents (``TALENT_FIX``) and the three base stats (``SAN_WEI_FIX``)."""
        row = self._nude()
        level, sanwei = row[LEVEL], self.sanwei(row)
        force = 0.0
        pairs = zip(_ATK_DEF_BASE, _ATK_DEF_ADDITION, strict=True)
        for (_key, index, conv, base, ics), (_name, ratio_base, ratio_ics) in pairs:
            value = sanwei[index] / 100 * row.get(conv, 0.0) + row.get(base, 0.0) + level * row.get(ics, 0.0)
            ratio = row.get(ratio_base, 0.0) + level * row.get(ratio_ics, 0.0)
            force += int(value * (1 + ratio / 10000))
        force += int(self.max_hp() / 10)
        force += sum(int(row.get(column, 0.0)) for column in _FINAL.values())
        force += int((sum(row.get(column, 0.0) for column in TALENT_COLUMNS) + TALENT_FIX) / 4)
        force += sum(sanwei) + SAN_WEI_FIX
        return int(force)

    def info(self) -> dict[str, Any]:
        """``getInfo``."""
        row = self._nude()
        normal = self.normal_skills()
        if not normal:
            raise ValueError(f"creature {self.id} attack skill is empty")
        level = row[LEVEL]
        info: dict[str, Any] = self.display()
        info["rageSkill"] = self._rage_skill()
        info["attackSkill"] = normal[0]
        info["arrSkill"] = list(dict.fromkeys(normal[1:] + self.extra_skills()))
        info["maxHp"] = self.max_hp()
        sanwei = self.sanwei(row)
        info["strength"], info["agile"], info["intelligence"] = sanwei
        for key, index, conv, base, ics in _ATK_DEF_BASE:
            info[key] = sanwei[index] / 100 * row.get(conv, 0.0) + row.get(base, 0.0) + level * row.get(ics, 0.0)
        for key, base, ics in _ATK_DEF_ADDITION:
            info[key] = row.get(base, 0.0) + level * row.get(ics, 0.0)
        for key, column in _FINAL.items():
            info[key] = row.get(column, 0.0)
        info["currRage"] = row.get(RAGE, 0.0)
        for key, base, ics in _LEVELLED:
            info[key] = row.get(base, 0.0) + level * row.get(ics, 0.0)
        for key, base, ics, index, column in _RATIOS:
            info[key] = row.get(base, 0.0) + level * row.get(ics, 0.0) + sanwei[index] * row.get(column, 0.0)
        info["absoluteAttack"] = row.get(63, 0.0)
        info["absoluteDefend"] = row.get(64, 0.0)
        info["charmSkill"] = row.get(CHARM_ID, 0.0)
        info["parrySkill"] = row.get(PARRY_ID, 0.0)
        info["chaosSkill"] = row.get(CHAOS_ID, 0.0)
        info["arrImmunedEffect"] = _ids(self.row[IMMUNE_BUFFER_ID])
        info["rageBase"] = row.get(RAGE_GET_BASE, 0.0)
        info["rageRatio"] = row.get(RAGE_GET_RATIO, 0.0)
        info["rageAmend"] = row.get(RAGE_GET_AMEND, 0.0)
        info["level"] = int(level)
        for key, column in _MODIFY.items():
            info[key] = row.get(column, 0.0)
        info["absoluteAttackRatio"] = 0
        info["absoluteDefendRatio"] = 0
        info["baseHtid"] = self.id
        info["hid"] = self.hid()
        info["htid"] = self.id
        info["currHp"] = self.max_hp()
        return info


def formation_attribute(store: Any, fid: int, level: int) -> dict[int, float] | None:
    """``FormationLogic::getFormationAtterByLv``: the formation's bonus as ``{attribute id: value}``."""
    formation = store["FORMATION"].get(fid)
    if formation is None or formation.get("attrID") is None or formation.get("attrLv") is None:
        return None
    base = int(num(formation.get("base_val")))
    return {int(num(formation["attrID"])): float(base + int(num(formation["attrLv"])) * level)}


def boss_formation(store: Any, army_id: int, levels: list[int] | None = None) -> list[Creature | None]:
    """``EnFormation::getBossFormationInfo``: TEAM ``army_id``'s nine slots."""
    team = store["TEAM"].get(army_id)
    if team is None:
        raise KeyError(f"no army {army_id}")
    attr = formation_attribute(store, int(num(team["fid"])), int(num(team["fmtLevel"])))
    result: list[Creature | None] = []
    for i in range(9):
        creature_id = int(num(team["fmt"].get(i, 0)))
        if creature_id == 0:
            result.append(None)
            continue
        level = levels[i] if levels else 0
        result.append(Creature(store, creature_id, level, attr))
    return result


def formation_info(creatures: Sequence[Creature | None]) -> dict[int, dict[str, Any]]:
    """``EnFormation::changeForObjToInfo``: slot -> info, with the slot as ``position``."""
    result: dict[int, dict[str, Any]] = {}
    for i, creature in enumerate(creatures):
        if creature is not None:
            info = creature.info()
            info["position"] = i
            result[i] = info
    return result
