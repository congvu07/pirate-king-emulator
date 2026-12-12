"""Campaign auto-battle (``modules/auto_atk.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character, _pushes
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import auto_atk, copy, hero, switch, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World

ARMY = 208  # copy 3: 1 stamina, 640 hero experience, 80 experience points per win


def _back(world: World, uid: int, seconds: int) -> None:
    row = auto_atk.load(world, uid)
    assert row is not None
    world.database.update(auto_atk.TABLE, {"last_atk_time": row["last_atk_time"] - seconds}, [("uid", "=", uid)])


async def test_auto_battle(world: World) -> None:
    s = await _character(world, 7997, name="Robin")
    uid = s.uid or 0
    copies = copy.Copies(world, uid)
    copies.add(3)
    copies.copies[3]["va_copy_info"]["defeat_id_times"][ARMY] = 1
    copies.save(3)
    with pytest.raises(RpcError):
        await call(s, "copy.startAutoAtk", 3, ARMY, 3)  # switch closed
    switch.open_switches(world, uid, [auto_atk.SWITCH_ATTACK_CONTINOUS])
    with pytest.raises(RpcError):
        await call(s, "copy.startAutoAtk", 3, 212, 3)  # army 212 not beaten yet
    assert await call(s, "copy.startAutoAtk", 3, ARMY, 4) == "ok"
    assert await call(s, "copy.attackOnce") == "err"  # nothing due yet
    with pytest.raises(RpcError, match="auto-battling"):  # the AutoAttackFilter hook
        await call(s, "copy.attack", 3, ARMY)

    stamina = user.current_execution(world, uid)
    experience = int(user.get_fields(world, uid, ["experience_num"])["experience_num"])
    _back(world, uid, 2 * auto_atk.AUTO_ATTACK_TIME + 30)
    result = await call(s, "copy.attackOnce")
    assert result["once_times"] == 2 and result["add_exp"] == 640 and result["experience"] == 80
    assert result["va_auto_atk_info"]["exp"] == 1280
    assert user.current_execution(world, uid) == stamina - 2
    assert int(user.get_fields(world, uid, ["experience_num"])["experience_num"]) == experience + 160
    # The client adds the experience but never the level: the heroes' real values follow the answer.
    assert await call(s, "copy.attackOnce") == "err"
    _back(world, uid, auto_atk.AUTO_ATTACK_TIME + 30)
    sent = _pushes(s)
    assert (await call(s, "copy.attackOnce"))["once_times"] == 1
    name, heroes = sent[-1]
    master = hero.master_row(world, uid)
    assert name == auto_atk.PUSH_HERO_PROPERTY
    assert {"hid": int(master["hid"]), "exp": int(master["exp"]), "level": int(master["level"]),
            "curHp": int(master["curHp"])} in heroes

    world.database.update("t_user", {"gold_num": 100}, [("uid", "=", uid)])
    done = await call(s, "copy.endAttackByGold")  # the last win, 5 gold
    assert done["once_times"] == 1 and int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == 95
    assert done["va_auto_atk_info"]["exp"] == 4 * 640
    assert auto_atk.load(world, uid)["start_time"] == 0  # type: ignore[index]
    # The client may still show the run: every call ends it cleanly instead of being refused.
    late = await call(s, "copy.attackOnce")
    assert late["once_times"] == 0 and late["items"]["bag"] == {}
    assert (await call(s, "copy.endAttackByGold"))["once_times"] == 0
    assert (await call(s, "copy.attackOnceByGold"))["once_times"] == 0
    assert await call(s, "copy.cancelAutoAtk") == {"va_auto_atk_info": auto_atk._empty_gains()}
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == 95

    # Wins due while away are counted at login.
    assert await call(s, "copy.startAutoAtk", 3, ARMY, 5) == "ok"
    _back(world, uid, 3 * auto_atk.AUTO_ATTACK_TIME)
    auto_atk.on_login(s)
    login = await call(s, "copy.checkWhenLogin")
    assert login["once_times"] == 3 and login["annihilate"] == 3 and login["times"] == 5
    assert await call(s, "copy.checkWhenLogin") == "ok"
    cancelled = await call(s, "copy.cancelAutoAtk")
    assert cancelled["va_auto_atk_info"]["exp"] == 3 * 640
