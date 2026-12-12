"""Honour shop (``modules/honourshop.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import bag, honourshop
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


async def test_buy(world: World) -> None:
    s = await _character(world, 9911)
    uid = s.uid or 0
    assert await call(s, "honourshop.honourInfo") == {"honourpoint": 0, "exiteminfo": {}}
    assert await call(s, "honourshop.exItemByHonour", 2, 1) == {"ret": "noPoint"}
    with pytest.raises(RpcError):
        await call(s, "honourshop.exItemByHonour", 99999, 1)
    honourshop.add_points(world, uid, 8000)
    got = await call(s, "honourshop.exItemByHonour", 2, 1)  # 3,500 honour, once ever
    assert got["ret"] == "ok" and got["items"]
    assert bag.Bag(world, uid).item_num_by_template(70609) == 1
    assert await call(s, "honourshop.honourInfo") == {"honourpoint": 4500, "exiteminfo": {2: 1}}
    assert await call(s, "honourshop.exItemByHonour", 2, 1) == {"ret": "noExTimes"}
    assert await call(s, "honourshop.exItemByHonour", 1, 1) in ({"ret": "noPoint"}, {"ret": "noLevel"})
