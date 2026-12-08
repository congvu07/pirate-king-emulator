"""Devil fruit factory (``rpcfw/module/applefactory``): fruit experience and demon kernels, and composing fruits.

``compose`` makes a devil fruit (``DAIMONAPPLE_REBIRTH``) from its ``item_need`` items and ``cost_gold`` gold.
🧪 rpcfw used the items up without checking that they were there; here a missing item refuses the compose.
"""

from __future__ import annotations

from typing import Any

from ..rpc import Session, rpc
from ..world import World
from . import bag, user

TABLE = "t_apple_factory"


def load(world: World, uid: int) -> dict[str, int]:
    """``AppleFactoryLogic::getInfo``: the row, made on first use."""
    row = world.database.select_one(TABLE, ["apple_experience", "demon_kernel"], [("uid", "=", uid)])
    if row is None:
        row = {"apple_experience": 0, "demon_kernel": 0}
        world.database.insert(TABLE, {"uid": uid, **row})
    return {k: int(v) for k, v in row.items()}


def update(world: World, uid: int, exp: int | None = None, kernel: int | None = None) -> None:
    """``AppleFactoryLogic::updateExpKernel``: set the values (never below 0)."""
    load(world, uid)
    values = {k: max(v, 0) for k, v in (("apple_experience", exp), ("demon_kernel", kernel)) if v is not None}
    if values:
        world.database.update(TABLE, values, [("uid", "=", uid)])


@rpc("applefactory.getInfo")
def get_info(session: Session) -> dict[str, int]:
    assert session.uid is not None
    info = load(session.world, session.uid)
    del info["demon_kernel"]
    return info


@rpc("applefactory.compose")
@bag._failing_returns(lambda: False)
def compose(session: Session, template_id: Any) -> Any:
    world, uid = session.world, session.uid
    assert uid is not None
    recipe = world.table("DAIMONAPPLE_REBIRTH").get(int(template_id))
    if recipe is None:
        return False
    the_bag = bag.Bag(world, uid)
    for need, num in dict(recipe["item_need"]).items():
        if not the_bag.delete_by_template(int(need), int(num)):
            raise bag._Failed
    if not the_bag.add_by_template(int(template_id), 1):
        raise bag._Failed
    if not user.add_resource(world, uid, "gold_num", -int(recipe["cost_gold"])):
        raise bag._Failed
    return {"baginfo": the_bag.update(), "curgold": int(user.get_fields(world, uid, ["gold_num"])["gold_num"])}
