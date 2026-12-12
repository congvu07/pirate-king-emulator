"""Mount decorations (``modules/horsedecoration.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import bag, horsedecoration, user
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


def _use(world: World, uid: int, template_id: int) -> tuple[int, int]:
    the_bag = bag.Bag(world, uid)
    assert the_bag.add_by_template(template_id, 1)
    the_bag.update()
    return next((g, int(i["item_id"])) for g, i in bag.Bag(world, uid).bag_info()[bag.USER].items()
                if i and int(i["item_template_id"]) == template_id)


async def test_decorations(world: World) -> None:
    s = await _character(world, 9801)
    uid = s.uid or 0
    info = await call(s, "horsedecoration.getInfo")
    assert info["resource"] == 0 and info["va_info"]["suitposition"][1] == {"itemid": 0, "level": 0}
    with pytest.raises(RpcError):
        await call(s, "horsedecoration.setSuit", 101)  # not collected

    for template_id in (77001, 77002, 76013):  # decorations 101, 102 and 1,000 crystals
        gid, item_id = _use(world, uid, template_id)
        assert (await call(s, "bag.useItem", gid, item_id, 1))["use_success"]
    info = horsedecoration.load(world, uid)
    assert info["resource"] == 1000 and info["va_info"]["collection"] == {1: [101, 102]}

    assert await call(s, "horsedecoration.setSuit", 101) == "ok"
    assert await call(s, "horsedecoration.reinforce", 1, 0) == "ok"
    info = horsedecoration.load(world, uid)
    assert info["va_info"]["suitposition"][1] == {"itemid": 101, "level": 1} and info["resource"] == 849

    with pytest.raises(RpcError):
        await call(s, "horsedecoration.replace", 101)  # nothing drawn
    drawn = await call(s, "horsedecoration.refresh", 101, False)
    assert drawn["success"] == "ok" and len(drawn["refreshinfo"]) == 2
    assert all(1 <= a["star"] <= 7 for a in drawn["refreshinfo"])
    assert horsedecoration.load(world, uid)["resource"] == 849 - 85
    assert await call(s, "horsedecoration.replace", 101) == {"success": "ok"}
    kept = horsedecoration.load(world, uid)["va_info"]["refreshinfo"]["old_attr"][1][101]
    assert kept == drawn["refreshinfo"]

    world.database.update(user.TABLE, {"gold_num": 100}, [("uid", "=", uid)])
    locked = kept[0]["id"]
    again = await call(s, "horsedecoration.refresh", 101, [locked])
    assert again["refreshinfo"][0] == kept[0] and again["curgold"] == 80  # one lock: 20 gold

    with pytest.raises(RpcError):  # 150 gold
        await call(s, "horsedecoration.transfer", horsedecoration.TRANSFER_BY_GOLD, 101, 102)
    world.database.update(user.TABLE, {"gold_num": 200}, [("uid", "=", uid)])
    assert await call(s, "horsedecoration.transfer", horsedecoration.TRANSFER_BY_GOLD, 101, 102) == {"curgold": 50}
    old = horsedecoration.load(world, uid)["va_info"]["refreshinfo"]["old_attr"][1]
    assert old[102] == kept and old[101] == []


async def test_stat_items(world: World) -> None:
    """Devil-fruit experience, demon kernels, haki points and element stones from items."""
    from pirate_king_server.modules import apple_factory, haki, jewelry

    s = await _character(world, 9802)
    uid = s.uid or 0
    for template_id in (76206, 71011, 71001, 70730):  # 800 exp, 1,000 kernels, 1 haki attack, 25 element stones
        gid, item_id = _use(world, uid, template_id)
        assert (await call(s, "bag.useItem", gid, item_id, 1))["use_success"]
    assert apple_factory.load(world, uid) == {"apple_experience": 800, "demon_kernel": 1000}
    assert haki.load(world, uid)["va_hakiInfo"]["attack"] == 1
    assert jewelry.load(world, uid)["element"] == 25
