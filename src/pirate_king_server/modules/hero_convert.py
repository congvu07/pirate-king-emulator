"""Hero conversion (``Hero::convert`` / ``convertByHtid``, ``HeroObj::convert``): a recruited crewmate becomes its
stronger version (``HERO_CONVERT[htid].htid``), keeping its level, experience, equipment and goodwill.

Needs: not in the formation, ``rebirth`` rebirths, ``level``, ``goodwill_level``; costs ``belly``, ``experience``
and blue (1) / purple (2) souls. ``pre_htid``: the previous step must have been converted first. Devil fruits that
were the old hero's own fruit in a slot become the new hero's fruit for that slot.

``copy`` (14 of 106): that hero copy stage must have been cleared first (``HeroCopyLogic::isCopyOver``).
"""

from __future__ import annotations

from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World
from . import hero, item, soul, task, user


def _uid(session: Session) -> int:
    assert session.uid is not None
    return session.uid


def convert_hero(world: World, uid: int, row: dict[str, Any]) -> None:
    """``HeroObj::convert`` on a recruited hero's row; raises ``fake`` when a requirement is missing."""
    htid = int(row["htid"])
    cfg = world.table("HERO_CONVERT").get(htid)
    if cfg is None:
        raise RpcError("fake", f"hero {htid} cannot be converted")
    if int(row["hid"]) in task.formation_hids(world, uid):
        raise RpcError("fake", "take the hero out of the formation first")
    if int(row.get("rebirthNum") or 0) < int(cfg["rebirth"]) or int(row["level"]) < int(cfg["level"]):
        raise RpcError("fake", "the hero's rebirths or level are too low")
    if int(row["va_hero"].get("goodwill", {}).get("level") or 0) < int(cfg["goodwill_level"]):
        raise RpcError("fake", "the hero's goodwill is too low")
    if int(cfg["copy"]):
        from . import herocopy

        if not herocopy.is_copy_over(world, uid, int(cfg["copy"])):
            raise RpcError("fake", f"hero copy {cfg['copy']} must be cleared first")
    va = user._va_user(world, uid)
    converted = [int(h) for h in va.get("convert_heroes") or []]
    if int(cfg["pre_htid"]) > 0 and int(cfg["pre_htid"]) not in converted:
        raise RpcError("fake", "convert the previous form first")
    if not user.add_resource(world, uid, "belly_num", -int(cfg["belly"])):
        raise RpcError("fake", "not enough belly")
    if not user.add_resource(world, uid, "experience_num", -int(cfg["experience"])):
        raise RpcError("fake", "not enough experience")
    souls = soul.load(world, uid)
    for kind, num in dict(cfg["soul"] or {}).items():
        key = "blue" if int(kind) == 1 else "purple"
        if souls[key] < int(num):
            raise RpcError("fake", f"not enough {key} souls")
        souls[key] -= int(num)
    soul.save(world, souls)

    _become(world, uid, row, int(cfg["htid"]), converted)


def _fruit(pair: Any) -> int:
    """The fruit of a ``CREATURES`` devil fruit slot: ``[rebirth, fruit template]``."""
    return int(pair[1]) if pair else 0


def _become(world: World, uid: int, row: dict[str, Any], to_htid: int, converted: list[int],
            return_kernels: bool = False) -> None:
    """The common end of both conversions: the hero becomes ``to_htid``. A slot holding the old hero's own fruit
    gets the new hero's fruit instead (haki conversion first returns the old fruit's experience and kernels)."""
    from . import daimon_apple

    htid = int(row["htid"])
    va_hero = row["va_hero"]
    va_hero["convert_from"] = [*(va_hero.get("convert_from") or []), htid]
    creatures = world.table("CREATURES")
    old_fruits = dict(creatures[htid].get(hero.CREATURE_DEVIL_FRUIT_SKILL) or {})
    new_fruits = dict(creatures[to_htid].get(hero.CREATURE_DEVIL_FRUIT_SKILL) or {})
    slots = {int(k): int(v) for k, v in dict(va_hero.get("daimonApple") or {}).items()}
    for pos, pair in old_fruits.items():
        pos, fruit = int(pos), _fruit(pair)
        if not fruit or slots.get(pos, hero.NO_ITEM) == hero.NO_ITEM:
            continue
        held = item.get(world, slots[pos])
        to_fruit = _fruit(new_fruits.get(pos))
        if held is None or int(held["item_template_id"]) != fruit or fruit == to_fruit:
            continue
        if return_kernels:
            daimon_apple.return_exp_kernel(world, uid, held)
        item.delete(world, slots[pos])
        # rpcfw added template 0 when the new form has no fruit there: the slot is emptied instead
        slots[pos] = item.add(world, to_fruit, uid=uid)[0] if to_fruit else hero.NO_ITEM
    if slots:
        va_hero["daimonApple"] = slots
    row["htid"] = to_htid
    hero.save(world, row)

    va = user._va_user(world, uid)  # spending wrote the user row: read it again
    heroes = [int(h) for h in va.get("heroes") or []]
    if htid in heroes:
        heroes[heroes.index(htid)] = to_htid
    va["heroes"] = heroes
    if htid not in converted:
        va["convert_heroes"] = [*converted, htid]
    world.database.update(user.TABLE, {"va_user": va}, [("uid", "=", uid)])


def haki_level(row: dict[str, Any]) -> int:
    """``HeroObj::getDomineerLevel``: the highest haki level, but never below 30 (as rpcfw had it)."""
    return max([30, *(int(h.get("level") or 0) for h in dict(row["va_hero"].get("haki") or {}).values())])


def convert_haki(world: World, uid: int, row: dict[str, Any]) -> None:
    """``HeroObj::convertHaki``: ``DOMINEER_HERO[htid]`` needs a level and a haki level; nothing is paid."""
    htid = int(row["htid"])
    cfg = world.table("DOMINEER_HERO").get(htid)
    if cfg is None:
        raise RpcError("fake", f"hero {htid} has no haki form")
    if int(row["hid"]) in task.formation_hids(world, uid):
        raise RpcError("fake", "take the hero out of the formation first")
    if int(row["level"]) < int(cfg["level"]) or haki_level(row) < int(cfg["domineer_level"]):
        raise RpcError("fake", "the hero's level or haki is too low")
    converted = [int(h) for h in user._va_user(world, uid).get("convert_heroes") or []]
    _become(world, uid, row, int(cfg["htid"]), converted, return_kernels=True)


@rpc("hero.convert")
def convert(session: Session, hid: Any) -> str:
    world, uid = session.world, _uid(session)
    convert_hero(world, uid, hero.own_recruited(world, uid, int(hid)))
    return "ok"


@rpc("hero.convertByHtid")
def convert_by_htid(session: Session, htid: Any) -> str:
    world, uid = session.world, _uid(session)
    row = next((r for r in hero.recruited(world, uid).values() if int(r["htid"]) == int(htid)), None)
    if row is None:
        raise RpcError("fake", f"hero {htid} is not recruited")
    convert_hero(world, uid, row)
    return "ok"
