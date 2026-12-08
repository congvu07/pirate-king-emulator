"""Item lock (``rpcfw/module/propertylock``): a code (with a security question) the client asks for before risky
actions. The server only stores it and counts the day's failures; the client does the locking.

As in rpcfw the code is stored as given and sent back with the status (the client works with it). 🧪 ``reset``
changes the code (rpcfw's wrote it to the wrong place, so the old code stayed).
"""

from __future__ import annotations

import time
from typing import Any

from ..rpc import Session, rpc
from ..util import is_same_day
from ..world import World

TABLE = "t_property_lock"
FIELDS = ["failures_password", "failures_question", "failures_time", "status", "va_property_lock"]
#: ``status``: 1 after ``setStatus``, 2 once a code is set
STATUS_SET, STATUS_LOCKED = 1, 2


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def load(world: World, uid: int) -> dict[str, Any]:
    """``PropertyLockLogic::getStatus``: the row (made on first use); the failure counts reset daily."""
    row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
    if row is None:
        world.database.insert(TABLE, {"uid": uid, "va_property_lock": ["password", "question_num", "answer"]})
        row = world.database.select_one(TABLE, FIELDS, [("uid", "=", uid)])
        assert row is not None
        return row
    if not is_same_day(int(row["failures_time"])):
        row.update(failures_password=0, failures_question=0, failures_time=int(time.time()))
        world.database.update(TABLE, row, [("uid", "=", uid)])
    return row


def _secret(row: dict[str, Any]) -> dict[str, Any]:
    va = row["va_property_lock"]
    return va if isinstance(va, dict) and "password" in va and not isinstance(va.get("password"), int) else {}


def _fail(world: World, uid: int, row: dict[str, Any], key: str) -> dict[str, Any]:
    row[key] = int(row[key]) + 1
    row["failures_time"] = int(time.time())
    world.database.update(TABLE, {key: row[key], "failures_time": row["failures_time"]}, [("uid", "=", uid)])
    return {"ret": "err", key: row[key]}


@rpc("propertylock.getStatus")
def get_status(session: Session) -> dict[str, Any]:
    return load(session.world, _uid(session))


@rpc("propertylock.setStatus")
def set_status(session: Session) -> dict[str, str]:
    world, uid = session.world, _uid(session)
    load(world, uid)
    world.database.update(TABLE, {"status": STATUS_SET}, [("uid", "=", uid)])
    return {"ret": "ok"}


@rpc("propertylock.initPassword")
def init_password(session: Session, pass1: Any, pass2: Any, question: Any, answer: Any) -> dict[str, str]:
    world, uid = session.world, _uid(session)
    load(world, uid)
    secret = {"password": str(pass1), "question_num": question, "answer": str(answer)}
    world.database.update(TABLE, {"status": STATUS_LOCKED, "va_property_lock": secret}, [("uid", "=", uid)])
    return {"ret": "ok"}


@rpc("propertylock.unlock")
def unlock(session: Session, password: Any, kind: Any = False) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    row = load(world, uid)
    if str(password) != str(_secret(row).get("password")):
        return _fail(world, uid, row, "failures_password")
    return {"ret": "ok"}


@rpc("propertylock.questionReset")
def question_reset(session: Session, question: Any, answer: Any) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    row = load(world, uid)
    secret = _secret(row)
    if str(question) != str(secret.get("question_num")) or str(answer) != str(secret.get("answer")):
        return _fail(world, uid, row, "failures_question")
    return {"ret": "ok"}


@rpc("propertylock.reset")
def reset(session: Session, old_password: Any, pass1: Any, pass2: Any) -> dict[str, Any]:
    world, uid = session.world, _uid(session)
    row = load(world, uid)
    secret = _secret(row)
    if str(old_password) == str(secret.get("password")) and str(pass1) == str(pass2):
        secret["password"] = str(pass1)
        world.database.update(TABLE, {"va_property_lock": secret}, [("uid", "=", uid)])
        return {"ret": "ok"}
    return _fail(world, uid, row, "failures_password")
