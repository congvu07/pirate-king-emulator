"""The website (``net/portal``): register, log in, member page, server list, Play page."""

from __future__ import annotations

import asyncio
from pathlib import Path

from pirate_king_server.net.http import HttpServer, LauncherConfig, start_http
from pirate_king_server.net.portal import FIRST_ID, Accounts, Portal
from pirate_king_server.persistence.db import Database
from pirate_king_server.world import World


def _site(tmp_path: Path) -> tuple[HttpServer, Portal]:
    client = tmp_path / "T9NuoYa"
    client.mkdir()
    web = HttpServer(client, LauncherConfig(game_port=8002))
    web.portal = Portal(Accounts(Database(tmp_path / "web.db")), web.play_page)
    return web, web.portal


def test_accounts(tmp_path: Path) -> None:
    accounts = Accounts(Database(tmp_path / "a.db"))
    assert isinstance(accounts.register("1abcdef", "secret1", "code123"), str)  # must start with a letter
    assert isinstance(accounts.register("luffy", "secret1", "code123"), str)  # too short
    assert isinstance(accounts.register("luffy1", "short", "code123"), str)
    assert accounts.register("luffy1", "secret1", "code123") == FIRST_ID
    assert accounts.register("zoro22", "secret2", "code456") == FIRST_ID + 1
    assert isinstance(accounts.register("LUFFY1", "secret1", "code123"), str)  # taken, any case
    assert accounts.login("luffy1", "secret1") == FIRST_ID and accounts.login("luffy1", "wrong12") is None
    assert accounts.check_code("luffy1", "code123") == FIRST_ID and accounts.check_code("luffy1", "x") is None
    accounts.set_password(FIRST_ID, "newpass")
    assert accounts.login("luffy1", "newpass") == FIRST_ID and accounts.login("luffy1", "secret1") is None
    row = accounts.db.conn.execute("SELECT password, code FROM t_web_account").fetchone()
    assert "newpass" not in row["password"] and "code123" not in row["code"]


def test_pages(tmp_path: Path) -> None:
    web, portal = _site(tmp_path)

    def get(path: str, cookie: str = "") -> tuple[int, str, dict[str, str]]:
        r = portal.respond("GET", path, {}, {}, {"cookie": cookie, "host": "192.168.1.5:8080"})
        return r.status, r.body.decode(), dict(r.headers)

    status, page, _ = get("/")
    assert status == 200 and "Log in" in page and "Register" in page and "PIRATE KING 2023" in page
    assert get("/member")[0] == 303 and get("/servers")[0] == 303 and get("/play")[0] == 303

    r = portal.respond("POST", "/register", {}, {"name": ["nami123"], "password": ["oranges"],
                                                 "password2": ["oranges"], "code": ["tangerine"]}, {})
    assert r.status == 303 and dict(r.headers)["Location"] == "/member"
    cookie = dict(r.headers)["Set-Cookie"].split(";")[0]
    assert "HttpOnly" in dict(r.headers)["Set-Cookie"]
    status, page, _ = get("/member", cookie)
    assert "nami123" in page and ">Play</a>" in page and 'href="/servers"' in page and "Webshop" in page
    key = portal.accounts.key(FIRST_ID)
    assert len(key) == 24 and f"http://192.168.1.5:8080/play/{key}" in page  # the member page shows the link
    # Play pops the server list up; the server opens the game in a new tab.
    popup = page.split('id="servers"')[1]
    assert "show('servers')" in page and f'href="/play/{key}" target="_blank"' in popup
    assert "<dialog" not in page and "<dialog" not in get("/")[1]  # unknown to Coowon (Chromium 32)
    status, page, _ = get("/servers", cookie)
    assert f'href="/play/{key}"' in page
    assert get("/play", cookie)[2]["Location"] == f"/play/{key}"
    status, page, _ = get(f"/play/{key}")  # the link works without logging in
    assert "pirateking:" in page and f"sid={key}" in page and "sid=1000" not in page and "Account 1000" in page
    page = web.launcher_page("192.168.1.5:8080", key, embed=True)
    assert "host=192.168.1.5" in page and f"pid={key}" in page and "pid=1000" not in page
    assert get("/play/" + "x" * 24)[0] == 303  # an unknown key
    # The account's bare number no longer opens it; its key does.
    assert "website" in web.launcher_page("192.168.1.5:8080", "1000") and "pid=" not in web.launcher_page(
        "192.168.1.5:8080", "1000", embed=True)
    assert f"sid={key}" in web.launcher_page("192.168.1.5:8080", key)
    assert "pid=" not in web.launcher_page("192.168.1.5:8080", "1001", embed=True)  # no plain numbers with the website
    # A new link replaces the old one.
    portal.respond("POST", "/newlink", {}, {}, {"cookie": cookie})
    assert portal.accounts.key(FIRST_ID) != key and get(f"/play/{key}")[0] == 303
    assert get("/", cookie)[0] == 303  # logged in: home goes to the member page

    # Wrong password, then log out.
    r = portal.respond("POST", "/login", {}, {"name": ["nami123"], "password": ["apples1"]}, {})
    assert "msg=" in dict(r.headers)["Location"]
    portal.respond("POST", "/logout", {}, {}, {"cookie": cookie})
    assert get("/member", cookie)[0] == 303
    # Forgotten password: the security code sets a new one.
    r = portal.respond("POST", "/forgot", {}, {"name": ["nami123"], "code": ["tangerine"], "password": ["melons1"]},
                       {})
    assert dict(r.headers)["Location"] == "/member"
    assert portal.accounts.login("nami123", "melons1") == FIRST_ID
    # Pictures, and nothing else, under /WebRes/.
    assert portal.respond("GET", "/WebRes/logo1.png", {}, {}, {}).body.startswith(b"\x89PNG")
    assert portal.respond("GET", "/WebRes/../__init__.py", {}, {}, {}).status == 404


async def test_login_over_http(tmp_path: Path) -> None:
    web, _ = _site(tmp_path)
    srv = await start_http("127.0.0.1", 0, web)
    port = srv.sockets[0].getsockname()[1]
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    body = b"name=robin1&password=flowers&password2=flowers&code=history1"
    writer.write(b"POST /register HTTP/1.1\r\nHost: x\r\nContent-Type: application/x-www-form-urlencoded\r\n"
                 + f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
    head = (await reader.readuntil(b"\r\n\r\n")).decode()
    assert head.startswith("HTTP/1.1 303") and "Location: /member" in head
    cookie = next(line for line in head.split("\r\n") if line.startswith("Set-Cookie:")).split(":", 1)[1]
    writer.write(f"GET /member HTTP/1.1\r\nHost: x\r\nCookie: {cookie.split(';')[0].strip()}\r\n\r\n".encode())
    head = (await reader.readuntil(b"\r\n\r\n")).decode()
    length = int(next(h for h in head.split("\r\n") if h.lower().startswith("content-length")).split(":")[1])
    assert b"robin1" in await reader.readexactly(length)
    writer.close()
    srv.close()


async def test_game_login_with_link_key(world: World) -> None:
    """Website accounts log in to the game with their link key; their bare number is refused."""
    from test_user import call, new_session

    accounts = Accounts(world.database)
    account = accounts.register("robin99", "flowers", "ohara1")
    assert isinstance(account, int)
    key = accounts.key(account)
    assert await call(new_session(world), "user.login", str(account)) == "fail"
    assert await call(new_session(world), "user.login", {"pid": account, "ptype": 0}) == "fail"
    s = new_session(world)
    assert await call(s, "user.login", {"pid": key, "ptype": 0}) == "ok" and s.pid == account
    assert await call(new_session(world), "user.login", "x" * 24) == "fail"  # unknown key
    assert await call(new_session(world), "user.login", "20009") == "fail"  # no plain numbers with the website
