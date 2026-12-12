"""The battle engine (port of the C++ battle server), monster and hero stats, and stored records."""

from __future__ import annotations

import base64
from typing import Any

import pytest
from conftest import GAME_ROOT
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.battle import creature, engine, lua
from pirate_king_server.battle.data import BattleData
from pirate_king_server.battle.hero import HeroCreature, user_formation
from pirate_king_server.content import babelcrypt
from pirate_king_server.modules import battle
from pirate_king_server.world import World


class _Fixed(engine.Rng):
    """Returns the given ``rand()`` values in turn."""

    def __init__(self, values: list[int]) -> None:
        super().__init__(0)
        self.values = list(values)

    def rand(self) -> int:
        return self.values.pop(0)


def _formation(arr_hero: dict[int, dict[str, Any]], uid: int = 0) -> dict[str, Any]:
    return {"uid": uid, "name": "side", "flag": 0, "level": 1, "formation": 10001, "isPlayer": uid != 0,
            "arrHero": arr_hero}


def _army(world: World, army_id: int) -> dict[int, dict[str, Any]]:
    return creature.formation_info(creature.boss_formation(world.store, army_id))


# -- data and helpers --------------------------------------------------------------------------------------------------
def test_battle_tables_load() -> None:
    data = BattleData.load(GAME_ROOT / "battle" / "data")  # the world's tables add the rebuilt fruit skills
    assert (len(data.skills), len(data.buffers), len(data.targets)) == (7799, 980, 61)
    skill = data.skill(2)
    assert (skill.type, skill.target_id, skill.damage_type) == (1, 7, 1)
    assert skill.element_type == [4, 5, 6, 7]
    assert (skill.physical_attack_ratio, skill.propability) == (10000, 10000)


def test_every_buffer_script_runs(world: World) -> None:
    class Anyone:
        def lua_field(self, key: str) -> float:
            return 50.0

    for buffer in world.battle.buffers.values():
        for script in (buffer.data, buffer.special_cond):
            if script:
                lua.run(script, Anyone(), Anyone(), Anyone(), Anyone())


def test_lua_semantics() -> None:
    class Hero:
        def lua_field(self, key: str) -> float:
            return {"currHp": 30.0, "maxHp": 120.0}.get(key, 0.0)

    h = Hero()
    assert lua.run("data = attacker.maxHp * 0.25 + 1", h, h, None, None) == 31
    assert lua.run("if defender.currHp < defender.maxHp / 2 then data = 7 elseif true then data = 8 end", h, h,
                   None, None) == 7
    assert lua.run("data = (nil or 3) + (false and 1 or 2)", h, h, None, None) == 5
    assert lua.run("data = -7 / 2", h, h, None, None) == -3  # C's truncating cast
    assert lua.run("data = 2 ^ 3 % 5", h, h, None, None) == 3


def test_random_helpers_follow_the_original() -> None:
    assert engine.rand_range(_Fixed([17]), 96, 104) == 96 + 17 % 8
    weights = [("hit", 9000), ("dodge", 1000)]
    assert engine.battle_rand(_Fixed([8999]), weights) == "hit"
    assert engine.battle_rand(_Fixed([9000]), weights) == "hit"  # both ends inclusive, as in the original
    assert engine.battle_rand(_Fixed([9001]), weights) == "dodge"
    with pytest.raises(engine.BattleError):
        engine.battle_rand(_Fixed([0]), [("x", 0)])


def test_babelcrypt_matches_openssl() -> None:
    keys = babelcrypt._subkeys(bytes.fromhex("133457799BBCDFF1"))
    assert babelcrypt._block(0x0123456789ABCDEF, keys) == 0x85E813540F0AB405  # the textbook DES vector
    assert babelcrypt.encrypt_number(123456) == "986651acca4c6b08"  # openssl enc -des-cbc, key BabelTim
    assert babelcrypt.decrypt_number(babelcrypt.encrypt_number(987654321)) == 987654321


# -- fighters ----------------------------------------------------------------------------------------------------------
def test_creature_info(world: World) -> None:
    info = creature.Creature(world.store, 1000011).info()
    assert info["maxHp"] == info["currHp"] == 115
    assert (info["strength"], info["agile"], info["intelligence"]) == (5173, 5173, 5173)
    assert info["physicalAttackBase"] == 112 + 6  # base + level 1 * growth (no strength conversion)
    assert (info["hit"], info["fatal"], info["parry"], info["dodge"]) == (10000, 1000, 500, 0)
    assert info["physicalAttackRatio"] == 14000
    assert (info["attackSkill"], info["rageSkill"], info["arrSkill"]) == (629, 355, [])
    assert (info["parrySkill"], info["charmSkill"], info["chaosSkill"]) == (2, 9, 7)


def test_boss_formation_adds_the_formation_bonus(world: World) -> None:
    # TEAM 16: one monster in the middle, formation 10001 level 1 (attribute 35, physical damage ratio: 900 + 20).
    army = _army(world, 16)
    assert list(army) == [4]
    assert army[4]["position"] == 4
    assert army[4]["physicalAttackRatio"] == 14000 + 920


# -- fights ------------------------------------------------------------------------------------------------------------
def _fighter(hid: int, position: int, **stats: Any) -> dict[str, Any]:
    config = {"hid": hid, "position": position, "attackSkill": 2, "maxHp": 1000, "level": 1, "strength": 10000,
              "agile": 10000, "intelligence": 10000, "hit": 10000, "physicalAttackBase": 100,
              "physicalDefendBase": 0, "physicalAttackRatio": 10000}
    config.update(stats)
    return config


def test_same_seed_same_fight(world: World) -> None:
    team1 = [_fighter(1, 0), _fighter(2, 4)]
    team2 = [_fighter(11, 1), _fighter(12, 3)]
    first = engine.do_hero(world.battle, team1, team2, engine.ROUND_NORMAL, {}, engine.Rng(5))
    second = engine.do_hero(world.battle, team1, team2, engine.ROUND_NORMAL, {}, engine.Rng(5))
    assert first == second
    assert first["server"]["appraisal"] == first["client"]["appraisal"]


def test_strong_side_wins_at_once(world: World) -> None:
    team1 = [_fighter(1, 0, physicalAttackBase=1_000_000)]
    team2 = [_fighter(11, 0)]
    result = engine.do_hero(world.battle, team1, team2, engine.ROUND_NORMAL, {}, engine.Rng(1))
    server = result["server"]
    assert server["round"] == 1
    assert server["team2"] == [{"hid": 11, "hp": 0, "costHp": 1000}]
    assert server["appraisal"] == "SSS"
    (action,) = result["client"]["battle"]
    assert (action["attacker"], action["defender"], action["action"], action["round"]) == (1, 11, 2, 1)
    reaction = action["arrReaction"][0]
    assert reaction["defender"] == 11
    # The record shows the whole blow (changeHp returns it), not only the 1000 hp the defender had.
    assert reaction["arrDamage"][0]["damageType"] == 1 and reaction["arrDamage"][0]["damageValue"] > 1000


def test_round_limit_lets_the_defender_hold(world: World) -> None:
    team1 = [_fighter(1, 0, maxHp=10**9)]
    team2 = [_fighter(11, 0, maxHp=10**9)]
    result = engine.do_hero(world.battle, team1, team2, engine.ROUND_NORMAL, {"attackRound": 3}, engine.Rng(1))
    assert result["server"]["round"] == 3
    assert result["server"]["appraisal"] == "F"
    result = engine.do_hero(world.battle, team1, team2, engine.ROUND_NORMAL, {"defendRound": 3}, engine.Rng(1))
    assert result["server"]["appraisal"] == "SSS"  # team 1 defends and holds; it lost almost no hp
    with pytest.raises(engine.BattleError):
        engine.do_hero(world.battle, team1, team2, engine.ROUND_NORMAL, {"attackRound": 30}, engine.Rng(1))


def test_hp_end_condition_stops_the_fight(world: World) -> None:
    team1 = [_fighter(1, 0, maxHp=10**6)]
    team2 = [_fighter(11, 0, maxHp=10**6)]
    result = engine.do_hero(world.battle, team1, team2, engine.ROUND_NORMAL, {"team2": [[11, 9999]]},
                            engine.Rng(1))
    # The first hit takes fighter 11 under 99.99%: the condition is met and team 1 wins.
    assert result["server"]["round"] == 1
    assert result["server"]["appraisal"] == "SSS"


def test_bad_fighter_config_is_refused(world: World) -> None:
    with pytest.raises(engine.BattleError):
        engine.do_hero(world.battle, [_fighter(1, 0, maxHp=0)], [_fighter(11, 0)], 0, {}, engine.Rng(1))
    with pytest.raises(engine.BattleError):  # a rage skill among the normal skills
        engine.do_hero(world.battle, [_fighter(1, 0, arrSkill=[355])], [_fighter(11, 0)], 0, {}, engine.Rng(1))


def test_skill_missing_from_the_table_is_left_out(world: World) -> None:
    # A skill neither skill.csv nor the rebuilt fruits have: the fight goes on without it.
    assert 99999999 not in world.battle.skills
    result = engine.do_hero(world.battle, [_fighter(1, 0, arrSkill=[99999999], physicalAttackBase=1_000_000)],
                            [_fighter(11, 0)], engine.ROUND_NORMAL, {}, engine.Rng(1))
    assert result["server"]["appraisal"] == "SSS"


def test_armies_fight_with_real_skills(world: World) -> None:
    for seed, (a, b) in enumerate([(16, 17), (17, 16), (16, 16)]):
        result = battle.do_hero(world, _formation(_army(world, a)), _formation(_army(world, b)), seed % 2,
                                rng=engine.Rng(seed))
        assert result["server"]["appraisal"] in battle.APPRAISAL


# -- records -----------------------------------------------------------------------------------------------------------
async def test_record_is_stored_for_replay(world: World) -> None:
    s = await _character(world, 7001)
    assert s.uid is not None
    rewards: list[dict[str, Any]] = []

    def callback(server: dict[str, Any]) -> dict[str, Any]:
        rewards.append(server)
        return {"belly": 10}

    champion = creature.Creature(world.store, 1000011).info() | {"hid": 1, "position": 0,
                                                                   "physicalAttackBase": 10**6}
    result = battle.do_hero(world, _formation({0: champion}, s.uid),
                            _formation(_army(world, 16)), battle.ROUND_NORMAL, callback,
                            extra={"bgid": 3, "musicId": 4, "type": 1}, rng=engine.Rng(2))
    server = result["server"]
    assert server["reward"] == {"belly": 10} and rewards[0]["brid"] == server["brid"]
    assert (server["uid1"], server["uid2"]) == (s.uid, 0)
    record = battle.decode_record(base64.b64decode(result["client"]))
    assert record["brid"] == server["brid"]
    assert babelcrypt.decrypt_number(record["url_brid"]) == server["brid"]
    assert (record["bgId"], record["musicId"], record["type"], record["reward"]) == (3, 4, 1, {"belly": 10})
    assert record["team1"]["uid"] == s.uid and record["team1"]["arrHero"][0]["hid"] == 1
    assert record["team2"]["totalHpCost"] == sum(h["costHp"] for h in server["team2"])
    assert await call(s, "battle.getRecord", server["brid"]) == result["client"]


async def test_player_heroes_fight(world: World) -> None:
    s = await _character(world, 7002)
    assert s.uid is not None
    heroes = user_formation(world, s.uid)
    master = next(h for h in heroes if h is not None)
    assert isinstance(master, HeroCreature) and master.is_master()
    info = master.info()
    assert info["hid"] == master.hid() and info["htid"] == master.id
    transfer = world.table("MASTER_HEROES_TRANSFER")[master.id][0]
    assert info["strength"] == float(transfer["transfer_baseStr"]) + info["level"] * creature.num(master.row[83])
    arr_hero = creature.formation_info(heroes)
    result = battle.do_hero(world, _formation(arr_hero, s.uid), _formation(_army(world, 16)), battle.ROUND_NORMAL,
                            rng=engine.Rng(3))
    assert result["server"]["team1"][0]["hid"] == master.hid()


def _team(world: World, name: str, uids_and_armies: list[tuple[int, int]]) -> dict[str, Any]:
    return {"name": name, "level": 1, "members": [{**_formation(_army(world, army), uid), "name": f"m{uid}"}
                                                  for uid, army in uids_and_armies]}


def test_team_series_runs_until_one_side_is_out(world: World) -> None:
    team1 = _team(world, "a", [(1, 16), (2, 17)])
    team2 = _team(world, "b", [(3, 17), (4, 16), (5, 16)])
    result = battle.do_multi_hero(world, 1, 2, team1, team2, rng=engine.Rng(7))
    server = result["server"]
    record = battle.decode_record(base64.b64decode(result["client"]))
    assert record["result"] is server["result"]
    fights = record["arena"][0]
    assert fights and len(fights) <= 2 + 3  # one brid per member, plus the series' own
    seen = {entry["uid"] for entry in server["record"]}
    assert {1, 3} <= seen  # the first members always meet
    for fight in fights:  # every fight is stored on its own
        one = battle.decode_record(battle.get_record_data(world, fight["brid"]))
        assert one["team1"]["uid"] in (1, 2, 3, 4, 5) and one["appraisal"] in battle.APPRAISAL
    assert record["maxWin"] and all(v == 2 for v in record["maxWin"].values())


def test_team_series_on_two_lines(world: World) -> None:
    team1 = _team(world, "a", [(1, 16), (2, 16), (3, 17)])
    team2 = _team(world, "b", [(4, 16), (5, 17)])
    result = battle.do_multi_hero(world, 2, 1, team1, team2, rng=engine.Rng(3))
    record = battle.decode_record(base64.b64decode(result["client"]))
    assert len(record["arena"]) == 2 and record["team1"] == {"memberCount": 3, "name": "a", "level": 1}


def test_starting_heroes_have_stats(world: World) -> None:
    """🧪 Yorki and Sayo take the starting-hero template the 2022 data gave Igaram (content/starter_heroes.py)."""
    from pirate_king_server.content import starter_heroes

    creatures = world.store["CREATURES"]
    for htid in starter_heroes.FILLED:
        assert [creatures[htid][c] for c in (26, 27, 28)] == [creatures[10062][c] for c in (26, 27, 28)]
        assert creatures[htid][29] > 0
    xml = b'<r><heroes htid="10062" strength="11600" agile="5"/><heroes htid="10021" strength="0" agile="0"/></r>'
    assert starter_heroes.patch_heroes_xml(xml) == (
        b'<r><heroes htid="10062" strength="11600" agile="5"/><heroes htid="10021" strength="11600" agile="5"/></r>')


async def test_campaign_giants_have_half_hp(world: World) -> None:
    """🧪 Campaign monsters of a million hp or more fight with half (modules/copy.py GIANT_HP_SCALE)."""
    from pirate_king_server.battle import creature
    from pirate_king_server.modules import copy

    boss = creature.Creature(world.store, 1059011)  # campaign 60 (newer than the 2013 data): 900 million hp
    full = boss.max_hp()
    assert full >= copy.GIANT_HP
    boss.hp_scale = copy.GIANT_HP_SCALE
    assert boss.max_hp() == full / 2 and boss.info()["maxHp"] == full / 2


def test_campaign_monsters_have_2013_hp(world: World) -> None:
    """🧪 Monsters take their 2013 base hp where the 2022 data raised it (content/legacy_stats.apply_monster_hp):
    Wapol (army 1220, campaign 13) 5,770 instead of 50,005,770, Mr.9's boss 2,575 instead of 40,002,575."""
    from pirate_king_server.battle import creature

    army = world.table("ARMY")[1220]
    wapol = [m for m in creature.boss_formation(world.store, int(army["monster_list_id"])) if m is not None]
    assert [round(m.max_hp()) for m in wapol] == [5770]
    assert creature.Creature(world.store, 2009154).max_hp() == 2575


def test_army_names_from_the_client(world: World) -> None:
    """Enemy names come from the client's army.xml / abyss_army.xml where the server's are Chinese
    (content/army_names.py): Wapol, not 瓦尔波; and the 18 Chinese in the client too get English names."""
    import re

    armies = world.table("ARMY")
    assert armies[1220]["name"] == "Wapol"
    assert armies[200410]["name"] == "Brownbeard"
    cjk = re.compile(r"[㐀-鿿]")
    assert not [k for k, v in armies.items() if cjk.search(str(v.get("name") or ""))]
    assert not [k for k, v in world.table("ABYSS_ARMY").items() if cjk.search(str(v.get("name") or ""))]


def test_newer_campaigns_follow_the_2013_curve(world: World) -> None:
    """🧪 From campaign 60 (newer than the 2013 data) monsters fight with at most the 2013 hp curve at their level
    (modules/copy.py FIRST_NEW_COPY); before it the 2013 hp stands."""
    from pirate_king_server.battle import creature
    from pirate_king_server.content import legacy_stats
    from pirate_king_server.modules import copy

    armies, teams = world.table("ARMY"), world.table("TEAM")
    old = legacy_stats.load(GAME_ROOT / "rpcfw" / "data" / "btscache" / "CREATURES.php")

    def monsters(copy_id: int) -> set[int]:
        found = set()
        for army in armies.values():
            team = teams.get(int(army.get("monster_list_id") or 0))
            if team and int(army.get("copy_id") or 0) == copy_id:
                found |= {int(float(v or 0)) for v in team["fmt"].values()} - {0}
        return {m for m in found if m >= legacy_stats.FIRST_MONSTER}

    assert monsters(copy.FIRST_NEW_COPY - 1) <= set(old)  # campaign 59: all in the 2013 copy
    assert not monsters(copy.FIRST_NEW_COPY) & set(old)  # campaign 60: none

    army = armies[5901]  # campaign 60, 900 million hp a monster in the 2022 data
    enemy = creature.boss_formation(world.store, int(army["monster_list_id"]))
    copy.scale_campaign_monsters(int(army["copy_id"]), enemy)
    for monster in (m for m in enemy if m is not None):
        assert monster.max_hp() == pytest.approx(copy.curve_hp(monster.get_level()))
        assert monster.max_hp() < 1_000_000

    wapol = creature.boss_formation(world.store, int(armies[1220]["monster_list_id"]))
    copy.scale_campaign_monsters(13, wapol)
    assert [round(m.max_hp()) for m in wapol if m is not None] == [5770]
