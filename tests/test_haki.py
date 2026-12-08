"""Haki trials (``modules/haki.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import haki, hero, switch, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


def _field(world: World, uid: int, name: str) -> int:
    return int(user.get_fields(world, uid, [name])[name])


async def test_haki(world: World) -> None:
    s = await _character(world, 8003, name="Nojiko")
    uid = s.uid or 0
    assert (await call(s, "haki.gethakiInfo"))["bellyTimes"] == 20  # loaded before haki opens
    with pytest.raises(RpcError):
        await call(s, "haki.trial", 1)
    switch.open_switches(world, uid, [haki.SWITCH_HAKI])
    world.database.update("t_user", {"belly_num": 3_000_000, "gold_num": 1000}, [("uid", "=", uid)])

    result = await call(s, "haki.trial", 1)
    assert result["isWin"] in ("win", "lose") and result["arenaId"] in (1, 2)
    gained = sum(result.get(k, 0) for k in ("attack", "defense", "hp"))
    assert 5 <= gained <= 13
    assert _field(world, uid, "belly_num") == 2_900_000
    info = await call(s, "haki.hakiInfo")
    assert info["bellyTimes"] == 19 and sum(info["hakiInfo"][k] for k in ("attack", "defense", "hp")) == gained

    gold = await call(s, "haki.trial", 2)  # 200 gold; always wins in the lower arenas
    assert gold["isWin"] == "win" and _field(world, uid, "gold_num") == 800
    with pytest.raises(RpcError):
        await call(s, "haki.allTrial", 1)  # 18 belly trials left, 20 needed

    # Spending points on a hero.
    row = haki.load(world, uid)
    row["va_hakiInfo"]["attack"] = 60
    haki._save(world, uid, row)
    master = hero.master_row(world, uid)
    with pytest.raises(RpcError):
        await call(s, "haki.addProperty", master["htid"], {"attack": 61})
    hakis = await call(s, "haki.addProperty", master["htid"], {"attack": 60})
    assert hakis["attack"]["expe"] == 60 and hakis["attack"]["level"] == 1  # 50 points for level 1
    assert haki.load(world, uid)["va_hakiInfo"]["attack"] == 0

    assert await call(s, "haki.levelupHakiScene") == "ok"
    assert (await call(s, "haki.hakiInfo"))["hakiInfo"]["arenaId"] == 9
