"""Growth plan (``modules/growupplan.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


async def test_growth_plan(world: World) -> None:
    s = await _character(world, 8016, name="Pell")
    uid = s.uid or 0
    assert await call(s, "growupplan.getInfo") == -1
    with pytest.raises(RpcError):
        await call(s, "growupplan.fetchPrize", 0)  # not bought
    world.database.update("t_user", {"gold_num": 1000}, [("uid", "=", uid)])
    bought = await call(s, "growupplan.activation")
    assert (await call(s, "growupplan.getInfo"))["days"] == bought
    assert await call(s, "growupplan.fetchPrize", 0) == "ok"
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == 500
    with pytest.raises(RpcError):
        await call(s, "growupplan.fetchPrize", 0)  # once
    assert (await call(s, "growupplan.getInfo"))["prized"] == {0: 1}
