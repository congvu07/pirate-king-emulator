"""The stats heroes fight with: worn items of every kind, star charts, goodwill, research, pets and titles."""

from __future__ import annotations

from typing import Any

from test_gameplay import _character
from test_user import pytestmark  # noqa: F401

from pirate_king_server.battle import bonuses
from pirate_king_server.battle.hero import HeroCreature, max_hp
from pirate_king_server.modules import hero, item, switch
from pirate_king_server.world import World


def _item(world: World, template_id: int, text: dict[str, Any]) -> dict[str, Any]:
    (item_id,) = item.add(world, template_id)
    row = item.get(world, item_id)
    assert row is not None
    row["va_item_text"] = {**(row["va_item_text"] or {}), **text}
    item.set_text(world, item_id, row["va_item_text"])
    return row


def test_devil_fruit_and_element_stats_and_skills(world: World) -> None:
    fruit = _item(world, 82721, {"exp": 25500 + 44600})  # two levels of EXPERIENCE_LEVEL_UP 1000006
    assert item.daimonapple_level(world, fruit) == 2
    assert item.item_stats(world, fruit) == {"physical_attack": 3000 + 30 * 2, "physical_defence": 3000 + 30 * 2,
                                             "hp": 20000 + 125 * 2}
    assert item.item_skills(world, fruit) == [31000560]  # daimonapple_skills[level]
    element = _item(world, 91000, {"exp": 0})
    assert item.item_stats(world, element) == {"wind_attack": 1000 + 1000 * 1}
    assert item.item_skills(world, element) == [31002900]  # element_skill[level - 1]


def test_fashion_and_jewelry_stats(world: World) -> None:
    fashion = _item(world, 177019, {"reinforce_level": 2})
    stats = item.item_stats(world, fashion)
    assert stats["hp"] == 10000 + 2 * 240 and stats["phyAttgift"] == 20000 + 2 * 30
    jewel = _item(world, 177018, {"reinforce_level": 3, "seal": {}})
    stats = item.item_stats(world, jewel)
    assert stats["hp"] == 10000 + 100 * 3 and stats["magic_defence"] == 100 + 100 * 3


async def test_star_charts(world: World) -> None:
    s = await _character(world, 7101)
    uid = s.uid
    assert uid is not None
    db = world.database
    db.insert("t_astrolabe_info", {"uid": uid, "ast_id": 1, "ast_type": 0, "ast_lev": 1, "ast_stat": 2,
                                   "skill_stat": 0, "exp_time": 0, "all_levlup_exp": 0})
    assert bonuses.astrolabe_main(world, uid) == {}  # the switch is closed
    switch.open_switches(world, uid, [bonuses.SWITCH_ASTROLABE])
    assert bonuses.astrolabe_main(world, uid) == {32: 6}  # star 1
    db.update("t_astrolabe_info", {"ast_lev": 11}, [("uid", "=", uid)])
    stars = [*range(1, 11), 11]  # stage 1 whole, then the first star of stage 2
    expected: dict[int, float] = {}
    for star in stars:
        row = world.table("ASTROLABE_STARS")[star]
        for i in range(1, 6):
            if row[f"astAttr{i}"]:
                expected[row[f"astAttr{i}"]] = expected.get(row[f"astAttr{i}"], 0) + row[f"astAttr{i}Value"]
    assert bonuses.astrolabe_main(world, uid) == expected
    db.insert("t_astrolabe_info", {"uid": uid, "ast_id": 2, "ast_type": 1, "ast_lev": 0, "ast_stat": 3,
                                   "skill_stat": 0, "exp_time": 0, "all_levlup_exp": 0})
    db.insert("t_constellation_info", {"uid": uid, "cons_id": 2001, "cons_lev": 3, "cons_stat": 2, "cons_type": 0,
                                       "all_levlup_exp": 0})
    talent = bonuses.astrolabe_talent(world, uid)
    assert talent[32] == 3 * 36 and talent[45] == 22000


async def test_research_pet_title_goodwill(world: World) -> None:
    s = await _character(world, 7102)
    uid = s.uid
    assert uid is not None
    db = world.database
    db.insert("t_sci_tech", {"uid": uid, "cd_time": 0, "cd_status": 0, "open_credit_mode": 0, "status": 1,
                             "va_st_info": {"st_id_lv": {10001: {"id": 10001, "lv": 4}}}})
    assert bonuses.science(world, uid) == {6: 4 * 5}
    db.insert("t_pet", {"uid": uid, "cd_time": 0, "cd_status": 0, "pet_slots": 1, "train_slots": 1,
                        "warehouse_slots": 1, "rapid_times": 0, "rapid_date": 0, "cur_pet": 1, "status": 1,
                        "va_pet_info": {1: {"tid": 1, "skill_info": {}, "qualifications": {
                            "pow": {"cur": 100}, "sen": {"cur": 0}, "int": {"cur": 0}, "phy": {"cur": 200}}}}})
    pet = bonuses.pet(world, uid, "t_pet")
    assert pet is not None
    assert (pet[bonuses.ATK_PHY], pet[bonuses.DEF_PHY], pet[bonuses.PET_HP]) == (30, 22.5, 300)
    db.insert("t_user_title", {"uid": uid, "title_id": 101104, "is_show": 1, "get_time": 0, "status": 1})
    assert bonuses.title(world, uid) == {6: 10}
    master = hero.master_row(world, uid)
    before = max_hp(world, master)
    master["va_hero"]["goodwill"]["level"] = 2
    assert bonuses.goodwill(world, master) == {1: 400, 6: 100, 7: 100, 8: 100}
    assert max_hp(world, master) == before + 400  # goodwill hp joins the base hp (no hp % on a new hero)
    info = HeroCreature(world, master).info()
    # Research is behind its switch, pets too; the title's physical attack (MapSciHero 6) applies directly.
    without_title = HeroCreature(world, master)
    db.update("t_user_title", {"status": 0}, [("uid", "=", uid)])
    assert info["physicalAttackBase"] == without_title.info()["physicalAttackBase"] + 10
