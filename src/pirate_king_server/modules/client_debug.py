"""``debug.clientError`` (emulator only, not in rpcfw): the patched client's uncaught-error handler
(``client_patches/Main/main.onUncaughtError.pcode``) sends each script error with its stack trace, and it is logged
here, once per distinct error per connection. Before, the client only hid them, so a screen that broke halfway
(an empty list, a frozen window) left no trace."""

from __future__ import annotations

import logging
from typing import Any

from ..rpc import Access, Session, rpc

log = logging.getLogger(__name__)
SEEN = "client_debug.seen"
#: Distinct errors logged per connection (an error in a per-frame handler repeats every frame).
MAX_PER_CONNECTION = 50


@rpc("debug.clientError", Access.ANYONE)
def client_error(session: Session, text: Any = "") -> None:
    message = str(text)[:4000]
    seen: set[str] = session.values.setdefault(SEEN, set())
    if message in seen or len(seen) >= MAX_PER_CONNECTION:
        return
    seen.add(message)
    log.warning("client error (uid=%s): %s", session.uid, message)
