"""Welfare: the daily salaries and the recharge chests."""

from __future__ import annotations

from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import charity, user
from pirate_king_server.world import World


async def test_salaries(world: World) -> None:
    s = await _character(world, 8501, name="Brook")
    uid = s.uid or 0
    fields = user.get_fields(world, uid, ["belly_num", "prestige_num"])
    belly, prestige = int(fields["belly_num"]), int(fields["prestige_num"])
    world.database.update(user.TABLE, {"vip": 1}, [("uid", "=", uid)])
    got = await call(s, "charity.onClicktoFetchSalary")
    assert got["PresigeSalary"] == "ok" and got["bountySalary"] == "ok" and got["VipSalary"] is not None
    level = user.master_level(world, uid)
    # the prestige tier; bounty 0 points: 10000; VIP 1: prize 201, 1200 belly per level
    by_prestige = charity._tier(world.table("PRESTIGE_SALARY"), prestige)
    assert int(user.get_fields(world, uid, ["belly_num"])["belly_num"]) == belly + by_prestige + 10000 + 1200 * level
    again = await call(s, "charity.onClicktoFetchSalary")
    assert again == {"PresigeSalary": "err", "bountySalary": "err", "VipSalary": "err"}


async def test_recharge_chests(world: World) -> None:
    s = await _character(world, 8502, name="Jinbe")
    uid = s.uid or 0
    assert await call(s, "charity.fetchCharity", 0) == "err"  # nothing charged
    world.database.insert("t_bbpay_gold", {"uid": uid, "gold_num": 150000})
    got = await call(s, "charity.fetchCharity", 0)
    assert got["prized_id"] == 1 and got["bag"]
    assert await call(s, "charity.fetchCharity", 0) == "err"  # once
    assert await call(s, "charity.fetchCharity", 1) == "err"  # 200,000 needed
    assert (await call(s, "charity.getCharityInfo"))["prize_id"] == 1
