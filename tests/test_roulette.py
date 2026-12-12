"""Experience plate (``modules/roulette.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import roulette, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


def _gold(world: World, uid: int) -> int:
    return int(user.get_fields(world, uid, ["gold_num"])["gold_num"])


async def test_spin_and_collect(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _character(world, 9601)
    uid = s.uid or 0
    assert await call(s, "roulette.getInitInfo") == {"freecount": 10, "count": 100, "areaid": 0}
    with pytest.raises(RpcError):
        await call(s, "roulette.recieveExp", 10000)  # no spin yet
    monkeypatch.setattr(roulette, "_roll", lambda: 8)
    got = await call(s, "roulette.start")
    assert got["areaid"] == 8 and got["freecount"] == 9 and got["costgold"] == 0
    level = user.master_level(world, uid)
    world.database.update(user.TABLE, {"gold_num": 1000}, [("uid", "=", uid)])
    got = await call(s, "roulette.recieveExp", 20000)
    assert got["exp"] == (level + 130) * 2 * 120 * 2 and got["costgold"] == 900 and got["areaid"] == 0
    assert _gold(world, uid) == 100
    with pytest.raises(RpcError):
        await call(s, "roulette.recieveExp", 15000)


async def test_batch(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _character(world, 9602)
    uid = s.uid or 0
    monkeypatch.setattr(roulette, "_roll", lambda: 1)
    world.database.update(user.TABLE, {"gold_num": 1000}, [("uid", "=", uid)])
    level = user.master_level(world, uid)
    got = await call(s, "roulette.batch", 10000, 3)  # free spins first, the rest kept
    assert got["freecount"] == 7 and got["count"] == 100 and got["costgold"] == 0
    assert got["exp"] == 3 * (level + 130) * 2 * 50
    got = await call(s, "roulette.batch", 10000, 8)  # 7 free + 1 paid
    assert got["freecount"] == 0 and got["count"] == 99 and got["costgold"] == 500
    with pytest.raises(RpcError):
        await call(s, "roulette.batch", 10000, 2)  # 1,000 gold: only 500 left
    assert _gold(world, uid) == 500
