"""The fight itself: a port of the closed-source C++ ``battle`` server (``bin/battle``), decompiled with Ghidra.

Class and method names follow the original (``CManager`` -> ``Battle``, ``CHero`` -> ``Fighter``, ``CSkill`` ->
``Skill``, ``CBuffer`` -> ``Buffer``, ``CFormation`` -> ``Formation``, the ``C*Record`` classes -> ``*Record``), and
so does the order of every random draw. The original's bugs are kept where they change the outcome (each is marked
"original bug"). Arithmetic is done in doubles where the C++ used floats; the int truncations are where the C++ has
them. See docs/battle.md.
"""

from __future__ import annotations

import logging
import random
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from . import lua
from .data import BattleData, RawBuffer, RawSkill, RawTarget

log = logging.getLogger(__name__)
#: Equipped skills missing from ``skill.csv`` that were already reported (one warning each).
_missing_skills: set[int] = set()

#: ``conf/config.xml``: ``attack_coef`` and ``defend_coef``.
ATTACK_COEF = 0.0001
DEFEND_COEF = 0.0001
#: ``CManager``'s default last round (when the end condition names none).
DEFAULT_LAST_ROUND = 30
FORMATION_SIZE = 9
MAX_BUFFERS = 100

# ERoundType
ROUND_NORMAL, ROUND_FORCE = 0, 1
# EAttackSequence
SEQUENCE_ASCEND, SEQUENCE_DESCEND = 1, 2
# Skill types (CRawSkill::type)
SKILL_PHYSICAL, SKILL_RAGE, SKILL_PASSIVE, SKILL_LIGHT_RING = 1, 2, 3, 4
# Reactions (CReactionRecord::mReactionId)
REACTION_HIT, REACTION_DODGE, REACTION_PARRY = 1, 2, 4
# Execute types (CSkill::attack's last argument)
EXECUTE_PARRY, EXECUTE_DODGE = 6, 7
# EDamageType
DAMAGE_PHYSICAL, DAMAGE_KILL, DAMAGE_MAGIC = 1, 2, 3
DAMAGE_WIND, DAMAGE_THUNDER, DAMAGE_WATER, DAMAGE_FIRE = 4, 5, 6, 7
# EWeightType
WEIGHT_HIT, WEIGHT_DODGE, WEIGHT_FATAL, WEIGHT_PARRY = 1, 2, 3, 4
# Buffer trigger conditions (CRawBuffer::enBufferCondition)
ON_INSTANT, ON_HIT, ON_BE_HIT, ON_HP_CHANGED, ON_KILL, ON_ROUND_BEGIN, ON_ROUND_END = 1, 2, 3, 4, 5, 6, 7
ON_PHYSICAL_ATTACK, ON_RAGE_ATTACK, ON_BE_PHYSICAL_ATTACKED, ON_BE_RAGE_ATTACKED = 8, 9, 10, 11
ON_RAGE_CHANGED, ON_SKILL_BEGIN, ON_SKILL_END = 12, 13, 14
# Buffer removal conditions (CRawBuffer::deBufferCondition)
LAST_EFFECT_COUNT, LAST_ROUNDS, LAST_FOREVER = 1, 2, 3
# Buffer cover types (CRawBuffer::coverType), when the receiver already has the buffer
COVER_REPLACE, COVER_IGNORE, COVER_LONGER, COVER_ADD = 1, 2, 3, 4


class BattleError(Exception):
    """What the C++ threw (``"inter"``/``"config"``): the whole fight fails."""


class Rng:
    """glibc ``rand()``'s range (0 .. 2**31-1). The original seeds from the clock, so fights are not reproducible
    anyway; tests pass a seed."""

    def __init__(self, seed: int | None = None) -> None:
        self._random = random.Random(seed)

    def rand(self) -> int:
        return self._random.getrandbits(31)


def rand_range(rng: Rng, begin: int, end: int) -> int:
    """``randRange``: ``rand() % (end - begin) + begin``, so ``end`` is excluded."""
    if begin < 0 or end < 0 or end <= begin:
        raise BattleError(f"bad range [{begin}, {end})")
    return rng.rand() % (end - begin) + begin


def battle_rand[K](rng: Rng, weights: Sequence[tuple[K, int]]) -> K:
    """``battleRand``: weights turned into running totals, ``r = rand() % total``, then a binary search for the
    entry with ``previous total <= r <= its total`` (both ends inclusive, as in the original)."""
    totals = []
    running = 0
    for _, weight in weights:
        running += weight
        totals.append(running)
    if running == 0:
        raise BattleError("all weights are 0")
    r = rng.rand() % running
    begin, end = 0, len(weights) - 1
    while begin <= end:
        middle = (begin + end) // 2
        left = totals[middle - 1] if middle > 0 else 0
        if left <= r <= totals[middle]:
            return weights[middle][0]
        if r < left:
            end = middle - 1
        else:
            begin = middle + 1
    raise BattleError("weight not found")


def _int(value: float) -> int:
    """C's float-to-int cast (truncation)."""
    return int(value)


def _u32(value: int) -> int:
    return value & 0xFFFFFFFF


def _i32(value: int) -> int:
    value &= 0xFFFFFFFF
    return value - (1 << 32) if value & 0x80000000 else value


# -- records (what the client replays) ---------------------------------------------------------------------------------
class BaseRecord:
    """``CBaseRecord``: the buffers a fighter gained, lost, resisted, and their effects, since the last record."""

    def __init__(self) -> None:
        self.en_buffers: list[int] = []
        self.de_buffers: list[int] = []
        self.im_buffers: list[int] = []
        self.effects: list[tuple[int, int, int]] = []
        self.rage = 0

    def record_buffer(self, fighter: Fighter) -> None:
        fighter.record_effect(self)
        fighter.record_en_buffer(self)
        fighter.record_de_buffer(self)
        fighter.record_im_buffer(self)

    def to_amf(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        if self.rage != 0:
            result["rage"] = self.rage
        if self.en_buffers:
            result["enBuffer"] = list(self.en_buffers)
        if self.de_buffers:
            result["deBuffer"] = list(self.de_buffers)
        if self.im_buffers:
            result["imBuffer"] = list(self.im_buffers)
        if self.effects:
            result["buffer"] = [{"bufferId": b, "type": t, "data": d} for b, t, d in self.effects]
        return result


class ReactionRecord(BaseRecord):
    """``CReactionRecord``: what happened to one defender."""

    def __init__(self, defender_uid: int) -> None:
        super().__init__()
        self.defender = defender_uid
        self.reaction = 0
        self.damages: list[tuple[int, int]] = []
        self.fatal = False

    def to_amf(self) -> dict[str, Any]:
        result = super().to_amf()
        result["defender"] = self.defender
        result["reaction"] = self.reaction
        if self.damages:
            result["arrDamage"] = [{"damageType": t, "damageValue": v} for t, v in self.damages]
        if self.fatal:
            result["fatal"] = True
        return result


class ActionRecord(BaseRecord):
    """``CActionRecord``: one skill use. A composite skill's later parts are children of the first record."""

    def __init__(self, attacker_uid: int, defender_uid: int, skill_id: int, round_: int) -> None:
        super().__init__()
        self.attacker = attacker_uid
        self.defender = defender_uid
        self.skill_id = skill_id
        self.round = round_
        self.reactions: list[ReactionRecord] = []
        self.children: list[ActionRecord] = []
        self.parent: ActionRecord | None = None

    def new_child(self, attacker_uid: int, defender_uid: int, skill_id: int, round_: int,
                  use_parent: bool) -> ActionRecord:
        if use_parent and self.parent is not None:
            return self.parent.new_child(attacker_uid, defender_uid, skill_id, round_, use_parent)
        child = ActionRecord(attacker_uid, defender_uid, skill_id, round_)
        child.parent = self
        self.children.append(child)
        return child

    def to_amf(self) -> dict[str, Any]:
        result = super().to_amf()
        result["attacker"] = self.attacker
        result["defender"] = self.defender
        result["action"] = self.skill_id
        result["round"] = self.round
        if self.reactions:
            result["arrReaction"] = [r.to_amf() for r in self.reactions]
        if self.children:
            result["arrChild"] = [c.to_amf() for c in self.children]
        return result


# -- skills ------------------------------------------------------------------------------------------------------------
class Skill:
    """``CSkill``: a skill a fighter owns. ``children[0]`` is the skill itself; a composite skill's type-1 parts
    follow."""

    def __init__(self, battle: Battle, skill_id: int, level: int = 1) -> None:
        self.battle = battle
        self.raw: RawSkill = battle.data.skill(skill_id)
        self.target: RawTarget = battle.data.target(self.raw.target_id)
        self.executed_count = 0
        self.level = level
        self.children: list[Skill] = [self]
        self.add_buffers = list(self.raw.add_buffers)

    def add_child(self, skill: Skill) -> None:
        if len(self.children) >= 5:
            raise BattleError(f"skill {self.raw.id} has too many children")
        self.children.append(skill)

    def is_composite(self) -> bool:
        return bool(self.raw.composite_ids)

    def is_enabled(self) -> bool:
        return self.raw.execute_count == 0 or self.executed_count < self.raw.execute_count

    def is_active_round(self, round_: int) -> bool:
        if round_ < self.raw.start_round:
            return False
        if self.raw.active_interval == 0:
            return self.raw.start_round == round_
        return (round_ - self.raw.start_round) % self.raw.active_interval == 0

    def lua_field(self, key: str) -> float:
        """``getSkillAttribute``: only ``level``."""
        if key == "level":
            return float(self.level)
        return 0.0  # the original throws; see docs/battle.md

    # rage
    def attacker_rage(self, attacker: Fighter) -> int:
        raw = self.raw
        return _int((attacker.buffer_rage_amend + raw.attacker_absolute_rage)
                    + (raw.attacker_rage_offset + attacker.rage_base)
                    * ((raw.attacker_rage_ratio + attacker.rage_ratio + attacker.buffer_rage_ratio) / 10000 + 1)
                    + attacker.rage_amend)

    def defender_rage(self, defender: Fighter) -> int:
        raw = self.raw
        return _int((defender.rage_amend + defender.buffer_rage_amend + raw.defender_absolute_rage)
                    + (raw.defender_rage_offset + defender.rage_base) * defender.rage_coef
                    * ((raw.defender_rage_ratio + defender.rage_ratio + defender.buffer_rage_ratio) / 10000 + 1))

    def rage_coef(self, attacker: Fighter) -> float:
        if not self.raw.use_rage_addition or attacker.rage_before_skill < 101:
            return 1.0
        return (min(150, attacker.rage_before_skill) - 100) * 0.005 + 1.0

    # damage
    def _base_damage(self, skill_ratio: int, atk_ratio: int, def_ignore: int, attack: int, defend: int,
                     attacker: Fighter, defender: Fighter) -> int:
        ratio = skill_ratio * (_i32(atk_ratio - def_ignore) / 10000) / 10000
        ratio = max(ratio, 0.0)
        tmp = float(attack) - float(defend)
        if self.raw.type == SKILL_PHYSICAL:
            tmp *= (attacker.modify_physical_attack - defender.modify_physical_defend) / 10000 + 1
        elif self.raw.type == SKILL_RAGE:
            tmp *= (attacker.modify_rage_attack - defender.modify_rage_defend) / 10000 + 1
        base = ((attacker.absolute_attack_ratio - defender.absolute_defend_ratio) / 10000 + 1) * tmp
        base = max(base, attack * 0.08)
        value = _int(base) * ratio
        return 0 if value <= 0 else _int(value)

    def physical_damage(self, attacker: Fighter, defender: Fighter) -> int:
        if defender.invincible or defender.physical_damage_ignore:
            return -1
        return self._base_damage(
            self.raw.physical_attack_ratio, attacker.physical_attack_ratio + attacker.buffer_physical_attack_ratio,
            defender.physical_damage_ignore_ratio + defender.buffer_physical_damage_ignore_ratio,
            attacker.physical_attack(self.raw), defender.physical_defend(), attacker, defender)

    def kill_damage(self, attacker: Fighter, defender: Fighter) -> int:
        if defender.invincible or defender.kill_damage_ignore:
            return -1
        return self._base_damage(
            self.raw.kill_attack_ratio, attacker.kill_attack_ratio + attacker.buffer_kill_attack_ratio,
            defender.kill_damage_ignore_ratio + defender.buffer_kill_damage_ignore_ratio,
            attacker.kill_attack(self.raw), defender.kill_defend(), attacker, defender)

    def magic_damage(self, attacker: Fighter, defender: Fighter) -> int:
        if defender.invincible or defender.magic_damage_ignore:
            return -1
        return self._base_damage(
            self.raw.magic_attack_ratio, attacker.magic_attack_ratio + attacker.buffer_magic_attack_ratio,
            defender.magic_damage_ignore_ratio + defender.buffer_magic_damage_ignore_ratio,
            attacker.magic_attack(self.raw), defender.magic_defend(), attacker, defender)

    def element_damage(self, element: int, attacker: Fighter, defender: Fighter) -> int:
        """``getWindDamage`` and the like: ``(1 + skill ratio) * attack * (1 - resistance / 10000)``."""
        if defender.invincible:
            return 0
        if element == DAMAGE_WIND:
            skill_ratio, attack, resist = self.raw.wind_attack_ratio, attacker.wind_attack(self.raw), \
                defender.wind_defend()
        elif element == DAMAGE_THUNDER:
            skill_ratio, attack, resist = self.raw.thunder_attack_ratio, attacker.thunder_attack(self.raw), \
                defender.thunder_defend()
        elif element == DAMAGE_WATER:
            skill_ratio, attack, resist = self.raw.water_attack_ratio, attacker.water_attack(self.raw), \
                defender.water_defend()
        elif element == DAMAGE_FIRE:
            skill_ratio, attack, resist = self.raw.fire_attack_ratio, attacker.fire_attack(self.raw), \
                defender.fire_defend()
        else:
            raise BattleError(f"skill {self.raw.id}: undefined element {element}")
        value = (skill_ratio / 10000 + 1) * _i32(attack) * (resist / -10000 + 1)
        return 0 if value <= 0 else _int(value)

    def absolute_damage(self, attacker: Fighter, defender: Fighter) -> int:
        if defender.invincible:
            return 0
        value = _i32(attacker.absolute_attack_total() + self.raw.absolute_attack - defender.absolute_defend_total())
        return max(value, 0)

    # targets
    def get_targets(self, attacker: Fighter, defender: Fighter) -> list[Fighter | None]:
        """``CSkill::getTarget``: an 18-slot list (a side's 9 positions, then the other side's)."""
        targets: list[Fighter | None] = [None] * (2 * FORMATION_SIZE)
        kind = self.target.type
        if kind == 2:
            self._enemy_targets(defender, targets)
        elif kind == 3:
            self._random_targets(attacker, defender, targets)
        elif kind == 1:
            self._ally_targets(attacker, defender, targets)
        else:
            raise BattleError(f"undefined target type {kind}")
        return targets

    def _ally_targets(self, attacker: Fighter, defender: Fighter, out: list[Fighter | None]) -> None:
        ally, enemy = attacker.formation_(), defender.formation_()
        kind = self.target.ally_type
        if kind == 1:
            out[0] = attacker
        elif kind == 2:
            ally.all_except_one(attacker, out, 0)
        elif kind == 3:
            ally.all_heroes(out, 0)
        elif kind == 4:
            ally.all_except_one(attacker, out, 0)
            enemy.all_heroes(out, FORMATION_SIZE)
        elif kind == 5:
            # Everyone, the attacker last: it is swapped to slot 8, which the enemies then overwrite (from 8 on),
            # and put back in slot 17.
            ally.all_heroes(out, 0)
            for i in range(FORMATION_SIZE):
                if out[i] is attacker and i != 8:
                    out[i], out[8] = out[8], out[i]
            enemy.all_heroes(out, 8)
            out[17] = attacker
        elif kind == 6:
            out[0] = ally.max_cost_hp_hero()
        elif kind == 7:
            out[0] = ally.max_rage_hero()
        elif kind == 8:
            out[0] = ally.min_rage_hero()
        elif kind == 9:
            out[0] = ally.min_hp_hero(attacker)
        else:
            raise BattleError(f"undefined ally target type {kind}")

    def _enemy_targets(self, defender: Fighter, out: list[Fighter | None]) -> None:
        team = defender.formation_()
        kind = self.target.enemy_type
        if kind == 1:
            out[0] = defender
        elif kind == 2:
            team.same_row_heroes(defender.position, out)
        elif kind == 3:
            team.same_col_heroes(defender.position, out)
        elif kind == 4:
            team.same_row_heroes(defender.position, out)
            team.same_col_heroes(defender.position, out)
        elif kind == 5:
            team.all_heroes(out, 0)
        elif kind in (6, 7):
            centre = defender.position if kind == 6 else 4
            assert self.target.enemy_matrix is not None and self.target.rage_coef_matrix is not None
            team.heroes_by_matrix(centre, self.target.enemy_matrix, self.target.rage_coef_matrix, out)
        elif kind == 8:
            out[0] = team.max_hp_hero()
        elif kind == 9:
            out[0] = team.min_hp_hero(None)
        elif kind == 10:
            out[0] = team.max_rage_hero()
        elif kind == 11:
            out[0] = team.min_rage_hero()
        else:
            raise BattleError(f"undefined enemy target type {kind}")

    def _random_targets(self, attacker: Fighter, defender: Fighter, out: list[Fighter | None]) -> None:
        pool: list[Fighter | None] = [None] * (2 * FORMATION_SIZE)
        kind = self.target.random_type
        if kind == 2:
            defender.formation_().all_heroes(pool, 0)
        elif kind == 3:
            attacker.formation_().all_heroes(pool, 0)
            defender.formation_().all_heroes(pool, FORMATION_SIZE)
        elif kind == 1:
            attacker.formation_().all_heroes(pool, 0)
        else:
            raise BattleError(f"undefined random target type {kind}")
        length = 0
        for i in range(len(pool)):  # pack the candidates to the front
            if pool[i] is not None:
                if length != i:
                    pool[length] = pool[i]
                    pool[i] = None
                length += 1
        counter = offset = 0
        while counter < self.target.random_num and offset < length:
            pick = rand_range(self.battle.rng, offset, length)
            chosen = pool[pick]
            if chosen is not None:
                pool[pick], pool[offset] = pool[offset], chosen
                if self.target.random_include_self or chosen is not attacker:
                    out[counter] = chosen
                    counter += 1
            offset += 1

    # CSkill::attack
    def attack(self, attacker: Fighter, defender: Fighter, reaction: ReactionRecord, execute_type: int) -> None:
        raw, rng = self.raw, self.battle.rng
        self.executed_count += 1
        reaction.reaction = REACTION_HIT
        if raw.type == SKILL_RAGE:
            attacker.trigger(ON_RAGE_ATTACK)
        elif raw.type == SKILL_PHYSICAL:
            attacker.trigger(ON_PHYSICAL_ATTACK)
        if not raw.skip_damage and not self._strike(attacker, defender, reaction, execute_type, rng):
            return
        for buffer_id in self.add_buffers:
            buffer = Buffer(self.battle, buffer_id)
            if buffer.apply(attacker, defender, self):
                if raw.type == SKILL_LIGHT_RING:
                    attacker.save_light_ring_buffer(buffer)
            else:
                buffer.destroy()

    def _strike(self, attacker: Fighter, defender: Fighter, reaction: ReactionRecord, execute_type: int,
                rng: Rng) -> bool:
        """The damage part of ``CSkill::attack``. False when the attack ends here (a dodge or a kill)."""
        raw = self.raw
        counter = execute_type in (EXECUTE_PARRY, EXECUTE_DODGE)
        if not counter and not raw.skip_dodge and not defender.faint:
            weights = [(WEIGHT_HIT, _u32(attacker.curr_hit + raw.hit_amend)), (WEIGHT_DODGE, _u32(defender.curr_dodge))]
            if battle_rand(rng, weights) == WEIGHT_DODGE:
                reaction.reaction = REACTION_DODGE
                return False
        if raw.type == SKILL_RAGE:
            defender.trigger(ON_BE_RAGE_ATTACKED)
        elif raw.type == SKILL_PHYSICAL:
            defender.trigger(ON_BE_PHYSICAL_ATTACKED)
        if not raw.skip_fatal:
            weights = [(WEIGHT_FATAL, _u32(attacker.curr_fatal + raw.fatal_amend)), (WEIGHT_HIT, 9000)]
            if battle_rand(rng, weights) == WEIGHT_FATAL:
                reaction.fatal = True
        if not counter and not raw.skip_parry and not defender.faint and defender.parry_skill is not None:
            weights = [(WEIGHT_PARRY, _u32(defender.curr_parry)), (WEIGHT_HIT, 9000)]
            if battle_rand(rng, weights) == WEIGHT_PARRY:
                reaction.reaction = REACTION_PARRY
        if raw.damage_type == 0:
            return True
        if raw.damage_type == DAMAGE_KILL:
            raw_damage = self.kill_damage(attacker, defender)
        elif raw.damage_type == DAMAGE_MAGIC:
            raw_damage = self.magic_damage(attacker, defender)
        elif raw.damage_type == DAMAGE_PHYSICAL:
            raw_damage = self.physical_damage(attacker, defender)
        else:
            raise BattleError(f"skill {raw.id}: undefined damage type {raw.damage_type}")
        damage = max(raw_damage, 0)  # getRealDamage: an immune defender's -1 becomes 0
        fatal_rate = 1.25 if reaction.fatal else 1.0
        parry_rate = 0.5 if execute_type == EXECUTE_PARRY or reaction.reaction == REACTION_PARRY else 1.0
        float_rate = rand_range(rng, 96, 104) / 100
        rage_coef = self.rage_coef(attacker)
        damage = _int(damage * defender.damage_coef * fatal_rate * parry_rate * float_rate * rage_coef)
        damage += self.absolute_damage(attacker, defender)
        if damage == 0:
            damage = 1
        defender.curr_calculated_damage = damage
        damage = -defender.change_hp(-damage, True)
        attacker.curr_skill_target_damage += damage
        defender.set_damage(raw.damage_type, damage)
        reaction.damages.append((raw.damage_type, damage))
        if defender.is_dead():
            attacker.trigger(ON_KILL)
            return False
        for element in raw.element_type:
            damage = self.element_damage(element, attacker, defender)
            damage = _int(damage * defender.damage_coef * parry_rate * rage_coef * float_rate)
            damage = -defender.change_hp(-damage, True)
            attacker.curr_skill_target_damage += damage
            defender.set_damage(element, damage)
            reaction.damages.append((element, damage))
            if defender.is_dead():
                attacker.trigger(ON_KILL)
                return False
        return True


# -- buffers -----------------------------------------------------------------------------------------------------------
#: ``CBuffer::enBuffer``: effect id -> the fighter attribute the effect's value is added to (removal subtracts it).
#: Note 0x13 and 0x15 change the fighter's own magic attack base and ratio, not the buffer ones (as the original).
_EFFECT_FIELDS = {
    8: "curr_max_hp", 10: "curr_strength", 11: "curr_agile", 12: "curr_intelligence",
    0x0D: "buffer_physical_attack_base", 0x0E: "buffer_physical_attack_addition",
    0x0F: "buffer_physical_attack_ratio", 0x10: "buffer_kill_attack_base", 0x11: "buffer_kill_attack_addition",
    0x12: "buffer_kill_attack_ratio", 0x13: "magic_attack_base", 0x14: "buffer_magic_attack_addition",
    0x15: "magic_attack_ratio", 0x16: "buffer_physical_defend_base", 0x17: "buffer_physical_defend_addition",
    0x18: "buffer_kill_defend_base", 0x19: "buffer_kill_defend_addition", 0x1A: "buffer_magic_defend_base",
    0x1B: "buffer_magic_defend_addition", 0x1D: "curr_hit", 0x1E: "curr_fatal", 0x1F: "curr_parry",
    0x20: "buffer_wind_attack_base", 0x21: "buffer_thunder_attack_base", 0x22: "buffer_water_attack_base",
    0x23: "buffer_fire_attack_base", 0x24: "buffer_wind_attack_addition", 0x25: "buffer_thunder_attack_addition",
    0x26: "buffer_water_attack_addition", 0x27: "buffer_fire_attack_addition", 0x28: "buffer_wind_defend_base",
    0x29: "buffer_thunder_defend_base", 0x2A: "buffer_water_defend_base", 0x2B: "buffer_fire_defend_base",
    0x2C: "curr_dodge", 0x2D: "buffer_absolute_attack", 0x2E: "buffer_absolute_defend",
    0x2F: "buffer_rage_ratio", 0x30: "buffer_rage_amend", 0x35: "buffer_physical_damage_ignore_ratio",
    0x36: "buffer_kill_damage_ignore_ratio", 0x37: "buffer_magic_damage_ignore_ratio",
    0x39: "modify_physical_attack", 0x3A: "modify_physical_defend", 0x3B: "modify_rage_attack",
    0x3C: "modify_rage_defend", 0x3D: "modify_cure_ratio", 0x3E: "modify_be_cured_ratio",
    0x3F: "absolute_attack_ratio", 0x40: "absolute_defend_ratio",
}
#: Flags set while the buffer lasts (``CBuffer::apply``, cleared by ``CBuffer::deBuffer``).
_EFFECT_FLAGS = {
    1: "faint", 2: "silent", 3: "physical_damage_ignore", 4: "kill_damage_ignore", 5: "magic_damage_ignore",
    6: "invincible", 7: "stop_add_rage", 0x31: "chaos", 0x32: "charmed", 0x33: "poison",
}
#: Counters raised while the buffer lasts.
_EFFECT_COUNTERS = {0x38: "burning", 0x41: "stop_add_hp", 0x42: "indomitable"}
_HP_EFFECTS = (9, 0x33, 0x38)
_RAGE_EFFECTS = (0x1C, 0x47)
#: Effects the "applied N times" check skips (it only logs).
_EFFECT_PROTECT_HP, _EFFECT_PROTECT_ONCE = 0x45, 0x46
_EFFECT_REFLECT_BUFFER, _EFFECT_ATTACKER_BUFFER = 0x34, 0x48
_INFINITE = 0x7FFFFFFF

# Effects of the rebuilt devil-fruit buffers (``battle/rebuilt.py``) only. Not in the original server, which never
# loaded those skills; invented so the fruits' descriptions can be expressed (docs/battle.md, "Rebuilt skills").
#: ``EXT_STRIKE | f``: adds to the field of effect ``f`` for the current strike only (undone when it ends).
EXT_STRIKE = 0x1000
#: Buffers of status kind ``data`` (``BattleData.status_kinds``) are refused while this lasts.
EXT_IMMUNE_STATUS = 0x2000
#: Applies buffer ``data`` from the receiver to the fighter it is striking.
EXT_ON_TARGET = 0x2001
#: A fall to 0 hp leaves the fighter at ``data`` hp instead, ``effectCount`` times.
EXT_REVIVE = 0x2002


class Buffer:
    """``CBuffer``: one buffer on one fighter."""

    def __init__(self, battle: Battle, buffer_id: int) -> None:
        self.battle = battle
        self.raw: RawBuffer = battle.data.buffer(buffer_id)
        self.index = -1
        self.end_round = 0xFFFFFFFF
        self.change_data = 0
        self.curr_effect_count = 0
        self.receiver: Fighter | None = None
        self.sender: Fighter | None = None
        self.skill: Skill | None = None
        self.show_icon = True
        self.light_ring_index = -1
        self.ext_value = 0
        self.ext_uses = 0

    def apply(self, attacker: Fighter, defender: Fighter, skill: Skill | None) -> bool:
        """``CBuffer::apply``. False means the buffer was not used (the caller drops it)."""
        raw = self.raw
        if raw.probability < rand_range(self.battle.rng, 0, 10000):
            return False
        if raw.special_cond and self.battle.run_lua(raw.special_cond, attacker, defender, skill) == 0:
            return False
        if defender.buffer_immuned(self):
            return True
        self.sender, self.receiver, self.skill = attacker, defender, skill
        if raw.de_buffer_condition == LAST_ROUNDS:
            self.end_round = defender.curr_round + battle_rand(self.battle.rng, raw.last_weight)
            added = defender.en_buffer(self)
        elif raw.de_buffer_condition in (LAST_EFFECT_COUNT, LAST_FOREVER):
            added = defender.en_buffer(self)
        else:
            raise BattleError(f"buffer {raw.id}: undefined deBufferCondition {raw.de_buffer_condition}")
        # The flags are set even when the receiver refused the buffer (original bug: they then never clear).
        effect = raw.effect_id
        if effect in _EFFECT_FLAGS:
            setattr(defender, _EFFECT_FLAGS[effect], True)
        elif effect in _EFFECT_COUNTERS:
            name = _EFFECT_COUNTERS[effect]
            setattr(defender, name, getattr(defender, name) + 1)
        if added and raw.en_buffer_condition == ON_INSTANT:
            self.en_buffer()
        return True

    def en_buffer(self) -> None:
        """``CBuffer::enBuffer``: the effect happens once."""
        raw, receiver = self.raw, self.receiver
        assert receiver is not None and self.sender is not None
        data = 0
        if raw.data:
            data = self.battle.run_lua(raw.data, self.sender, receiver, self.skill)
        effect = raw.effect_id
        if effect in _EFFECT_FIELDS:
            name = _EFFECT_FIELDS[effect]
            setattr(receiver, name, getattr(receiver, name) + data)
        elif effect in _HP_EFFECTS:
            data = receiver.change_hp(data, False)
            receiver.buffer_effect(raw.id, 9, data)
        elif effect in _RAGE_EFFECTS:
            data = receiver.change_rage(data, False)
            receiver.buffer_effect(raw.id, 0x1C, data)
        elif effect == _EFFECT_REFLECT_BUFFER:
            # The new buffer goes from the receiver back onto the one who sent this one.
            assert self.sender is not None
            chained = Buffer(self.battle, data)
            if not chained.apply(receiver, self.sender, None):
                chained.destroy()
        elif effect == _EFFECT_ATTACKER_BUFFER:
            if receiver.attacker is not None:
                chained = Buffer(self.battle, data)
                if not chained.apply(receiver, receiver.attacker, None):
                    chained.destroy()
        elif effect == _EFFECT_PROTECT_HP:
            receiver.protector.add(self, data, _INFINITE, raw.effect_count)
        elif effect == _EFFECT_PROTECT_ONCE:
            receiver.protector.add(self, _INFINITE, data, raw.effect_count)
        elif effect >= EXT_STRIKE:
            self._en_extension(receiver, effect, data)
            data = 0  # nothing for deBuffer to undo
        self.change_data += data
        self.curr_effect_count += 1
        if raw.de_buffer_condition == LAST_EFFECT_COUNT and raw.effect_count <= self.curr_effect_count:
            receiver.de_buffer(self)  # CHero::deBuffer: removed without undoing the effect (as the original)

    def _en_extension(self, receiver: Fighter, effect: int, data: int) -> None:
        if effect & ~0xFF == EXT_STRIKE and effect & 0xFF in _EFFECT_FIELDS:
            name = _EFFECT_FIELDS[effect & 0xFF]
            setattr(receiver, name, getattr(receiver, name) + data)
            self.battle.strike_changes.append((receiver, name, data))
        elif effect == EXT_IMMUNE_STATUS:
            if self.ext_value == 0:
                self.ext_value = data
                receiver.immune_kinds[data] = receiver.immune_kinds.get(data, 0) + 1
        elif effect == EXT_ON_TARGET:
            target = receiver.target
            if data and target is not None and not target.is_dead():
                chained = Buffer(self.battle, data)
                if not chained.apply(receiver, target, None):
                    chained.destroy()
        elif effect == EXT_REVIVE:
            self.ext_value = data
            if self not in receiver.revivers:
                receiver.revivers.append(self)
        else:
            raise BattleError(f"undefined effect {effect} for buffer {self.raw.id}")

    def de_buffer(self) -> None:
        """``CBuffer::deBuffer``: undo the effect and take the buffer off its receiver."""
        receiver = self.receiver
        assert receiver is not None
        if self.index < 0:
            return  # already removed (the original would throw here)
        undo = -self.change_data
        effect = self.raw.effect_id
        if effect in _EFFECT_FIELDS:
            name = _EFFECT_FIELDS[effect]
            setattr(receiver, name, getattr(receiver, name) + undo)
        elif effect in _EFFECT_FLAGS:
            setattr(receiver, _EFFECT_FLAGS[effect], False)
        elif effect in _EFFECT_COUNTERS:
            name = _EFFECT_COUNTERS[effect]
            setattr(receiver, name, max(getattr(receiver, name) - 1, 0))
        elif effect in (_EFFECT_PROTECT_HP, _EFFECT_PROTECT_ONCE):
            receiver.protector.remove(self)
        elif effect == EXT_IMMUNE_STATUS:
            if self.ext_value:
                receiver.immune_kinds[self.ext_value] -= 1
                self.ext_value = 0
        elif effect == EXT_REVIVE:
            if self in receiver.revivers:
                receiver.revivers.remove(self)
        elif effect >= EXT_STRIKE:
            pass
        elif effect not in (*_HP_EFFECTS, *_RAGE_EFFECTS, _EFFECT_REFLECT_BUFFER, _EFFECT_ATTACKER_BUFFER):
            raise BattleError(f"undefined effect {effect} for buffer {self.raw.id}")
        receiver.de_buffer(self)

    def destroy(self) -> None:
        """``~CBuffer``: an aura's buffer leaves its owner's list."""
        if self.light_ring_index >= 0 and self.sender is not None:
            self.sender.light_ring_buffers[self.light_ring_index] = None
            self.light_ring_index = -1


@dataclass
class _Shield:
    buffer: Buffer | None
    total: int
    once: int
    count: int


class Protector:
    """``CProtector``: shields that absorb damage (effects 0x45, 0x46)."""

    def __init__(self) -> None:
        self.shields: list[_Shield] = []

    def add(self, buffer: Buffer, total: int, once: int, count: int) -> None:
        self.shields.append(_Shield(buffer, total, once, count))

    def remove(self, buffer: Buffer) -> None:
        for shield in self.shields:
            if shield.buffer is buffer:
                shield.buffer = None
                return

    def active(self) -> bool:
        return bool(self.shields)

    def work(self, damage: int) -> int:
        """Absorb (part of) a negative hp change; returns what is left of it."""
        i = 0
        while i < len(self.shields) and damage < 0:
            shield = self.shields[i]
            if shield.buffer is None:
                del self.shields[i]
                continue
            absorbed = min(shield.total, shield.once, -damage)
            damage += absorbed
            shield.total -= absorbed
            shield.count -= 1
            if shield.total < 1 or shield.count < 1:
                shield.buffer.de_buffer()
                del self.shields[i]
            else:
                i += 1
        return damage


# -- fighters ----------------------------------------------------------------------------------------------------------
def _words(text: str) -> list[str]:
    return text.split()


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)([A-Z])", r"_\1", name).lower()


#: ``getHeroAttribute``: the fields a buffer script may read.
_LUA_NAMES = _words(
    "currHp maxHp bufferAbsoluteDefend currAgile currRound currDodge currHit currParry currFatal uid baseHtid "
    "physicalAttackRatio bufferPhysicalAttackRatio magicAttackRatio bufferMagicAttackRatio killAttackRatio "
    "bufferKillAttackRatio position currMaxHp maxRage physicalAttackBase bufferPhysicalAttackBase "
    "physicalAttackAddition bufferPhysicalAttackAddition physicalDefendBase bufferPhysicalDefendBase "
    "physicalDefendAddition bufferPhysicalDefendAddition magicAttackBase bufferMagicAttackBase magicAttackAddition "
    "bufferMagicAttackAddition magicDefendBase bufferMagicDefendBase magicDefendAddition bufferMagicDefendAddition "
    "killAttackBase bufferKillAttackBase killAttackAddition bufferKillAttackAddition killDefendBase "
    "bufferKillDefendBase killDefendAddition bufferKillDefendAddition windAttackBase bufferWindAttackBase "
    "windAttackAddition bufferWindAttackAddition windDefendBase bufferWindDefendBase thunderAttackBase "
    "bufferThunderAttackBase thunderAttackAddition bufferThunderAttackAddition thunderDefendBase "
    "bufferThunderDefendBase waterAttackBase bufferWaterAttackBase waterAttackAddition bufferWaterAttackAddition "
    "waterDefendBase bufferWaterDefendBase fireAttackBase bufferFireAttackBase fireAttackAddition "
    "bufferFireAttackAddition fireDefendBase bufferFireDefendBase absoluteAttack bufferAbsoluteAttack "
    "absoluteDefend modifyPhysicalAttack modifyPhysicalDefend modifyRageAttack modifyRageDefend modifyCureRatio "
    "modifyBeCuredRatio absoluteAttackRatio absoluteDefendRatio dodge agile intelligence currIntelligence strength "
    "currStrength fatal hit parry currKillDamage currPhysicalDamage currMagicDamage currWindDamage "
    "currThunderDamage currWaterDamage currFireDamage currCalculatedDamage currSkillTargetDamage "
    "currSkillTargetRage victim changedRage rageAmend rageRatio bufferRageAmend bufferRageRatio rageBase currRage "
    "rageBeforeSkill level"
)
LUA_FIELDS = {name: _snake(name) for name in _LUA_NAMES}
#: Flags read as 0/1.
LUA_FLAGS = {
    "poison": "poison", "burning": "burning", "silent": "silent", "faint": "faint", "chaos": "chaos",
    "charmed": "charmed", "stopAddRage": "stop_add_rage", "physicalDamageIgnore": "physical_damage_ignore",
    "killDamageIgnore": "kill_damage_ignore", "magicDamageIgnore": "magic_damage_ignore", "stopAddHp": "stop_add_hp",
}

#: ``BattleDef::$ARR_BATTLE_KEY``'s numeric fields: config key -> attribute.
CONFIG_FIELDS = {name: _snake(name) for name in _words(
        "physicalAttackBase physicalAttackAddition physicalAttackRatio physicalDefendBase physicalDefendAddition "
        "magicAttackBase magicAttackAddition magicAttackRatio magicDefendAddition magicDefendBase killAttackBase "
        "killAttackAddition killAttackRatio killDefendAddition killDefendBase fireAttackBase fireAttackAddition "
        "fireDefendBase windAttackBase windAttackAddition windDefendBase waterAttackBase waterAttackAddition "
        "waterDefendBase thunderAttackBase thunderAttackAddition thunderDefendBase physicalDamageIgnoreRatio "
        "killDamageIgnoreRatio magicDamageIgnoreRatio rageBase rageRatio rageAmend absoluteAttack absoluteDefend "
        "absoluteKillAttack absoluteKillDefend absoluteMagicAttack absoluteMagicDefend absolutePhysicalAttack "
        "absolutePhysicalDefend modifyPhysicalAttack modifyPhysicalDefend modifyRageAttack modifyRageDefend "
        "modifyCureRatio modifyBeCuredRatio absoluteAttackRatio absoluteDefendRatio baseHtid"
    )}
#: Stats with a current value that buffers change (``mDodge`` and ``mCurrDodge``...).
_CURRENT_STATS = {"dodge": "curr_dodge", "fatal": "curr_fatal", "parry": "curr_parry", "hit": "curr_hit",
                  "strength": "curr_strength", "intelligence": "curr_intelligence", "agile": "curr_agile"}


class Fighter:
    """``CHero``: a fighter on one side."""

    physical_attack_base = physical_attack_addition = physical_attack_ratio = 0
    physical_defend_base = physical_defend_addition = 0
    magic_attack_base = magic_attack_addition = magic_attack_ratio = 0
    magic_defend_base = magic_defend_addition = 0
    kill_attack_base = kill_attack_addition = kill_attack_ratio = 0
    kill_defend_base = kill_defend_addition = 0
    wind_attack_base = wind_attack_addition = wind_defend_base = 0
    thunder_attack_base = thunder_attack_addition = thunder_defend_base = 0
    water_attack_base = water_attack_addition = water_defend_base = 0
    fire_attack_base = fire_attack_addition = fire_defend_base = 0
    physical_damage_ignore_ratio = kill_damage_ignore_ratio = magic_damage_ignore_ratio = 0
    rage_base = rage_ratio = rage_amend = 0
    absolute_attack = absolute_defend = 0
    absolute_kill_attack = absolute_kill_defend = absolute_magic_attack = absolute_magic_defend = 0
    absolute_physical_attack = absolute_physical_defend = 0
    modify_physical_attack = modify_physical_defend = modify_rage_attack = modify_rage_defend = 0
    modify_cure_ratio = modify_be_cured_ratio = 0
    absolute_attack_ratio = absolute_defend_ratio = 0
    base_htid = 0
    # what buffers add (``mBuffer*``)
    buffer_physical_attack_base = 0
    buffer_physical_attack_addition = 0
    buffer_physical_attack_ratio = 0
    buffer_physical_defend_base = 0
    buffer_physical_defend_addition = 0
    buffer_magic_attack_base = 0
    buffer_magic_attack_addition = 0
    buffer_magic_attack_ratio = 0
    buffer_magic_defend_base = 0
    buffer_magic_defend_addition = 0
    buffer_kill_attack_base = 0
    buffer_kill_attack_addition = 0
    buffer_kill_attack_ratio = 0
    buffer_kill_defend_base = 0
    buffer_kill_defend_addition = 0
    buffer_wind_attack_base = 0
    buffer_wind_attack_addition = 0
    buffer_wind_defend_base = 0
    buffer_thunder_attack_base = 0
    buffer_thunder_attack_addition = 0
    buffer_thunder_defend_base = 0
    buffer_water_attack_base = 0
    buffer_water_attack_addition = 0
    buffer_water_defend_base = 0
    buffer_fire_attack_base = 0
    buffer_fire_attack_addition = 0
    buffer_fire_defend_base = 0
    buffer_absolute_attack = 0
    buffer_absolute_defend = 0
    buffer_rage_amend = 0
    buffer_rage_ratio = 0
    buffer_physical_damage_ignore_ratio = 0
    buffer_kill_damage_ignore_ratio = 0
    buffer_magic_damage_ignore_ratio = 0

    def __init__(self, battle: Battle) -> None:
        self.battle = battle
        self.formation: Formation | None = None
        self.uid = 0
        self.position = 0
        self.level = 1
        self.max_hp = self.curr_max_hp = self.curr_hp = self.origin_hp = 0
        self.curr_rage = self.origin_rage = self.max_rage = 0
        self.dodge = self.curr_dodge = self.hit_ = self.curr_hit = 0
        self.parry = self.curr_parry = self.fatal = self.curr_fatal = 0
        self.strength = self.curr_strength = self.agile = self.curr_agile = 0
        self.intelligence = self.curr_intelligence = 0
        # flags and counters
        self.faint = self.silent = self.invincible = self.stop_add_rage = False
        self.physical_damage_ignore = self.kill_damage_ignore = self.magic_damage_ignore = False
        self.chaos = self.charmed = self.poison = False
        self.burning = self.stop_add_hp = self.indomitable = 0
        # per-action state
        self.damage_coef = 1.0
        self.rage_coef = 1.0
        self.rage_before_skill = 0
        self.victim = 0
        self.changed_rage = 0
        self.curr_round = 0
        self.curr_physical_damage = self.curr_kill_damage = self.curr_magic_damage = 0
        self.curr_wind_damage = self.curr_thunder_damage = self.curr_water_damage = self.curr_fire_damage = 0
        self.curr_calculated_damage = 0
        self.curr_skill_target_damage = self.curr_skill_target_rage = 0
        self.attacker: Fighter | None = None
        self.target: Fighter | None = None  # who this fighter is striking (rebuilt buffers read it)
        self.immune_kinds: dict[int, int] = {}  # EXT_IMMUNE_STATUS
        self.revivers: list[Buffer] = []  # EXT_REVIVE
        # skills
        self.skills: list[Skill] = []
        self.physical_skills: list[Skill] = []
        self.passive_skills: list[Skill] = []
        self.light_ring_skills: list[Skill] = []
        self.attack_skill: Skill | None = None
        self.rage_skill: Skill | None = None
        self.parry_skill: Skill | None = None
        self.dodge_skill: Skill | None = None
        self.charm_skill: Skill | None = None
        self.chaos_skill: Skill | None = None
        self.death_skill: Skill | None = None
        # buffers
        self.buffers: list[Buffer | None] = [None] * MAX_BUFFERS
        self.buffer_count = 0
        self.new_buffers: list[Buffer] = []
        self.removed_buffers: list[Buffer] = []
        self.resisted_buffers: list[Buffer] = []
        self.effects: list[tuple[int, int, int]] = []
        self.immune_effects: list[int] = []
        self.light_ring_buffers: list[Buffer | None] = []
        self.protector = Protector()

    # ``hit`` is both a stat and a trigger in the original; the stat is ``hit_`` here.
    def formation_(self) -> Formation:
        if self.formation is None:
            raise BattleError(f"fighter {self.uid} is in no formation")
        return self.formation

    def init(self, config: dict[str, Any]) -> None:
        """``CHero::init``, from one entry of ``BattleUtil::prepareBattleFormation``."""
        self.uid = _require(config, "hid")
        skill_ids = list(config.get("arrSkill") or [])
        if len(skill_ids) > 9:
            raise BattleError("more than 9 skills")
        total_weight = 0
        for skill_id in skill_ids:
            if int(skill_id) not in self.battle.data.skills:
                # 176 devil fruits / elements of this repack name skills its skill.csv lacks (the original battle
                # server never loaded that file). Fight without the skill rather than fail the battle.
                if int(skill_id) not in _missing_skills:
                    _missing_skills.add(int(skill_id))
                    log.warning("fighter %s: equipped skill %s is not in skill.csv, left out", self.uid, skill_id)
                continue
            skill = Skill(self.battle, int(skill_id))
            self.equip_skill(skill, install=True)
            if skill.raw.type == SKILL_RAGE:
                raise BattleError(f"skill {skill.raw.id} is a rage skill, a normal one is required")
            if skill.raw.type == SKILL_PHYSICAL:
                if skill.raw.act_weight == 0:
                    raise BattleError(f"skill {skill.raw.id}: act weight can't be zero")
                total_weight += skill.raw.act_weight
        if total_weight > 9999:
            raise BattleError(f"fighter {self.uid}: skill weights add up to {total_weight}")
        self.attack_skill = Skill(self.battle, _require(config, "attackSkill"))
        self.equip_skill(self.attack_skill, install=False)
        for key, attr in (("rageSkill", "rage_skill"), ("parrySkill", "parry_skill"), ("dodgeSkill", "dodge_skill"),
                          ("charmSkill", "charm_skill"), ("chaosSkill", "chaos_skill"),
                          ("deathSkill", "death_skill")):
            if config.get(key):
                skill = Skill(self.battle, int(config[key]))
                setattr(self, attr, skill)
                self.equip_skill(skill, install=False)
        self.position = _require(config, "position")
        self.max_hp = self.curr_max_hp = _require(config, "maxHp")
        self.curr_hp = int(config["currHp"]) if config.get("currHp") is not None else self.max_hp
        self.curr_hp = min(self.curr_hp, self.max_hp)
        self.origin_hp = self.curr_hp
        if self.origin_hp == 0:
            raise BattleError(f"fighter {self.uid}: originHp is zero")
        self.curr_rage = int(config["currRage"]) if config.get("currRage") is not None else 0
        self.origin_rage = self.curr_rage
        for key, attr in CONFIG_FIELDS.items():
            setattr(self, attr, _i32(int(config.get(key) or 0)))
        for key in ("dodge", "fatal", "parry", "hit", "strength", "intelligence", "agile"):
            value = _i32(int(config.get(key) or 0))
            setattr(self, "hit_" if key == "hit" else key, value)
            setattr(self, _CURRENT_STATS[key], value)
        self.immune_effects = [int(e) for e in config.get("arrImmunedEffect") or []]
        self.level = _require(config, "level")
        self.apply_passive_skill()

    def equip_skill(self, skill: Skill, install: bool) -> None:
        """``CHero::equipSkill`` (a composite skill's parts are equipped too)."""
        self.skills.append(skill)
        kind = skill.raw.type
        if kind == SKILL_PHYSICAL:
            if install:
                self.physical_skills.append(skill)
        elif kind == SKILL_PASSIVE:
            self.passive_skills.append(skill)
        elif kind == SKILL_LIGHT_RING:
            self.light_ring_skills.append(skill)
        elif kind != SKILL_RAGE:
            raise BattleError(f"skill {skill.raw.id}: undefined type {kind}")
        for part_id in skill.raw.composite_ids:
            part = Skill(self.battle, part_id)
            if part.raw.type == SKILL_PASSIVE:
                if install:
                    self.passive_skills.append(part)
                    self.skills.append(part)
            elif part.raw.type == SKILL_LIGHT_RING:
                if install:
                    self.light_ring_skills.append(part)
                    self.skills.append(part)
            elif part.raw.type == SKILL_PHYSICAL:
                skill.add_child(part)
            else:
                raise BattleError(f"skill {part.raw.id}: type {part.raw.type} cannot be part of a composite")

    def apply_passive_skill(self) -> None:
        record = ReactionRecord(0)
        for skill in self.passive_skills:
            skill.attack(self, self, record, 0)

    def can_be_target(self) -> bool:
        return True

    def is_dead(self) -> bool:
        return self.curr_hp == 0

    def lua_field(self, key: str) -> float:
        if key in LUA_FIELDS:
            return float(getattr(self, LUA_FIELDS[key] if key != "hit" else "hit_"))
        if key in LUA_FLAGS:
            return 1.0 if getattr(self, LUA_FLAGS[key]) else 0.0
        return 0.0  # "currFinalDamage" and unknown keys; the original throws on unknown keys (docs/battle.md)

    # stats as the damage formulas use them
    def _scaled(self, coef: float, base: int, addition: int, absolute: int, stat: int) -> int:
        value = coef * (_i32(base) * (_i32(addition) / 10000 + 1) + absolute) * stat
        return _int(value) if value >= 0 else 0

    def physical_attack(self, raw: RawSkill) -> int:
        return self._scaled(ATTACK_COEF,
                            raw.physical_attack_amend + self.physical_attack_base + self.buffer_physical_attack_base,
                            raw.physical_attack_addition + self.physical_attack_addition
                            + self.buffer_physical_attack_addition,
                            self.absolute_physical_attack, self.curr_strength)

    def physical_defend(self) -> int:
        return self._scaled(DEFEND_COEF, self.physical_defend_base + self.buffer_physical_defend_base,
                            self.physical_defend_addition + self.buffer_physical_defend_addition,
                            self.absolute_physical_defend, self.curr_strength)

    def kill_attack(self, raw: RawSkill) -> int:
        return self._scaled(ATTACK_COEF, self.kill_attack_base + raw.kill_attack_amend + self.buffer_kill_attack_base,
                            raw.kill_attack_addition + self.kill_attack_addition + self.buffer_kill_attack_addition,
                            self.absolute_kill_attack, self.curr_agile)

    def kill_defend(self) -> int:
        return self._scaled(DEFEND_COEF, self.kill_defend_base + self.buffer_kill_defend_base,
                            self.kill_defend_addition + self.buffer_kill_defend_addition,
                            self.absolute_kill_defend, self.curr_agile)

    def magic_attack(self, raw: RawSkill) -> int:
        return self._scaled(ATTACK_COEF,
                            self.magic_attack_base + raw.magic_attack_amend + self.buffer_magic_attack_base,
                            raw.magic_attack_addition + self.magic_attack_addition
                            + self.buffer_magic_attack_addition,
                            self.absolute_magic_attack, self.curr_intelligence)

    def magic_defend(self) -> int:
        return self._scaled(DEFEND_COEF, self.magic_defend_base + self.buffer_magic_defend_base,
                            self.magic_defend_addition + self.buffer_magic_defend_addition,
                            self.absolute_magic_defend, self.curr_intelligence)

    def _element_attack(self, addition: int, base: int) -> int:
        value = (_i32(addition) / 10000 + 1) * _i32(base)
        return _int(value) if value >= 0 else 0

    def wind_attack(self, raw: RawSkill) -> int:
        return self._element_attack(self.wind_attack_addition + self.buffer_wind_attack_addition,
                                    self.wind_attack_base + raw.wind_attack_amend + self.buffer_wind_attack_base)

    def thunder_attack(self, raw: RawSkill) -> int:
        return self._element_attack(self.thunder_attack_addition + self.buffer_thunder_attack_addition,
                                    self.thunder_attack_base + raw.thunder_attack_amend
                                    + self.buffer_thunder_attack_base)

    def water_attack(self, raw: RawSkill) -> int:
        return self._element_attack(self.water_attack_addition + self.buffer_water_attack_addition,
                                    self.water_attack_base + raw.water_attack_amend + self.buffer_water_attack_base)

    def fire_attack(self, raw: RawSkill) -> int:
        return self._element_attack(self.fire_attack_addition + self.buffer_fire_attack_addition,
                                    self.fire_attack_base + raw.fire_attack_amend + self.buffer_fire_attack_base)

    def wind_defend(self) -> int:
        return max(_i32(self.wind_defend_base + self.buffer_wind_defend_base), 0)

    def thunder_defend(self) -> int:
        return max(_i32(self.thunder_defend_base + self.buffer_thunder_defend_base), 0)

    def water_defend(self) -> int:
        return max(_i32(self.water_defend_base + self.buffer_water_defend_base), 0)

    def fire_defend(self) -> int:
        return max(_i32(self.fire_defend_base + self.buffer_fire_defend_base), 0)

    def absolute_attack_total(self) -> int:
        return max(_i32(self.absolute_attack + self.buffer_absolute_attack), 0)

    def absolute_defend_total(self) -> int:
        return max(_i32(self.absolute_defend + self.buffer_absolute_defend), 0)

    # buffer triggers (``hit``, ``beHit``, ``kill``... in the original)
    def trigger(self, condition: int) -> None:
        """``CHero::applyBuffer``: run the buffers that fire on ``condition``."""
        size = self.buffer_count
        i = j = 0
        while i < MAX_BUFFERS and j < size:
            buffer = self.buffers[i]
            if buffer is not None:
                j += 1
                if buffer.raw.en_buffer_condition == condition:
                    buffer.en_buffer()
            i += 1

    def round_begin(self) -> None:
        self.trigger(ON_ROUND_BEGIN)
        self.curr_round += 1

    def round_end(self) -> None:
        self.trigger(ON_ROUND_END)
        self.check_de_buffer()

    def skill_begin(self) -> None:
        self.rage_before_skill = self.curr_rage
        self.changed_rage = 0
        self.curr_skill_target_damage = 0
        self.curr_skill_target_rage = 0
        self.trigger(ON_SKILL_BEGIN)

    def skill_end(self) -> None:
        self.trigger(ON_SKILL_END)

    def reset_damage(self) -> None:
        self.curr_physical_damage = self.curr_kill_damage = self.curr_magic_damage = 0
        self.curr_wind_damage = self.curr_thunder_damage = self.curr_water_damage = self.curr_fire_damage = 0
        self.changed_rage = 0
        self.curr_calculated_damage = 0

    def set_damage(self, damage_type: int, value: int) -> None:
        name = {DAMAGE_PHYSICAL: "curr_physical_damage", DAMAGE_KILL: "curr_kill_damage",
                DAMAGE_MAGIC: "curr_magic_damage", DAMAGE_WIND: "curr_wind_damage",
                DAMAGE_THUNDER: "curr_thunder_damage", DAMAGE_WATER: "curr_water_damage",
                DAMAGE_FIRE: "curr_fire_damage"}.get(damage_type)
        if name is None:
            raise BattleError(f"undefined damage type {damage_type}")
        setattr(self, name, getattr(self, name) + value)

    # hp and rage
    def change_hp(self, amount: int, trigger: bool) -> int:
        """``CHero::changeHp``: returns the change the client shows."""
        if self.curr_hp == 0:
            return 0
        if self.stop_add_hp and amount > 0:
            return 0
        if amount < 0 and self.protector.active():
            amount = self.protector.work(amount)
        shown = amount
        if self.indomitable and self.curr_hp + amount < 1:
            shown = 1 - self.curr_hp
        if self.curr_hp + shown < self.curr_max_hp:
            amount = max(shown, -self.curr_hp)
        else:
            amount = shown = self.curr_max_hp - self.curr_hp
        self.curr_hp += amount
        if self.curr_hp == 0 and self.revivers:
            shown = 1 - (self.curr_hp - amount)  # the blow leaves 1 hp, as indomitable would
            self._revive()
        if self.curr_hp == 0:
            self.be_killed()
        if trigger:
            self.trigger(ON_HP_CHANGED)
        return shown

    def _revive(self) -> None:
        """EXT_REVIVE: back to the reviver's hp, shown as a heal from its buffer."""
        buffer = self.revivers[0]
        self.curr_hp = 1
        heal = min(max(buffer.ext_value, 1), self.curr_max_hp) - 1
        self.curr_hp += heal
        self.buffer_effect(buffer.raw.id, 9, heal)
        buffer.ext_uses += 1
        if buffer.ext_uses >= max(buffer.raw.effect_count, 1):
            buffer.de_buffer()

    def be_killed(self) -> None:
        for buffer in list(self.light_ring_buffers):
            if buffer is not None:
                buffer.de_buffer()
        if self.death_skill is not None:
            self.curr_hp = 1
            self.battle.just_execute_skill(self.death_skill, self, None, 0)
            self.curr_hp = 0
        self.formation_().del_hero(self)

    def change_rage(self, amount: int, trigger: bool) -> int:
        if self.stop_add_rage and amount > 0:
            return 0
        if self.curr_rage + amount < 0:
            amount = -self.curr_rage
        self.curr_rage += amount
        if trigger:
            self.trigger(ON_RAGE_CHANGED)
        return amount

    # buffers
    def buffer_immuned(self, buffer: Buffer) -> bool:
        kind = self.battle.data.status_kinds.get(buffer.raw.id)
        if buffer.raw.effect_id in self.immune_effects or (kind and self.immune_kinds.get(kind)):
            self.resisted_buffers.append(buffer)
            return True
        return False

    def buffer_by_id(self, buffer_id: int) -> Buffer | None:
        size = self.buffer_count
        i = j = 0
        while i < MAX_BUFFERS and j < size:
            buffer = self.buffers[i]
            if buffer is not None:
                j += 1
                if buffer.raw.id == buffer_id:
                    return buffer
            i += 1
        return None

    def en_buffer(self, buffer: Buffer) -> bool:
        """``CHero::enBuffer``: take a buffer, following its cover type when one with its id is already on."""
        old = self.buffer_by_id(buffer.raw.id)
        if old is None:
            self.add_buffer(buffer, None)
            return True
        cover = buffer.raw.cover_type
        if cover == COVER_REPLACE:
            self.add_buffer(buffer, old)
            return True
        if cover == COVER_IGNORE:
            return True  # original bug: the caller then still applies the buffer's effect once
        if cover == COVER_LONGER:
            if buffer.end_round <= old.end_round:
                buffer.show_icon = False
                self.del_buffer(buffer)
                return False
            self.add_buffer(buffer, old)
            return True
        if cover == COVER_ADD:
            self.add_buffer(buffer, None)
            return True
        raise BattleError(f"buffer {buffer.raw.id}: undefined cover type {cover}")

    def add_buffer(self, new: Buffer, old: Buffer | None) -> None:
        if old is None:
            if self.buffer_count >= MAX_BUFFERS:
                raise BattleError(f"fighter {self.uid} has too many buffers")
            index = self.buffers.index(None)
        else:
            index = old.index
            old.de_buffer()
        self.buffers[index] = new
        self.buffer_count += 1
        new.index = index
        self.new_buffers.append(new)

    def de_buffer(self, buffer: Buffer) -> None:
        """``CHero::deBuffer``: off the list (the effect stays)."""
        if buffer.index < 0:
            return
        self.buffers[buffer.index] = None
        self.buffer_count -= 1
        self.del_buffer(buffer)

    def del_buffer(self, buffer: Buffer) -> None:
        buffer.index = -1
        self.removed_buffers.append(buffer)

    def check_de_buffer(self) -> None:
        size = self.buffer_count
        i = j = 0
        while i < MAX_BUFFERS and j < size:
            buffer = self.buffers[i]
            if buffer is not None:
                j += 1
                if buffer.end_round <= self.curr_round:
                    buffer.de_buffer()
            i += 1

    def buffer_effect(self, buffer_id: int, kind: int, data: int) -> None:
        self.effects.append((buffer_id, kind, data))

    def save_light_ring_buffer(self, buffer: Buffer) -> None:
        if len(self.light_ring_buffers) >= MAX_BUFFERS:
            raise BattleError("too many aura buffers")
        self.light_ring_buffers.append(buffer)
        buffer.light_ring_index = len(self.light_ring_buffers) - 1

    # what a record takes from a fighter
    def record_effect(self, record: BaseRecord) -> None:
        record.effects.extend(self.effects)
        self.effects = []

    def record_en_buffer(self, record: BaseRecord) -> None:
        record.en_buffers.extend(b.raw.id for b in self.new_buffers if b.raw.show_icon)
        self.new_buffers = []

    def record_de_buffer(self, record: BaseRecord) -> None:
        for buffer in self.removed_buffers:
            if buffer.raw.show_icon and buffer.show_icon:
                record.de_buffers.append(buffer.raw.id)
            buffer.destroy()
        self.removed_buffers = []

    def record_im_buffer(self, record: BaseRecord) -> None:
        for buffer in self.resisted_buffers:
            record.im_buffers.append(buffer.raw.id)
            buffer.destroy()
        self.resisted_buffers = []


def _require(config: dict[str, Any], key: str) -> int:
    if config.get(key) is None:
        raise BattleError(f"fighter config lacks {key}")
    return int(config[key])


# -- formations --------------------------------------------------------------------------------------------------------
class Formation:
    """``CFormation``: one side's 3x3 grid; position = row * 3 + column, row 0 at the front."""

    def __init__(self, battle: Battle) -> None:
        self.battle = battle
        self.heroes: list[Fighter | None] = [None] * FORMATION_SIZE
        self.count = 0
        self.next_position = 0

    def add_hero(self, position: int, hero: Fighter) -> None:
        if not 0 <= position < FORMATION_SIZE or self.heroes[position] is not None:
            raise BattleError(f"cannot place fighter {hero.uid} at {position}")
        self.heroes[position] = hero
        self.count += 1
        hero.position = position
        hero.formation = self

    def del_hero(self, hero: Fighter) -> None:
        if self.heroes[hero.position] is not None:
            self.heroes[hero.position] = None
            self.count -= 1

    def next_hero(self) -> Fighter | None:
        if self.count == 0:
            raise BattleError("no fighter left")
        while self.next_position < FORMATION_SIZE:
            hero = self.heroes[self.next_position]
            self.next_position += 1
            if hero is not None:
                return hero
        return None

    def rewind(self) -> None:
        self.next_position = 0

    def first_same_col(self, col: int, sequence: int) -> Fighter | None:
        rows = (2, 1, 0) if sequence == SEQUENCE_DESCEND else (0, 1, 2)
        for row in rows:
            hero = self.heroes[row * 3 + col]
            if hero is not None:
                return hero
        return None

    def get_target(self, position: int, sequence: int) -> Fighter:
        """The fighter facing ``position``: the first one in the same column, else in the next columns."""
        col = position % 3
        for c in (col, *{0: (1, 2), 1: (0, 2), 2: (1, 0)}[col]):
            hero = self.first_same_col(c, sequence)
            if hero is not None:
                return hero
        raise BattleError("no target")

    def all_heroes(self, out: list[Fighter | None], offset: int) -> None:
        out[offset:offset + FORMATION_SIZE] = self.heroes

    def all_except_one(self, hero: Fighter, out: list[Fighter | None], offset: int) -> None:
        self.all_heroes(out, offset)
        for i in range(offset, offset + FORMATION_SIZE):
            if out[i] is hero:
                out[i] = None

    def same_row_heroes(self, position: int, out: list[Fighter | None]) -> None:
        row = position // 3
        for col in range(3):
            out[row * 3 + col] = self.heroes[row * 3 + col]

    def same_col_heroes(self, position: int, out: list[Fighter | None]) -> None:
        col = position % 3
        for row in range(3):
            out[row * 3 + col] = self.heroes[row * 3 + col]

    def heroes_by_matrix(self, position: int, targets: list[float], rage_coefs: list[float],
                         out: list[Fighter | None]) -> None:
        """A 5x5 matrix centred on ``position``: non-zero cells pick the fighters under them and set their damage
        and rage coefficients."""
        col, row = position % 3, position // 3
        for mcol in range(2 - col, 5 - col):
            for mrow in range(2 - row, 5 - row):
                cell = mrow * 5 + mcol
                if targets[cell] == 0.0:
                    continue
                slot = (mrow - (2 - row)) * 3 + (mcol - (2 - col))
                hero = self.heroes[slot]
                if hero is not None:
                    hero.damage_coef = targets[cell]
                    hero.rage_coef = rage_coefs[cell]
                    out[slot] = hero

    def _pick(self, better: Any) -> Fighter:
        best: Fighter | None = None
        for hero in self.heroes:
            if hero is not None and better(hero, best):
                best = hero
        if best is None:
            raise BattleError("no fighter to pick")
        return best

    def max_cost_hp_hero(self) -> Fighter:
        return self._pick(lambda h, b: b is None and h.curr_max_hp - h.curr_hp >= 0
                          or b is not None and h.curr_max_hp - h.curr_hp >= b.curr_max_hp - b.curr_hp)

    def max_hp_hero(self) -> Fighter:
        return self._pick(lambda h, b: h.curr_hp > (b.curr_hp if b is not None else 0))

    def max_rage_hero(self) -> Fighter:
        return self._pick(lambda h, b: h.curr_rage >= (b.curr_rage if b is not None else 0))

    def min_rage_hero(self) -> Fighter:
        return self._pick(lambda h, b: h.curr_rage < (b.curr_rage if b is not None else 0x7FFFFFFF))

    def min_hp_hero(self, exclude: Fighter | None) -> Fighter:
        """The ally (or enemy) with the least hp other than ``exclude``; ``exclude`` itself when alone."""
        best: Fighter | None = exclude
        lowest = 0x7FFFFFFF
        for hero in self.heroes:
            if hero is not None and hero is not exclude and hero.curr_hp < lowest:
                lowest, best = hero.curr_hp, hero
        if best is None:
            raise BattleError("no fighter to pick")
        return best


# -- the battle --------------------------------------------------------------------------------------------------------
@dataclass
class _HpCondition:
    uid: int
    percent: int
    team_id: int
    meet: bool = False


class Battle:
    """``CManager``: one fight between two formations."""

    def __init__(self, data: BattleData, rng: Rng | None = None) -> None:
        self.data = data
        self.rng = rng or Rng()
        self.team1 = Formation(self)
        self.team2 = Formation(self)
        self.attack_team: Formation | None = None
        self.defend_team: Formation | None = None
        self.running = True
        self.records: list[ActionRecord] = []
        self.heroes: list[Fighter | None] = [None] * (2 * FORMATION_SIZE)
        self.end_conditions: dict[int, _HpCondition] = {}
        self.attack_round = True
        self.last_round = DEFAULT_LAST_ROUND
        self.cur_round = 0
        self.strike_changes: list[tuple[Fighter, str, int]] = []  # EXT_STRIKE

    def run_lua(self, script: str, attacker: Fighter, defender: Fighter, skill: Skill | None) -> int:
        return lua.run(script, attacker, defender, defender.attacker, skill, defender.target)

    def end_strike(self) -> None:
        """Undo the EXT_STRIKE changes of the strike that just ended."""
        for fighter, name, data in reversed(self.strike_changes):
            setattr(fighter, name, getattr(fighter, name) - data)
        self.strike_changes = []

    def add_team(self, team: Formation, configs: Sequence[dict[str, Any]], offset: int) -> None:
        """``CBattleCommand::doHero``'s loading loop. (Pets, entries with a ``pid``, never reach the battle server:
        ``prepareBattleFormation`` drops that key.)"""
        for i, config in enumerate(configs):
            hero = Fighter(self)
            self.heroes[offset + i] = hero
            hero.init(dict(config))
            team.add_hero(hero.position, hero)

    def run(self, round_type: int, end_condition: dict[str, Any]) -> dict[str, Any]:
        """``CManager::runBattle``."""
        if "attackRound" in end_condition:
            self.last_round = int(end_condition["attackRound"])
            if not 0 < self.last_round < DEFAULT_LAST_ROUND:
                raise BattleError(f"invalid lastRound {self.last_round}")
        elif "defendRound" in end_condition:
            self.last_round = int(end_condition["defendRound"])
            if not 0 < self.last_round < DEFAULT_LAST_ROUND:
                raise BattleError(f"invalid lastRound {self.last_round}")
            self.attack_round = False
        for key, team_id in (("team1", 1), ("team2", 2)):
            for uid, percent in end_condition.get(key) or []:
                self._hero_offset(int(uid))
                self.end_conditions[int(uid)] = _HpCondition(int(uid), int(percent), team_id)
        self.apply_light_ring_skill()
        self.running = self.team1.count != 0 and self.team2.count != 0
        self.cur_round = 1
        while self.cur_round <= self.last_round and self.running:
            if round_type == ROUND_FORCE:
                self._force_round()
            else:
                self._normal_round()
            self.cur_round += 1
        self.cur_round -= 1
        return self.gen_result(self.cur_round)

    def _normal_round(self) -> None:
        self.team1.rewind()
        self.team2.rewind()
        while self.running:
            if not self.do_one_battle(self.team1, self.team2):
                break
            if not self.do_one_battle(self.team2, self.team1):
                break
        while self.running:  # the side with fighters left keeps attacking
            assert self.attack_team is not None and self.defend_team is not None
            if not self.do_one_battle(self.attack_team, self.defend_team):
                break

    def _force_round(self) -> None:
        self.team1.rewind()
        while self.running and self.do_one_battle(self.team1, self.team2):
            if not self.do_one_battle(self.team2, self.team1):
                self.team2.rewind()

    def do_one_battle(self, attack_team: Formation, defend_team: Formation) -> bool:
        attacker = attack_team.next_hero()
        if attacker is None:
            self.attack_team, self.defend_team = defend_team, attack_team
            return False
        self.execute_skill(None, attacker, defend_team, self.cur_round)
        if attack_team.count == 0 or defend_team.count == 0 or not self.running:
            self.running = False
            return False
        return True

    def apply_light_ring_skill(self) -> None:
        for hero in self.heroes:
            if hero is None:
                continue
            for skill in list(hero.light_ring_skills):
                enemy = self.team1 if hero.formation is self.team2 else self.team2
                self.execute_skill(skill, hero, enemy, 0)

    def _hero_offset(self, uid: int) -> int:
        for i, hero in enumerate(self.heroes):
            if hero is not None and hero.uid == uid:
                return i
        raise BattleError(f"no fighter {uid} for the end condition")

    def check_end_condition(self, hero: Fighter) -> bool:
        condition = self.end_conditions.get(hero.uid)
        if condition is None:
            return False
        if condition.percent < hero.curr_hp * 10000 // hero.curr_max_hp:
            return False
        condition.meet = True
        return True

    def get_skill(self, hero: Fighter) -> Skill:
        """``CManager::getSkill``: charm or chaos skill when under those, the rage skill at 100 rage, else a weighted
        pick between the physical skills and the normal attack."""
        if hero.charmed and hero.charm_skill is not None:
            return hero.charm_skill
        if hero.chaos and hero.chaos_skill is not None:
            return hero.chaos_skill
        if hero.rage_skill is not None and hero.curr_rage > 99 and not hero.silent:
            return hero.rage_skill
        weights: list[tuple[int, int]] = []
        total = 0
        for i, skill in enumerate(hero.physical_skills):
            if skill.is_enabled():
                weights.append((i, skill.raw.act_weight))
                total += skill.raw.act_weight
        if total > 9999:
            raise BattleError(f"fighter {hero.uid}: skill weights add up to {total}")
        weights.append((10, 10000 - total))
        index = battle_rand(self.rng, weights)
        if index == 10:
            assert hero.attack_skill is not None
            return hero.attack_skill
        return hero.physical_skills[index]

    def execute_skill(self, skill: Skill | None, attacker: Fighter, defend_team: Formation, round_: int) -> None:
        """``CManager::executeSkill``: one fighter's turn."""
        record: ActionRecord | None = None
        attacker.reset_damage()
        attacker.round_begin()
        if attacker.faint:
            record = ActionRecord(attacker.uid, 0, 0, round_)
            self.records.append(record)
        else:
            chosen = skill or self.get_skill(attacker)
            for part in list(chosen.children):
                if defend_team.count == 0:
                    return
                if self.check_end_condition(attacker):
                    self.running = False
                    return
                target = defend_team.get_target(attacker.position, part.target.attack_sequence)
                if record is None:
                    record = ActionRecord(attacker.uid, target.uid, chosen.raw.id, round_)
                    self.records.append(record)
                else:
                    record = record.new_child(attacker.uid, target.uid, part.raw.id, round_, True)
                if attacker.is_dead():
                    record.record_buffer(attacker)
                    return
                if part.raw.propability < rand_range(self.rng, 0, 10000):
                    break
                if not self._use_part(part, attacker, target, record):
                    return
        if defend_team.count != 0:
            attacker.round_end()
        assert record is not None
        record.record_buffer(attacker)

    def _use_part(self, part: Skill, attacker: Fighter, target: Fighter, record: ActionRecord) -> bool:
        """One part of a skill inside ``executeSkill``; False when the turn ends early."""
        targets = part.get_targets(attacker, target)
        attacker.skill_begin()
        rage = 0
        rage_changed = False
        if part.raw.type == SKILL_RAGE:
            rage += attacker.change_rage(-part.raw.rage_cost, True)
            rage_changed = True
        hit_any, defender = self._strike_all(part, attacker, targets, record, 0)
        if hit_any is None:
            return False
        attacker.skill_end()
        if hit_any and part.raw.add_rage:
            rage += attacker.change_rage(part.attacker_rage(attacker), True)
            rage_changed = True
        if rage_changed:
            record.rage = rage
            if self.check_end_condition(attacker):
                self.running = False
                return False
            if attacker.is_dead():
                record.record_buffer(attacker)
                return False
        count = sum(1 for t in targets if t is not None)
        reaction_id = record.reactions[0].reaction if count else 0
        if count == 1 and reaction_id in (REACTION_PARRY, REACTION_DODGE):
            assert defender is not None
            if defender.is_dead():
                record.reactions[0].reaction = REACTION_HIT
            else:
                record.record_buffer(attacker)
                defender.reset_damage()
                if reaction_id == REACTION_PARRY:
                    if defender.parry_skill is None:
                        record.reactions[0].reaction = REACTION_HIT
                    else:
                        self.just_execute_skill(defender.parry_skill, defender, attacker, EXECUTE_PARRY)
                elif defender.dodge_skill is not None and defender.parry_skill is not None:
                    # Original bug: a dodge counter uses the parry skill.
                    self.just_execute_skill(defender.parry_skill, defender, attacker, EXECUTE_DODGE)
        else:
            record.record_buffer(attacker)
        return True

    def _strike_all(self, part: Skill, attacker: Fighter, targets: list[Fighter | None], record: ActionRecord,
                    execute_type: int) -> tuple[bool | None, Fighter | None]:
        """Hit every target. Returns (anyone hit, the last target), or (None, _) when the turn must end."""
        defenders = [t for t in targets if t is not None]
        last = defenders[-1] if defenders else None
        attacker.victim = last.uid if len(defenders) == 1 and last is not None else 0
        coef = part.target.damage_coef_map.get(len(defenders), 1.0)
        hit_any = False
        counter = execute_type in (EXECUTE_PARRY, EXECUTE_DODGE)
        for defender in defenders:
            if not defender.can_be_target():
                raise BattleError(f"fighter {defender.uid} cannot be a target")
            defender.reset_damage()
            reaction = ReactionRecord(defender.uid)
            defender.damage_coef *= coef
            defender.attacker = attacker
            attacker.target = defender
            part.attack(attacker, defender, reaction, execute_type)
            record.reactions.append(reaction)
            if not counter:
                if reaction.reaction != REACTION_DODGE:
                    hit_any = True
                    if part.raw.add_rage:
                        rage = defender.change_rage(part.defender_rage(defender), True)
                        defender.changed_rage = rage
                        reaction.rage = rage
                        attacker.curr_skill_target_rage += rage
                    attacker.trigger(ON_HIT)
                    defender.trigger(ON_BE_HIT)
                defender.rage_coef = 1.0
            self.end_strike()
            attacker.target = None
            defender.damage_coef = 1.0
            defender.attacker = None
            reaction.record_buffer(defender)
            if self.check_end_condition(attacker) or self.check_end_condition(defender):
                self.running = False
                return None, last
            if attacker.is_dead():
                record.record_buffer(attacker)
                return None, last
        return hit_any, last

    def just_execute_skill(self, skill: Skill, attacker: Fighter, defender: Fighter | None,
                           execute_type: int) -> None:
        """``CManager::justExecuteSkill``: a counter-attack or a death skill (no rage, no turn)."""
        record: ActionRecord | None = None
        # Original bug: the "defending" team is the attacker's own side.
        team = self.team1 if attacker.formation is self.team1 else self.team2
        attacker.reset_damage()
        for part in list(skill.children):
            if attacker.is_dead():
                break
            if team.count == 0:
                return
            if self.check_end_condition(attacker):
                self.running = False
                return
            if part.raw.propability < rand_range(self.rng, 0, 10000):
                break
            target = defender or team.get_target(attacker.position, part.target.attack_sequence)
            targets = part.get_targets(attacker, target)
            if record is None:
                record = ActionRecord(attacker.uid, target.uid, skill.raw.id, self.cur_round)
                self.records.append(record)
            else:
                record = record.new_child(attacker.uid, target.uid, part.raw.id, self.cur_round, True)
            hit_any, _ = self._strike_all(part, attacker, targets, record, execute_type)
            if hit_any is None:
                return
        if record is not None:  # the original writes through a null record here (harmless when nothing is pending)
            record.record_buffer(attacker)

    # results (CManager::genResult)
    def calc_appraisal(self, round_: int) -> str:
        winner = 0
        for uid in sorted(self.end_conditions):
            condition = self.end_conditions[uid]
            if condition.meet:
                winner = 2 if condition.team_id == 1 else 1
        if winner == 0:
            if self.team1.count and self.team2.count:
                winner = 2 if self.attack_round else 1  # out of rounds: the defender holds
            else:
                winner = 2 if self.team1.count == 0 else 1
        max_hp = sum(h.max_hp for h in self.heroes[:FORMATION_SIZE] if h is not None)
        cur_hp = sum(h.curr_hp for h in self.heroes[:FORMATION_SIZE] if h is not None)
        if max_hp < 1:
            raise BattleError("team1 has no hp")
        cost = (max_hp - cur_hp) * 100 // max_hp
        if winner == 2:
            return "F"
        for grade, rounds, percent in (("SSS", 5, 6), ("SS", 7, 11), ("S", 9, 16), ("A", 10, 21), ("B", 11, 31),
                                       ("C", 12, 41)):
            if round_ < rounds or cost < percent:
                return grade
        return "D"

    @staticmethod
    def _server_team(heroes: Sequence[Fighter | None]) -> list[dict[str, int]]:
        return [{"hid": h.uid, "hp": h.curr_hp, "costHp": h.origin_hp - h.curr_hp} for h in heroes if h is not None]

    def gen_result(self, round_: int) -> dict[str, Any]:
        appraisal = self.calc_appraisal(round_)
        return {
            "server": {
                "round": round_,
                "team1": self._server_team(self.heroes[:FORMATION_SIZE]),
                "team2": self._server_team(self.heroes[FORMATION_SIZE:]),
                "appraisal": appraisal,
            },
            "client": {"battle": [r.to_amf() for r in self.records], "appraisal": appraisal},
        }


def do_hero(data: BattleData, team1: Sequence[dict[str, Any]], team2: Sequence[dict[str, Any]], round_type: int,
            end_condition: dict[str, Any], rng: Rng | None = None) -> dict[str, Any]:
    """``CBattleCommand::doHero``: run a fight and return ``{"server": ..., "client": ...}``."""
    battle = Battle(data, rng)
    battle.add_team(battle.team1, team1, 0)
    battle.add_team(battle.team2, team2, FORMATION_SIZE)
    return battle.run(round_type, end_condition)
