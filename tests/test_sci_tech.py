"""Research and ship skills (``modules/sci_tech.py``, ``sailboat.equipSkill``)."""

from __future__ import annotations

import time

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.battle import bonuses
from pirate_king_server.modules import hero, sailboat, sci_tech, switch, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


async def test_research(world: World) -> None:
    s = await _character(world, 7921)
    uid = s.uid or 0
    assert await call(s, "sciTech.getCdEndTime") == "err"
    assert await call(s, "sciTech.getAllSciTechLv") == []
    switch.open_switches(world, uid, [sailboat.SWITCH_BOAT, sailboat.SWITCH_RESEARCH])
    assert (await call(s, "sciTech.getCdEndTime"))["cd_status"] == "F"
    assert await call(s, "sciTech.getAllSciTechLv") == {}
    # Opening the research room opens the level-1 technologies.
    assert await call(s, "sailboat.openNewCabin", sailboat.SCI_TECH_ROOM) == "ok"
    techs = await call(s, "sciTech.getAllSciTechLv")
    assert set(techs) == {t for t, d in world.table("TECH").items() if int(d["open_lv"]) <= 1}
    with pytest.raises(RpcError):
        await call(s, "sciTech.plusSciTechLv", 10003)  # opens at level 20

    world.database.update("t_user", {"experience_num": 1000}, [("uid", "=", uid)])
    result = await call(s, "sciTech.plusSciTechLv", 10001)
    cost = world.table("ST_LV")[10001][1]
    assert result["cd_status"] == "B" and result["cd_time"] >= int(time.time()) + int(cost["time"]) - 2
    assert user.get_fields(world, uid, ["experience_num"])["experience_num"] == 1000 - int(cost["experience"])
    assert await call(s, "sciTech.plusSciTechLv", 10002) == "err"  # cooling down
    assert bonuses.science(world, uid)[6] == 5  # 10001: attribute 6, +5 a level

    # Gold clears the cooldown: one per started 5 minutes.
    gold = user.get_fields(world, uid, ["gold_num"])["gold_num"]
    paid = await call(s, "sciTech.clearCdTimeByGold")
    assert paid == 1 and user.get_fields(world, uid, ["gold_num"])["gold_num"] == gold - 1
    # Level 2 needs research room level 2.
    with pytest.raises(RpcError):
        await call(s, "sciTech.plusSciTechLv", 10001)

    # Credit mode: research goes on until the cooldown reaches 24 hours (🧪 rpcfw: 4), never past 24 hours.
    world.database.update("t_user", {"vip": 2}, [("uid", "=", uid)])
    assert await call(s, "sciTech.openCreditMode") == "ok"
    now = int(time.time())
    world.database.update("t_sci_tech", {"cd_time": now + 5 * 3600}, [("uid", "=", uid)])
    assert (await call(s, "sciTech.plusSciTechLv", 10002))["cd_status"] == "F"  # 5 hours ahead: still open
    world.database.update("t_sci_tech", {"cd_time": now + 30 * 3600}, [("uid", "=", uid)])
    capped = await call(s, "sciTech.getCdEndTime")
    assert capped["cd_time"] <= int(time.time()) + 86400

    # Levelling up the main character opens more technologies.
    master = hero.master_row(world, uid)
    hero.add_exp(world, master, 10**7, 1)
    assert 10003 in await call(s, "sciTech.getAllSciTechLv")


async def test_ship_skills(world: World) -> None:
    s = await _character(world, 7922)
    uid = s.uid or 0
    switch.open_switches(world, uid, [sailboat.SWITCH_BOAT, sailboat.SWITCH_RESEARCH])
    await call(s, "sailboat.getBoatInfo")
    model = world.table("BOAT")[sailboat.REFIT_ID_01]
    skill, need = next((int(k), int(v)) for k, v in model["skill_lv"].items())
    with pytest.raises(RpcError):
        await call(s, "sailboat.equipSkill", [skill])  # technology 10001 not open
    await call(s, "sailboat.openNewCabin", sailboat.SCI_TECH_ROOM)
    with pytest.raises(RpcError):
        await call(s, "sailboat.equipSkill", [skill])  # level 10 needed for one skill
    hero.add_exp(world, hero.master_row(world, uid), 10**7, 1)
    with pytest.raises(RpcError):
        await call(s, "sailboat.equipSkill", [skill])  # technology level too low
    row = sci_tech.load(world, uid)
    assert row is not None
    row["st_id_lv"][sailboat.SKILL_TECH]["lv"] = need
    sci_tech.save(world, row)
    assert await call(s, "sailboat.equipSkill", [skill]) == "ok"
    assert sailboat.boat(world, uid)["va_boat_info"]["now_skill"] == [skill]
