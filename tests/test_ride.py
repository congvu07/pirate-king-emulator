"""Mounts (``modules/ride.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import bag, ride
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


async def test_mounts(world: World) -> None:
    s = await _character(world, 9961)
    uid = s.uid or 0
    assert (await call(s, "ride.getInfo"))["ridids"] == [1, 2, 3]
    with pytest.raises(RpcError):
        await call(s, "ride.mount", 7)
    assert ride.add_ride(world, uid, 7) and not ride.add_ride(world, uid, 7)
    await call(s, "ride.mount", 7)
    assert (await call(s, "ride.getInfo"))["cur_ride"] == 7
    await call(s, "ride.disMount")
    assert (await call(s, "ride.getInfo"))["cur_ride"] == 0
    assert await call(s, "ride.receiveCellectReward", 1)
    assert bag.Bag(world, uid).item_num_by_template(ride.COLLECT_REWARD) == 1
    assert await call(s, "ride.receiveCellectReward", 1) == "err"
    assert await call(s, "ride.getCellectInfo") is None
