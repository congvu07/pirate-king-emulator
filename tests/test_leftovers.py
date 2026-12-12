"""The last same-server calls (``user.delUser``, ``blood.*``) and the client's item texts."""

from __future__ import annotations

import time

import pytest
from test_gameplay import _character
from test_user import call, new_session, pytestmark  # noqa: F401

from pirate_king_server.content import item_text
from pirate_king_server.modules import user
from pirate_king_server.world import World


async def test_delete_and_take_back(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    s = new_session(world)
    assert await call(s, "user.login", "20002") == "ok"
    assert await call(s, "user.createUser", 2, "Buggy") == "ok"
    (char,) = await call(s, "user.getUsers")
    uid = char["uid"]
    assert await call(s, "user.delUser", uid) == "ok"
    assert await call(s, "user.delUser", uid) == "fake"  # already put aside
    (char,) = await call(s, "user.getUsers")
    assert char["dtime"] > time.time()
    assert await call(s, "user.cancelDel", uid) == "ok"
    (char,) = await call(s, "user.getUsers")
    assert char["dtime"] == 0  # "never" again
    assert await call(s, "user.delUser", uid) == "ok"
    later = time.time() + user.SUSPEND_DAY * 86400 + 5
    monkeypatch.setattr(user.time, "time", lambda: later)
    assert await call(s, "user.getUsers") == []  # gone for good
    assert await call(s, "user.cancelDel", uid) == "user_not_found"


async def test_blood_rooms(world: World) -> None:
    s = await _character(world, 9911, name="Jango")
    assert await call(s, "blood.create", 1001, False, 0) == "ok"
    assert await call(s, "blood.create", 1001, False, 0) == "err"
    assert await call(s, "blood.join", 5) == "err"


def test_item_texts() -> None:
    assert item_text.clean("name", "天使指环改良版") == "Angel Ring (Improved)"
    assert item_text.clean("info", "每升一级增加生命2%\\n每升一级增加生命200") == \
        "Each level: HP +2%&#13;Each level: HP +200"
    assert item_text.clean("info", "上场第1、2次受到普通攻击伤害和第1、2次受到怒气攻击伤害分别减少5%") == \
        "Damage from the 1st and 2nd normal attacks and the 1st and 2nd rage attacks taken is reduced by 5%"
    assert item_text.clean("info", "普通攻击和怒气攻击时，对怒气小于等于66目标伤害增加38%") == \
        "Normal and rage attacks deal 38% more damage to targets with 66 Rage or less"
    assert item_text.clean("info", "lớn sáp nến.Sau khi đông cứng；có thể！") == "lớn sáp nến. Sau khi đông cứng; có thể!"
    assert item_text.clean("name", "卍-Vô ngôn kiếm-卍") == "Vô ngôn kiếm"
    assert item_text.clean("itemSmall", "a.png") == "a.png"
