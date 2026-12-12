"""The game socket server: what ``lcserver`` did on port 8002, with the PHP layer called in-process."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import logging
import time
from typing import Any

from ..protocol import framing
from ..protocol.amf3 import Amf3Error
from ..rpc import Request, RpcError, Session, dispatch, flush_pushes
from ..world import World

log = logging.getLogger(__name__)
#: Every request, its answer and every push, whatever the log level (``logs/requests.log`` when the server runs).
traffic = logging.getLogger("pirate_king_server.requests")
TRAFFIC_LIMIT = 4000


def _short(value: Any) -> str:
    text = repr(value)
    return text if len(text) <= TRAFFIC_LIMIT else f"{text[:TRAFFIC_LIMIT]}... ({len(text)} chars)"

#: ``max_request_size`` in the lcserver config.
MAX_REQUEST_SIZE = 1024000
#: ``heartbeat_interval`` in the lcserver config (seconds).
HEARTBEAT_INTERVAL = 60
#: ``read_timeout`` for the first request, ``max_connect_time`` in the lcserver config (seconds).
FIRST_REQUEST_TIMEOUT = 120


class Connection:
    _tokens = itertools.count(1)

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, world: World) -> None:
        self.reader = reader
        self.writer = writer
        peer = writer.get_extra_info("peername")
        self.peer = f"{peer[0]}:{peer[1]}" if peer else "?"
        self.session = Session(peer=self.peer, push=self.push, world=world)
        self.session.close = writer.close
        self.world = world

    # -- output -----------------------------------------------------------------------------------------------
    def _send(self, responses: list[Any]) -> None:
        payload = {"ret": responses, "token": str(next(self._tokens)), "time": int(time.time())}
        self.writer.write(framing.build_server_frame(payload, batch=True))

    async def push(self, callback_name: str, ret: Any) -> None:
        """Send a server-initiated message (rpcfw's ``RPCContext::sendMsg``) to this client."""
        traffic.info("%s uid=%s PUSH %s %s", self.peer, self.session.uid, callback_name, _short(ret))
        self._send([{"err": "ok", "callback": {"callbackName": callback_name}, "ret": ret}])
        await self.writer.drain()

    # -- input ------------------------------------------------------------------------------------------------
    async def serve(self) -> None:
        self.world.sessions.add(self.session)
        heartbeat = asyncio.create_task(self._heartbeat())
        try:
            first = await asyncio.wait_for(self.reader.readexactly(1), FIRST_REQUEST_TIMEOUT)
            if first == b"<":
                await self._answer_policy(first)
                return
            log.info("client connected from %s", self.peer)
            await self._serve_frames(first)
        except (asyncio.IncompleteReadError, ConnectionError, TimeoutError):
            pass
        finally:
            heartbeat.cancel()
            for listener in self.session.on_close:
                try:
                    listener(self.session)
                except Exception:
                    log.exception("%s: close listener failed", self.peer)
            self.world.sessions.discard(self.session)
            self.writer.close()
            with contextlib.suppress(Exception):
                await self.writer.wait_closed()
            log.info("client %s disconnected (pid=%s uid=%s)", self.peer, self.session.pid, self.session.uid)

    async def _answer_policy(self, first: bytes) -> None:
        request = first + await self.reader.readuntil(b"\x00")
        if request == framing.POLICY_REQUEST:
            self.writer.write(framing.POLICY_FILE)
            await self.writer.drain()

    async def _serve_frames(self, first: bytes) -> None:
        header = first + await self.reader.readexactly(framing.HEADER_SIZE - 1)
        while True:
            length, has_checksum, compressed = framing.parse_client_header(header)
            if length > MAX_REQUEST_SIZE:
                log.warning("%s: request of %d bytes is too large", self.peer, length)
                return
            digest = await self.reader.readexactly(framing.CHECKSUM_SIZE) if has_checksum else None
            frame = framing.ClientFrame(await self.reader.readexactly(length), digest, compressed)
            if digest is not None and not framing.checksum_matches(frame):
                log.debug("%s: request checksum does not match the known algorithm", self.peer)
            if not await self._handle(frame):
                return
            header = await self.reader.readexactly(framing.HEADER_SIZE)

    async def _handle(self, frame: framing.ClientFrame) -> bool:
        """Process one request; returns False when the connection must be closed."""
        try:
            request = Request.from_payload(frame.payload())
        except (Amf3Error, RpcError, ValueError) as e:
            log.warning("%s: bad request: %s", self.peer, e)
            return False

        keep_open = True
        traffic.info("%s uid=%s CALL %s %s", self.peer, self.session.uid, request.method, _short(request.args))
        try:
            ret = await dispatch(self.session, request)
            response: dict[str, Any] = {"err": "ok", "callback": request.callback, "ret": ret}
        except RpcError as e:
            level = logging.INFO if e.code != "close" else logging.WARNING
            log.log(level, "%s: %s -> %s (%s)", self.peer, request.method, e.code, e)
            if str(e).startswith("unimplemented method"):
                # Report it to the client instead of dropping the connection, so development can go on.
                response = {"err": f"unimplemented: {request.method}", "callback": request.callback}
            else:
                response = {"err": e.code, "callback": request.callback}
                keep_open = e.code != "close"
        except Exception:
            log.exception("%s: %s failed", self.peer, request.method)
            response = {"err": "inter", "callback": request.callback}
        else:
            log.debug("%s: %s%r -> ok", self.peer, request.method, tuple(request.args))

        traffic.info("%s uid=%s REPLY %s err=%s %s", self.peer, self.session.uid, request.method, response["err"],
                     _short(response.get("ret")))
        self._send([response])
        await self.writer.drain()
        if keep_open:
            await flush_pushes(self.session)
        return keep_open

    async def _heartbeat(self) -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_INTERVAL)
            self._send([{"err": "ping"}])
            await self.writer.drain()


async def _policy_only(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Flash asks port 843 for the socket policy before connecting to the game port."""
    try:
        request = await asyncio.wait_for(reader.readuntil(b"\x00"), 10)
        if request == framing.POLICY_REQUEST:
            writer.write(framing.POLICY_FILE)
            await writer.drain()
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError, TimeoutError):
        pass
    finally:
        writer.close()


async def start_servers(host: str, port: int, policy_port: int | None, world: World) -> list[asyncio.Server]:
    async def on_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await Connection(reader, writer, world).serve()

    servers = [await asyncio.start_server(on_client, host, port)]
    log.info("game socket listening on %s:%d", host, port)
    if policy_port:
        try:
            servers.append(await asyncio.start_server(_policy_only, host, policy_port))
            log.info("socket policy server listening on %s:%d", host, policy_port)
        except OSError as e:
            log.warning(
                "cannot listen on policy port %d (%s); the game port also answers policy requests", policy_port, e
            )
    return servers
