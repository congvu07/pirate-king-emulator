"""Requests, sessions and errors, mirroring ``rpcfw/lib/RPCFramework.class.php``."""

from __future__ import annotations

import enum
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from ..world import World

#: A call lcserver ran on behalf of a team (``team.excute.abysscopy.enterRoom``): the method after the prefix.
TEAM_EXECUTE = "team.excute."


class Access(enum.Enum):
    """Who may call a method; the three method tables of ``rpcfw/conf/Framework.cfg.php``."""

    #: ``$ARR_EXCLUDE_CONNECT_METHOD``: callable before ``user.login`` (e.g. ``user.login`` itself).
    ANYONE = "anyone"
    #: ``$ARR_EXCLUDE_LOGIN_METHOD``: needs ``global.pid`` (account), e.g. ``user.getUsers``.
    CONNECTED = "connected"
    #: ``$ARR_PUBLIC_METHOD``: needs ``global.uid`` (a character picked with ``user.userLogin``).
    LOGGED_IN = "logged_in"


class RpcError(Exception):
    """Raised by a handler to answer with ``err`` set to ``code`` instead of ``ok``.

    Codes used by rpcfw: ``close`` (bad or unauthorised call; the connection is dropped), ``fake`` (forged
    request), ``sys`` / ``inter`` (server errors), ``timeout``.
    """

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code


@dataclass(slots=True)
class Request:
    """One decoded client request: ``{method, args, callback: {callbackName, callbackParameID?}, token, type}``."""

    method: str
    args: list[Any]
    callback: dict[str, Any]
    token: str
    type: int

    @classmethod
    def from_payload(cls, payload: Any) -> Request:
        if not isinstance(payload, dict):
            raise RpcError("close", "request is not an object")
        method = payload.get("method")
        if isinstance(method, str) and method.startswith(TEAM_EXECUTE):
            method = method[len(TEAM_EXECUTE):]  # lcserver ran ``module.method`` for the player's team
        if not isinstance(method, str) or method.count(".") != 1:
            raise RpcError("close", f"invalid method {method!r}")
        args = payload.get("args")
        if args is None:
            args = []
        elif isinstance(args, dict):  # sparse AS3 array
            args = [args[k] for k in sorted(k for k in args if isinstance(k, int))]
        callback = payload.get("callback")
        if not isinstance(callback, dict) or not callback.get("callbackName"):
            raise RpcError("close", "request has no callback")
        token = payload.get("token")
        raw_type = payload.get("type")
        return cls(
            method=method,
            args=list(args),
            callback=dict(callback),
            token="0" if token is None else str(token),
            type=raw_type if isinstance(raw_type, int) else 0,
        )


Push = Callable[[str, Any], Awaitable[None]]


@dataclass(eq=False)
class Session:
    """Per-connection state. ``values`` holds what rpcfw kept in the session (``global.pid``, ``global.uid``...)."""

    peer: str
    push: Push
    world: World
    values: dict[str, Any] = field(default_factory=dict)
    #: Called when the connection closes (rpcfw's ``RPCContext::addListener``, e.g. ``user.userLogoff``).
    on_close: list[Callable[[Session], None]] = field(default_factory=list)
    #: Set by the server: drops this connection (used to kick a duplicate login).
    close: Callable[[], None] = lambda: None

    @property
    def pid(self) -> int | None:
        value = self.values.get("global.pid")
        return int(value) if value else None

    @property
    def uid(self) -> int | None:
        value = self.values.get("global.uid")
        return int(value) if value else None
