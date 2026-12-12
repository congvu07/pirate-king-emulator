"""Harbours (``modules/port.py``)."""

from __future__ import annotations

import time

from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import captain, harbor_bots, port
from pirate_king_server.world import World


async def test_berths(world: World) -> None:
    a = await _character(world, 7901, name="Usopp")
    b = await _character(world, 7902, name="Nami")
    assert a.uid is not None and b.uid is not None
    assert await call(a, "port.getPort") == 0
    assert await call(a, "port.selfBerthInfo") == []
    # Town 3's harbours: 8 (neutral) and 9, 10 (camps); see TOWN.town_enter_ports.
    assert port.enter_port_of_town(world, 3) == 0 and port.enter_port_of_town(world, 3, 1) == 8
    port.move_into_port(world, a.uid, 8)
    port.move_into_port(world, b.uid, 8)
    info = await call(b, "port.selfBerthInfo")
    assert info["page_count"] == 1 and info["page_id"] == 1
    # The players first, then the harbour bots moored when the berths were looked at (``harbor_bots``).
    names = [s["uname"] for s in info["data"].values()]
    assert names[:2] == ["Usopp", "Nami"] and len(names) == 2 + harbor_bots.BOTS_PER_PORT
    assert info["data"][1]["boat_type"] == 1 and info["data"][2]["place_id"] == 2

    # Moving within the town: only to a neutral harbour or the camp's own, once every 6 hours.
    assert int(world.table("PORT")[9]["port_type"]) != port.PORT_TYPE_NEUTRAL
    assert (await call(a, "port.moveInPort", 9))["move_success"] is False  # another camp's (no camp yet)
    assert (await call(a, "port.moveInPort", 8))["move_success"] is False  # already there
    world.database.update("t_user", {"group_id": int(world.table("PORT")[9]["port_type"])}, [("uid", "=", a.uid)])
    moved = await call(a, "port.moveInPort", 9)
    assert moved["move_success"] is True
    assert await call(a, "port.getMoveCD") >= int(time.time()) + port.PORT_MOVE_TIME - 5
    assert (await call(a, "port.moveInPort", 8))["move_success"] is False  # cooldown


def test_harbour_bonuses_on_sailing(world: World) -> None:
    plain = captain.sail_belly(world, 1, 1, 0)
    assert plain == 290
    harbour = next(p for p, data in world.table("PORT").items() if int(data["port_modulus"]) != 10000
                   or data.get("port_attrs"))
    data = world.table("PORT")[harbour]
    attrs = port.port_attrs(world, int(harbour))
    expected = int((290 + attrs[port.ATTR_VOYAGE_MODIFY]) * int(data["port_modulus"]) / 10000
                   * (1 + attrs[port.ATTR_VOYAGE_BELLY_PERCENT] / 10000))
    assert abs(captain.sail_belly(world, 1, 1, 0, int(harbour)) - expected) <= 1
