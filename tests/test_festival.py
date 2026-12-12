"""Festivals (``modules/festival.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import festival, user
from pirate_king_server.world import World


async def test_off_with_this_data(world: World) -> None:
    s = await _character(world, 9601)
    assert await call(s, "festival.getFestivalUserInfo") in (False, {"times": 0, "point": 0})
    assert await call(s, "festival.flopCards", 0) == {"ret": "noFestival"}
    assert await call(s, "festival.getExchangePoint") == "noFestival"
    assert await call(s, "festival.exchangeItem", 0) == "err"


async def test_card_flipping(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _character(world, 9602)
    uid = s.uid or 0
    on = {"festival_flopcard_onoff": 1, "festival_flopcard_point": 2, "festival_point_max": 3}
    monkeypatch.setattr(festival, "running", lambda world, now=None: on)
    assert await call(s, "festival.getFestivalUserInfo") == {"times": 0, "point": 0}
    assert await call(s, "festival.flopCards", 0) == {"ret": "noTimes"}
    for _ in range(5):
        festival.add_point(world, uid, festival.SAIL)
    assert await call(s, "festival.getFestivalUserInfo") == {"times": 1, "point": 3}  # capped at 3
    belly = int(user.get_fields(world, uid, ["belly_num"])["belly_num"])
    got = await call(s, "festival.flopCards", 2)
    assert got["ret"] == "ok" and len(got["cardsInfo"]) == festival.CARD_NUM
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) > belly  # every card pays belly
    assert await call(s, "festival.flopCards", 2) == {"ret": "noTimes"}


async def test_shop(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = await _character(world, 9603)
    uid = s.uid or 0
    shop = dict(world.table("FESTIVALMALL")[1])
    monkeypatch.setattr(festival, "mall", lambda world, now=None: shop)
    template_id, price = next((int(t), int(p)) for t, p in shop["festival_exchangeitems"].items())
    assert (await call(s, "festival.exchangeItem", template_id))["ret"] == "noPoint"
    user.add_resource(world, uid, "gold_num", price)
    user.add_resource(world, uid, "gold_num", -price)  # a point a gold spent
    assert await call(s, "festival.getExchangePoint") == {"point": price}
    got = await call(s, "festival.exchangeItem", template_id)
    assert got["ret"] == "ok" and got["items"]
    assert await call(s, "festival.getExchangePoint") == {"point": 0}
