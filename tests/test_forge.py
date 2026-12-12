"""The forge: enhancing equipment, its cooldown, and the server-wide success probability."""

from __future__ import annotations

import random
import time

from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import bag, forge, hero, item, switch, user
from pirate_king_server.rpc import Session
from pirate_king_server.world import World

NOW = 1_700_000_000
SABER = 11001  # "Pirate Saber", given in the prologue; REINFORCEFEE 11: 12 belly for level 1, 38 for level 2


async def _with_saber(world: World, pid: int, level: int = 10) -> tuple[Session, int, int]:
    s = await _character(world, pid, name=f"Smith{pid}")
    uid = s.uid
    assert uid is not None
    switch.open_switches(world, uid, [forge.SWITCH_REINFORCE])
    master = hero.master_row(world, uid)
    master["level"] = level
    hero.save(world, master)
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(SABER, 1)
    the_bag.update()
    item_id = next(i for i in bag.Bag(world, uid).bags[bag.USER].values()
                   if i and item.get(world, i)["item_template_id"] == SABER)  # type: ignore[index]
    return s, uid, item_id


def _level(world: World, item_id: int) -> int:
    row = item.get(world, item_id)
    assert row is not None
    return int(row["va_item_text"]["reinforce_level"])


async def test_reinforce_raises_level_and_stats(world: World) -> None:
    s, uid, item_id = await _with_saber(world, 7401)
    before = user.get_fields(world, uid, ["belly_num"])["belly_num"]
    row = item.get(world, item_id)
    assert row is not None
    attack = item.arm_stats(world, row)["physical_attack"]
    # A new character (switch 11 closed) always succeeds.
    ret = await call(s, "forge.reinforce", item_id, False)
    assert ret["reinforce_success"] is True and ret["reinforce_time"] > 0 and ret["reinforce_freeze"] == 0
    assert _level(world, item_id) == 1
    assert user.get_fields(world, uid, ["belly_num"])["belly_num"] == before - 12
    row = item.get(world, item_id)
    assert row is not None
    assert item.arm_stats(world, row)["physical_attack"] == attack + 6  # reinforce_physical_attack
    cd = await call(s, "forge.getReinforceCD")
    assert cd["reinforce_time"] > 0 and cd["reinforce_freeze"] == 0
    # Weakening gives back the level's belly.
    assert await call(s, "forge.weakening", item_id, 1) is True
    assert _level(world, item_id) == 0
    assert user.get_fields(world, uid, ["belly_num"])["belly_num"] == before
    assert await call(s, "forge.weakening", item_id, 1) is False  # already 0


async def test_reinforce_limits_and_freeze(world: World) -> None:
    s, uid, item_id = await _with_saber(world, 7402, level=2)
    assert (await call(s, "forge.reinforce", item_id, False))["reinforce_success"]
    assert (await call(s, "forge.reinforce", item_id, False))["reinforce_success"]
    assert await call(s, "forge.reinforce", item_id, False) == []  # not above the main character's level
    assert _level(world, item_id) == 2
    # Ten minutes of cooldown freeze the forge; gold clears it.
    world.database.update("t_forge", {"reinforce_time": 2**31 - 1, "reinforce_freeze": 1}, [("uid", "=", uid)])
    hero_row = hero.master_row(world, uid)
    hero_row["level"] = 10
    hero.save(world, hero_row)
    assert await call(s, "forge.reinforce", item_id, False) == []
    world.database.update("t_forge", {"reinforce_time": 0, "reinforce_freeze": 0}, [("uid", "=", uid)])
    import time
    world.database.update("t_forge", {"reinforce_time": int(time.time()) + 90}, [("uid", "=", uid)])
    user.add_resource(world, uid, "gold_num", 10)
    assert await call(s, "forge.resetReinforceTime") == 2  # 90 s: two started minutes
    assert (await call(s, "forge.getReinforceCD"))["reinforce_time"] == 0
    # Someone else's item cannot be enhanced.
    _, _, other_item = await _with_saber(world, 7403)
    assert await call(s, "forge.reinforce", other_item, False) == []


async def test_reinforce_can_fail_once_the_newcomer_phase_ends(world: World) -> None:
    _, uid, item_id = await _with_saber(world, 7404, level=30)
    switch.open_switches(world, uid, [forge.SWITCH_FUNCTION_CHANGE])
    world.database.insert("t_global", {"sq_id": forge.GLOBAL_ID, "module_name": "forge", "value_1": 50,
                                       "value_2": 1, "value_3": 2**31 - 1})
    world.database.update("t_forge", {"reinforce_time": 0}, [("uid", "=", uid)])
    results = []
    for seed in range(20):
        world.database.update("t_forge", {"reinforce_time": 0, "reinforce_freeze": 0}, [("uid", "=", uid)])
        user.add_resource(world, uid, "belly_num", 1000)
        results.append(forge.reinforce(world, uid, item_id, False, now=NOW, rng=random.Random(seed)))
    assert all(isinstance(r, dict) for r in results)
    successes = sum(1 for r in results if isinstance(r, dict) and r["reinforce_success"])
    assert 0 < successes < 20
    assert _level(world, item_id) == successes


def test_probability_drifts_within_bounds(world: World) -> None:
    rng = random.Random(1)
    value, _ = forge.probability(world, now=NOW, rng=rng)
    assert 83 <= value <= 95
    assert forge.probability(world, now=NOW + 100, rng=rng)[0] == value  # until the next half hour
    seen = {forge.probability(world, now=NOW + 1800 * i, rng=rng)[0] for i in range(1, 40)}
    assert min(seen) >= forge.MIN_PROBABILITY and max(seen) <= forge.MAX_PROBABILITY
    assert len(seen) > 3


async def test_potential_refining(world: World) -> None:
    s = await _character(world, 7403, name="Smith7403")
    uid = s.uid or 0
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(10001, 1)  # refinable (potential 31): 20000 / 10000 belly
    the_bag.update()
    item_id = next(i for i in bag.Bag(world, uid).bags[bag.USER].values()
                   if i and item.get(world, i)["item_template_id"] == 10001)  # type: ignore[index]
    assert await call(s, "forge.randRefresh", item_id, 0) == {"refresh_success": False}  # switch closed
    switch.open_switches(world, uid, [forge.SWITCH_ARM_REFRESH])
    world.database.update("t_user", {"belly_num": 100000, "gold_num": 100, "vip": 9}, [("uid", "=", uid)])

    rolled = await call(s, "forge.randRefresh", item_id, 0)
    assert rolled["refresh_success"] and user.get_fields(world, uid, ["belly_num"])["belly_num"] == 80000
    text = item.get(world, item_id)["va_item_text"]  # type: ignore[index]
    assert forge.RAND_REFRESH in text and forge.FIXED_REFRESH in text
    assert await call(s, "forge.randRefreshAffirm", item_id) is True
    text = item.get(world, item_id)["va_item_text"]  # type: ignore[index]
    assert forge.RAND_REFRESH not in text and forge.FIXED_REFRESH not in text
    kept = {int(a): int(v) for a, v in text[forge.POTENTIAL].items()}
    assert await call(s, "forge.randRefreshAffirm", item_id) is False  # nothing waiting

    # Gold refining (VIP 9: gold type, 25 gold) only nudges the same potentials.
    fixed = await call(s, "forge.fixedRefresh", item_id, forge.FIXED_GOLD)
    assert fixed["refresh_success"] and set(fixed["potentiality"]) == set(kept)
    assert user.get_fields(world, uid, ["gold_num"])["gold_num"] == 75
    assert await call(s, "forge.fixedRefreshAffirm", item_id) is True
    assert await call(s, "forge.fixedRefresh", item_id, 9) == {"refresh_success": False}


async def test_transfer(world: World) -> None:
    from pirate_king_server.modules import bag, forge, item, switch, user

    s = await _character(world, 8009, name="Kuina")
    uid = s.uid or 0
    switch.open_switches(world, uid, [forge.SWITCH_REINFORCE])
    world.database.update("t_user", {"gold_num": 100}, [("uid", "=", uid)])
    assert (await call(s, "forge.getTransferInfo"))["transfer_time"] == 0
    the_bag = bag.Bag(world, uid)
    source_id, target_id = item.add(world, 10001)[0], item.add(world, 10001)[0]
    assert the_bag.add_item(source_id) and the_bag.add_item(target_id)
    the_bag.update()
    item.set_text(world, source_id, {**item.get(world, source_id)["va_item_text"], "reinforce_level": 3})  # type: ignore[index]
    master_level = user.master_level(world, uid)
    moved = await call(s, "forge.transfer", source_id, target_id)
    # Same template: the same fees buy back the same levels (capped by the character's level).
    assert moved[target_id]["va_item_text"]["reinforce_level"] == min(3, master_level)
    assert moved[source_id]["va_item_text"]["reinforce_level"] == 0
    assert (await call(s, "forge.getTransferInfo"))["transfer_time"] == 1
    await call(s, "forge.transfer", target_id, source_id)  # the second costs 10 gold
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == 90


async def test_potentiality_transfer(world: World) -> None:
    from pirate_king_server.modules import bag, forge, item, user

    s = await _character(world, 8010, name="Koala")
    uid = s.uid or 0
    world.database.update("t_user", {"gold_num": 150, "vip": 9}, [("uid", "=", uid)])  # VIP 9: 1 free a week
    the_bag = bag.Bag(world, uid)
    source_id, target_id = item.add(world, 10003)[0], item.add(world, 10003)[0]
    assert the_bag.add_item(source_id) and the_bag.add_item(target_id)
    the_bag.update()
    attr_id = next(iter(world.table("POTENTIALITY")[511]["potentiality_list"]))
    text = dict(item.get(world, source_id)["va_item_text"] or {})  # type: ignore[index]
    item.set_text(world, source_id, {**text, "potentiality": {attr_id: 42}})

    info = await call(s, "forge.getPotentialityTransfer")
    assert info["potentiality_free_time"] == 0 and info["potentiality_refresh_time"] > 0
    moved = await call(s, "forge.potentialityTransfer", source_id, target_id, forge.PTRANSFER_FREE)
    assert moved["transfer_success"]
    stored = {i: item.get(world, i)["va_item_text"]["potentiality"] for i in (source_id, target_id)}  # type: ignore[index]
    assert {int(k): v for k, v in stored[target_id].items()} == {attr_id: 42} and not stored[source_id]
    back = await call(s, "forge.potentialityTransfer", target_id, source_id, forge.PTRANSFER_FREE)
    assert back == {"transfer_success": False}  # the week's free one is used
    back = await call(s, "forge.potentialityTransfer", target_id, source_id, forge.PTRANSFER_GOLD)
    assert back["transfer_success"] and int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == 50


async def test_freeze_is_reported(world: World) -> None:
    """The attempt that reaches the cooldown limit says so, so the client offers to clear it with gold."""
    s, uid, item_id = await _with_saber(world, 7409)
    await call(s, "forge.getReinforceCD")  # the forge row
    near = int(time.time()) + forge.FREEZE_TIME - 1
    world.database.update("t_forge", {"reinforce_time": near, "reinforce_freeze": 0}, [("uid", "=", uid)])
    ret = await call(s, "forge.reinforce", item_id, False)
    assert ret["reinforce_freeze"] == 1 and ret["reinforce_time"] > near
    assert await call(s, "forge.reinforce", item_id, False) == []  # frozen
    world.database.update(user.TABLE, {"gold_num": 10_000}, [("uid", "=", uid)])
    assert await call(s, "forge.resetReinforceTime") > 0
    assert "reinforce_success" in await call(s, "forge.reinforce", item_id, False)


async def test_reinforce_to_max(world: World) -> None:
    s, uid, item_id = await _with_saber(world, 7410, level=8)
    world.database.update(user.TABLE, {"belly_num": 10_000_000}, [("uid", "=", uid)])
    ret = await call(s, "forge.reinforce", item_id, forge.SPECIAL_TO_MAX)
    assert ret["reinforce_success"] is True and _level(world, item_id) == 8 and ret["pk_level"] == 7
    assert await call(s, "forge.reinforce", item_id, forge.SPECIAL_TO_MAX) == []  # at the character's level
