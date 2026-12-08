import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from pirate_king_server.net.http import HttpServer, LauncherConfig, start_http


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


@pytest.mark.parametrize("path", ["/T9NuoYa/php.php", "/T9NuoYa/../secret.txt", "/T9NuoYa/%2e%2e/secret.txt"])
def test_refuses_scripts_and_traversal(server: HttpServer, path: str) -> None:
    assert server.respond(path, "h")[0] in (403, 404)


def test_launcher_page(server: HttpServer) -> None:
    import html
    from urllib.parse import parse_qs, unquote, urlsplit

    # The Play page: a pirateking: link and the projector address, with the flashvars as its query.
    status, body, _ = server.respond("/T9NuoYa/T9NuoYa.html?sid=42", "192.168.1.5:8080")
    page = body.decode()
    assert status == 200
    swf = html.unescape(page.split('<input readonly value="')[1].split('"')[0])
    url = urlsplit(swf)
    assert (url.scheme, url.netloc, url.path) == ("http", "192.168.1.5:8080", "/T9NuoYa/loading.swf")
    params = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert params["host"] == "192.168.1.5" and params["pid"] == "42" and params["port"] == "8002"
    assert params["swfURL"] == "http://192.168.1.5:8080/T9NuoYa/Main.swf"
    link = html.unescape(page.split('class="play" href="')[1].split('"')[0])
    assert link.startswith("pirateking:") and unquote(link[len("pirateking:"):]) == swf

    # The embedding page, for a browser with Flash Player or Ruffle.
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
