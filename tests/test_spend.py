"""Gold-spending rewards (``modules/spend.py``) and rpcfw's fixed answers."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import spend, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


async def test_spend_log_and_event(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _character(world, 9971)
    uid = s.uid or 0
    assert await call(s, "spend.getInfo") == {"ret": "over", "res": []}  # the data's events ended in 2024
    user.add_resource(world, uid, "gold_num", 1000)
    user.add_resource(world, uid, "gold_num", -600)
    assert user.spent_gold_since(world, uid, "20000101") == 600

    config = world.table("SPEND_ACCUM")
    monkeypatch.setattr(spend, "running", lambda w: {int(i): c for i, c in config.items()})
    monkeypatch.setattr(spend, "_start_day", lambda c: "20000101")
    assert await call(s, "spend.getInfo") == {"ret": "ok", "res": {"gold_accum": 600, "reward": []}}
    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    got = await call(s, "spend.getReward", 1)  # 500 gold
    assert got["ret"] == "ok" and got["res"]["grid"]
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) > belly
    assert (await call(s, "spend.getInfo"))["res"]["reward"] == [1]
    with pytest.raises(RpcError):
        await call(s, "spend.getReward", 1)
    with pytest.raises(RpcError):
        await call(s, "spend.getReward", 2)  # 1000 gold


async def test_fixed_answers(world: World) -> None:
    s = await _character(world, 9972)
    assert await call(s, "change.changeMasterHeroHtid", 1) == {"error": "ok"}
    assert await call(s, "tehuishop.buy") == ["bag"]
    assert (await call(s, "pachinko.play"))["id"] == 2
