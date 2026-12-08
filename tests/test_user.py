"""Character selection against the real schema and btstore data (skipped when the extracted server is absent)."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import GAME_ROOT

from pirate_king_server import modules  # noqa: F401
from pirate_king_server.rpc import Request, RpcError, Session, dispatch, flush_pushes
from pirate_king_server.world import World

pytestmark = pytest.mark.skipif(not (GAME_ROOT / "rpcfw").is_dir(), reason="extracted server files not present")

async def _noop_push(name: str, ret: Any) -> None:
    pass


def new_session(world: World) -> Session:
    session = Session(peer="test", push=_noop_push, world=world)
    world.sessions.add(session)
    return session


async def call(session: Session, method: str, *args: Any) -> Any:
    request = Request(method, list(args), {"callbackName": "cb"}, "0", 2)
    result = await dispatch(session, request)
    await flush_pushes(session)
    return result


async def test_full_character_flow(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    # getRandomName starts at a random offset in 0..1000; the test pool only has 40 names.
    monkeypatch.setattr("pirate_king_server.modules.user.random.randint", lambda a, b: a)
    s = new_session(world)
    assert await call(s, "user.login", "20001") == "ok"
    assert await call(s, "user.getUsers") == []

    names = await call(s, "user.getRandomName", 5, 1)
    assert 0 < len(names) <= 5 and all(n["name"].startswith("name") for n in names)

    assert await call(s, "user.createUser", 2, "Luffy") == "ok"
    (user,) = await call(s, "user.getUsers")
    assert user["uname"] == "Luffy" and user["utid"] == 2 and user["level"] == 1
    assert user["dtime"] == 0 and user["title"] == 0 and user["last_place_type"] == 1
    assert 7 <= user["last_x"] <= 16 and 18 <= user["last_y"] <= 21
    assert user["uid"] == 20000  # first id of dataproxy's uid generator

    db = world.database
    row = db.select_one("t_user", None, [("uid", "=", user["uid"])])
    assert row is not None
    assert row["va_user"]["heroes"] == [10062, 10024, 10021, 10066, 11001]
    master = db.select_one("t_hero", None, [("hid", "=", row["master_hid"])])
    assert master is not None and master["htid"] == 11001 and master["status"] == 2
    assert master["va_hero"]["master"]["learned_rage_skills"] == [50002]
    assert master["va_hero"]["master"]["learned_normal_skills"] == [50001]
    formation = db.select_one("t_hero_formation", None, [("uid", "=", user["uid"])])
    assert formation is not None and formation["hid5"] == row["master_hid"] and formation["fid"] == 10001

    # Only one character per account.
    with pytest.raises(RpcError) as err:
        await call(s, "user.createUser", 1, "Nami")
    assert err.value.code == "fake"

    assert await call(s, "user.userLogin", user["uid"]) == "ok"
    assert s.uid == user["uid"]
    row = db.select_one("t_user", ["status", "last_login_time", "va_user"], [("uid", "=", user["uid"])])
    assert row is not None and row["status"] == 1 and row["last_login_time"] > 0
    assert len(row["va_user"]["login_date"]) == 1

    me = await call(s, "user.getUser")
    assert me["uid"] == user["uid"] and me["uname"] == "Luffy" and me["vip"] == 9
    assert me["belly_num"] == 100_000_000 and me["gold_num"] == 100_000_000
    assert me["can_arena_num"] == 0 and me["practice_last_time"] == -1 and me["charge_gold"] == 0
    assert me["login_time"] == s.values["global.login_time"] and me["title"] == 0
    assert me["blueSoul"] == me["purpleSoul"] == me["greenSoul"] == 0
    assert me["va_user"]["rideid"] == 0 and me["va_user"]["showride"] == 1
    assert me["va_user"]["dress"] == [{}] and me["va_user"]["imageDress"] == [{"template_id": 0}]
    assert me["va_user"]["goodwill"]["heritage"] == {"cfg_gold_num": 1}
    assert me["va_user"]["group_info"] == {"free_transfer": 0, "gold_transfer": 0}
    assert not {"pid", "status", "msg", "last_xy", "mute", "master_hid"} & set(me)
    assert await call(s, "user.getSwitch") == []

    for listener in s.on_close:
        listener(s)
    row = db.select_one("t_user", ["status"], [("uid", "=", user["uid"])])
    assert row is not None and row["status"] == 2


async def test_create_user_name_checks(world: World) -> None:
    s = new_session(world)
    await call(s, "user.login", 20002)
    assert await call(s, "user.createUser", 1, "bad name") == "invalid_char"
    assert await call(s, "user.createUser", 1, "xfuckx") == "sensitive_word"
    # Name taken by an arena NPC seeded from init_user.sql.
    taken = world.database.select_one("t_user", ["uname"], [("uid", "=", 10001)])
    assert taken is not None
    assert await call(s, "user.createUser", 1, taken["uname"]) == "name_used"
    with pytest.raises(RpcError):
        await call(s, "user.createUser", 99, "Zoro")


async def test_cannot_log_in_as_someone_else(world: World) -> None:
    s = new_session(world)
    await call(s, "user.login", 20003)
    with pytest.raises(RpcError) as err:
        await call(s, "user.userLogin", 10001)  # belongs to pid 1
    assert err.value.code == "close"


async def test_second_login_drops_first_connection(world: World) -> None:
    first, second = new_session(world), new_session(world)
    closed: list[bool] = []
    first.close = lambda: closed.append(True)
    for s in (first, second):
        await call(s, "user.login", 20004)
    await call(first, "user.createUser", 3, "Usopp")
    (user,) = await call(first, "user.getUsers")
    assert await call(first, "user.userLogin", user["uid"]) == "ok"
    assert await call(second, "user.userLogin", user["uid"]) == "ok"
    assert closed == [True] and first.uid is None and second.uid == user["uid"]


async def test_switches(world: World) -> None:
    from pirate_king_server.modules import switch

    s = new_session(world)
    await call(s, "user.login", 20005)
    await call(s, "user.createUser", 4, "Robin")
    (user,) = await call(s, "user.getUsers")
    await call(s, "user.userLogin", user["uid"])
    uid = user["uid"]
    assert switch.open_switches(world, uid, [1, 25, 26, switch.PRACTISE])
    assert not switch.open_switches(world, uid, [1])
    assert await call(s, "user.getSwitch") == [1, 14, 25, 26]
    row = world.database.select_one("t_switch", None, [("uid", "=", uid)])
    assert row is not None and row["data0"] == 1 | 1 << 13 | 1 << 24 and row["data1"] == 1
    assert (await call(s, "user.getUser"))["practice_last_time"] == 0

    belly = (await call(s, "user.getUser"))["belly_num"]
    reward = world.table("SWITCH_REWARD")[1]
    assert await call(s, "user.switchReward", 1) == {
        "ret": "ok", "res": {"belly": reward["belly"], "experience": reward["experience"]},
    }
    assert (await call(s, "user.getUser"))["belly_num"] == belly + reward["belly"]
    assert await call(s, "user.getSwitchRewardInfo") == [1]
    with pytest.raises(RpcError):
        await call(s, "user.switchReward", 1)  # already taken
    with pytest.raises(RpcError):
        await call(s, "user.switchReward", 2)  # not open


async def test_extra_arguments_are_ignored_as_in_php(world: World) -> None:
    """The character screen sends ``user.createUser`` a third argument; PHP ignored arguments past a method's own."""
    s = new_session(world)
    assert await call(s, "user.login", 7501) == "ok"
    assert await call(s, "user.createUser", 3, "Zoro", "extra") == "ok"
    with pytest.raises(RpcError) as missing:  # too few is still an error
        await call(s, "user.createUser", 3)
    assert missing.value.code == "php"
