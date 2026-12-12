import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from pirate_king_server.net.http import HttpServer, LauncherConfig, client_timezone_offset, start_http


@pytest.fixture
def www(tmp_path: Path) -> Path:
    client = tmp_path / "T9NuoYa"
    (client / "assets").mkdir(parents=True)
    (client / "Main.swf").write_bytes(b"FWS")
    (client / "assets" / "a.png").write_bytes(b"\x89PNG")
    (client / "swfobject.js").write_text("var swfobject;")
    (client / "php.php").write_text("<?php evil();")
    (client / "T9NuoYa.html").write_text("<script>alert(1)</script>")
    (tmp_path / "secret.txt").write_text("outside")
    return tmp_path


@pytest.fixture
def server(www: Path) -> HttpServer:
    return HttpServer(www / "T9NuoYa", LauncherConfig(game_port=8002))


def test_static_files(server: HttpServer) -> None:
    assert server.respond("/T9NuoYa/Main.swf", "h") == (200, b"FWS", "application/x-shockwave-flash")
    assert server.respond("/T9NuoYa/assets/a.png?v=3", "h")[:2] == (200, b"\x89PNG")
    assert server.respond("/T9NuoYa/swfobject.js", "h")[0] == 200
    assert server.respond("/T9NuoYa/missing.swf", "h")[0] == 404


def test_drawn_item_icons(server: HttpServer) -> None:
    """Item pictures the client names but lacks are served from the ones drawn for the server (content/art)."""
    from pirate_king_server.net.http import ART_ROOT

    for folder in ("itemSmall", "itemBig"):
        status, body, ctype = server.respond(f"/T9NuoYa/assets/bitmaps/{folder}/dabienredline.png", "h")
        assert (status, ctype) == (200, "image/png")
        assert body == (ART_ROOT / folder / "dabienredline.png").read_bytes()
    assert server.respond("/T9NuoYa/assets/bitmaps/itemSmall/nothing.png", "h")[0] == 404


def test_team_fight_small_models(server: HttpServer, www: Path) -> None:
    """A missing ``battle/<model>_small.swf``: the copy in ``teamWar/``, else the normal model."""
    battle, team_war = www / "T9NuoYa" / "assets" / "battle", www / "T9NuoYa" / "assets" / "teamWar"
    battle.mkdir()
    team_war.mkdir()
    (battle / "HJ001.swf").write_bytes(b"normal")
    (battle / "HJ004.swf").write_bytes(b"normal4")
    (team_war / "HJ004_small.swf").write_bytes(b"small4")
    assert server.respond("/T9NuoYa/assets/battle/HJ001_small.swf", "h")[:2] == (200, b"normal")
    assert server.respond("/T9NuoYa/assets/battle/HJ004_small.swf", "h")[:2] == (200, b"small4")
    assert server.respond("/T9NuoYa/assets/battle/HJ009_small.swf", "h")[0] == 404
    assert server.respond("/T9NuoYa/assets/HJ001_small.swf", "h")[0] == 404  # only in battle/


@pytest.mark.parametrize("path", ["/T9NuoYa/php.php", "/T9NuoYa/../secret.txt", "/T9NuoYa/%2e%2e/secret.txt"])
def test_refuses_scripts_and_traversal(server: HttpServer, path: str) -> None:
    assert server.respond(path, "h")[0] in (403, 404)


def test_launcher_page(server: HttpServer) -> None:
    import html
    from urllib.parse import parse_qs, unquote

    # The Play page: on to the game page with Flash, else a pirateking: link that opens it in Coowon.
    status, body, _ = server.respond("/T9NuoYa/T9NuoYa.html?sid=42", "192.168.1.5:8080")
    page = body.decode()
    assert status == 200
    game = html.unescape(page.split('<input readonly value="')[1].split('"')[0])
    assert game == "http://192.168.1.5:8080/T9NuoYa/T9NuoYa.html?sid=42&embed=1"
    assert f'location.replace("{game}")' in page
    link = html.unescape(page.split('class="play" href="')[1].split('"')[0])
    assert link.startswith("pirateking:") and unquote(link[len("pirateking:"):]) == game

    # The game page's flashvars.
    page = server.respond(game[len("http://192.168.1.5:8080"):], "192.168.1.5:8080")[1].decode()
    flashvars = html.unescape(page.split('flashvars="')[1].split('"')[0])
    params = {k: v[0] for k, v in parse_qs(flashvars).items()}
    assert params["host"] == "192.168.1.5" and params["pid"] == "42" and params["port"] == "8002"
    assert params["swfURL"] == "http://192.168.1.5:8080/T9NuoYa/Main.swf"
    # The client's clock and 04:00 day turnover follow the server's timezone, not its UTC+8 default.
    assert params["offset"] == str(client_timezone_offset())
    assert "function doResize" in page  # the client calls it

    page = server.respond("/?sid=42&embed=1", "192.168.1.5:8080")[1].decode()
    assert "host=192.168.1.5&amp;" in page and "pid=42" in page and "port=8002" in page
    assert 'src="http://192.168.1.5:8080/T9NuoYa/loading.swf"' in page
    assert 'socketProxy: [{host: "192.168.1.5", port: 8002, proxyUrl: "ws://192.168.1.5:8080/ws"}]' in page
    assert "maxExecutionDuration: 300" in page  # unpacking the XML takes Ruffle longer than its 15 s default
    assert "alert" not in page
    # No or malformed sid: ask for the account number instead of starting the client.
    for target in ("/", "/?sid=", "/?sid=1%22;alert(1)", "/?sid=10"):
        assert "<form" in server.respond(target, "localhost")[1].decode()
    # A hostile Host header is not echoed into the page.
    for target in ("/?sid=11", "/?sid=11&embed=1"):
        assert "<script>alert" not in server.respond(target, "<script>alert")[1].decode()
        assert "<script>alert" not in server.respond(target, "a:1<script>alert")[1].decode()


@pytest.fixture
async def port(server: HttpServer) -> AsyncIterator[int]:
    srv = await start_http("127.0.0.1", 0, server)
    yield srv.sockets[0].getsockname()[1]
    srv.close()


async def test_keep_alive_over_socket(port: int) -> None:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    for path in ("/T9NuoYa/Main.swf", "/crossdomain.xml"):
        writer.write(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode())
        head = await reader.readuntil(b"\r\n\r\n")
        assert head.startswith(b"HTTP/1.1 200 OK")
        length = int(next(h for h in head.split(b"\r\n") if h.lower().startswith(b"content-length")).split(b":")[1])
        body = await reader.readexactly(length)
    assert b"allow-access-from" in body
    writer.close()
    await writer.wait_closed()


async def test_websocket_bridge(www: Path) -> None:
    """Ruffle's socketProxy: binary WebSocket messages reach the game port unchanged, and back."""
    import os
    import struct

    from pirate_king_server.net import websocket

    async def echo(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        while data := await reader.read(65536):
            writer.write(data.upper())
            await writer.drain()
        writer.close()

    game = await asyncio.start_server(echo, "127.0.0.1", 0)
    game_port = game.sockets[0].getsockname()[1]
    web = await start_http("127.0.0.1", 0, HttpServer(www / "T9NuoYa", LauncherConfig(game_port=game_port)))
    reader, writer = await asyncio.open_connection("127.0.0.1", web.sockets[0].getsockname()[1])
    key = "dGhlIHNhbXBsZSBub25jZQ=="
    crlf = "\r\n"
    request = ["GET /ws HTTP/1.1", "Host: x", "Upgrade: websocket", "Connection: keep-alive, Upgrade",
               f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13", "", ""]
    writer.write(crlf.join(request).encode())
    head = await reader.readuntil((crlf * 2).encode())
    assert head.startswith(b"HTTP/1.1 101") and b"s3pPLMBiTxaQ9kYGzzhZRbK+xOo=" in head  # RFC 6455 example

    def frame(opcode: int, payload: bytes, final: bool = True) -> bytes:
        mask = os.urandom(4)
        n = len(payload)
        size = bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n)
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        return bytes([(0x80 if final else 0) | opcode]) + size + mask + body

    # A message in two fragments, then a ping.
    writer.write(frame(websocket.OP_BINARY, b"hello ", final=False) + frame(websocket.OP_CONTINUATION, b"x" * 300))
    writer.write(frame(websocket.OP_PING, b"p"))
    received = b""
    pong = False
    while len(received) < 306 or not pong:
        final, opcode, payload = await _server_frame(reader)
        if opcode == websocket.OP_PONG:
            pong = payload == b"p"
        else:
            assert opcode == websocket.OP_BINARY
            received += payload
    assert received == b"HELLO " + b"X" * 300
    writer.write(frame(websocket.OP_CLOSE, struct.pack(">H", 1000)))
    final, opcode, _ = await _server_frame(reader)
    assert opcode == websocket.OP_CLOSE
    writer.close()
    web.close()
    game.close()


async def _server_frame(reader: asyncio.StreamReader) -> tuple[bool, int, bytes]:
    import struct

    b0, b1 = await reader.readexactly(2)
    n = b1 & 0x7F
    if n == 126:
        (n,) = struct.unpack(">H", await reader.readexactly(2))
    elif n == 127:
        (n,) = struct.unpack(">Q", await reader.readexactly(8))
    return bool(b0 & 0x80), b0 & 0x0F, await reader.readexactly(n)


def test_xml_package_is_repaired_for_ruffle(www: Path) -> None:
    """Faults Flash forgave and Ruffle does not: a glued attribute, GBK comments, a byte-order mark."""
    import io
    import xml.parsers.expat
    import zipfile

    from pirate_king_server.net import xml_package

    package = www / "T9NuoYa" / xml_package.PACKAGE
    package.parent.mkdir(parents=True)
    with zipfile.ZipFile(package, "w") as z:
        z.writestr("itemconfig.xml", b'<root><item id="1" name="a"info="b=c"/></root>')
        z.writestr("mounts.xml", b'<root><m a="1"/>  <!--\xc4\xfa\xba\xc3--></root>')
        z.writestr("module.xml", b"\xef\xbb\xbf<root/>")
        z.writestr("vip.xml", b'<root><vip level="0" skipCopy="15" strongskip="0"/><vip level="9" skipCopy="5"/></root>')
    server = HttpServer(www / "T9NuoYa", LauncherConfig(game_port=8002))
    status, body, _ = server.respond("/T9NuoYa/assets/xmls/xmls.txt?v=1", "h")
    assert status == 200
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        assert z.namelist() == ["itemconfig.xml", "mounts.xml", "module.xml", "vip.xml"]
        for name in z.namelist():
            xml.parsers.expat.ParserCreate().Parse(z.read(name), True)
        assert b'name="a" info="b=c"' in z.read("itemconfig.xml")
        # Campaign fights can be skipped from the first round at any VIP level (docs/progress.md).
        assert z.read("vip.xml") == b'<root><vip level="0" skipCopy="0" strongskip="0"/><vip level="9" skipCopy="0"/></root>'


def test_loading_swf_opens_at_the_game_size(www: Path) -> None:
    """The projector opens at the header's frame size; loading.swf declares 600 x 600, the game needs 1260 x 660."""
    import struct
    import zlib

    from pirate_king_server.net import swf_size

    body = swf_size._rect(600, 600) + b"\x00\x1e\x01\x00" + b"rest of the movie"
    original = b"CWS\x0b" + struct.pack("<I", 8 + len(body)) + zlib.compress(body)
    (www / "T9NuoYa" / "loading.swf").write_bytes(original)
    server = HttpServer(www / "T9NuoYa", LauncherConfig(game_port=8002))
    status, served, ctype = server.respond("/T9NuoYa/loading.swf", "h")
    assert status == 200 and ctype == "application/x-shockwave-flash"
    assert swf_size.frame_size(original) == (600, 600)
    assert swf_size.frame_size(served) == (1260, 660)
    new_body = zlib.decompress(served[8:])
    assert new_body.endswith(b"\x00\x1e\x01\x00rest of the movie")
    assert struct.unpack("<I", served[4:8])[0] == 8 + len(new_body)


def test_battle_texts_in_english() -> None:
    """Buffer statuses and skill texts the client left in Chinese are served in English (content/battle_text.py)."""
    from pirate_king_server.net.xml_package import translate_battle_texts

    buffers = '<root><buffer id="1" modelName="眩晕" name="眩晕" des="伤害加深"/><buffer id="2" name="Điều trị"/></root>'
    out = translate_battle_texts("buffer.xml", buffers.encode()).decode()
    assert out == '<root><buffer id="1" modelName="眩晕" name="Stun" des="Takes more damage"/><buffer id="2" name="Điều trị"/></root>'
    skills = '<skill id="1" class="怒氣攻擊" des="[Đ.biệt]：自己" skillTip="强化魔器可提高治疗量"/>'
    assert translate_battle_texts("skill.xml", skills.encode()).decode() == (
        '<skill id="1" class="Nộ công" des="[Đ.biệt]: Self." skillTip="Upgrading the magic item raises healing"/>')


def test_guide_tips_in_english() -> None:
    """The guide girl's tips, such as the Gold Room's after quest 19006, are served in English (content/guide_text.py)."""
    from pirate_king_server.net.xml_package import translate_battle_texts

    guide = ('<root><guide id="6" type="主船"/><newhero id="3" heroID="10021" text="" heroName="约基"/>'
             '<girl id="6" text="恭喜您，藏金室可以开启了，在主船界面可以进行藏金室的查看。" type="2" next="7" /></root>')
    out = translate_battle_texts("guide.xml", guide.encode()).decode()
    assert 'heroName="Yorki"' in out
    assert 'text="The Gold Room can now be opened! Find it on your main ship."' in out
    assert 'type="主船"' in out


def test_enemy_texts_not_in_chinese() -> None:
    """Enemy names, lines and descriptions in the served package are Vietnamese or English (content/enemy_text.py):
    the client's own Vietnamese where it has one (Brownbeard's description), English otherwise."""
    import html
    import io
    import re
    import zipfile

    from pirate_king_server.net.xml_package import repair_package

    root = Path(__file__).resolve().parents[1] / "client" / "assets" / "xmls" / "xmls.txt"
    package = zipfile.ZipFile(io.BytesIO(repair_package(root.read_bytes())))
    cjk = re.compile(r"[㐀-鿿]")
    wanted = {"army.xml": ("name", "info", "vitorCondition"), "elitecopy.xml": ("name", "info", "awardItem"),
              "heroes.xml": ("name", "desc"), "boatBattle_hero.xml": ("name", "desc")}
    for filename, attributes in wanted.items():
        text = package.read(filename).decode()
        for attribute in attributes:
            left = [v for v in re.findall(f' {attribute}="([^"]*)"', text) if cjk.search(html.unescape(v))]
            assert not left, (filename, attribute, left[:3])
    boat = package.read("boatBattle_hero.xml").decode()
    assert 'name="Eustass Kid"' in boat and 'name="Brownbeard"' in boat


def test_campaign_monster_texts_not_in_chinese() -> None:
    """The per-campaign monster files (the battle node's monster info) are served with Vietnamese or English names
    and descriptions (content/monster_text.py), the immunity note kept."""
    import re
    import zlib

    from pirate_king_server.content import monster_text

    folder = Path(__file__).resolve().parents[1] / "client" / monster_text.FOLDER
    cjk = re.compile(r"[㐀-鿿]")
    for file in folder.glob("*" + monster_text.SUFFIX):
        text = zlib.decompress(monster_text.served(file)).decode()
        left = [v for v in re.findall(r' (?:name|desc)="([^"]*)"', text) if cjk.search(v)]
        assert not left, (file.name, left[:2])
    assert monster_text.description("九蛇剑士其实是左撇子，但是她一拿起剑左手食指就会抽筋。（免疫物理伤害）") == (
        "Kiếm sĩ Kuja bị thuận tay trái, nhưng khi cầm kiếm thì tay trái lại bị chuột rút. (Miễn dịch vật lý)")
    assert monster_text.description("龙宫城下海士兵团的成员，红色是他们的代表色。（免疫魔法伤害）") == (
        "A member of Ryugu Palace's Lower Sea Soldiers; red is their colour. (Immune to magic damage)")
