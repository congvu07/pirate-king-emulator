"""Item lock (``modules/property_lock.py``)."""

from __future__ import annotations

from test_gameplay import _character
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.world import World


async def test_property_lock(world: World) -> None:
    s = await _character(world, 8017, name="Dalton")
    assert (await call(s, "propertylock.getStatus"))["status"] == 0
    assert await call(s, "propertylock.initPassword", "1234", "1234", 2, "blue") == {"ret": "ok"}
    assert (await call(s, "propertylock.getStatus"))["status"] == 2
    assert await call(s, "propertylock.unlock", "0000") == {"ret": "err", "failures_password": 1}
    assert await call(s, "propertylock.unlock", "1234") == {"ret": "ok"}
    assert (await call(s, "propertylock.questionReset", 2, "red"))["failures_question"] == 1
    assert await call(s, "propertylock.questionReset", 2, "blue") == {"ret": "ok"}
    assert await call(s, "propertylock.reset", "1234", "9999", "9999") == {"ret": "ok"}
    assert await call(s, "propertylock.unlock", "9999") == {"ret": "ok"}
    assert await call(s, "propertylock.setStatus") == {"ret": "ok"}
