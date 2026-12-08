"""Feature switches (``rpcfw/module/switch``): which parts of the UI a character has unlocked.

A switch is a number from 1 (``SwitchDef``); quests open them (btstore ``SWITCH``: task id -> switches opened when
the task reaches a status). They are stored as bits in ``t_switch``: switch ``n`` is bit ``(n-1) % 25`` of column
``data{(n-1) // 25}``; the ``reward*`` columns record which one-time unlock rewards were taken.

The client's handbook (``ModuleValuableBook``, "Cẩm nang"; ``valuablebook.xml``) lists the open switches in its own
order and shows the next one with the level it comes at, so the switches must open in that order.

🧪 This server's ``SWITCH`` table had been edited: the haki system (54) opened with the second quest and the arena
(19) with the third (and the arena's own quest 1019 was cut out of the chain, see ``task.patch_table``), so a new
character had both at level 1 and the handbook jumped to its level-102 entry. ``SWITCH_MOVES`` puts them back where
the handbook places them: haki on completing its story quest 53005 (level 101), the arena on accepting quest 1019
(level 14), and switch 57 on completing it (the client's ``openterm.xml``; the server had it on quest 16).
``repair`` applies this to existing characters at login. Still as edited (their features are not
ported): switches 50, 52, 60, 62 and 63 point at quests that do not exist, so they never open.
"""

from __future__ import annotations

from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World

TABLE = "t_switch"
WIDTH = 25
DATA_FIELDS = ("data0", "data1", "data2")
REWARD_FIELDS = ("reward0", "reward1", "reward2")

#: Switch -> (the quest that opens it now, at which status), replacing the edited ``SWITCH`` entries (see above).
SWITCH_MOVES = {54: (53005, 4), 19: (1019, 3), 57: (1019, 4)}

# SwitchDef, the values other modules ask about.
PRACTISE = 14
TREASURE = 27
SOUL = 42
ALLBLUE = 41


def _row(world: World, uid: int) -> dict[str, Any]:
    """``SwitchLogic::get`` / ``getRewardInfo``: the row, created empty on first use."""
    db = world.database
    row = db.select_one(TABLE, None, [("uid", "=", uid)])
    if row is None:
        db.insert(TABLE, {"uid": uid, **dict.fromkeys(DATA_FIELDS + REWARD_FIELDS, 0)}, ignore=True)
        row = db.select_one(TABLE, None, [("uid", "=", uid)])
        assert row is not None
    return row


def _key_and_bit(switch: int, prefix: str) -> tuple[str, int]:
    return f"{prefix}{(switch - 1) // WIDTH}", 1 << ((switch - 1) % WIDTH)


def _bits_to_list(row: dict[str, Any], fields: tuple[str, ...]) -> list[int]:
    result: list[int] = []
    for index, name in enumerate(fields):
        data = int(row[name])
        result.extend(index * WIDTH + pos + 1 for pos in range(WIDTH) if data & (1 << pos))
    return result


def is_open(world: World, uid: int, switch: int) -> bool:
    key, bit = _key_and_bit(switch, "data")
    return bool(int(_row(world, uid)[key]) & bit)


def open_switches(world: World, uid: int, switches: list[int]) -> bool:
    """``SwitchLogic::setArrValue``. Returns whether anything changed.

    Opening treasure hunting or souls also initialises those modules in rpcfw; that part is missing. (All Blue's
    ``initAllBlueCollectTime`` needs nothing here: its row starts the gathering day when first loaded.)
    """
    row = _row(world, uid)
    changed: dict[str, int] = {}
    for switch in switches:
        key, bit = _key_and_bit(switch, "data")
        current = changed.get(key, int(row[key]))
        if not current & bit:
            changed[key] = current | bit
    if changed:
        world.database.update(TABLE, changed, [("uid", "=", uid)])
    return bool(changed)


def patch_table(table: Any) -> None:
    """The ``SWITCH`` table patch (``Btstore`` ``patches``): apply ``SWITCH_MOVES``."""
    for config in table.values():
        for key in [k for k, c in config.items() if int(c["type"]) in SWITCH_MOVES]:
            del config[key]
    for switch, (task_id, status) in SWITCH_MOVES.items():
        config = table.setdefault(task_id, {})
        config[max(config, default=-1) + 1] = {"status": status, "type": switch}


def close_switches(world: World, uid: int, switches: list[int]) -> None:
    row = _row(world, uid)
    changed: dict[str, int] = {}
    for switch in switches:
        key, bit = _key_and_bit(switch, "data")
        changed[key] = changed.get(key, int(row[key])) & ~bit
    if changed:
        world.database.update(TABLE, changed, [("uid", "=", uid)])


def repair(world: World, uid: int) -> None:
    """At login: the moved switches are open exactly when their new quest has reached its status (characters made
    before the move had them from the start)."""
    from . import task

    for switch, (task_id, status) in SWITCH_MOVES.items():
        rows = world.database.select(task.TABLE, ["status"], [("uid", "=", uid), ("taskId", "=", task_id)])
        reached = any(_reached(int(r["status"]), status) for r in rows)
        if reached != is_open(world, uid, switch):
            (open_switches if reached else close_switches)(world, uid, [switch])


def _reached(have: int, want: int) -> bool:
    """Task statuses in the order a quest goes through them: accepted (3), can hand in (1), complete (4)."""
    order = {3: 0, 1: 1, 4: 2}
    return have in order and order[have] >= order.get(want, 2)


@rpc("user.getSwitch")
def get_switch(session: Session) -> list[int]:
    """``User::getSwitch``: the open switches, ascending."""
    assert session.uid is not None
    return _bits_to_list(_row(session.world, session.uid), DATA_FIELDS)


@rpc("user.getSwitchRewardInfo")
def get_switch_reward_info(session: Session) -> list[int]:
    """``User::getSwitchRewardInfo``: the switches whose unlock reward was taken."""
    assert session.uid is not None
    return _bits_to_list(_row(session.world, session.uid), REWARD_FIELDS)


@rpc("user.switchReward")
def switch_reward(session: Session, switch: Any) -> dict[str, Any]:
    """``SwitchLogic::reward``: the one-time belly/experience reward for an unlocked switch."""
    from . import user  # avoid an import cycle

    world, uid, switch = session.world, session.uid, int(switch)
    assert uid is not None
    if not is_open(world, uid, switch):
        raise RpcError("fake", f"switch {switch} is not open")
    row = _row(world, uid)
    key, bit = _key_and_bit(switch, "reward")
    if int(row[key]) & bit:
        raise RpcError("fake", f"switch {switch} reward already taken")
    rewards = world.table("SWITCH_REWARD")
    if switch not in rewards:
        raise RpcError("close", f"no reward for switch {switch}")
    config = rewards[switch]
    if config.get("arrItem"):
        raise NotImplementedError("switch rewards with items need the bag module")
    result: dict[str, Any] = {"ret": "ok", "res": {}}
    with world.database.transaction():
        for field, column in (("belly", "belly_num"), ("experience", "experience_num")):
            if field in config:
                user.add_resource(world, uid, column, int(config[field]))
                result["res"][field] = int(config[field])
        world.database.update(TABLE, {key: int(row[key]) | bit}, [("uid", "=", uid)])
    return result
