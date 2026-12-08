"""Mail (``modules/mail.py``)."""

from __future__ import annotations

import pytest
from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import item, mail
from pirate_king_server.rpc import RpcError
from pirate_king_server.world import World


async def test_mail(world: World) -> None:
    a, b = await _character(world, 7991, name="Usopp"), await _character(world, 7992, name="Sanji")
    assert await call(a, "mail.sendMail", b.uid, "Hi", "Dinner?") is True
    assert await call(a, "mail.sendMail", b.uid, "x" * 16, "") is False
    with pytest.raises(RpcError):
        await call(a, "mail.sendMail", a.uid, "Me", "")
    box = await call(b, "mail.getPlayMailList", 0, 10)
    assert box["mail_number"] == 1 and box["list"][0]["sender_uname"] == "Usopp"
    mid = box["list"][0]["mid"]
    detail = await call(b, "mail.getMailDetail", mid)
    assert detail["content"] == "Dinner?"
    assert (await call(b, "mail.getMailBoxList", 0, 10))["list"][0]["read_time"] > 0
    with pytest.raises(RpcError):
        await call(a, "mail.getMailDetail", mid)  # not the receiver

    # A system mail with items attached.
    template = int(next(iter(world.table("ITEMS"))))
    ids = item.add(world, template, 1)
    item_mid = mail.send_items(world, b.uid or 0, ids, 0, [])
    mail.send_system(world, b.uid or 0, mail.BOAT_BEING_ORDER_SUCCESS, [mail.template_user(world, a.uid or 0), 10])
    assert (await call(b, "mail.getSysMailList", 0, 10))["mail_number"] == 1
    items = await call(b, "mail.getSysItemMailList", 0, 10)
    assert items["list"][0]["mid"] == item_mid
    assert set((await call(b, "mail.getMailDetail", item_mid))["va_extra"]["items"]) == set(ids)
    fetched = await call(b, "mail.fetchAllItems", item_mid)
    assert fetched["fetch_success"] and fetched["bag_modify"]
    assert (await call(b, "mail.getSysItemMailList", 0, 10))["mail_number"] == 0

    assert await call(b, "mail.deleteMail", mid) is True
    assert await call(b, "mail.deleteMail", mid) is False
    assert await call(b, "mail.deleteAllSystemMail") is True
    assert (await call(b, "mail.getMailBoxList", 0, 10))["mail_number"] == 0
