"""Fashion reinforcing and splitting (``modules/dress.py``)."""

from __future__ import annotations

from test_gameplay import _character
from test_horsedecoration import _use
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import bag, dress, exchange, item, user
from pirate_king_server.world import World

FASHION = 2100001  # strength table 1: level 1 needs 5 stones and 100,000 belly


async def test_reinforce_and_split(world: World) -> None:
    s = await _character(world, 9901)
    uid = s.uid or 0
    _gid, item_id = _use(world, uid, FASHION)
    assert (await call(s, "dress.reinforce", item_id))["success"] is False  # no stones
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(dress.FASHION_STONE, 5)
    the_bag.update()
    user.add_resource(world, uid, "belly_num", 100_000)
    user.add_resource(world, uid, "experience_num", 10**6)
    ret = await call(s, "dress.reinforce", item_id)
    assert ret["success"] is True and ret["level"] == 1
    row = item.get(world, item_id)
    assert row is not None and row["va_item_text"]["reinforce_level"] == 1
    assert (await call(s, "dress.reinforce", item_id))["success"] is False  # no stones left

    ret = await call(s, "dress.split", item_id)
    returned = int(world.table("DRESS_STRENGTH")[1]["returnNum"][1])
    assert ret["success"] is True and ret["va_items"] == {dress.FASHION_STONE: returned}
    assert exchange.load(world, uid)["item_id"] == item_id
    assert bag.Bag(world, uid).grid_id(item_id) == 0
    await call(s, "dress.changeFigure", FASHION)
    assert dress.get_room_info(world, uid)["cur_dress"] == FASHION
