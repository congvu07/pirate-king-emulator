"""Heroes (``rpcfw/module/hero``)."""

from __future__ import annotations

import time
from typing import Any

from ..rpc import RpcError, Session, rpc
from ..world import World

#: ``HeroDef``
STATUS_RECRUIT = 2

#: ``UserConf::$MASTER_HEROES``: the six playable main characters.
MASTER_HEROES = frozenset({11001, 11002, 11003, 11004, 11005, 11006})

#: ``CreatureInfoKey`` columns of the CREATURES table.
CREATURE_NORMAL_ATK = 20
CREATURE_DEVIL_FRUIT_SKILL = 22

NO_ITEM = 0
#: ``ArmingDef::$ARMING_NO_ARMING``: positions 1-8 (arm, ring, book, clothing, hat, mantle, necklace, earring).
NO_ARMING = {pos: NO_ITEM for pos in range(1, 9)}
#: ``FashionDressDef::$FASHION_NO_DRESS``
NO_DRESS = {1: NO_ITEM}
#: ``JewelryDef::$JEWELRY_NO_JEWELRY``
NO_JEWELRY = {pos: NO_ITEM for pos in range(1, 7)}
#: ``ElementDef::$ELEMENT_NO_ELEMENT``
NO_ELEMENT = {pos: NO_ITEM for pos in range(1, 9)}

HERO_TABLE = "t_hero"


def is_master_hero(htid: int) -> bool:
    return htid in MASTER_HEROES


def initial_goodwill() -> dict[str, int]:
    return {"exp": 0, "level": 0, "upgrade_time": 0, "heritage": 0}


def recruit_for_init(world: World, uid: int, htid: int, fields: dict[str, Any] | None = None) -> int:
    """``HeroLogic::recruitForInit``: create a recruited hero from its template; returns the new hid."""
    fields = dict(fields or {})
    fields["status"] = STATUS_RECRUIT
    return insert_from_template(world, uid, htid, fields)


def insert_from_template(world: World, uid: int, htid: int, fields: dict[str, Any] | None = None) -> int:
    """``HeroLogic::insertFromTemplate``"""
    row: dict[str, Any] = dict(fields or {})
    row["htid"] = htid
    row["uid"] = uid
    row.setdefault("curHp", 0)
    row.setdefault("level", 1)
    row.setdefault("rebirthNum", 0)
    row.setdefault("exp", 0)
    row.setdefault("all_exp", 0)
    row.setdefault("stateId", 0)
    row.setdefault("upgrade_time", int(time.time()))
    va: dict[Any, Any] = dict(row.get("va_hero") or {})
    va.setdefault("daimonApple", {})

    creature = world.table("CREATURES")[htid]
    if is_master_hero(htid):
        transfer = world.table("MASTER_HEROES_TRANSFER")[htid][0]
        rage_skill = int(next(iter(transfer["transfer_rageSkills"])))
        normal_skill = int(creature[CREATURE_NORMAL_ATK][0])
        va["master"] = {
            "transfer_num": 0,
            "using_skill_time": 0,
            "using_skill_num": 0,
            "learned_rage_skills": [rage_skill],
            "using_skill": rage_skill,
            "learned_normal_skills": [normal_skill],
            "using_normal_skill": normal_skill,
        }
        va["daimonApple"] = {0: 0}

    # Devil-fruit slots open at rebirth 0, some with a fruit already in them.
    for pos, pair in creature[CREATURE_DEVIL_FRUIT_SKILL].items():
        rebirth, fruit_tid = pair[0], pair[1]  # PHP list($rebirthNum, $DmTid); pair is a {0:, 1:} array
        if int(rebirth) == 0:
            fruit = NO_ITEM
            if int(fruit_tid) != 0:
                from . import item

                (fruit,) = item.add(world, int(fruit_tid))
            va["daimonApple"][pos] = fruit

    va["arming"] = dict(NO_ARMING)
    va["dress"] = dict(NO_DRESS)
    va["jewelry"] = dict(NO_JEWELRY)
    va["element"] = dict(NO_ELEMENT)
    va["goodwill"] = initial_goodwill()
    va["haki"] = {
        kind: {"level": 0, "expe": 0, "property": {}} for kind in ("hp", "master", "xiuluo", "defense", "attack")
    }
    va["master_haki_id"] = 0
    va["talnet_skill_level"] = 0
    row["va_hero"] = va

    db = world.database
    row["hid"] = db.next_id("hid")
    db.insert(HERO_TABLE, row)
    return int(row["hid"])


def get_heroes(world: World, hids: list[int], fields: list[str]) -> dict[int, dict[str, Any]]:
    """``HeroLogic::getArrHero``: rows keyed by hid."""
    rows = world.database.select(HERO_TABLE, ["hid", *fields], [("hid", "IN", hids)])
    return {int(r["hid"]): r for r in rows}



# -- the character's heroes --------------------------------------------------------------------------------------------
STATUS_PUB = 1
#: ``HeroDef::$HERO_FIELDS``
HERO_FIELDS = ["hid", "htid", "uid", "curHp", "status", "level", "upgrade_time", "rebirthNum", "exp", "all_exp",
               "va_hero"]
#: ``UserConf::CAN_RECRUIT_NUM``
CAN_RECRUIT_NUM = 1000
CREATURE_VOCATION = 12
CREATURE_PRICE = 23
CREATURE_HP = 24
CREATURE_HP_ICS = 82

EQUIP_TYPES = ("arming", "dress", "jewelry", "element")
#: Which item sub-type each slot takes (``ArmingDef::$ARMING_POSITIONS`` & co.); the template field holding it.
ARMING_POSITIONS = {pos: pos for pos in range(1, 9)}
#: ``ArmingDef::ARMING_CLOTHING_POSITION``
ARMING_CLOTHING_POSITION = 4
DRESS_POSITIONS = {1: 1}
JEWELRY_POSITIONS = {pos: pos for pos in range(1, 7)}
#: ``SwitchDef::JEWELRY_EQUIP``
SWITCH_JEWELRY_EQUIP = 45
FORMATION_KEYS = [f"hid{i}" for i in range(1, 10)]


class HeroError(Exception):
    """A hero action was refused (rpcfw's ``return FALSE`` paths)."""


def _int_keys(slots: Any) -> dict[int, int]:
    """Equipment slots as ``{position: item_id}`` (stored dicts come back from AMF with string keys)."""
    if isinstance(slots, dict):
        return {int(k): int(v) for k, v in slots.items()}
    return {i: int(v) for i, v in enumerate(slots or [])}


def _defaults(va: dict[str, Any]) -> dict[str, Any]:
    """``OtherHeroObj::__construct`` / ``initGoodwill``: slots and goodwill that older rows may lack."""
    va.setdefault("dress", dict(NO_DRESS))
    va.setdefault("jewelry", dict(NO_JEWELRY))
    va.setdefault("element", dict(NO_ELEMENT))
    if "goodwill" not in va:
        va["goodwill"] = initial_goodwill()
    else:
        va["goodwill"].setdefault("heritage", 0)
    for kind in EQUIP_TYPES + ("daimonApple",):
        if kind in va:
            va[kind] = _int_keys(va[kind])
    return va


def get_row(world: World, hid: int) -> dict[str, Any] | None:
    row = world.database.select_one(HERO_TABLE, HERO_FIELDS, [("hid", "=", hid)])
    if row is not None:
        row["va_hero"] = _defaults(dict(row["va_hero"] or {}))
    return row


def save(world: World, row: dict[str, Any]) -> None:
    """``HeroObj::update`` (``getModifyAttr`` raises a hp of 0 to 1)."""
    fields = {k: row[k] for k in HERO_FIELDS if k not in ("hid", "uid")}
    fields["curHp"] = max(int(fields["curHp"]), 1)
    world.database.update(HERO_TABLE, fields, [("hid", "=", row["hid"])])


def recruit_order(world: World, uid: int) -> list[int]:
    from . import user

    va_user = user.get_fields(world, uid, ["va_user"])["va_user"] or {}
    return [int(h) for h in va_user.get("recruit_hero_order", [])]


def _set_recruit_order(world: World, uid: int, order: list[int]) -> None:
    from . import user

    va_user = dict(user.get_fields(world, uid, ["va_user"])["va_user"] or {})
    va_user["recruit_hero_order"] = order
    world.database.update("t_user", {"va_user": va_user}, [("uid", "=", uid)])


def all_htids(world: World, uid: int) -> list[int]:
    """``getAllHero``: every hero the character owns (recruited or waiting in the tavern)."""
    from . import user

    va_user = user.get_fields(world, uid, ["va_user"])["va_user"] or {}
    return [int(h) for h in va_user.get("heroes", [])]


def recruited(world: World, uid: int) -> dict[int, dict[str, Any]]:
    """``getAttrRctHeroes``: the heroes in ``recruit_hero_order``, keyed by hid, in that order."""
    order = recruit_order(world, uid)
    rows = {int(r["hid"]): r for r in world.database.select(HERO_TABLE, HERO_FIELDS, [("hid", "IN", order)])}
    result = {}
    for hid in order:
        if hid in rows:
            rows[hid]["va_hero"] = _defaults(dict(rows[hid]["va_hero"] or {}))
            result[hid] = rows[hid]
    return result


def own_recruited(world: World, uid: int, hid: int) -> dict[str, Any]:
    """``getHeroObj``: one of the character's recruited heroes, or ``fake``."""
    row = recruited(world, uid).get(int(hid))
    if row is None:
        raise RpcError("fake", f"hero {hid} is not recruited by {uid}")
    return row


def master_row(world: World, uid: int) -> dict[str, Any]:
    for row in recruited(world, uid).values():
        if is_master_hero(int(row["htid"])):
            return row
    raise RpcError("sys", f"user {uid} has no master hero")


def add_new_hero_to_pub(world: World, uid: int, htid: int) -> bool:
    """``addNewHeroToPub``: a new hero joins the tavern (hero cards, quest rewards). False if already owned."""
    from . import user

    if htid in all_htids(world, uid) or htid not in world.table("CREATURES"):
        return False
    va_user = dict(user.get_fields(world, uid, ["va_user"])["va_user"] or {})
    va_user["heroes"] = [*va_user.get("heroes", []), htid]
    world.database.update("t_user", {"va_user": va_user}, [("uid", "=", uid)])
    from . import achievements

    achievements.notify(world, uid, achievements.MAX_HEROS, len(va_user["heroes"]))
    achievements.notify(world, uid, achievements.OWN_HERO, htid)
    return True


def max_hp(world: World, row: dict[str, Any]) -> int:
    """``OtherHeroObj::getMaxHp`` (``battle/hero.py``)."""
    from ..battle.hero import max_hp as hero_max_hp

    return hero_max_hp(world, row)


def _item_infos(world: World, slots: dict[int, int]) -> dict[int, Any]:
    """``arrItemInfo``: ``{position: itemInfo or {}}``."""
    from . import item

    rows = item.get_many(world, slots.values())
    return {pos: (item.info(world, rows[i]) if i in rows else {}) for pos, i in slots.items()}


def _public(row: dict[str, Any]) -> dict[str, Any]:
    hero = dict(row)
    hero.pop("uid", None)
    hero.pop("upgrade_time", None)
    return hero


# -- RPC methods -------------------------------------------------------------------------------------------------------
@rpc("hero.getRecruitHeroes")
def get_recruit_heroes(session: Session, uid: Any = 0) -> list[dict[str, Any]]:
    """``Hero::getRecruitHeroes``: the recruited heroes in formation order, with their equipment."""
    world = session.world
    own = not uid or int(uid) == session.uid
    target = session.uid if own else int(uid)
    assert target is not None
    result = []
    for row in recruited(world, target).values():
        va = row["va_hero"]
        hero = dict(row)
        hero["armingInfo"] = _item_infos(world, _int_keys(va.get("arming", {})))
        hero["daimonApple"] = _item_infos(world, _int_keys(va.get("daimonApple", {})))
        dress, jewelry, element = (
            _item_infos(world, _int_keys(va.get(k, {}))) for k in ("dress", "jewelry", "element")
        )
        if own:
            # rpcfw clears slots whose item has disappeared.
            changed = False
            for kind, infos in (("arming", hero["armingInfo"]), ("dress", dress), ("jewelry", jewelry),
                                ("element", element)):
                for pos, info in infos.items():
                    if not info and va[kind].get(pos, NO_ITEM) != NO_ITEM:
                        va[kind][pos] = NO_ITEM
                        changed = True
            if changed:
                save(world, row)
        else:
            hero.update(san_wei(world, row))
            hero["maxHp"] = max_hp(world, row)
        if is_master_hero(int(row["htid"])):
            master = {k: v for k, v in va.get("master", {}).items() if k not in ("using_skill_time", "using_skill_num")}
            hero.update(master)
        hero = _public(hero)
        out_va: dict[str, Any] = {
            "goodwill": va["goodwill"], "dress": dress, "jewelry": jewelry, "element": element,
            "master_haki_id": va.get("master_haki_id", 0),
        }
        if not own:
            from . import user

            if not user.get_fields(world, target, ["show_dress"])["show_dress"]:
                del out_va["dress"]
        out_va["talnet_skill_level"] = 0
        out_va["haki"] = va.get("haki", {})
        hero["va_hero"] = out_va
        result.append(hero)
    return result


def san_wei(world: World, row: dict[str, Any]) -> dict[str, float]:
    """``OtherHeroObj::getSanWei`` as ``getRecruitHeroes`` shows another player's hero: strength, agility and
    intelligence (divided by 100) and what rebirths add to them."""
    from ..battle import creature
    from ..battle.hero import HeroCreature

    nude = HeroCreature(world, row)._nude()
    stg, agile, itg = HeroCreature.sanwei(nude)
    rebirth = nude.get(202, 0.0)
    return {"stg": stg / 100, "agile": agile / 100, "itg": itg / 100,
            "stgAdd": rebirth * nude.get(creature.STG_REBIRTH, 0.0) / 100,
            "agileAdd": nude.get(creature.AGL_REBIRTH, 0.0) * rebirth / 100,
            "itgAdd": rebirth * nude.get(creature.ITG_REBIRTH, 0.0) / 100}


@rpc("hero.getPubHeroes")
def get_pub_heroes(session: Session) -> list[dict[str, Any]]:
    """``Hero::getPubHeroes``: owned heroes waiting in the tavern (fired ones keep their row and level)."""
    world, uid = session.world, session.uid
    assert uid is not None
    recruited_htids = {int(r["htid"]) for r in recruited(world, uid).values()}
    pub = [h for h in all_htids(world, uid) if h not in recruited_htids]
    rows = {
        int(r["htid"]): r
        for r in world.database.select(HERO_TABLE, HERO_FIELDS, [("uid", "=", uid), ("htid", "IN", pub)])
    } if pub else {}
    result = []
    for htid in pub:
        hero = rows.get(htid)
        if hero is None:
            result.append({"htid": htid})
            continue
        hero = _public(hero)
        va = hero.get("va_hero") or {}
        hero["va_hero"] = {
            "goodwill": va.get("goodwill") or initial_goodwill(),
            # rpcfw sends this placeholder fruit for every tavern hero.
            "daimonApple": [{"item_id": 1, "item_template_id": 1, "item_num": 1, "item_time": int(time.time()),
                             "va_item_text": {"exp": 0, "evo_level": 0}}],
        }
        result.append(hero)
    return result


@rpc("hero.getHeroByHid")
def get_hero_by_hid(session: Session, uid: Any, hid: Any) -> dict[str, Any]:
    """``Hero::getHeroByHid``: one recruited hero of any character."""
    from . import user

    world = session.world
    uid = int(uid) or session.uid
    assert uid is not None
    row = own_recruited(world, uid, int(hid))
    hero = dict(row)
    hero["armingInfo"] = _item_infos(world, _int_keys(row["va_hero"].get("arming", {})))
    hero["all_talnet_arrt"] = {}
    hero["cur_formation"] = 10003
    hero["cur_formation_lv"] = 0
    if is_master_hero(int(row["htid"])):
        master = row["va_hero"].get("master", {})
        hero["name"] = user.get_fields(world, uid, ["uname"])["uname"]
        hero["using_skill"] = master.get("using_skill", 0)
        hero["transfer_num"] = master.get("transfer_num", 0)
        from . import astrolabe

        hero["talent_ast_id"] = astrolabe.current_talent_id(world, uid)
    return _public(hero)


@rpc("hero.recruit")
def recruit(session: Session, htid: Any) -> dict[str, Any]:
    """``Hero::recruit`` + ``HeroObj::recruit``: hire a tavern hero for its belly price."""
    from . import task, user

    world, uid, htid = session.world, session.uid, int(htid)
    assert uid is not None
    if htid not in all_htids(world, uid):
        raise RpcError("fake", f"hero {htid} is not owned")
    order = recruit_order(world, uid)
    if len(recruited(world, uid)) >= CAN_RECRUIT_NUM:
        raise RpcError("fake", "too many recruited heroes")
    row = world.database.select_one(HERO_TABLE, HERO_FIELDS, [("uid", "=", uid), ("htid", "=", htid)])
    if row is not None and int(row["status"]) == STATUS_RECRUIT:
        if int(row["hid"]) in order:
            raise RpcError("fake", f"hero {htid} already recruited")
        # rpcfw repairs a recruited hero missing from the order, then makes the client reconnect.
        _set_recruit_order(world, uid, [*order, int(row["hid"])])
        raise RpcError("fixing", "recruit order repaired")
    price = int(world.table("CREATURES")[htid][CREATURE_PRICE])
    if not user.add_resource(world, uid, "belly_num", -price):
        raise RpcError("fake", "not enough belly")
    if row is not None:
        row["va_hero"] = _defaults(dict(row["va_hero"] or {}))
        row["status"] = STATUS_RECRUIT
        save(world, row)
        hid = int(row["hid"])
    else:
        hid = insert_from_template(world, uid, htid, {"status": STATUS_RECRUIT})
        fresh = get_row(world, hid)
        assert fresh is not None
        fresh["curHp"] = max_hp(world, fresh)
        save(world, fresh)
    if hid not in order:
        _set_recruit_order(world, uid, [*order, hid])
    hero = get_row(world, hid)
    assert hero is not None
    va = hero["va_hero"]
    hero["armingInfo"] = _item_infos(world, _int_keys(va.get("arming", {})))
    hero["daimonApple"] = {
        pos: ({**info, "va_item_text": {"exp": 0, "evo_level": 0}} if info else info)
        for pos, info in _item_infos(world, _int_keys(va.get("daimonApple", {}))).items()
    }
    hero = _public(hero)
    hero["va_hero"] = {"goodwill": va["goodwill"]}
    task.notify_operate(world, uid, task.OPERATE_RECRUIT)
    return hero


@rpc("hero.fire")
def fire(session: Session, htid: Any) -> dict[str, Any]:
    """``Hero::fire``: send a recruited hero back to the tavern; its equipment returns to the bag."""
    from . import bag as bag_module

    world, uid = session.world, session.uid
    assert uid is not None
    rows = recruited(world, uid)
    row = next((r for r in rows.values() if int(r["htid"]) == int(htid)), None)
    if row is None:
        raise RpcError("fake", f"hero {htid} is not recruited")
    if is_master_hero(int(row["htid"])):
        raise RpcError("fake", "the main character cannot be fired")
    result: dict[str, Any] = {"ret": "ok", "grid": {}}
    order = recruit_order(world, uid)
    hid = int(row["hid"])
    if int(row["status"]) != STATUS_RECRUIT:
        _set_recruit_order(world, uid, [h for h in order if h != hid])
        return result
    from . import train

    if train.is_training(world, uid, hid):
        raise RpcError("fake", "the hero is training")
    bag = bag_module.Bag(world, uid)
    va = row["va_hero"]
    for kind in EQUIP_TYPES:
        slots = _int_keys(va.get(kind, {}))
        for pos, item_id in slots.items():
            if item_id == NO_ITEM:
                continue
            if not bag.add_item(item_id):
                raise _BagFull
            slots[pos] = NO_ITEM
        va[kind] = slots
    world.database.conn.execute(
        "UPDATE t_hero_formation SET "
        + ", ".join(f"{k} = CASE WHEN {k} = ? THEN 0 ELSE {k} END" for k in FORMATION_KEYS)
        + " WHERE uid = ?", [*([hid] * len(FORMATION_KEYS)), uid],
    )
    row["status"] = STATUS_PUB
    save(world, row)
    _set_recruit_order(world, uid, [h for h in order if h != hid])
    result["grid"] = bag.update()
    return result


class _BagFull(RpcError):
    def __init__(self) -> None:
        super().__init__("fake", "bag full")


@rpc("hero.saveRecruitHeroOrder")
def save_recruit_hero_order(session: Session, htids: Any) -> str:
    """Reorder the recruited heroes; the main character must stay first."""
    world, uid = session.world, session.uid
    assert uid is not None
    wanted = [int(h) for h in (htids.values() if isinstance(htids, dict) else htids)]
    by_htid = {int(r["htid"]): int(r["hid"]) for r in recruited(world, uid).values()}
    if sorted(wanted) != sorted(by_htid) or not wanted or not is_master_hero(wanted[0]):
        raise RpcError("fake", "bad hero order")
    _set_recruit_order(world, uid, [by_htid[h] for h in wanted])
    return "ok"


# -- equipment ---------------------------------------------------------------------------------------------------------
def _can_wear(world: World, row: dict[str, Any], kind: str, item_id: int) -> bool:
    """``HeroObj::set*ByPosition`` checks: level, rebirth and vocation (arming/jewelry); level and hero (dress)."""
    from . import item

    if item_id == NO_ITEM:
        return True
    it = item.get(world, item_id)
    if it is None:
        return False
    tpl = item.template(world, int(it["item_template_id"]))
    level, rebirth = int(row["level"]), int(row["rebirthNum"])
    master = is_master_hero(int(row["htid"]))
    if kind == "dress":
        return level >= int(tpl["lvLimit"]) and int(row["htid"]) in {int(k) for k in tpl["canDressHero"]}
    req_level, req_rebirth = int(tpl["hero_level"]), int(tpl["rebirth_num"])
    if master and level < req_level:
        return False
    if not master and not (level >= req_level or rebirth >= req_rebirth):
        return False
    if kind == "arming":
        vocation = int(tpl["hero_vocation"])
        return vocation == 0 or int(world.table("CREATURES")[int(row["htid"])][CREATURE_VOCATION]) == vocation
    return True


def _set_slot(world: World, row: dict[str, Any], kind: str, pos: int, item_id: int) -> bool:
    slots = _int_keys(row["va_hero"].get(kind, {}))
    if pos not in slots:
        raise RpcError("fake", f"invalid {kind} position {pos}")
    if not _can_wear(world, row, kind, item_id):
        return False
    slots[pos] = item_id
    row["va_hero"][kind] = slots
    return True


def _add_equip(session: Session, kind: str, hid: Any, pos: Any, item_id: Any) -> dict[str, Any]:
    """``Hero::addEquip``: wear an item from the bag; what was worn goes back to the bag."""
    from . import bag as bag_module

    world, uid = session.world, session.uid
    assert uid is not None
    failed = {"add_success": False, "gid": 0}
    pos, item_id = int(pos), int(item_id)
    bag = bag_module.Bag(world, uid)
    if bag.grid_id(item_id) == 0:
        return failed
    row = own_recruited(world, uid, int(hid))
    old = _int_keys(row["va_hero"].get(kind, {})).get(pos, NO_ITEM)
    if not _set_slot(world, row, kind, pos, item_id):
        return failed
    bag.remove_item(item_id)
    if old != NO_ITEM and not bag.add_item(old):
        raise _BagFull
    save(world, row)
    modify = bag.update()
    return {"add_success": True, "gid": min(modify) if modify else 0}


def _remove_equip(session: Session, kind: str, hid: Any, pos: Any) -> int:
    """``Hero::removeEquip``: put a worn item back in the bag; returns its grid (0 if it did not fit)."""
    from . import bag as bag_module

    world, uid = session.world, session.uid
    assert uid is not None
    row = own_recruited(world, uid, int(hid))
    pos = int(pos)
    item_id = _int_keys(row["va_hero"].get(kind, {})).get(pos, NO_ITEM)
    if item_id == NO_ITEM:
        return 0
    _set_slot(world, row, kind, pos, NO_ITEM)
    bag = bag_module.Bag(world, uid)
    if not bag.add_item(item_id):
        return 0
    save(world, row)
    modify = bag.update()
    return next(iter(modify), 0)


def _check_type(session: Session, item_id: Any, kind: int, field: str, positions: dict[int, int], pos: Any) -> bool:
    from . import item

    it = item.get(session.world, int(item_id))
    if it is None or int(pos) not in positions:
        return False
    tpl = item.template(session.world, int(it["item_template_id"]))
    return int(tpl["type"]) == kind and int(tpl[field]) == positions[int(pos)]


@rpc("hero.addArming")
def add_arming(session: Session, hid: Any, pos: Any, item_id: Any) -> dict[str, Any]:
    from . import item, task

    if not _check_type(session, item_id, item.ARM, "arm_type", ARMING_POSITIONS, pos):
        return {"add_success": False, "gid": 0}
    result = _add_equip(session, "arming", hid, pos, item_id)
    if result["add_success"]:
        assert session.uid is not None
        task.notify_operate(session.world, session.uid, task.OPERATE_ARMING)
        from . import achievements

        achievements.notify(session.world, session.uid, achievements.HERO_ITEM_COLOR, int(hid))
    return result


@rpc("hero.removeArming")
def remove_arming(session: Session, hid: Any, pos: Any) -> int:
    return _remove_equip(session, "arming", hid, pos)


@rpc("hero.addDress")
def add_dress(session: Session, hid: Any, pos: Any, item_id: Any) -> dict[str, Any]:
    from . import item

    if not _check_type(session, item_id, item.FASHION_DRESS, "equipType", DRESS_POSITIONS, pos):
        return {"add_success": False, "gid": 0}
    return _add_equip(session, "dress", hid, pos, item_id)


@rpc("hero.removeDress")
def remove_dress(session: Session, hid: Any, pos: Any) -> int:
    return _remove_equip(session, "dress", hid, pos)


@rpc("hero.addJewelry")
def add_jewelry(session: Session, hid: Any, pos: Any, item_id: Any) -> dict[str, Any]:
    from . import item, switch

    assert session.uid is not None
    if not switch.is_open(session.world, session.uid, SWITCH_JEWELRY_EQUIP):
        raise RpcError("fake", "jewelry not unlocked")
    if not _check_type(session, item_id, item.JEWELRY, "equipType", JEWELRY_POSITIONS, pos):
        return {"add_success": False, "gid": 0}
    return _add_equip(session, "jewelry", hid, pos, item_id)


@rpc("hero.removeJewelry")
def remove_jewelry(session: Session, hid: Any, pos: Any) -> int:
    return _remove_equip(session, "jewelry", hid, pos)


def _move(session: Session, kind: str, src_hid: Any, des_hid: Any, positions: list[int]) -> bool:
    """``HeroMoveEquip``: swap equipment between two recruited heroes."""
    world, uid = session.world, session.uid
    assert uid is not None
    src, des = own_recruited(world, uid, int(src_hid)), own_recruited(world, uid, int(des_hid))
    for pos in positions:
        a = _int_keys(src["va_hero"].get(kind, {})).get(pos, NO_ITEM)
        b = _int_keys(des["va_hero"].get(kind, {})).get(pos, NO_ITEM)
        if not _set_slot(world, des, kind, pos, a) or not _set_slot(world, src, kind, pos, b):
            return False
    save(world, src)
    save(world, des)
    return True


@rpc("hero.moveArming")
def move_arming(session: Session, src_hid: Any, des_hid: Any, pos: Any) -> bool:
    world, uid = session.world, session.uid
    assert uid is not None
    if _int_keys(own_recruited(world, uid, int(src_hid))["va_hero"]["arming"]).get(int(pos), NO_ITEM) == NO_ITEM:
        return False
    if not _move_or_rollback(session, "arming", src_hid, des_hid, [int(pos)]):
        return False
    from . import achievements

    for hid in (src_hid, des_hid):
        achievements.notify(world, uid, achievements.HERO_ITEM_COLOR, int(hid))
    return True


#: ``ElementDef::$ELEMENT_POSITIONS`` (position n takes element type n); ``SwitchDef::ELEMENT``
ELEMENT_POSITIONS = {pos: pos for pos in range(1, 9)}
SWITCH_ELEMENT = 61


@rpc("hero.addElementItem")
def add_element_item(session: Session, hid: Any, pos: Any, item_id: Any) -> dict[str, Any]:
    """Wear an element stone (``Hero::addElementItem``; the level / rebirth needs are the arms' ones)."""
    from . import item, switch

    assert session.uid is not None
    if not switch.is_open(session.world, session.uid, SWITCH_ELEMENT):
        raise RpcError("fake", "elements not unlocked")
    if not _check_type(session, item_id, item.ELEMENT, "element_type", ELEMENT_POSITIONS, pos):
        return {"add_success": False, "gid": 0}
    return _add_equip(session, "element", hid, pos, item_id)


@rpc("hero.removeElementItem")
def remove_element_item(session: Session, hid: Any, pos: Any) -> int:
    return _remove_equip(session, "element", hid, pos)


@rpc("hero.moveElementItem")
def move_element_item(session: Session, src_hid: Any, des_hid: Any, pos: Any) -> bool:
    world, uid = session.world, session.uid
    assert uid is not None
    if _int_keys(own_recruited(world, uid, int(src_hid))["va_hero"]["element"]).get(int(pos), NO_ITEM) == NO_ITEM:
        return False
    return _move_or_rollback(session, "element", src_hid, des_hid, [int(pos)])


@rpc("hero.moveJewelry")
def move_jewelry(session: Session, src_hid: Any, des_hid: Any, pos: Any) -> bool:
    world, uid = session.world, session.uid
    assert uid is not None
    if _int_keys(own_recruited(world, uid, int(src_hid))["va_hero"]["jewelry"]).get(int(pos), NO_ITEM) == NO_ITEM:
        return False
    return _move_or_rollback(session, "jewelry", src_hid, des_hid, [int(pos)])


def _move_or_rollback(session: Session, kind: str, src: Any, des: Any, positions: list[int]) -> bool:
    try:
        with session.world.database.transaction():
            if not _move(session, kind, src, des, positions):
                raise _MoveRefused
    except _MoveRefused:
        return False
    return True


class _MoveRefused(Exception):
    pass


@rpc("hero.moveAllArming")
def move_all_arming(session: Session, src_hid: Any, des_hid: Any) -> str:
    if not _move_or_rollback(session, "arming", src_hid, des_hid, list(NO_ARMING)):
        raise RpcError("fake", "cannot swap equipment")
    return "ok"


@rpc("hero.moveAllJewelry")
def move_all_jewelry(session: Session, src_hid: Any, des_hid: Any) -> str:
    if not _move_or_rollback(session, "jewelry", src_hid, des_hid, list(NO_JEWELRY)):
        raise RpcError("fake", "cannot swap jewelry")
    return "ok"


@rpc("hero.moveAllArmingAndJewelry")
def move_all_arming_and_jewelry(session: Session, src_hid: Any, des_hid: Any) -> str:
    """Swap both arms and jewelry between two heroes; nothing moves if either swap is refused."""
    try:
        with session.world.database.transaction():
            for kind, slots in (("arming", NO_ARMING), ("jewelry", NO_JEWELRY)):
                if not _move(session, kind, src_hid, des_hid, list(slots)):
                    raise _MoveRefused
    except _MoveRefused:
        return "fail"
    return "ok"


#: ``HeroConf::MAX_REBIRTH_NUM``
MAX_REBIRTH_NUM = 30


@rpc("hero.rebirth")
def rebirth(session: Session, htid: Any) -> dict[str, Any]:
    """``HeroObj::rebirth``: a recruited hero at ``HERO_REBIRTH``'s level (paying its item) starts again at level 1,
    keeping the experience of the levels past the requirement; its devil fruit slots for the new rebirth open."""
    from . import bag

    world, uid = session.world, session.uid
    assert uid is not None
    row = next((r for r in recruited(world, uid).values() if int(r["htid"]) == int(htid)), None)
    if row is None or int(row["rebirthNum"]) >= MAX_REBIRTH_NUM:
        raise RpcError("fake", f"hero {htid} cannot be reborn")
    cfg = world.table("HERO_REBIRTH")[int(row["rebirthNum"]) + 1]
    need_level, need_item = int(cfg["need_level"]), int(cfg["need_item"] or 0)
    if int(row["level"]) < need_level:
        raise RpcError("fake", "level too low to be reborn")
    the_bag = bag.Bag(world, uid)
    if need_item and not the_bag.delete_by_template(need_item, 1):
        raise RpcError("fake", "the rebirth item is missing")
    creature = world.table("CREATURES")[int(row["htid"])]
    row["rebirthNum"] = int(row["rebirthNum"]) + 1
    slots = _int_keys(row["va_hero"].get("daimonApple", {}))
    for pos, pair in creature[CREATURE_DEVIL_FRUIT_SKILL].items():
        if int(pair[0]) == row["rebirthNum"]:
            slots.setdefault(int(pos), NO_ITEM)
    row["va_hero"]["daimonApple"] = slots
    table = world.table("EXP_TBL")[int(creature[CREATURE_EXP_ID])]
    extra = sum(int(table[i]) for i in range(need_level + 1, int(row["level"]) + 1))
    row["level"] = 1
    row["upgrade_time"] = int(time.time())
    save(world, row)
    from . import user

    add_exp(world, row, extra, user.master_level(world, uid))
    from . import achievements

    achievements.notify(world, uid, achievements.HERO_REBIRTH, row["rebirthNum"])
    return {"grid": the_bag.update(), "ret": "ok"}


# -- experience --------------------------------------------------------------------------------------------------------
#: ``HeroConf::MAX_LEVEL`` (other heroes, also capped at the main character's level) and ``UserConf::MAX_LEVEL``.
HERO_MAX_LEVEL = 200
MASTER_MAX_LEVEL = 99999
CREATURE_EXP_ID = 11


def add_exp(world: World, row: dict[str, Any], num: int, master_level: int) -> bool:
    """``HeroObj::addExp`` (and ``MasterHeroObj``'s ``all_exp`` bookkeeping); saves the hero. Returns whether the
    level changed. The main character's level-up fills the blood package (``fullBloodPackage``)."""
    master = is_master_hero(int(row["htid"]))
    max_level = MASTER_MAX_LEVEL if master else min(master_level, HERO_MAX_LEVEL)
    if int(row["level"]) >= max_level:
        return False
    row["exp"] = int(row["exp"]) + num
    if master:
        row["all_exp"] = int(row["all_exp"]) + num
    table = world.table("EXP_TBL")[int(world.table("CREATURES")[int(row["htid"])][CREATURE_EXP_ID])]
    old_level = level = int(row["level"])
    while level + 1 in table and int(table[level + 1]) <= row["exp"]:
        row["exp"] -= int(table[level + 1])
        level += 1
        row["upgrade_time"] = int(time.time())
        if level >= max_level:
            break
    row["level"] = level
    if level != old_level:
        if level >= max_level:
            if master:
                row["all_exp"] -= row["exp"]
            row["exp"] = 0
        row["curHp"] = max_hp(world, row)
    save(world, row)
    from . import achievements

    if master and level != old_level:
        from . import practice, sci_tech, talks, user

        user.full_blood_package(world, int(row["uid"]))  # MasterHeroObj::levelChange
        talks.open_window(world, int(row["uid"]), level)
        sci_tech.open_new(world, int(row["uid"]), level)
        practice.on_master_level(world, int(row["uid"]), level)
        achievements.notify(world, int(row["uid"]), achievements.LEVEL, level)
    if level != old_level:
        from . import task

        # HeroObj::addExp: TaskNotify::heroUpgrade, and userLevelChange for the main character
        task.notify_hero_upgrade(world, int(row["uid"]))
        if master:
            task.notify_level_change(world, int(row["uid"]))
        achievements.notify(world, int(row["uid"]), achievements.HEROS_LEVEL, level)
        achievements.notify(world, int(row["uid"]), achievements.HERO_LEVEL, int(row["htid"]), level)
    return level != old_level


def set_to_max_hp(world: World, row: dict[str, Any], use_medical_room: bool = False) -> bool:
    """``OtherHeroObj::setToMaxHp``: refill the hero from the blood package; saves the hero. Returns False when the
    package ran short (the hero gets what was left). After a fight (``use_medical_room``) the ship's medical room
    lowers the cost by ``MEDICAL_ROOM.after_battle_hp_percent`` per mille per level."""
    from . import sailboat, user

    max_hp_ = max_hp(world, row)
    diff = max_hp_ - int(row.get("curHp") or 0)
    full = True
    if diff > 0:
        uid = int(row["uid"])
        need: float = diff
        if use_medical_room:
            level = sailboat.cabin_level(world, uid, sailboat.MEDICAL_ROOM)
            need = diff * (1 - int(world.table("MEDICAL_ROOM")["after_battle_hp_percent"]) * level / 1000)
        if int(user.get_fields(world, uid, ["blood_package"])["blood_package"]) < need:
            row["curHp"] = int(row.get("curHp") or 0) + user.sub_fit_blood_package(world, uid, int(need))
            full = False
        else:
            user.sub_fit_blood_package(world, uid, int(need))
            row["curHp"] = int(row.get("curHp") or 0) + diff
    elif diff < 0:
        row["curHp"] = max_hp_
    save(world, row)
    return full


@rpc("hero.getConvertHeroes")
def get_convert_heroes(session: Session) -> list[Any]:
    """``va_user.convert_heroes``: the heroes converted so far (``hero_convert``)."""
    from . import user

    assert session.uid is not None
    va = user.get_fields(session.world, session.uid, ["va_user"])["va_user"]
    return list((va if isinstance(va, dict) else {}).get("convert_heroes") or [])


# -- Prestige recruits and the captain's skills ---------------------------------------------------------------------
#: ``SwitchDef::TRANSFER``; ``TaskOperateType::LEARN_SKILL`` / ``ADD_PRESTIGE_HERO``
SWITCH_TRANSFER = 17
OPERATE_TRANSFER, OPERATE_LEARN_SKILL, OPERATE_ADD_PRESTIGE_HERO = 11, 12, 27
#: ``HeroConf::MAX_TRANSFER_NUM``
MAX_TRANSFER_NUM = 7


@rpc("hero.addPrestigeHero")
def add_prestige_hero(session: Session, htid: Any) -> str:
    """``UserObj::addPrestigeHero``: a hero joins the tavern once the character has enough prestige
    (``PRESTIGE_HERO``). rpcfw's camp check read ``arrPtgHero['htid']`` (a typo for ``[$htid]``), which is unset,
    so a camp-bound hero went only to characters without a camp; that behaviour is kept."""
    from . import task, user

    world, uid, htid = session.world, session.uid, int(htid)
    assert uid is not None
    config = world.table("PRESTIGE_HERO").get(htid)
    if config is None:
        raise RpcError("fake", f"{htid} is not a prestige hero")
    fields = user.get_fields(world, uid, ["prestige_num", "group_id"])
    if int(fields["prestige_num"]) < int(config["prestige_num"]):
        raise RpcError("fake", "not enough prestige")
    if int(config["group_id"]) != 0 and int(fields["group_id"] or 0) != 0:
        raise RpcError("fake", "another camp's hero")
    if not add_new_hero_to_pub(world, uid, htid):
        raise RpcError("fake", f"hero {htid} already owned")
    task.notify_operate(world, uid, OPERATE_ADD_PRESTIGE_HERO)
    return "ok"


def _master(session: Session) -> dict[str, Any]:
    assert session.uid is not None
    row = master_row(session.world, session.uid)
    row["va_hero"].setdefault("master", {})
    return row


@rpc("hero.masterTransfer")
def master_transfer(session: Session) -> dict[str, Any]:
    """``MasterHeroObj::transfer``: the captain's next job, for level, prestige, belly and experience
    (``MASTER_HEROES_TRANSFER``); each job teaches more skills."""
    from . import bag, switch, task, user

    world, uid = session.world, session.uid
    assert uid is not None
    if not switch.is_open(world, uid, SWITCH_TRANSFER):
        raise RpcError("fake", "job change is not open")
    row = _master(session)
    master = row["va_hero"]["master"]
    done = int(master.get("transfer_num", 0))
    if done >= MAX_TRANSFER_NUM:
        raise RpcError("fake", "no further job")
    config = world.table("MASTER_HEROES_TRANSFER")[int(row["htid"])][done + 1]
    fields = user.get_fields(world, uid, ["prestige_num", "belly_num", "experience_num"])
    if int(config["need_lv"]) > user.master_level(world, uid) or int(config["need_prestige"]) > int(
            fields["prestige_num"]):
        raise RpcError("fake", "level or prestige too low")
    belly, experience = int(config["cost_belly"]), int(config["cost_experience"])
    if int(fields["belly_num"]) < belly or int(fields["experience_num"]) < experience:
        raise RpcError("fake", "not enough belly or experience")
    # No job costs items (``cost_item`` is empty everywhere); rpcfw's item check was inverted and refused any.
    if config.get("cost_item"):
        raise RpcError("fake", "job changes costing items are not supported")
    user.add_resource(world, uid, "belly_num", -belly)
    user.add_resource(world, uid, "experience_num", -experience)
    master["transfer_num"] = done + 1
    save(world, row)
    task.notify_operate(world, uid, OPERATE_TRANSFER)
    return {"ret": "ok", "grid": bag.Bag(world, uid).update()}


@rpc("hero.masterLearnSkill")
def master_learn_skill(session: Session, skill_id: Any) -> str:
    """``MasterHeroObj::learnSkill``: buy a skill the captain's current job offers (``MASTER_HEROES_TRANSFER``)."""
    from . import switch, task, user

    world, uid, skill = session.world, session.uid, int(skill_id)
    assert uid is not None
    if not switch.is_open(world, uid, SWITCH_TRANSFER):
        raise RpcError("fake", "job change is not open")
    row = _master(session)
    master = row["va_hero"]["master"]
    config = world.table("MASTER_HEROES_TRANSFER")[int(row["htid"])][int(master.get("transfer_num", 0))]
    normal = {int(k): int(v) for k, v in (config.get("transfer_normalSkills") or {}).items()}
    rage = {int(k): int(v) for k, v in (config.get("transfer_rageSkills") or {}).items()}
    if skill in normal:
        key, belly = "learned_normal_skills", normal[skill]
    elif skill in rage:
        key, belly = "learned_rage_skills", rage[skill]
    else:
        raise RpcError("fake", f"skill {skill} is not taught")
    learned = [int(s) for s in master.get(key, [])]
    if skill in learned:
        raise RpcError("fake", f"skill {skill} already learned")
    # rpcfw ignored subBelly's result here; a character short of belly is refused instead of going negative.
    if not user.add_resource(world, uid, "belly_num", -belly):
        raise RpcError("fake", "not enough belly")
    master[key] = [*learned, skill]
    save(world, row)
    task.notify_operate(world, uid, OPERATE_LEARN_SKILL)
    return "ok"


#: ``CreatureInfoKey::good_will_skill``: goodwill level -> {main character htid: skill}
CREATURE_GOOD_WILL_SKILL = 127


def goodwill_skills(world: World, row: dict[str, Any], master_htid: int) -> list[int]:
    """``OtherHeroObj::canLearnedGoodwillSkill``: the rage skills the main character may learn from this hero at its
    goodwill level."""
    level = int((row["va_hero"].get("goodwill") or {}).get("level") or 0)
    result = []
    table = world.table("CREATURES")[int(row["htid"])].get(CREATURE_GOOD_WILL_SKILL) or {}
    for need, skills in sorted(table.items()):
        if level < int(need):
            break
        skill = (skills or {}).get(master_htid)
        if skill:
            result.append(int(skill))
    return result


@rpc("hero.masterLearnSkillFromOther")
def master_learn_skill_from_other(session: Session, hid: Any, skill_id: Any) -> dict[str, str]:
    """``MasterHeroObj::learnSkillFromOther``: learn a crewmate's goodwill skill, free."""
    from . import achievements, switch

    world, uid, skill = session.world, session.uid, int(skill_id)
    assert uid is not None
    if not switch.is_open(world, uid, SWITCH_TRANSFER):
        raise RpcError("fake", "job change is not open")
    row = _master(session)
    if int(hid) == int(row["hid"]):
        raise RpcError("fake", "the main character cannot teach itself")
    teacher = own_recruited(world, uid, int(hid))
    if skill not in goodwill_skills(world, teacher, int(row["htid"])):
        raise RpcError("fake", f"hero {hid} cannot teach skill {skill}")
    master = row["va_hero"]["master"]
    learned = [int(s) for s in master.get("learned_rage_skills", [])]
    if skill in learned:
        raise RpcError("fake", f"skill {skill} already learned")
    master["learned_rage_skills"] = [*learned, skill]
    save(world, row)
    achievements.notify(world, uid, achievements.LEARN_GOOD_WILL_SKILL_NUM, 1)
    return {"ret": "ok"}


@rpc("hero.masterUsingSkill")
def master_using_skill(session: Session, skill_id: Any, kind: Any) -> str:
    """``MasterHeroObj::usingSkill``: pick the rage (0) or normal (1) skill the captain fights with."""
    from ..util import is_same_day

    world, skill, kind = session.world, int(skill_id), int(kind)
    row = _master(session)
    master = row["va_hero"]["master"]
    if skill in (int(master.get("using_skill", 0)), int(master.get("using_normal_skill", 0) or 0)):
        return "ok"
    if not is_same_day(int(master.get("using_skill_time", 0))):
        master["using_skill_time"] = master["using_skill_num"] = 0
    master["using_skill_num"] = int(master.get("using_skill_num", 0)) + 1
    master["using_skill_time"] = int(time.time())
    if kind == 0:
        if skill not in [int(s) for s in master.get("learned_rage_skills", [])]:
            raise RpcError("fake", f"rage skill {skill} not learned")
        master["using_skill"] = skill
    elif kind == 1:
        if skill not in [int(s) for s in master.get("learned_normal_skills", [])]:
            raise RpcError("fake", f"normal skill {skill} not learned")
        master["using_normal_skill"] = skill
    save(world, row)
    return "ok"


@rpc("hero.getMasterHeroProperty")
def get_master_hero_property(session: Session, uid: Any = 0) -> dict[str, Any]:
    owner = int(uid or 0) or session.uid
    assert owner is not None
    row = master_row(session.world, owner)
    result = {k: v for k, v in row["va_hero"].get("master", {}).items()
              if k not in ("using_skill_time", "using_skill_num")}
    result.update(htid=row["htid"], hid=row["hid"])
    return result


@rpc("hero.getMaxHp")
def get_max_hp(session: Session, hid: Any) -> int:
    assert session.uid is not None
    return max_hp(session.world, own_recruited(session.world, session.uid, int(hid)))
