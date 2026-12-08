"""Feature switches (``modules/switch.py``)."""

from __future__ import annotations

from test_gameplay import _character
from test_user import pytestmark  # noqa: F401

from pirate_king_server.modules import switch
from pirate_king_server.world import World


async def test_handbook_order(world: World) -> None:
    """Haki and the arena open at their handbook levels, not with the first quests; old characters are repaired."""
    from pirate_king_server.modules import task

    config = world.table("SWITCH")
    assert all(int(c["type"]) not in (19, 54) for t in (15, 16) for c in config.get(t, {}).values())
    assert {"status": 4, "type": 54} in config[53005].values()
    assert {"status": 3, "type": 19} in config[1019].values()
    quests = world.table("TASKS")  # the arena quest is back in the main chain
    assert quests[11010]["nextTaskId"] == 1019 and quests[1037]["condition"][8] == {0: 1019}

    s = await _character(world, 8040, name="Usopp")
    uid = s.uid or 0
    switch.open_switches(world, uid, [19, 54])  # a character made before the fix
    switch.repair(world, uid)
    assert not switch.is_open(world, uid, 19) and not switch.is_open(world, uid, 54)
    world.database.insert(task.TABLE, {"kid": 987654, "taskId": 1019, "uid": uid, "complete_time": 0,
                                       "status": task.Status.ACCEPT, "va_task": []})
    switch.repair(world, uid)
    assert switch.is_open(world, uid, 19) and not switch.is_open(world, uid, 54)
