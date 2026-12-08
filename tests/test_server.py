"""End to end: a fake client that frames requests exactly like ``BabelTimeSocket.sendMessage``."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest

from pirate_king_server import modules  # noqa: F401
from pirate_king_server.net.server import start_servers
from pirate_king_server.protocol import framing
from pirate_king_server.world import World


class FakeClient:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.reader = reader
        self.writer = writer
        self.token = "0"

    async def call(self, method: str, *args: Any, checksum: bool = True) -> dict[str, Any]:
        request = {
            "method": method,
            "callback": {"callbackName": "re." + method},
            "type": 2,
            "token": self.token,
            "args": list(args),
        }
        self.writer.write(framing.build_client_frame(request, with_checksum=checksum))
        await self.writer.drain()
        header = await self.reader.readexactly(8)
        body = await self.reader.readexactly(int.from_bytes(header[:4], "big"))
        payload, batch = framing.parse_server_frame(header + body)
        assert batch
        # Unix time is beyond AMF3's 29-bit integers, so it travels as a double (as from PHP).
        assert isinstance(payload["time"], float)
        assert payload["time"].is_integer()
        self.token = payload["token"]
        (response,) = payload["ret"]
        assert response["callback"]["callbackName"] == "re." + method
        return dict(response)


_open: list[asyncio.StreamWriter] = []


@pytest.fixture
async def port() -> AsyncIterator[int]:
    servers = await start_servers("127.0.0.1", 0, None, World())
    yield servers[0].sockets[0].getsockname()[1]
    # Server.wait_closed() waits for every connection, so close the clients first.
    while _open:
        _open.pop().close()
    for s in servers:
        s.close()
        await asyncio.wait_for(s.wait_closed(), 5)


async def connect(port: int) -> FakeClient:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    _open.append(writer)
    return FakeClient(reader, writer)


async def test_policy_request(port: int) -> None:
    client = await connect(port)
    client.writer.write(framing.POLICY_REQUEST)
    assert await asyncio.wait_for(client.reader.read(), 5) == framing.POLICY_FILE


async def test_login_flow(port: int) -> None:
    client = await connect(port)
    assert await client.call("user.login", "20001") == {
        "err": "ok",
        "callback": {"callbackName": "re.user.login"},
        "ret": "ok",
    }
    assert client.token != "0"
    # Not ported yet: reported to the client without dropping the connection.
    response = await client.call("pet.getAllPet")
    assert response["err"] == "unimplemented: pet.getAllPet"


async def test_login_with_object_argument(port: int) -> None:
    client = await connect(port)
    assert (await client.call("user.login", {"pid": 20001, "ptype": 0}))["ret"] == "ok"


@pytest.mark.parametrize("pid", ["abc", "", None])
async def test_login_rejects_bad_pid(port: int, pid: Any) -> None:
    client = await connect(port)
    assert (await client.call("user.login", pid))["ret"] == "fail"


async def test_reserved_pid_is_fake(port: int) -> None:
    client = await connect(port)
    assert (await client.call("user.login", "5"))["err"] == "fake"


async def test_method_needing_login_closes_connection(port: int) -> None:
    from pirate_king_server.rpc import Access, registry

    if "test.secret" not in registry.methods:
        registry.register("test.secret", Access.LOGGED_IN)(lambda session: "secret")
    client = await connect(port)
    response = await client.call("test.secret", checksum=False)
    assert response["err"] == "close"
    assert await asyncio.wait_for(client.reader.read(), 5) == b""
