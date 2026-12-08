"""Daily tasks (``modules/daytask.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import daytask, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


def _field(world: World, uid: int, name: str) -> int:
    return int(user.get_fields(world, uid, [name])[name])


async def test_daily_tasks(world: World) -> None:
    s = await _character(world, 7951)
    uid = s.uid or 0
    info = await call(s, "daytask.getInfo")
    assert info["level"] == 1 and info["complete_num"] == 0 and len(info["canAccept"]) == 5
    assert info["left_free_refresh_num"] == 1 and info["accept"] == [] and len(info["target_type"]) == 1
    # Take a gold-spending task: spending gold counts for it.
    tasks = world.table("DAYTASK")
    record = daytask.load(world, uid)
    gold_task = next(t for t, c in tasks.items() if int(c["type"]) == daytask.COST_GOLD and
                     int(t) in world.table("DAYTASK_LIB")[1]["weigth"].values())
    record["va_daytask"]["canAccept"][0] = int(gold_task)
    daytask._save(world, record)
    taken = await call(s, "daytask.accept", gold_task, 0)
    assert taken["ret"] == "ok" and taken["res"]["status"] == daytask.ACCEPT
    with pytest.raises(RpcError):
        await call(s, "daytask.complete", gold_task)  # not done
    need = int(tasks[gold_task]["count"])
    world.database.update("t_user", {"gold_num": 100}, [("uid", "=", uid)])
    for _ in range(need):
        user.add_resource(world, uid, "gold_num", -1)
    assert (await call(s, "daytask.getInfo"))["accept"][0]["status"] == daytask.CAN_SUBMIT
    experience = _field(world, uid, "experience_num")
    done = await call(s, "daytask.complete", gold_task)
    assert done["ret"] == "ok" and len(done["res"]["canAccept"]) == 5
    assert _field(world, uid, "experience_num") == experience + int(tasks[gold_task]["experience"])
    info = await call(s, "daytask.getInfo")
    assert info["complete_num"] == 1 and info["integral"] >= int(tasks[gold_task]["integral"])
    assert info["accept"] == []

    # Renewing the offer: once free, then 5 gold.
    assert (await call(s, "daytask.freeRefreshTask"))["ret"] == "ok"
    with pytest.raises(RpcError):
        await call(s, "daytask.freeRefreshTask")
    gold = _field(world, uid, "gold_num")
    await call(s, "daytask.goldRefreshTask")
    assert _field(world, uid, "gold_num") == gold - daytask.REFRESH_COST_GOLD

    # Points open the rewards.
    record = daytask.load(world, uid)
    record["integral"] = 30
    daytask._save(world, record)
    belly, gold = _field(world, uid, "belly_num"), _field(world, uid, "gold_num")
    reward = await call(s, "daytask.getIntegralReward")
    assert reward["integral_reward"][:3] == [1, 1, 0]  # 15 → 30000 belly, 30 → 50 gold
    assert _field(world, uid, "belly_num") == belly + 30000 and _field(world, uid, "gold_num") == gold + 50

    # Abandon.
    offer = (await call(s, "daytask.getInfo"))["canAccept"]
    await call(s, "daytask.accept", offer[1]["taskId"], 1)
    assert await call(s, "daytask.abandon", offer[1]["taskId"]) == "ok"
    assert (await call(s, "daytask.getInfo"))["accept"] == []
