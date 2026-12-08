"""Pets (``modules/pet.py``)."""

from __future__ import annotations

import time

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import bag, hero, item, pet, sailboat, switch, user
from pirate_king_server.rpc import RpcError, Session
from pirate_king_server.world import World

EGG = 110001  # hatches pet 1 (petEggType 1)


async def _pet_room(world: World, number: int, name: str, cabin: int = 1) -> tuple[Session, int]:
    s = await _character(world, number, name=name)
    uid = s.uid or 0
    switch.open_switches(world, uid, [sailboat.SWITCH_BOAT, pet.SWITCH_PET])
    boat = sailboat.boat(world, uid, int(time.time()))
    boat["va_boat_info"]["cabin_id_lv"][sailboat.PET_ROOM] = {"level": cabin}
    sailboat.save(world, boat)
    master = hero.master_row(world, uid)
    master["level"] = 60  # pets train up to the character's level
    hero.save(world, master)
    world.database.update(user.TABLE, {"gold_num": 5000, "belly_num": 1_000_000, "experience_num": 100_000},
                          [("uid", "=", uid)])
    return s, uid


async def _hatch(world: World, s: Session, uid: int) -> int:
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(EGG, 1)
    the_bag.update()
    egg = the_bag.item_ids_by_type(item.PETEGG)[0]
    result = await call(s, "bag.useItem", bag.Bag(world, uid).grid_id(egg), egg, 1)
    assert result["use_success"] and result["pet_modify"]["tid"] == 1
    return int(result["pet_modify"]["id"])


async def test_hatch_train_and_slots(world: World) -> None:
    s, uid = await _pet_room(world, 8030, "Chouchou")
    info = await call(s, "pet.getUserPetInfo")
    assert info["pet_slots"] == 2 and info["warehouse_slots"] == 3 and info["va_pet_info"] == {}
    first = await _hatch(world, s, uid)
    assert first == 1
    created = (await call(s, "pet.getUserPetInfo"))["va_pet_info"][1]
    assert created["lv"] == 1 and created["know_points"] == 1 and len(created["skill_info"]) == 2

    # Training an hour ago: 60 minutes × cabin 1 × 20 experience.
    start = await call(s, "pet.train", first)
    assert start > 0
    row = pet.load(world, uid)
    assert row is not None
    row["va_pet_info"][first]["train_start_time"] = int(time.time()) - 3600
    pet.save(world, row)
    trained = (await call(s, "pet.getUserPetInfo"))["va_pet_info"][first]
    assert trained["lv"] > 1 or trained["exp"] == 1200

    # Rapid training (40 experience per cabin level) adds cooldown; gold rapid costs 20 gold.
    assert await call(s, "pet.rapid", first) == "ok"
    assert await call(s, "pet.getCDTime") > 0
    assert int(user.get_fields(world, uid, ["experience_num"])["experience_num"]) == 100_000 - 40
    assert await call(s, "pet.rapidByGold", first) == "ok"
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == 5000 - 20
    assert await call(s, "pet.clearCDByGold") >= 1
    assert await call(s, "pet.stopTrain", first) == "ok"

    # Slots: a second pet fills the two slots; the warehouse frees one.
    second = await _hatch(world, s, uid)
    the_bag = bag.Bag(world, uid)
    the_bag.add_by_template(EGG, 1)
    the_bag.update()
    egg = the_bag.item_ids_by_type(item.PETEGG)[0]
    assert (await call(s, "bag.useItem", the_bag.grid_id(egg), egg, 1))["use_success"] is False  # slots full
    assert await call(s, "pet.equip", second) == "ok"
    with pytest.raises(RpcError):
        await call(s, "pet.putInWarehouse", second)  # equipped
    assert await call(s, "pet.unequip") == "ok"
    assert await call(s, "pet.putInWarehouse", second) == "ok"
    with pytest.raises(RpcError):
        await call(s, "pet.equip", second)  # in the warehouse
    assert await call(s, "pet.openSlot") == "ok"  # VIP 9: the third slot for 10 gold
    assert (await call(s, "pet.getUserPetInfo"))["pet_slots"] == 3
    assert await call(s, "pet.getOutWarehouse", second) == "ok"
    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    assert await call(s, "pet.sell", second) == "ok"
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) == belly + 5000
    assert second not in (await call(s, "pet.getUserPetInfo"))["va_pet_info"]


async def test_skills_and_reset(world: World) -> None:
    s, uid = await _pet_room(world, 8031, "Hachi")
    first = await _hatch(world, s, uid)
    result = await call(s, "pet.understand", first)
    assert result["petInfo"]["know_points"] == 0 and result["stat"] in (0, 3, 6)
    assert await call(s, "pet.understand", first) == "err"  # no points left
    learnt = next((k for k, v in result["petInfo"]["skill_info"].items() if v["lv"] > 0), None)
    if learnt is not None:
        assert await call(s, "pet.lockSkill", first, learnt) == "ok"  # 10 gold
        assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == 4990
        assert await call(s, "pet.unLockSkill", first, learnt) == "ok"
    reset = await call(s, "pet.resetByGold", first)  # level 1: (0 + 1) × 1 gold
    assert reset["points"] == 1 and all(v["lv"] == 0 for v in reset["pet"]["skill_info"].values())


async def test_growth_and_aptitude(world: World) -> None:
    s, uid = await _pet_room(world, 8032, "Pandaman")
    first = await _hatch(world, s, uid)
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(200001, 30) and the_bag.add_by_template(200002, 5)
    the_bag.update()
    assert (await call(s, "pet.feedingAll", first))["exp"] == 300  # 30 × 10; aptitude fish kept
    assert bag.Bag(world, uid).item_num_by_template(200002) == 5
    refreshed = await call(s, "pet.refreshQualifications", first, 200002)  # one fish at aptitude 0
    assert bag.Bag(world, uid).item_num_by_template(200002) == 4
    adds = [q["add"] for q in refreshed["qualifications"].values()]
    assert sum(1 for a in adds if a) <= 2  # two attributes rolled (an add may be 0)
    assert await call(s, "pet.commitRefresh", first) == "ok"
    quals = (await call(s, "pet.getUserPetInfo"))["va_pet_info"][first]["qualifications"]
    assert all(q["add"] == 0 and q["cur"] >= 0 for q in quals.values())
    with pytest.raises(RpcError):
        await call(s, "pet.evolution", first)  # growth 820 and level 50 needed
    row = pet.load(world, uid)
    assert row is not None
    row["va_pet_info"][first].update(grow_up_exp=900, lv=50)
    pet.save(world, row)
    assert await call(s, "pet.evolution", first) == "ok"
    evolved = (await call(s, "pet.getUserPetInfo"))["va_pet_info"][first]
    assert evolved["grow_up_lv"] == 1 and evolved["grow_up_exp"] == 80
    assert await call(s, "pet.degenerateToEgg", first) != "err"  # growth level 1 < 5: back into the egg
    assert bag.Bag(world, uid).item_num_by_template(EGG) == 1


async def test_transfer(world: World) -> None:
    s, uid = await _pet_room(world, 8033, "Dalton")
    src, dst = await _hatch(world, s, uid), await _hatch(world, s, uid)
    row = pet.load(world, uid)
    assert row is not None
    row["va_pet_info"][src].update(lv=20, grow_up_exp=400)
    row["va_pet_info"][src]["qualifications"]["pow"]["cur"] = 300
    pet.save(world, row)
    with pytest.raises(RpcError):
        await call(s, "pet.transfer", src, src, 0)
    result = await call(s, "pet.transfer", src, dst, 0)  # 500 gold
    assert result["ret"] == "ok" and int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == 4500
    got = result["pet"]
    assert got["lv"] > 1 and got["grow_up_exp"] == 200 and got["be_transfer_times"] == 1
    # the aptitude passes only up to the target's top, which is 0 at growth level 0 (qualifications_base 0)
    assert got["qualifications"]["pow"]["cur"] == 0
    assert await call(s, "pet.transfer", src, dst, 0) != "err"  # the second costs 1000 gold
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == 3500
