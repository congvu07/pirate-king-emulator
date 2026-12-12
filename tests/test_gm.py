"""The GM tool and the exchange page (``net/portal/gm.py``, ``net/portal``)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from test_gameplay import _character
from test_user import pytestmark  # noqa: F401

from pirate_king_server.content import item_text
from pirate_king_server.modules import hero, user
from pirate_king_server.net.portal import FIRST_ID, GOLD_PER_POINT, WELCOME_BALANCE, Accounts, Portal
from pirate_king_server.net.portal import gm as gm_tool
from pirate_king_server.world import World

CLIENT = Path(__file__).resolve().parents[1] / "client"


def _portal(world: World) -> Portal:
    return Portal(Accounts(world.database), lambda *a: "", world=world, client_root=CLIENT)


def _post(portal: Portal, path: str, form: dict[str, str], cookie: str = "", peer: str = "127.0.0.1") -> Any:
    return portal.respond("POST", path, {}, {k: [v] for k, v in form.items()}, {"cookie": cookie, ":peer": peer})


def _cookie(response: Any) -> str:
    return str(dict(response.headers)["Set-Cookie"].split(";")[0])


async def _gm(world: World) -> tuple[Portal, str, int]:
    portal = _portal(world)
    assert portal.accounts.register("captain1", "secret1", "code123") == FIRST_ID
    s = await _character(world, portal.accounts.key(FIRST_ID), name="Usopp")  # type: ignore[arg-type]
    assert s.uid is not None
    remote = _post(portal, "/admin/setup", {"password": "gmpass99", "password2": "gmpass99"}, peer="192.168.2.9")
    assert b"server PC itself" in remote.body and not portal.gm.has_password()  # set up from this machine only
    r = _post(portal, "/admin/setup", {"password": "gmpass99", "password2": "gmpass99"})
    assert r.status == 303 and portal.gm.has_password()
    return portal, _cookie(r), s.uid


async def test_gm_login(world: World) -> None:
    portal, cookie, _ = await _gm(world)
    assert b"Enter the GM password" in portal.respond("GET", "/admin", {}, {}, {}).body
    assert b"Wrong GM password" in _post(portal, "/admin/login", {"password": "nope"}).body
    again = _post(portal, "/admin/login", {"password": "gmpass99"})
    assert again.status == 303
    page = portal.respond("GET", "/admin", {}, {}, {"cookie": _cookie(again)}).body.decode()
    assert "SERVER IS RUNNING" in page and "Add Belly" in page and "PGaming" not in page
    _post(portal, "/admin/logout", {}, cookie)
    assert b"Enter the GM password" in portal.respond("GET", "/admin", {}, {}, {"cookie": cookie}).body


async def test_gm_buttons(world: World) -> None:
    portal, cookie, uid = await _gm(world)
    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    page = _post(portal, "/admin", {"action": "addGold", "target": "captain1", "amount": ""}, cookie).body.decode()
    assert "Usopp: Gold 100,000,000." in page
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == gold + 100_000_000
    _post(portal, "/admin", {"action": "addBeri", "target": "Usopp", "amount": "5"}, cookie)  # by character name
    page = _post(portal, "/admin", {"action": "addVIP", "target": "captain1", "amount": ""}, cookie).body.decode()
    assert "VIP set to 12" in page and int(user.get_fields(world, uid, ["vip"])["vip"]) == 12
    level = int(hero.master_row(world, uid)["level"])
    _post(portal, "/admin", {"action": "addMainHero1Level", "target": "captain1", "amount": ""}, cookie)
    assert int(hero.master_row(world, uid)["level"]) == level + 1
    page = _post(portal, "/admin", {"action": "addHakiNumber", "target": "captain1"}, cookie).body.decode()
    assert "not unlocked haki" in page  # no t_haki row yet
    page = _post(portal, "/admin", {"action": "addGold", "target": "nobody"}, cookie).body.decode()
    assert "No game account or character" in page
    mails = world.database.conn.execute("SELECT COUNT(*) FROM t_mail WHERE reciever_uid = ?", (uid,)).fetchone()[0]
    _post(portal, "/admin", {"action": "addItemGemLv8", "target": "captain1"}, cookie)
    after = world.database.conn.execute("SELECT COUNT(*) FROM t_mail WHERE reciever_uid = ?", (uid,)).fetchone()[0]
    assert after > mails
    page = _post(portal, "/admin", {"page": "showDetailAccount", "target": "captain1"}, cookie).body.decode()
    assert "Account details" in page and "captain1" in page and f"{WELCOME_BALANCE:,}" in page


async def test_exchange(world: World) -> None:
    portal = _portal(world)
    portal.accounts.register("nami1234", "oranges", "tangerine")
    s = await _character(world, portal.accounts.key(FIRST_ID), name="Nami")  # type: ignore[arg-type]
    uid = s.uid
    assert uid is not None
    r = _post(portal, "/login", {"name": "nami1234", "password": "oranges"})
    cookie = _cookie(r)
    page = portal.respond("GET", "/exchange", {}, {}, {"cookie": cookie}).body.decode()
    assert "Server 1" in page and "Nami" in page and "PGaming" not in page
    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    r = _post(portal, "/exchange", {"uid": str(uid), "points": "3"}, cookie)
    assert "Exchange+done" in dict(r.headers)["Location"]
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == gold + 3 * GOLD_PER_POINT
    assert portal.accounts.balance(FIRST_ID) == WELCOME_BALANCE - 3
    charged = world.database.conn.execute("SELECT SUM(gold_num) FROM t_bbpay_gold WHERE uid = ?", (uid,))
    assert charged.fetchone()[0] == 3 * GOLD_PER_POINT
    assert int(user.get_fields(world, uid, ["vip"])["vip"]) >= 1  # VIP from the top-ups
    r = _post(portal, "/exchange", {"uid": str(uid), "points": "300000"}, cookie)  # past the gold cap
    assert "2%2C000%2C000%2C000" in dict(r.headers)["Location"]
    assert portal.accounts.balance(FIRST_ID) == WELCOME_BALANCE - 3  # refunded
    r = _post(portal, "/exchange", {"uid": "999999", "points": "1"}, cookie)
    assert "choose+one+of+your+characters" in dict(r.headers)["Location"]


async def test_gm_lists(world: World) -> None:
    portal, cookie, uid = await _gm(world)
    page = _post(portal, "/admin", {"page": "sendItemWithMail", "target": "captain1"}, cookie).body.decode()
    assert "Send item" in page and ("itemBig/" in page or "itemSmall/" in page)
    page = _post(portal, "/admin/item", {"target": "captain1", "list": "mount"}, cookie).body.decode()
    assert "Mounts" in page
    for which in ("equip", "gem", "gift", "misc"):
        page = _post(portal, "/admin/item", {"target": "captain1", "list": which}, cookie).body.decode()
        assert f'class="brk-btn on" name="list" value="{which}"' in page and 'name="id" value="' in page
    lists = {k: {i["id"] for i in portal.gm.items() if gm_tool._in_list(k, int(i["type"]))} for k in gm_tool.ITEM_LISTS}
    assert lists["all"] == set().union(*(v for k, v in lists.items() if k != "all"))  # misc holds the rest
    levels = {i["level"] for i in portal.gm.items() if i["id"] in lists["equip"]}
    assert "Use level" in page and any(v.startswith("Lv. ") for v in levels)
    chests = [i for i in portal.gm.items() if i.get("itemBig") == "itemBig/30004.jpg"]  # a shared stand-in
    assert chests and sum(i["picture"] == i["itemSmall"] for i in chests) > len(chests) // 2  # their own icons
    assert not portal.gm._has_picture("itemSmall/jin_8_pifeng_102.png")  # a TIFF file no browser shows
    gems = [i for i in portal.gm.items() if i["id"] in lists["gem"]]
    assert gems and all(not item_text.HAN.search(i.get("name", "") + i.get("info", "")) for i in portal.gm.items())
    page = _post(portal, "/admin/item", {"target": "captain1", "id": "manual", "manual": "120015"},
                 cookie).body.decode()
    assert "item 120015 sent to the mailbox" in page
    page = _post(portal, "/admin", {"page": "sendHeroWithMail", "target": "captain1"}, cookie).body.decode()
    assert "Add crewmate" in page and "headbig/" in page
    owned = set(hero.all_htids(world, uid))
    htid = next(h["htid"] for h in portal.gm.heroes() if int(h["htid"]) not in owned and h["htid"] == h["modelId"])
    page = _post(portal, "/admin/hero", {"target": "captain1", "id": htid}, cookie).body.decode()
    assert f"crewmate {htid} added" in page and int(htid) in hero.all_htids(world, uid)
