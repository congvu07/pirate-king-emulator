"""Co-pets: breeding from two pets, swallowing, protection, transfer, back to an egg."""

from __future__ import annotations

import time

from test_pet import _hatch, _pet_room
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import copet, pet, switch, user
from pirate_king_server.world import World


async def _parents(world: World) -> tuple[object, int, int, int]:
    s, uid = await _pet_room(world, 8401, "Chopper")
    switch.open_switches(world, uid, [copet.SWITCH_COPET])
    left, right = await _hatch(world, s, uid), await _hatch(world, s, uid)
    row = pet.load(world, uid)
    assert row is not None
    row["va_pet_info"][left]["tid"] = 12  # two quality-3 pets: PET_REPRODUCE[6]
    row["va_pet_info"][right]["tid"] = 3
    pet.save(world, row)
    return s, uid, left, right


async def test_breed_and_swallow(world: World) -> None:
    s, uid, left, right = await _parents(world)
    room = await call(s, "copet.getUserPetInfo")
    assert room["pet_slots"] == 12 and room["va_pet_info"] == {}
    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    room = await call(s, "copet.born", left, right, 1)
    (first,) = room["va_pet_info"].values()
    assert first["tid"] in world.table("PET_REPRODUCE")[6]["output"] and first["lv"] == 1 and first["lock"] == 0
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) == belly - copet.BORN_BELLY
    assert room["cd_status"] == pet.RAPID_BUSY and room["cd_time"] >= int(time.time()) + copet.BORN_CD - 5

    # a full cooldown stops single breeding; ten at once pays gold for it
    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    ten = await call(s, "copet.bornTwins", left, right, 10)
    assert len(ten["pet"]["va_pet_info"]) == 11
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) < gold

    ids = sorted(ten["pet"]["va_pet_info"])
    eater, eaten, kept = ids[0], ids[1], ids[2]
    await call(s, "copet.protect", kept)
    await call(s, "copet.swallow", eater, eaten)
    after = await call(s, "copet.getUserPetInfo")
    assert eaten not in after["va_pet_info"] and after["va_pet_info"][kept]["lock"] == 1
    assert await call(s, "copet.equip", eater) == "ok"
    assert (await call(s, "copet.getUserPetInfo"))["cur_pet"] == eater


async def test_transfer_and_egg(world: World) -> None:
    s, uid, left, right = await _parents(world)
    await call(s, "copet.bornTwins", left, right, 10)
    src, dst = 1, 2
    row = copet.load(world, uid)
    row["va_pet_info"][src]["qualifications"]["pow"]["cur"] = 10
    copet.save(world, row)
    room = await call(s, "copet.transfer", src, dst, 60)
    assert room["va_pet_info"][src]["qualifications"]["pow"]["cur"] == 0
    assert room["va_pet_info"][dst]["qualifications"]["pow"]["cur"] == 6
    egg = await call(s, "copet.changeToEgg", dst)
    assert egg["bagInfo"] and dst not in copet.load(world, uid)["va_pet_info"]
