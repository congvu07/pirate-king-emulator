"""Method registration and dispatch (``RPCFramework::executeRequest``)."""

from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from .core import Access, Request, RpcError, Session

log = logging.getLogger(__name__)

Handler = Callable[..., Any]


@dataclass(slots=True, frozen=True)
class Method:
    name: str
    access: Access
    handler: Handler


class Registry:
    def __init__(self) -> None:
        self.methods: dict[str, Method] = {}
        #: rpcfw's response hooks (``hook/*.hook.php``): run after each request, inside its transaction.
        self.hooks: list[Callable[[Session], None]] = []
        #: rpcfw's request hooks (``FrameworkConfig::$ARR_BEFORE_HOOK``): run before each request with its method;
        #: an ``RpcError`` refuses it.
        self.before_hooks: list[Callable[[Session, str], None]] = []

    def register(self, name: str, access: Access = Access.LOGGED_IN) -> Callable[[Handler], Handler]:
        """Register ``handler(session, *args)`` as ``name`` (``module.method``, as the client spells it)."""

        def wrap(handler: Handler) -> Handler:
            if name in self.methods:
                raise ValueError(f"method {name} registered twice")
            self.methods[name] = Method(name, access, handler)
            return handler

        return wrap

    def after_request(self, hook: Callable[[Session], None]) -> Callable[[Session], None]:
        self.hooks.append(hook)
        return hook

    def before_request(self, hook: Callable[[Session, str], None]) -> Callable[[Session, str], None]:
        self.before_hooks.append(hook)
        return hook


registry = Registry()
rpc = registry.register


async def dispatch(session: Session, request: Request, reg: Registry = registry) -> Any:
    """Run a request and return its ``ret`` value; raises ``RpcError`` for an error response."""
    method = reg.methods.get(request.method)
    if method is None:
        raise RpcError("close", f"unimplemented method {request.method}")
    if method.access is Access.CONNECTED and session.pid is None:
        raise RpcError("close", f"{request.method} needs user.login first")
    if method.access is Access.LOGGED_IN and session.uid is None:
        raise RpcError("close", f"{request.method} needs user.userLogin first")
    db = session.world.db
    session.values.pop("push.pending", None)
    args = list(request.args)
    limit = _max_args(method.handler)
    if limit is not None and len(args) > limit:
        # PHP ignores arguments beyond a method's parameters, and the client sends some (user.createUser gets a
        # third one from the character screen).
        log.info("%s: ignoring %d extra argument(s) %r", request.method, len(args) - limit, args[limit:])
        args = args[:limit]
    try:
        if db is None:
            result = method.handler(session, *args)
        else:
            # One transaction per request, as each PHP request was: an error undoes the whole call.
            with db.transaction():
                for before in reg.before_hooks:
                    before(session, request.method)
                result = method.handler(session, *args)
                for hook in reg.hooks:
                    hook(session)
    except TypeError as e:
        # Wrong argument count from the client: rpcfw would raise a PHP warning ('php').
        if not _signature_accepts(method.handler, len(args)):
            raise RpcError("php", f"{request.method}: {e}") from e
        raise
    except BaseException:
        session.values.pop("push.pending", None)  # the request was undone: so are its messages
        raise
    if inspect.isawaitable(result):
        result = await _await(result)
    return result


async def flush_pushes(session: Session) -> None:
    """Send the messages queued during the last request (rpcfw's ``sendMsg`` and lcserver's town notices). The
    server calls this after the response, so the client handles the answer first (e.g. it builds the town map
    before the characters in it arrive)."""
    for name, payload in session.values.pop("push.pending", []):
        await session.push(name, payload)


async def _await(awaitable: Awaitable[Any]) -> Any:
    return await awaitable


_max_args_cache: dict[Handler, int | None] = {}


def _max_args(handler: Handler) -> int | None:
    """How many arguments after the session ``handler`` takes; None when it takes any number."""
    if handler not in _max_args_cache:
        params = list(inspect.signature(handler).parameters.values())[1:]
        if any(p.kind is inspect.Parameter.VAR_POSITIONAL for p in params):
            _max_args_cache[handler] = None
        else:
            positional = (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            _max_args_cache[handler] = sum(1 for p in params if p.kind in positional)
    return _max_args_cache[handler]


def _signature_accepts(handler: Handler, count: int) -> bool:
    try:
        inspect.signature(handler).bind(None, *([None] * count))
    except TypeError:
        return False
    return True
