"""The training room (``modules/train.py``)."""

from __future__ import annotations

import io
import time
import zipfile
from typing import Any

import pytest
from test_gameplay import _character, _pushes
from test_user import call, pytestmark  # noqa: F401

from pirate_king_server.modules import hero, sailboat, switch, train, user
from pirate_king_server.rpc import RpcError, Session
from pirate_king_server.world import World


async def _crewmate(s: Session) -> dict[str, Any]:
    """Recruit a crewmate from the tavern (adding one first)."""
    world, uid = s.world, s.uid or 0
    hero.add_new_hero_to_pub(world, uid, 10022)
    world.database.update("t_user", {"belly_num": 10**6}, [("uid", "=", uid)])
    recruited: dict[str, Any] = await call(s, "hero.recruit", 10022)
    return recruited


async def test_training(world: World) -> None:
    s = await _character(world, 7961)
    uid = s.uid or 0
    with pytest.raises(RpcError):
        await call(s, "train.getUserTrainInfo")  # not open
    switch.open_switches(world, uid, [sailboat.SWITCH_BOAT, train.SWITCH_TRAIN])
    await call(s, "sailboat.openNewCabin", sailboat.TRAIN_ROOM)
    info = await call(s, "train.getUserTrainInfo")
    assert info["train_slots"] == 2 and info["va_train_info"] == {} and info["addExp"] == {}
    mate = await _crewmate(s)
    hid = int(mate["hid"])
    master = hero.master_row(world, uid)
    world.database.update("t_hero", {"level": 30}, [("hid", "=", int(master["hid"]))])
    with pytest.raises(RpcError):
        await call(s, "train.startTrain", int(master["hid"]), 1, 1)  # not the main character
    end = await call(s, "train.startTrain", hid, 1, 1)  # plain mode, one hour, free
    assert abs(end - (int(time.time()) + 3600)) < 5
    assert train.is_training(world, uid, hid)
    with pytest.raises(RpcError):
        await call(s, "hero.fire", mate["htid"])  # training

    # Ten minutes later: 10 × room level 1 × 80 × 1.0 experience.
    row = train.load(world, uid)
    row["va_train_info"][hid]["train_start_time"] -= 600
    train.save(world, row)
    exp_before = int(hero.get_row(world, hid)["exp"])
    level_before = int(hero.get_row(world, hid)["level"])
    added = (await call(s, "train.getUserTrainInfo"))["addExp"]
    assert added == {hid: 800}
    after = hero.get_row(world, hid)
    assert int(after["level"]) > level_before or int(after["exp"]) == exp_before + 800

    # Rapid training: 2400 experience for 30 experience points, 3 minutes of cooldown.
    world.database.update("t_hero", {"level": 1, "exp": 0}, [("hid", "=", hid)])
    world.database.update("t_user", {"experience_num": 100}, [("uid", "=", uid)])
    result = await call(s, "train.rapidByTimes", hid, 5)
    assert result["times"] == 3  # 100 experience points pay for three
    assert user.get_fields(world, uid, ["experience_num"])["experience_num"] == 10
    assert 0 < await call(s, "train.getCDTime") <= 3 * 180
    gold = int(user.get_fields(world, uid, ["gold_num"])["gold_num"])
    assert await call(s, "train.clearCDByGold") == 1
    assert int(user.get_fields(world, uid, ["gold_num"])["gold_num"]) == gold - 1

    assert await call(s, "train.stopTrain", hid) == "ok"
    assert not train.is_training(world, uid, hid)


def test_client_counts_training_at_the_server_rates(world: World) -> None:
    """The client counts a training's experience itself: it is served the server's rates (Kuja 2099999999, not its
    own 50000), and each one comes back exactly from the rate a training is sent with (it finds the mode by it)."""
    from pirate_king_server.net.xml_package import repair_package

    ratios = world.table("TRAIN_ROOM")["train_lv_ratio"]
    assert tuple(int(ratios[mode]) for mode in sorted(ratios)) == train.EXP_RATES
    assert all(rate / train.LITTLE_WHITE_PERCENT * train.LITTLE_WHITE_PERCENT == rate for rate in train.EXP_RATES)
    package = repair_package((world.client_root / "assets" / "xmls" / "xmls.txt").read_bytes())
    with zipfile.ZipFile(io.BytesIO(package)) as served:
        room = served.read("roomconfig.xml").decode()
    assert "<expRate_pergrade>" + ",".join(map(str, train.EXP_RATES)) + "</expRate_pergrade>" in room


async def test_rapid_at_the_cap_tells_the_level(world: World) -> None:
    """A crewmate already at the main character's level: rapid training answers its real level and spends nothing
    (the client's window may still show it lower, see train._at_cap), with the real amounts pushed after."""
    s = await _character(world, 7962)
    uid = s.uid or 0
    switch.open_switches(world, uid, [sailboat.SWITCH_BOAT, train.SWITCH_TRAIN])
    await call(s, "sailboat.openNewCabin", sailboat.TRAIN_ROOM)
    hid = int((await _crewmate(s))["hid"])
    await call(s, "train.startTrain", hid, 1, 1)
    master_level = user.master_level(world, uid)
    world.database.update("t_hero", {"level": master_level, "exp": 0}, [("hid", "=", hid)])
    world.database.update("t_user", {"experience_num": 1000, "gold_num": 5000}, [("uid", "=", uid)])
    sent = _pushes(s)
    assert await call(s, "train.rapidByTimes", hid, 10) == {"times": 0, "lv": master_level, "exp": 0}
    assert await call(s, "train.rapidByGold", hid) == {"lv": master_level, "exp": 0}
    fields = user.get_fields(world, uid, ["experience_num", "gold_num"])
    assert (int(fields["experience_num"]), int(fields["gold_num"])) == (1000, 5000)
    pushed = [payload for name, payload in sent if name == "re.user.updateUser"]
    assert pushed and pushed[-1] == {"gold_num": 5000, "experience_num": 1000}
