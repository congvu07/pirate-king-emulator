"""Devil-fruit and element skills that ``skill.csv`` lacks, rebuilt from the GM tool's design lines.

176 fruits and elements of this repack name 1,081 skills that ``battle/data/skill.csv`` does not have (the original
battle server never loaded that file, so nobody noticed). The GM tool's ``www/_admincp_v4/config/skill.xml`` still
has every skill's design line (``modelName``)::

    狐狸形态0,普通技能,物理攻击,敌方单体,物理伤害,5率1回1级麻痹,,00气,,,,,1000，
    name     kind     category target   damage   effect          rage      trigger weight

and the client's ``buffer.xml`` (copy in ``toolCompareXmls/XMLS-CN``) names the buffer behind most effects, with the
id the client shows icons for. Neither says what a buffer *does*, so this module builds each missing skill:

* an attack (``物理攻击``) copies an existing skill of the same shape (kind, target, damage, rage) and takes its
  trigger weight and effect buffers from the design line. The effect is an existing buffer when one has that name
  (**faithful**), else a copy of its closest sibling in the buffer grid with the chance and rounds the name gives;
* a passive (``被动技能``) gets buffers built from the item's description (values interpolated from level 0 to 10),
  using four effects the original engine does not have (``engine.EXT_*``). These are **guessed**.

``rebuild`` adds the skills and buffers to a loaded ``BattleData`` (the files are not changed) and returns what it
built, with each skill's status. ``python -m pirate_king_server.battle.rebuilt [game_root]`` prints that list.
"""

from __future__ import annotations

import collections
import logging
import re
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .data import BattleData, RawBuffer, RawSkill, to_weights
from .engine import (
    COVER_ADD,
    COVER_REPLACE,
    EXT_IMMUNE_STATUS,
    EXT_ON_TARGET,
    EXT_REVIVE,
    EXT_STRIKE,
    LAST_EFFECT_COUNT,
    LAST_FOREVER,
    LAST_ROUNDS,
    ON_BE_HIT,
    ON_BE_PHYSICAL_ATTACKED,
    ON_BE_RAGE_ATTACKED,
    ON_HIT,
    ON_INSTANT,
    ON_KILL,
    ON_PHYSICAL_ATTACK,
    ON_RAGE_ATTACK,
    ON_SKILL_BEGIN,
)

log = logging.getLogger(__name__)

#: Relative to the GM tool's config folder (``www/_admincp_v4/config``).
SKILL_XML = Path("skill.xml")
BUFFER_XML = Path("toolCompareXmls/XMLS-CN/buffer.xml")

FAITHFUL, GUESSED = "faithful", "guessed"

#: Status kinds a fruit can make its owner immune to (``BattleData.status_kinds``; ``EXT_IMMUNE_STATUS``'s data).
STUN, PETRIFY, FREEZE, PARALYSIS, CHARM, CHAOS, SILENCE, SEAL_HEALING, POISON, WEAKNESS = range(1, 11)
_KIND_NAMES = {"眩晕": STUN, "石化": PETRIFY, "冰冻": FREEZE, "麻痹": PARALYSIS, "魅惑": CHARM, "混乱": CHAOS,
               "沉默": SILENCE, "封印治疗": SEAL_HEALING, "毒": POISON, "脱力": WEAKNESS}
#: Effect id -> status kind (effect 1, "faint", is told apart by the buffer's name).
_EFFECT_KINDS = {0x32: CHARM, 0x31: CHAOS, 2: SILENCE, 65: SEAL_HEALING, 0x33: POISON, 7: WEAKNESS}

# Damage modifier effects (``engine._EFFECT_FIELDS``), per 1/10000.
_MOD_PHYSICAL_ATTACK, _MOD_PHYSICAL_DEFEND, _MOD_RAGE_ATTACK, _MOD_RAGE_DEFEND = 0x39, 0x3A, 0x3B, 0x3C
_ABS_ATTACK_RATIO, _ABS_DEFEND_RATIO, _ABSOLUTE_ATTACK = 0x3F, 0x40, 0x2D
_EFFECT_FAINT, _EFFECT_KILL_IMMUNE, _EFFECT_HP, _EFFECT_RAGE, _EFFECT_SELF_BUFFER, _EFFECT_ATTACKER_BUFFER = (
    1, 4, 9, 0x1C, 0x34, 0x48)
_PHYS_DEF_ADD, _KILL_DEF_ADD, _MAGIC_DEF_ADD = 0x17, 0x19, 0x1B
_EFFECT_MAX_HP = 8

#: Ids for helper buffers the client has no entry for (never shown: no icon).
_HELPER_BASE = 9_000_000


# -- design lines --------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Design:
    kind: str  # 普通技能 / 怒气技能
    category: str  # 物理攻击 / 被动技能 / 光环技能 / ...
    target: str
    damage: str
    effect: str
    rage: str
    weight: int | None

    @classmethod
    def parse(cls, line: str) -> Design:
        fields = [f.strip() for f in line.replace("，", ",").split(",")] + [""] * 13
        numbers = [f for f in fields[8:13] if f.isdigit()]
        weight = int(numbers[-1]) if numbers else None
        return cls(fields[1], fields[2], fields[3], fields[4], fields[5], fields[7], weight)

    def shape(self) -> tuple[str, str, str, str, str]:
        return self.kind, self.category, self.target, self.damage, self.rage


def _attributes(tag: str) -> dict[str, str]:
    return dict(re.findall(r'(\w+)="([^"]*)"', tag))


def read_designs(path: Path) -> dict[int, Design]:
    text = path.read_text(encoding="utf-8")
    return {int(m.group(1)): Design.parse(m.group(2))
            for m in re.finditer(r'<skill id="(\d+)" modelName="([^"]*)"', text)}


@dataclass(frozen=True, slots=True)
class ClientBuffer:
    name: str
    icon: bool


def read_client_buffers(path: Path) -> dict[int, ClientBuffer]:
    text = path.read_text(encoding="utf-8")
    out = {}
    for m in re.finditer(r'<buffer id="(\d+)" ([^>]*?)/?>', text):
        a = _attributes(m.group(2))
        out[int(m.group(1))] = ClientBuffer(a.get("modelName", ""), bool(a.get("icon")))
    return out


# -- what was built ------------------------------------------------------------------------------------------------
@dataclass(slots=True)
class Rebuilt:
    skill_id: int
    effect: str
    status: str  # FAITHFUL / GUESSED
    note: str


@dataclass(slots=True)
class Report:
    skills: list[Rebuilt] = field(default_factory=list)
    buffers: int = 0

    def count(self, status: str) -> int:
        return sum(1 for s in self.skills if s.status == status)


# -- the builder ---------------------------------------------------------------------------------------------------
def _level(effect: str) -> int:
    m = re.search(r"(\d+)级", effect) or re.search(r"(\d+)$", effect)
    return min(int(m.group(1)), 10) if m else 0


def _lerp(low: float, high: float, level: int) -> float:
    return low + (high - low) * level / 10


def _pct(value: float) -> int:
    """A percentage as the engine's 1/10000 units."""
    return round(value * 100)


def _hp_lost_steps(per: float) -> str:
    """Lua: whole ``per``-percent steps of the receiver's hp lost (``x - x % 1`` is floor)."""
    lost = f"(1-attacker.currHp/attacker.currMaxHp)*{100 / per:g}"
    return f"({lost}-({lost})%1)"


class _Builder:
    def __init__(self, data: BattleData, designs: dict[int, Design], client: dict[int, ClientBuffer]) -> None:
        self.data = data
        self.designs = designs
        self.client = client
        self.client_by_name: dict[str, int] = {}
        for buffer_id, info in sorted(client.items()):
            self.client_by_name.setdefault(info.name, buffer_id)
        self.next_helper = _HELPER_BASE
        self.report = Report()
        self._passive_donor = self._find_passive_donor()
        self._targets = self._target_map()

    # buffers
    def new_buffer(self, name: str | None, *, effect: int, data: str = "", trigger: int = ON_INSTANT,
                   removal: int = LAST_FOREVER, count: int = 1, rounds: int = 1, chance: int = 10000,
                   cover: int = COVER_REPLACE) -> int:
        """A buffer under the client's id for ``name`` when the client has one (and it is free), else a helper id."""
        buffer_id = self.client_by_name.get(name) if name else None
        if buffer_id is None or buffer_id in self.data.buffers:
            buffer_id = self.next_helper
            self.next_helper += 1
        icon = buffer_id < _HELPER_BASE and self.client[buffer_id].icon
        self.data.buffers[buffer_id] = RawBuffer(
            id=buffer_id, show_icon=icon, probability=chance, en_buffer_condition=trigger, effect_id=effect,
            data=data, cover_type=cover, de_buffer_condition=removal, effect_count=count,
            last_weight=to_weights(f"{rounds}|10000") if removal == LAST_ROUNDS else [])
        self.report.buffers += 1
        return buffer_id

    def existing_buffer(self, name: str) -> int | None:
        buffer_id = self.client_by_name.get(name)
        return buffer_id if buffer_id is not None and buffer_id in self.data.buffers else None

    def copy_buffer(self, donor: int, name: str, **changes: object) -> int:
        buffer_id = self.client_by_name.get(name)
        if buffer_id is None or buffer_id in self.data.buffers:
            buffer_id = self.next_helper
            self.next_helper += 1
        self.data.buffers[buffer_id] = replace(self.data.buffers[donor], id=buffer_id, **changes)  # type: ignore[arg-type]
        self.report.buffers += 1
        return buffer_id

    # skills
    def _find_passive_donor(self) -> RawSkill:
        for skill_id, design in self.designs.items():
            skill = self.data.skills.get(skill_id)
            if skill is not None and skill.type == 3 and design.category == "被动技能" and design.target == "目标自己":
                return skill
        raise LookupError("no passive skill to copy")

    def _target_map(self) -> dict[str, int]:
        votes: dict[str, collections.Counter[int]] = collections.defaultdict(collections.Counter)
        for skill_id, design in self.designs.items():
            skill = self.data.skills.get(skill_id)
            if skill is not None:
                votes[design.target][skill.target_id] += 1
        return {name: counter.most_common(1)[0][0] for name, counter in votes.items()}

    def add(self, skill_id: int, skill: RawSkill, effect: str, status: str, note: str) -> None:
        self.data.skills[skill_id] = skill
        self.report.skills.append(Rebuilt(skill_id, effect, status, note))

    def passive(self, skill_id: int, design: Design, buffers: list[int], status: str, note: str) -> None:
        skill = replace(self._passive_donor, id=skill_id, add_buffers=buffers, del_buffers=[], composite_ids=[])
        self.add(skill_id, skill, design.effect, status, note)

    def attack(self, skill_id: int, design: Design) -> None:
        donor, exact = self._attack_donor(design)
        if donor is None:
            log.warning("skill %s: no attack of shape %s to copy, left out", skill_id, design.shape())
            return
        buffers, status, note = self.attack_effect(design.effect)
        skill = replace(donor, id=skill_id, add_buffers=buffers, del_buffers=[], composite_ids=[],
                        target_id=self._targets.get(design.target, donor.target_id),
                        act_weight=design.weight if design.weight is not None else donor.act_weight)
        if not exact:
            note = f"{note}; copied a skill with another target" if note else "copied a skill with another target"
        self.add(skill_id, skill, design.effect, status, note)

    def _attack_donor(self, design: Design) -> tuple[RawSkill | None, bool]:
        loose = None
        for skill_id, other in self.designs.items():
            skill = self.data.skills.get(skill_id)
            if skill is None or skill.composite_ids:
                continue
            if other.shape() == design.shape():
                return skill, True
            if loose is None and (other.kind, other.category, other.damage, other.rage) == (
                    design.kind, design.category, design.damage, design.rage):
                loose = skill
        return loose, False

    # attack effects
    def attack_effect(self, effect: str) -> tuple[list[int], str, str]:
        if effect in ("", "1234"):
            return [], FAITHFUL, ""
        found = self.existing_buffer(effect)
        if found is not None:
            return [found], FAITHFUL, ""
        m = re.fullmatch(r"(\d+(?:\.\d+)?)率(\d+)回(?:\d+级)?(必杀|魔法)?(剧毒|灼烧)", effect)
        if m:
            return [self._dot(effect, float(m.group(1)), int(m.group(2)), m.group(3) or "", m.group(4))], FAITHFUL, \
                "buffer copied from its grid sibling"
        m = re.fullmatch(r"(\d+(?:\.\d+)?)率(\d+)回(?:\d+级)?麻痹", effect)
        if m:
            # 罗级麻痹1级 (buffer 1921), the table's only paralysis, is a faint: the engine has no "no normal attack".
            buffer = self.copy_buffer(1921, effect, probability=round(float(m.group(1)) * 2000),
                                      last_weight=to_weights(f"{m.group(2)}|10000"))
            return [buffer], GUESSED, "paralysis is a faint, as the table's own paralysis buffer"
        if re.fullmatch(r"天马蜘蛛\d+级眩晕", effect):
            buffer = self.new_buffer(effect, effect=_EFFECT_FAINT, removal=LAST_ROUNDS, rounds=1)
            return [buffer], GUESSED, "stuns every target hit for 1 round"
        if re.fullmatch(r"碎裂催眠果实\d+级降怒", effect):
            buffer = self.new_buffer(effect, effect=_EFFECT_RAGE, data="data=-35", removal=LAST_EFFECT_COUNT,
                                     chance=5000)
            return [buffer], GUESSED, "50% chance to take 35 rage (the chance is not given)"
        log.warning("attack effect %r unknown, the skill has none", effect)
        return [], GUESSED, "effect unknown, left out"

    def _dot(self, name: str, chance: float, rounds: int, attack: str, kind: str) -> int:
        """Poison and burn by the grid: ``{chance}率{rounds}回1级{attack}{kind}``, copied from the nearest one."""
        best: tuple[int, int] | None = None
        for buffer_id, info in self.client.items():
            if buffer_id not in self.data.buffers:
                continue
            m = re.fullmatch(r"(\d+)率(\d+)回1级" + attack + kind, info.name)
            if m:
                score = abs(int(m.group(2)) - rounds) * 10 + abs(int(m.group(1)) - 5)
                if best is None or score < best[0]:
                    best = (score, buffer_id)
        if best is None:
            raise LookupError(f"no buffer like {name}")
        return self.copy_buffer(best[1], name, probability=round(chance * 2000),
                                last_weight=to_weights(f"{rounds}|10000"))

    # passive effects
    def strike(self, name: str | None, triggers: list[int], field_effect: int, data: str, count: int = 0) -> list[int]:
        """A per-strike modifier on each trigger: for the first ``count`` times, or always (``count`` 0)."""
        out = []
        for trigger in triggers:
            removal = LAST_EFFECT_COUNT if count else LAST_FOREVER
            out.append(self.new_buffer(name, effect=EXT_STRIKE | field_effect, data=data, trigger=trigger,
                                       removal=removal, count=max(count, 1)))
            name = None
        return out

    def first_hits_reduced(self, percent: float, times: int = 2) -> list[int]:
        """Damage taken from the first ``times`` normal and rage attacks reduced by ``percent``."""
        return (self.strike(None, [ON_BE_PHYSICAL_ATTACKED], _MOD_PHYSICAL_DEFEND, f"data={_pct(percent)}", times)
                + self.strike(None, [ON_BE_RAGE_ATTACKED], _MOD_RAGE_DEFEND, f"data={_pct(percent)}", times))

    def immunity(self, name: str | None, kind: int, rounds: int, chance: int) -> int:
        return self.new_buffer(name, effect=EXT_IMMUNE_STATUS, data=f"data={kind}", removal=LAST_ROUNDS,
                               rounds=rounds, chance=chance)

    def on_target(self, name: str | None, child: int, trigger: int = ON_HIT) -> int:
        return self.new_buffer(name, effect=EXT_ON_TARGET, data=f"data={child}", trigger=trigger)


def _kind(word: str) -> int:
    for name, kind in _KIND_NAMES.items():
        if name in word:
            return kind
    raise LookupError(word)


Family = Callable[[_Builder, str, int], list[int]]


def _first(triggers: list[int], effect: int, low: float, high: float, times: int = 1) -> Family:
    return lambda b, name, lv: b.strike(name, triggers, effect, f"data={_pct(_lerp(low, high, lv))}", times)


def _when(triggers: list[int], effect: int, low: float, high: float, cond: str) -> Family:
    return lambda b, name, lv: b.strike(name, triggers, effect,
                                        f"if {cond} then data={_pct(_lerp(low, high, lv))} end")


def _per_hp_lost(triggers: list[int], effect: int, per: float, low: float, high: float) -> Family:
    return lambda b, name, lv: b.strike(name, triggers, effect,
                                        f"data={_hp_lost_steps(per)}*{_pct(_lerp(low, high, lv))}")


def _on_kill(effect: int, expr: Callable[[int], str]) -> Family:
    return lambda b, name, lv: [b.new_buffer(name, effect=effect, data=f"data={expr(lv)}", trigger=ON_KILL)]


_ATTACKS = [ON_PHYSICAL_ATTACK, ON_RAGE_ATTACK]
_ATTACKED = [ON_BE_PHYSICAL_ATTACKED, ON_BE_RAGE_ATTACKED]


def _fruit_immunity(b: _Builder, name: str, lv: int) -> list[int]:
    """免疫X果实N级效果: immune to X in round 1, in round 2 by 10% a level; first 2+2 hits taken -20%..-35%."""
    kind = _kind(name.removeprefix("免疫"))
    out = [b.immunity(None, kind, 1, 10000)]
    if lv:
        out.append(b.immunity(None, kind, 2, lv * 1000))
    return out + b.first_hits_reduced(_lerp(20, 35, lv))


def _chance_immunity(b: _Builder, name: str, lv: int) -> list[int]:
    m = re.fullmatch(r"(\d+(?:\.\d+)?)率免疫(.+?)(\d+)回合", name)
    assert m
    return [b.immunity(name, _kind(m.group(2)), int(m.group(3)), round(float(m.group(1)) * 1000))]


def _first_round_immunity(b: _Builder, name: str, lv: int) -> list[int]:
    m = re.fullmatch(r"首回合免疫(.+?)次回合(\d+)率免疫.+", name)
    assert m
    kind = _kind(m.group(1))
    return [b.immunity(name, kind, 1, 10000), b.immunity(None, kind, 2, int(m.group(2)) * 1000)]


def _armour_break(b: _Builder, name: str, lv: int) -> list[int]:
    """破甲果实1号: hits lower the target's defences; lifesteal on weakened or burning targets; first hits reduced."""
    out = []
    for i, effect in enumerate((_PHYS_DEF_ADD, _KILL_DEF_ADD, _MAGIC_DEF_ADD), 1):
        child = b.new_buffer(f"破甲果实1号1级破甲{i}", effect=effect, data="data=-1000", removal=LAST_ROUNDS, rounds=2)
        out.append(b.on_target(None, child))
    steal = _pct(_lerp(10, 30, lv)) / 10000
    out.append(b.new_buffer(f"破甲果实1号脱力吸血{lv}级", effect=_EFFECT_HP, trigger=ON_HIT,
                            data=f"if target.stopAddRage==1 or target.burning>0 then "
                                 f"data=target.currCalculatedDamage*{steal:g} end"))
    return out + b.first_hits_reduced(_lerp(20, 35, lv))


def _lucci(b: _Builder, name: str, lv: int) -> list[int]:
    """路奇: hits stun 5%..15% of the time for 1 round; hitting a stunned target heals that share of own hp."""
    share = _lerp(5, 15, lv)
    stun = b.new_buffer(None, effect=_EFFECT_FAINT, removal=LAST_ROUNDS, rounds=1, chance=_pct(share))
    heal = b.new_buffer(None, effect=_EFFECT_HP, trigger=ON_HIT,
                        data=f"if target.faint==1 then data=attacker.currHp*{share / 100:g} end")
    return [b.on_target(name, stun), heal]


def _smoke(b: _Builder, name: str, lv: int) -> list[int]:
    """罗修罗 (Moku Moku): every hit stuns 20% of the time for 1 round; immune to stun."""
    stun = b.new_buffer(None, effect=_EFFECT_FAINT, removal=LAST_ROUNDS, rounds=1, chance=2000)
    return [b.on_target(name, stun), b.immunity(None, STUN, 999, 10000)]


def _golden_monkey(b: _Builder, name: str, lv: int) -> list[int]:
    """金猴: a rage attack has 20%..40% chance to raise all damage 20%..30% for 2 rounds."""
    child = b.new_buffer(None, effect=_ABS_ATTACK_RATIO, data=f"data={_pct(_lerp(20, 30, lv))}",
                         removal=LAST_ROUNDS, rounds=2, chance=_pct(_lerp(20, 40, lv)))
    return [b.new_buffer(name, effect=_EFFECT_SELF_BUFFER, data=f"data={child}", trigger=ON_RAGE_ATTACK)]


def _revenge_mark(b: _Builder, name: str, lv: int) -> list[int]:
    """复仇 (mark): whoever hits the owner takes 10%..20% more damage (from everyone: no per-owner marks)."""
    child = b.new_buffer(name.replace("母状态", "子状态"), effect=_ABS_DEFEND_RATIO,
                         data=f"data=-{_pct(_lerp(10, 20, lv))}")
    return [b.new_buffer(name, effect=_EFFECT_ATTACKER_BUFFER, data=f"data={child}", trigger=ON_BE_HIT)]


def _revenge_guard(b: _Builder, name: str, lv: int) -> list[int]:
    """复仇 (guard): each of the first 2 hits taken reduces later damage taken by 5%..15%."""
    child = b.new_buffer(None, effect=_ABS_DEFEND_RATIO, data=f"data={_pct(_lerp(5, 15, lv))}", cover=COVER_ADD)
    return [b.new_buffer(name, effect=_EFFECT_SELF_BUFFER, data=f"data={child}", trigger=ON_BE_HIT,
                         removal=LAST_EFFECT_COUNT, count=2)]


def _revive(b: _Builder, name: str, lv: int) -> list[int]:
    m = re.fullmatch(r"重生(\d+)回(\d+)%血", name)
    times, percent = (int(m.group(1)), int(m.group(2))) if m else (1_000_000, 100)
    return [b.new_buffer(name, effect=EXT_REVIVE, data=f"data=attacker.currMaxHp*{percent / 100:g}",
                         count=times)]


def _wind_ball(b: _Builder, name: str, lv: int) -> list[int]:
    """风元素球增加生命上限N级 (an element aura on its owner): max hp +N x 0.1%, filled."""
    m = re.search(r"(\d+)级", name)
    share = int(m.group(1)) / 1000 if m else 0
    return [b.new_buffer(name, effect=_EFFECT_MAX_HP, data=f"data=attacker.currMaxHp*{share:g}"),
            b.new_buffer(None, effect=_EFFECT_HP, data=f"data=attacker.currMaxHp*{share:g}")]


def _nothing(b: _Builder, name: str, lv: int) -> list[int]:
    return []


#: Passive effect families: name pattern -> (builder, note). Values come from the items' descriptions.
_FAMILIES: list[tuple[str, Family, str]] = [
    (r"猫头鹰形态第一次伤害加深\d+级", _first([ON_RAGE_ATTACK], _MOD_RAGE_ATTACK, 5, 6),
     "first rage attack +5%..6%"),
    (r"强腕果实第一次伤害加深\d+级", _first([ON_SKILL_BEGIN], _ABS_ATTACK_RATIO, 4, 5), "first attack +4%..5%"),
    (r"灰兔形态第一次受伤减少\d+级", _first([ON_BE_PHYSICAL_ATTACKED], _MOD_PHYSICAL_DEFEND, 5, 6),
     "first normal attack taken -5%..6%"),
    (r"音速果实第一次受伤减少\d+级", _first([ON_BE_RAGE_ATTACKED], _MOD_RAGE_DEFEND, 5, 6),
     "first rage attack taken -5%..6%"),
    (r"鹌鹑形态第一次伤害加深\d+级", _first([ON_PHYSICAL_ATTACK], _MOD_PHYSICAL_ATTACK, 7.5, 9),
     "first normal attack +7.5%..9%"),
    (r"气泡果实第一次伤害加深\d+级", _first([ON_RAGE_ATTACK], _MOD_RAGE_ATTACK, 7.5, 9),
     "first rage attack +7.5%..9%"),
    (r"风车形态第一次受伤减少\d+级", _first([ON_BE_PHYSICAL_ATTACKED], _MOD_PHYSICAL_DEFEND, 10, 12),
     "first normal attack taken -10%..12%"),
    (r"香菇果实第一次受伤减少\d+级", _first([ON_BE_RAGE_ATTACKED], _MOD_RAGE_DEFEND, 10, 12),
     "first rage attack taken -10%..12%"),
    (r"蟋蟀形态第一次伤害加深\d+级", _first([ON_SKILL_BEGIN], _ABS_ATTACK_RATIO, 20, 40), "first attack +20%..40%"),
    (r"狮鹫果实前两次伤害加深\d+级", _first([ON_SKILL_BEGIN], _ABS_ATTACK_RATIO, 30, 60), "first attack +30%..60%"),
    (r"停止果实前两次受伤减少\d+级", lambda b, n, lv: b.first_hits_reduced(_lerp(15, 30, lv)),
     "first 2 normal and 2 rage attacks taken -15%..30%"),
    (r"雪怪果实前三次伤害减少\d+级", lambda b, n, lv: b.first_hits_reduced(_lerp(25, 50, lv)),
     "first 2 normal and 2 rage attacks taken -25%..50% (the description says 2, the name 3)"),
    (r"骨头果实伤害加深\d+级", _when([ON_PHYSICAL_ATTACK], _MOD_PHYSICAL_ATTACK, 5, 6, "target.currRage>=75"),
     "normal attacks +5%..6% on targets with 75+ rage"),
    (r"心情果实伤害加深\d+级", _when([ON_RAGE_ATTACK], _MOD_RAGE_ATTACK, 5, 6, "target.currRage>=75"),
     "rage attacks +5%..6% on targets with 75+ rage"),
    (r"蝙蝠形态伤害加深\d+级", _when([ON_PHYSICAL_ATTACK], _MOD_PHYSICAL_ATTACK, 5, 6,
                                    "target.currHp*2<=target.currMaxHp"),
     "normal attacks +5%..6% on targets at half hp or less"),
    (r"跳跃果实伤害加深\d+级", _when([ON_RAGE_ATTACK], _MOD_RAGE_ATTACK, 5, 6, "target.currHp*2<=target.currMaxHp"),
     "rage attacks +5%..6% on targets at half hp or less"),
    (r"鹦鹉形态伤害加深\d+级", _per_hp_lost([ON_PHYSICAL_ATTACK], _MOD_PHYSICAL_ATTACK, 10, 0.25, 0.3),
     "normal attacks +0.25%..0.3% per 10% hp lost"),
    (r"雀蜂形态伤害加深\d+级", _per_hp_lost([ON_RAGE_ATTACK], _MOD_RAGE_ATTACK, 10, 0.25, 0.3),
     "rage attacks +0.25%..0.3% per 10% hp lost"),
    (r"螳螂形态血魔\d+级", _per_hp_lost(_ATTACKS, _ABS_ATTACK_RATIO, 10, 0.5, 1),
     "all damage +0.5%..1% per 10% hp lost"),
    (r"反弹果实攻击血魔\d+级", _per_hp_lost(_ATTACKS, _ABS_ATTACK_RATIO, 1, 0.1, 0.2),
     "all damage +0.1%..0.2% per 1% hp lost"),
    (r"三叶虫果实防御血魔\d+级", _per_hp_lost(_ATTACKED, _ABS_DEFEND_RATIO, 1, 0.3, 0.5),
     "damage taken -0.3%..0.5% per 1% hp lost"),
    (r"龙马果实伤害减少\d+级", _when(_ATTACKED, _ABS_DEFEND_RATIO, 10, 20, "attacker.currHp<curAttacker.currHp"),
     "damage taken -10%..20% from attackers with more hp"),
    (r"羊羊果实伤害减少\d+级", _when(_ATTACKED, _ABS_DEFEND_RATIO, 10, 20, "attacker.currRage<curAttacker.currRage"),
     "damage taken -10%..20% from attackers with more rage"),
    (r"雄鹰果实伤害加深\d+级", lambda b, n, lv: b.strike(
        n, _ATTACKS, _ABS_ATTACK_RATIO,
        f"if target.currRage<{_lerp(30, 70, lv):g} then data={_pct(_lerp(20, 40, lv))} end"),
     "attacks +20%..40% on targets under 30..70 rage"),
    (r"黑洞果实\d+级扣血新", lambda b, n, lv: b.strike(
        n, _ATTACKS, _ABSOLUTE_ATTACK,
        f"if target.currHp<target.currMaxHp*{_lerp(10, 20, lv) / 100:g} then data=target.currHp end"),
     "a target under 10%..20% hp takes its current hp as extra damage"),
    (r"吸血鬼\d+级", _on_kill(_EFFECT_HP, lambda lv: f"attacker.currMaxHp*{_lerp(3, 3.6, lv) / 100:g}"),
     "a kill heals 3%..3.6% of max hp"),
    (r"大吸血鬼\d+级", _on_kill(_EFFECT_HP, lambda lv: f"attacker.currMaxHp*{_lerp(5, 15, lv) / 100:g}"),
     "a kill heals 5%..15% of max hp"),
    (r"神吸血鬼\d+级", _on_kill(_EFFECT_HP, lambda lv: f"attacker.currMaxHp*{_lerp(15, 25, lv) / 100:g}"),
     "a kill heals 15%..25% of max hp"),
    (r"吸怒鬼\d+级", _on_kill(_EFFECT_RAGE, lambda lv: f"{_lerp(15, 25, lv):g}"), "a kill gives 15..25 rage"),
    (r"狼獾吸血\d+级", lambda b, n, lv: [b.new_buffer(
        n, effect=_EFFECT_HP, trigger=ON_HIT,
        data=f"if attacker.rageBeforeSkill>attacker.currRage and target.currRage>=75 then "
             f"data=target.currCalculatedDamage*{_lerp(10, 20, lv) / 100:g} end")],
     "rage attacks on targets with 75+ rage heal 10%..20% of the damage"),
    (r"免疫.+果实\d+级效果", _fruit_immunity,
     "immune in round 1 (round 2: 10% a level); first 2 normal and 2 rage attacks taken -20%..35%"),
    (r"[\d.]+率免疫.+\d+回合", _chance_immunity, "immune for the rounds named, chance 10% per 率"),
    (r"首回合免疫.+次回合\d+率免疫.+", _first_round_immunity, "immune in round 1, round 2 at 10% per 率"),
    (r"盾牌果实必杀免疫", lambda b, n, lv: [b.new_buffer(n, effect=_EFFECT_KILL_IMMUNE, removal=LAST_ROUNDS,
                                                         rounds=2)], "immune to kill damage for 2 rounds"),
    (r"破甲果实1号\d+级效果", _armour_break,
     "hits lower defences 10% for 2 rounds; 10%..30% lifesteal on weakened or burning targets; first hits reduced"),
    (r"路奇霸气一进果实\d+级眩晕", _lucci, "hits stun 5%..15%; heal that share of hp when hitting a stunned target"),
    (r"罗修罗天赋条件麻痹", _smoke, "hits stun 20% for 1 round; immune to stun"),
    (r"金猴果实怒气攻击概率加伤\d+", _golden_monkey, "rage attacks: 20%..40% chance of +20%..30% damage, 2 rounds"),
    (r"复仇果实伤害加深母状态\d+级", _revenge_mark, "attackers take 10%..20% more damage"),
    (r"复仇果实免伤母状态\d+级", _revenge_guard, "the first 2 hits taken each give -5%..15% damage taken"),
    (r"重生\d+回\d+%血|永久重生", _revive, "revives with the hp share named"),
    (r"风元素球增加生命上限\d+级", _wind_ball, "max hp +0.1% a level (no value given)"),
    (r"自残专用|免疫盾牌果实效果|.+天赋晋升\d+级.+", _nothing, "a test fruit with no description: no effect"),
]


def _passive(b: _Builder, skill_id: int, design: Design) -> None:
    found = b.existing_buffer(design.effect)
    if found is not None:
        b.passive(skill_id, design, [found], FAITHFUL, "")
        return
    for pattern, family, note in _FAMILIES:
        if re.fullmatch(pattern, design.effect):
            b.passive(skill_id, design, family(b, design.effect, _level(design.effect)), GUESSED, note)
            return
    log.warning("skill %s: passive effect %r unknown, no effect", skill_id, design.effect)
    b.passive(skill_id, design, [], GUESSED, "effect unknown: no effect")


def _status_kinds(data: BattleData, client: dict[int, ClientBuffer]) -> dict[int, int]:
    kinds = {}
    for buffer_id, buffer in data.buffers.items():
        if buffer.effect_id == _EFFECT_FAINT:
            name = client[buffer_id].name if buffer_id in client else ""
            kinds[buffer_id] = next((k for w, k in _KIND_NAMES.items() if w in name and k in (PETRIFY, FREEZE,
                                                                                               PARALYSIS)), STUN)
        elif buffer.effect_id in _EFFECT_KINDS:
            kinds[buffer_id] = _EFFECT_KINDS[buffer.effect_id]
    return kinds


def rebuild(data: BattleData, config_dir: Path, wanted: set[int] | None = None) -> Report:
    """Add the skills of ``skill.xml`` that ``data`` lacks (those in ``wanted``, or all the fruits and elements
    use when None) and the buffers they need."""
    designs = read_designs(config_dir / SKILL_XML)
    client = read_client_buffers(config_dir / BUFFER_XML)
    b = _Builder(data, designs, client)
    for skill_id in sorted(wanted if wanted is not None else designs):
        if skill_id in data.skills or skill_id not in designs:
            continue
        design = designs[skill_id]
        if design.category == "物理攻击":
            b.attack(skill_id, design)
        elif design.category in ("被动技能", "光环技能"):
            _passive(b, skill_id, design)
    data.status_kinds.update(_status_kinds(data, client))
    return b.report


def fruit_skill_ids(items: Mapping[int, Mapping[str, Any]]) -> set[int]:
    """Every skill the ITEMS table's devil fruits (``daimonapple_skills``) and elements (``element_skill``) give."""
    out: set[int] = set()

    def walk(value: Any) -> None:
        if isinstance(value, Mapping):
            for v in value.values():
                walk(v)
        elif isinstance(value, (list, tuple)):
            for v in value:
                walk(v)
        elif isinstance(value, int) and value > 0:
            out.add(value)
        elif isinstance(value, str) and value.isdigit() and int(value) > 0:
            out.add(int(value))

    for row in items.values():
        for key in ("daimonapple_skills", "element_skill"):
            walk(row.get(key))
    return out


def load_with_fruits(game_root: Path, items: Mapping[int, Mapping[str, Any]]) -> BattleData:
    """The battle tables plus the rebuilt skills of every fruit and element (none when the GM tool's files are
    missing)."""
    data = BattleData.load(game_root / "battle" / "data")
    config_dir = game_root / "www" / "_admincp_v4" / "config"
    if not (config_dir / SKILL_XML).is_file() or not (config_dir / BUFFER_XML).is_file():
        log.warning("%s lacks skill.xml or buffer.xml: fruit skills missing from skill.csv stay out", config_dir)
        return data
    report = rebuild(data, config_dir, fruit_skill_ids(items))
    log.info("rebuilt %d fruit and element skills (%d faithful, %d guessed) with %d buffers",
             len(report.skills), report.count(FAITHFUL), report.count(GUESSED), report.buffers)
    return data


def main(argv: list[str]) -> None:
    """Print the rebuilt skills: id, status, effect, note (all of ``skill.xml``'s missing attacks and passives)."""
    from ..config import Settings

    root = Path(argv[1]) if len(argv) > 1 else Settings().game_root
    data = BattleData.load(root / "battle" / "data")
    report = rebuild(data, root / "www" / "_admincp_v4" / "config")
    for item in report.skills:
        print(item.skill_id, item.status, item.effect, item.note, sep="\t")
    print(f"{len(report.skills)} skills ({report.count(FAITHFUL)} faithful, {report.count(GUESSED)} guessed), "
          f"{report.buffers} buffers", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv)
