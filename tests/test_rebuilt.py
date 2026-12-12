"""The devil-fruit and element skills rebuilt from the GM tool's design lines (battle/rebuilt.py)."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import GAME_ROOT
from test_battle import _fighter

from pirate_king_server.battle import engine, rebuilt
from pirate_king_server.battle.data import BattleData
from pirate_king_server.world import World

_REPORT: rebuilt.Report | None = None


@pytest.fixture
def report(world: World) -> rebuilt.Report:
    """What rebuilding the fruits on fresh tables gives (the world's tables are already rebuilt)."""
    global _REPORT
    if _REPORT is None:
        data = BattleData.load(GAME_ROOT / "battle" / "data")
        _REPORT = rebuilt.rebuild(data, GAME_ROOT / "www" / "_admincp_v4" / "config",
                                  rebuilt.fruit_skill_ids(world.table("ITEMS")))
    return _REPORT


def test_every_fruit_and_element_skill_exists(world: World, report: rebuilt.Report) -> None:
    wanted = rebuilt.fruit_skill_ids(world.table("ITEMS"))
    assert not [s for s in wanted if s not in world.battle.skills]
    assert len(report.skills) == 1081
    assert report.count(rebuilt.FAITHFUL) + report.count(rebuilt.GUESSED) == 1081
    assert not [s for s in report.skills if "unknown" in s.note]


def test_design_lines_parse() -> None:
    design = rebuilt.Design.parse("狐狸形态0,普通技能,物理攻击,敌方单体,物理伤害,5率1回1级麻痹,,00气,,,,,1000，")
    assert (design.category, design.target, design.effect, design.rage, design.weight) == (
        "物理攻击", "敌方单体", "5率1回1级麻痹", "00气", 1000)
    assert rebuilt.Design.parse("被动技能272,怒气技能,被动技能,目标自己,1234,反弹果实攻击血魔0级,,,,,,,").weight is None


def test_an_attack_copies_its_shape_and_takes_the_design_weight(world: World) -> None:
    fox = world.battle.skill(20004510)  # 狐狸形态0: 敌方单体, 5率1回1级麻痹, weight 1000
    assert (fox.type, fox.act_weight) == (1, 1000)
    paralysis = world.battle.buffer(fox.add_buffers[0])
    assert paralysis.id == 888  # the client's id for 5率1回1级麻痹 (its icon shows)
    assert (paralysis.effect_id, paralysis.probability) == (1, 10000)
    assert world.battle.status_kinds[888] == rebuilt.PARALYSIS


def _fight(world: World, skills: list[int], seed: int, **stats: Any) -> dict[str, Any]:
    def side(first: int) -> list[dict[str, Any]]:
        return [_fighter(first + i, pos, arrSkill=skills, rageSkill=355, currRage=100, maxHp=3000,
                         currHp=3000 - 1200 * (i == 2), **stats)
                for i, pos in enumerate((0, 1, 4))]

    return engine.do_hero(world.battle, side(1), side(11), engine.ROUND_NORMAL, {}, engine.Rng(seed))


def test_every_rebuilt_skill_fights(world: World, report: rebuilt.Report) -> None:
    for i, item in enumerate(report.skills):
        result = _fight(world, [item.skill_id], i)
        assert result["server"]["appraisal"] in ["SSS", "SS", "S", "A", "B", "C", "D", "F"], item


def _hero(world: World, skills: list[int], **stats: Any) -> engine.Fighter:
    battle = engine.Battle(world.battle, engine.Rng(1))
    battle.add_team(battle.team1, [_fighter(1, 0, arrSkill=skills, **stats)], 0)
    hero = battle.heroes[0]
    assert hero is not None
    return hero


def test_revive_once(world: World) -> None:
    designs = rebuilt.read_designs(GAME_ROOT / "www" / "_admincp_v4" / "config" / rebuilt.SKILL_XML)
    skill = next(s for s in range(20009224, 20009234) if designs[s].effect == "重生1回50%血")
    hero = _hero(world, [skill], maxHp=1000)
    assert hero.change_hp(-5000, True) == -999  # left at 1, then healed by the revive buffer
    assert hero.curr_hp == 500 and not hero.is_dead()
    assert hero.effects[-1][1:] == (9, 499)
    hero.change_hp(-5000, True)
    assert hero.is_dead()  # only once


def test_immunity_refuses_the_status(world: World) -> None:
    # 首回合免疫眩晕次回合5率免疫眩晕 (20008940): immune to stun in round 1; 10率1回眩晕 (469) is refused.
    hero = _hero(world, [20008940])
    stun = engine.Buffer(hero.battle, 469)
    assert stun.apply(hero, hero, None)
    assert hero.resisted_buffers and not hero.faint


def test_first_hit_bonus_lasts_one_strike(world: World) -> None:
    # 蟋蟀形态第一次伤害加深10级: the first attack +40%, undone after the strike and never again.
    designs = rebuilt.read_designs(GAME_ROOT / "www" / "_admincp_v4" / "config" / rebuilt.SKILL_XML)
    skill = next(s for s, d in designs.items() if d.effect == "蟋蟀形态第一次伤害加深10级")
    hero = _hero(world, [skill])
    hero.trigger(engine.ON_SKILL_BEGIN)
    assert hero.absolute_attack_ratio == 4000
    hero.battle.end_strike()
    hero.trigger(engine.ON_SKILL_BEGIN)
    assert hero.absolute_attack_ratio == 0
