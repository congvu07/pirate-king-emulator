"""Battles (``rpcfw/module/battle``): run a fight on the battle engine and keep its record for the client's replay.

``do_hero`` is ``BattleLogic::doHero``: it hands both sides to the battle server (``battle.engine``, the port of the
C++ ``bin/battle``), stores the client's record in ``t_battle_record`` and returns ``{"server": ..., "client": ...}``
with the record as base64, as the callers (campaign, arena...) expect.
"""

from __future__ import annotations

import base64
import time
import zlib
from collections.abc import Callable, Mapping
from typing import Any

from ..battle import engine
from ..content.babelcrypt import encrypt_number
from ..protocol import amf3
from ..rpc import RpcError, Session, rpc
from ..world import World

TABLE = "t_battle_record"
#: ``RecordType``
RECORD_TEMP, RECORD_PERM = 1, 2
#: ``BattleDef::$APPRAISAL``
APPRAISAL = {"SSS": 1, "SS": 2, "S": 3, "A": 4, "B": 5, "C": 6, "D": 7, "E": 8, "F": 9}
#: ``EBattleType`` (``doHero``'s ``$type``): normal rounds, or "force" rounds (team 1 keeps the initiative).
ROUND_NORMAL, ROUND_FORCE = engine.ROUND_NORMAL, engine.ROUND_FORCE

#: ``BattleDef::$ARR_BATTLE_KEY``: what the battle server gets, and how each value is checked.
BATTLE_KEYS: dict[str, str] = {
    "chaosSkill": "int_empty", "charmSkill": "int_empty", "attackSkill": "int", "parrySkill": "int_empty",
    "rageSkill": "int_empty", "physicalAttackBase": "int", "physicalAttackAddition": "int",
    "physicalAttackRatio": "int", "physicalDefendBase": "int", "physicalDefendAddition": "int",
    "magicAttackBase": "int", "magicAttackAddition": "int", "magicAttackRatio": "int",
    "magicDefendAddition": "int", "magicDefendBase": "int", "killAttackBase": "int", "killAttackAddition": "int",
    "killAttackRatio": "int", "killDefendAddition": "int", "killDefendBase": "int", "fireAttackBase": "int",
    "fireAttackAddition": "int", "fireDefendBase": "int", "windAttackBase": "int", "windAttackAddition": "int",
    "windDefendBase": "int", "waterAttackBase": "int", "waterAttackAddition": "int", "waterDefendBase": "int",
    "thunderAttackBase": "int", "thunderAttackAddition": "int", "thunderDefendBase": "int", "maxHp": "int",
    "hit": "int", "dodge": "int", "fatal": "int", "intelligence": "int", "strength": "int", "hid": "int",
    "position": "int", "parry": "int", "agile": "int", "currRage": "int_empty", "physicalDamageIgnoreRatio": "int",
    "killDamageIgnoreRatio": "int", "magicDamageIgnoreRatio": "int", "rageBase": "int", "rageRatio": "int",
    "rageAmend": "int", "currHp": "int_empty", "arrImmunedEffect": "array_int_empty",
    "arrSkill": "array_int_empty", "level": "int", "absoluteAttack": "int", "absoluteDefend": "int",
    "absoluteKillAttack": "int", "absoluteKillDefend": "int", "absoluteMagicAttack": "int",
    "absoluteMagicDefend": "int", "absolutePhysicalAttack": "int", "absolutePhysicalDefend": "int",
    "modifyPhysicalAttack": "int", "modifyPhysicalDefend": "int", "modifyRageAttack": "int",
    "modifyRageDefend": "int", "modifyCureRatio": "int", "modifyBeCuredRatio": "int",
    "absoluteAttackRatio": "int", "absoluteDefendRatio": "int", "baseHtid": "int",
}
#: ``BattleDef::$ARR_CLIENT_KEY``: what the client's record shows of each fighter.
CLIENT_KEYS: dict[str, str] = {
    "hid": "int", "htid": "raw", "maxHp": "int", "currHp": "int_empty", "currRage": "int_empty",
    "equipInfo": "raw", "daimonApple": "raw", "position": "int", "arrSkill": "array_int_empty",
    "rageSkill": "int_empty", "attackSkill": "int", "level": "int", "show_dress": "raw", "dress": "raw",
    "imageDress": "raw",
}


class BattleConfigError(ValueError):
    """``prepareFormation``'s ``inter``: a fighter lacks a required value."""


def intval(value: Any) -> int:
    """PHP's ``intval``: truncation for floats, the leading number of a string, 0 otherwise."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value == value and abs(value) < 2**63 else 0
    if isinstance(value, str):
        text = value.strip()
        end = 0
        while end < len(text) and (text[end].isdigit() or (end == 0 and text[end] in "+-")):
            end += 1
        try:
            return int(text[:end])
        except ValueError:
            return 0
    if isinstance(value, (Mapping, list)):
        return 1 if value else 0
    return 0


def _values(value: Any) -> list[Any]:
    if isinstance(value, Mapping):
        return list(value.values())
    return list(value)


def prepare_formation(heroes: list[Mapping[str, Any]], keys: Mapping[str, str]) -> list[dict[str, Any]]:
    """``BattleUtil::prepareFormation``: keep ``keys`` of each fighter, converted as their type says."""
    result = []
    for hero in heroes:
        out: dict[str, Any] = {}
        for key, kind in keys.items():
            value = hero.get(key)
            if kind == "int":
                if value is None:
                    raise BattleConfigError(f"argument {key} can't be empty")
                value = intval(value)
            elif kind == "int_empty":
                if value is None:
                    continue
                value = intval(value)
            elif kind == "array_int_empty":
                if value is None:
                    continue
                if not isinstance(value, (Mapping, list, tuple)):
                    raise BattleConfigError(f"invalid argument {key}, array expected")
                value = [intval(v) for v in _values(value)]
            out[key] = value
        result.append(out)
    return result


def _heroes(formation: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """``unsetEmpty`` over ``arrHero`` (a slot -> info map, or a list)."""
    heroes = formation.get("arrHero") or {}
    return [h for h in _values(heroes) if h]


def prepare_client_formation(formation: Mapping[str, Any], server_heroes: list[Mapping[str, Any]]) -> dict[str, Any]:
    """``BattleUtil::prepareClientFormation``."""
    return {
        "name": formation.get("name"), "flag": formation.get("flag"), "uid": formation.get("uid"),
        "level": formation.get("level"), "totalHpCost": sum(int(h["costHp"]) for h in server_heroes),
        "formation": formation.get("formation"), "arrHero": prepare_formation(_heroes(formation), CLIENT_KEYS),
        "isPlayer": formation.get("isPlayer"),
    }


def encode_record(client: Mapping[str, Any]) -> bytes:
    """``Util::amfEncode($arrClient, true, 0, AMF_BIG_ENDIAN | AMF_AMF3)``: AMF3, then ``gzcompress``."""
    return zlib.compress(amf3.encode(client, php=True))


def decode_record(data: bytes) -> Any:
    return amf3.decode(zlib.decompress(data))


def do_hero(world: World, formation1: Mapping[str, Any], formation2: Mapping[str, Any], round_type: int,
            callback: Callable[[dict[str, Any]], Any] | None = None, end_condition: Mapping[str, Any] | None = None,
            extra: Mapping[str, Any] | None = None, rng: engine.Rng | None = None) -> dict[str, Any]:
    """``BattleLogic::doHero``: fight, store the record, and return ``{"server": ..., "client": <base64 record>}``.

    ``formation1``/``formation2`` are ``{uid, name, flag, level, formation, isPlayer, arrHero}``; ``callback`` gets
    the server result and returns the reward shown with the record. (Cross-server battles, ``isKFZ``, are not
    supported.)"""
    extra = dict(extra or {})
    for key in ("bgid", "musicId", "type"):
        extra.setdefault(key, 0)
    heroes1, heroes2 = _heroes(formation1), _heroes(formation2)
    condition = dict(end_condition) if end_condition else {"dummy": True}
    result = engine.do_hero(world.battle, prepare_formation(heroes1, BATTLE_KEYS),
                            prepare_formation(heroes2, BATTLE_KEYS), round_type, condition, rng)
    brid = world.database.next_id("brid")
    server: dict[str, Any] = result["server"]
    server["uid1"] = formation1.get("uid")
    server["uid2"] = formation2.get("uid")
    server["brid"] = brid
    client: dict[str, Any] = dict(result["client"])
    if callback is not None:
        reward = callback(server)
        client["reward"] = reward
        server["reward"] = reward
    if "dlgId" in extra:
        client["dlgId"] = extra["dlgId"]
        client["dlgRound"] = extra["dlgRound"]
    client["bgId"] = extra["bgid"]
    client["type"] = extra["type"]
    client["musicId"] = extra["musicId"]
    client["brid"] = brid
    client["url_brid"] = encrypt_number(brid)
    client["team1"] = prepare_client_formation(formation1, server["team1"])
    client["team2"] = prepare_client_formation(formation2, server["team2"])
    data = encode_record(client)
    world.database.insert(TABLE, {"brid": brid, "record_data": data, "record_time": int(time.time()),
                                  "record_type": RECORD_TEMP})
    return {"server": server, "client": base64.b64encode(data).decode("ascii")}


def set_permanent(world: World, brid: int) -> None:
    """``BattleLogic::setPermanent``: the record is kept for good."""
    world.database.update(TABLE, {"record_type": RECORD_PERM}, [("brid", "=", brid)])


def get_record_data(world: World, brid: int) -> bytes:
    """``BattleDao::getRecord``."""
    row = world.database.select_one(TABLE, ["record_data"], [("brid", "=", intval(brid))])
    if row is None:
        raise RpcError("fake", f"battle record {brid} not found")
    return bytes(row["record_data"])


# -- RPC methods -------------------------------------------------------------------------------------------------------
@rpc("battle.getRecord")
def get_record(session: Session, brid: Any) -> str:
    """``Battle::getRecord``: a stored fight, base64, for the client to replay. (Cross-server ids are not
    supported.)"""
    return base64.b64encode(get_record_data(session.world, intval(brid))).decode("ascii")


#: ``BattleConf::MAX_ARENA_COUNT``
MAX_ARENA_COUNT = 3
_MULTI_EXTRA_KEYS = ("mainBgid", "subBgid", "mainMusicId", "subMusicId", "mainCallback", "subCallback",
                     "arrEndCondition", "mainType", "subType")
_PASSED_KEYS = ("attackLevel", "defendLevel", "flags", "singleCount")


class _Queue:
    """``BattleQueue``: one side's members (``{uid, name, level, arrHero, ...}`` each) waiting to fight."""

    def __init__(self, team: Mapping[str, Any], queue_id: int) -> None:
        self.members: list[dict[str, Any]] = [dict(m) for m in _values(team["members"])]
        self.name, self.level, self.id = team["name"], team["level"], queue_id
        self.total = len(self.members)
        self.won = False

    def info(self) -> dict[str, Any]:
        return {"memberCount": self.total, "name": self.name, "level": self.level}

    def pop(self) -> dict[str, Any] | None:
        member = self.members.pop(0) if self.members else None
        if not member:
            return None
        member["arrHero"] = {k: v for k, v in _items(member["arrHero"]) if v}  # unsetEmpty
        return member

    def push(self, member: dict[str, Any]) -> None:
        self.members.insert(0, member)

    def is_end(self) -> bool:
        return not self.members


def _items(value: Any) -> list[tuple[Any, Any]]:
    return list(value.items()) if isinstance(value, Mapping) else list(enumerate(value))


class _Manager:
    def __init__(self, world: World, brids: list[int]) -> None:
        self.world, self.brids, self.wins = world, brids, dict[Any, int]()

    def next_brid(self) -> int:
        if not self.brids:
            raise RuntimeError("inter")
        return self.brids.pop(0)

    def inc_win(self, uid: Any) -> None:
        self.wins[uid] = self.wins.get(uid, 0) + 1


def _reset_hp(heroes: Mapping[Any, Any], after: list[Mapping[str, Any]]) -> dict[Any, Any]:
    """``BattleArena::resetHp``: survivors keep their hp, the dead leave (``array_merge`` renumbers)."""
    hp = {h["hid"]: h["hp"] for h in after}
    kept = []
    for _, hero in _items(heroes):
        if hp.get(hero["hid"]):
            kept.append({**hero, "currHp": hp[hero["hid"]]})
    return dict(enumerate(kept))


class _Arena:
    """``BattleArena``: one of the parallel fight lines; the winner stays on and meets the next challenger."""

    def __init__(self, manager: _Manager, attackers: _Queue, defenders: _Queue, position: int, max_win: int,
                 extra: Mapping[str, Any], rng: engine.Rng | None) -> None:
        self.manager, self.attackers, self.defenders = manager, attackers, defenders
        self.position, self.max_win, self.rng = position, max_win, rng
        self.end_condition = dict(extra["arrEndCondition"] or {"dummy": True})
        self.defender = defenders.pop()
        self.attacker: dict[str, Any] | None = None
        self.last_round = 0
        self.records: list[dict[str, Any]] = []
        self.index: dict[Any, list[int]] = {}
        self.after: dict[Any, Any] = {}
        self.bgid, self.music, self.callback, self.type = (extra["subBgid"], extra["subMusicId"],
                                                           extra["subCallback"], extra["subType"])
        self.running = True
        self.sent = False
        self.max_wins: dict[Any, int] = {}

    def send(self) -> None:
        self.sent = False
        if not self.running:
            return
        self.attacker = self.attackers.pop()
        if self.defender is None or self.attacker is None:
            if self.defender is not None:
                self.defenders.push(self.defender)
            if self.attacker is not None:
                self.attackers.push(self.attacker)
            self.running = False
            return
        self.sent = True

    def read(self) -> None:
        if not self.sent:
            return
        attacker, defender = self.attacker, self.defender
        assert attacker is not None and defender is not None
        world = self.manager.world
        try:
            result = engine.do_hero(world.battle, prepare_formation(_heroes(attacker), BATTLE_KEYS),
                                    prepare_formation(_heroes(defender), BATTLE_KEYS), ROUND_NORMAL,
                                    self.end_condition, self.rng)
            server: dict[str, Any] = result["server"]
            client: dict[str, Any] = dict(result["client"])
            if self.callback:
                reward = self.callback(server)
                client["reward"] = server["reward"] = reward
            self.after[attacker["uid"]] = server["team1"]
            self.after[defender["uid"]] = server["team2"]
            brid = self.manager.next_brid()
            client.update({"url_brid": encrypt_number(brid), "brid": brid, "bgid": self.bgid,
                           "musicId": self.music, "type": self.type})
            client["team1"] = prepare_client_formation(attacker, server["team1"])
            attacker["last_brid"] = brid
            client["team1"].update({k: attacker[k] for k in _PASSED_KEYS if k in attacker})
            client["team2"] = prepare_client_formation(defender, server["team2"])
            last_brid = defender.get("last_brid", 0)
            defender["last_brid"] = brid
            client["team2"].update({k: defender[k] for k in _PASSED_KEYS if k in defender})
            _store(world, brid, encode_record(client))
        except Exception:  # the original drops the defender and goes on
            self.defender = self.defenders.pop()
            return
        self.records.append({"brid": brid, "attacker": self.attackers.id, "lastBrid": last_brid})
        self.index.setdefault(attacker["uid"], []).append(brid)
        self.index.setdefault(defender["uid"], []).append(brid)
        self.last_round = len(result["client"]["battle"])
        appraisal = server["appraisal"]
        lost = appraisal in ("E", "F")
        self.attackers.won, self.defenders.won = not lost, lost
        if appraisal == "E":
            self.defender = self.defenders.pop()
            return
        winner, team = (defender, "team2") if appraisal == "F" else (attacker, "team1")
        self.manager.inc_win(winner["uid"])
        max_win = int(winner.get("maxWin", self.max_win))
        self.max_wins[winner["uid"]] = max_win
        if self.manager.wins.get(winner["uid"], 0) >= max_win:
            self.defender = self.defenders.pop()
            return
        winner["arrHero"] = _reset_hp(winner["arrHero"], server[team])
        if winner is attacker:  # the winning attacker defends next
            self.defender = attacker
            self.attackers, self.defenders = self.defenders, self.attackers

    def result(self) -> dict[str, Any]:
        return {"record": self.records, "position": self.position, "index": self.index, "maxWin": self.max_wins,
                "arrAfterBattleInfo": self.after}


def _store(world: World, brid: int, data: bytes) -> None:
    world.database.insert(TABLE, {"brid": brid, "record_data": data, "record_time": int(time.time()),
                                  "record_type": RECORD_TEMP})


def do_multi_hero(world: World, arena_count: int, max_win: int, team1: Mapping[str, Any], team2: Mapping[str, Any],
                  extra: Mapping[str, Any] | None = None, rng: engine.Rng | None = None) -> dict[str, Any]:
    """``BattleLogic::doMultiHero`` (``BattleManager``): team against team on ``arena_count`` lines.

    A team is ``{name, level, members: [{uid, name, level, arrHero, maxWin?...}]}``. On each line the first members
    fight; the winner keeps its surviving heroes' hp and faces the other side's next member, until it reaches
    ``maxWin`` wins. The side with members left wins. Every fight is a record; the series is one more.

    The original sorts the lines after each step with a comparator that compares a line with itself
    (``arenaCmp``), which leaves PHP's sort order to chance; the lines keep their order here."""
    options: dict[str, Any] = {key: 0 for key in _MULTI_EXTRA_KEYS}
    options.update(extra or {})
    queue1, queue2 = _Queue(team1, 1), _Queue(team2, 2)
    count = 1 if queue1.total * queue2.total == 0 else queue1.total + queue2.total
    manager = _Manager(world, [world.database.next_id("brid") for _ in range(count)])
    arenas = [_Arena(manager, queue1, queue2, i, max_win, options, rng) for i in range(arena_count)]
    while True:
        running = False
        for arena in arenas:
            arena.send()
            running = running or arena.running
        if not running:
            break
        for arena in arenas:
            arena.read()
    if not queue1.is_end():
        won = True
    elif not queue2.is_end():
        won = False
    else:
        won = queue1.won
    records: list[Any] = []
    index: list[dict[str, Any]] = []
    after: dict[Any, Any] = {}
    max_wins: dict[Any, int] = {}
    for arena in arenas:
        for uid, value in arena.after.items():
            after.setdefault(uid, value)
    for arena in sorted(arenas, key=lambda a: a.position):
        records.append(arena.records)
        for uid, value in arena.max_wins.items():
            max_wins.setdefault(uid, value)
        index += [{"uid": uid, "records": brids} for uid, brids in arena.index.items()]
    client: dict[str, Any] = {}
    if options["mainCallback"]:
        client["reward"] = options["mainCallback"](won, after)
    brid = manager.next_brid()
    client["team1"], client["team2"] = queue1.info(), queue2.info()
    last = (queue1 if won else queue2).pop()
    if last:
        client["lastTeam"] = last
    client.update({"result": won, "arena": records, "url_brid": encrypt_number(brid), "brid": brid,
                   "bgid": options["mainBgid"], "musicId": options["mainMusicId"], "type": options["mainType"],
                   "index": index, "maxWin": max_wins})
    data = encode_record(client)
    _store(world, brid, data)
    return {"client": base64.b64encode(data).decode("ascii"),
            "server": {"result": won, "brid": brid, "record": index, "battleInfo": after}}


#: ``BattleConf::URL_PREFIX``: rpcfw's web replay page (long gone)
RECORD_URL_PREFIX = "http://www.zuiyouxi.com/game/replay?"


@rpc("battle.getRecordUrl")
def get_record_url(session: Session, brid: Any) -> str:
    """``Battle::getRecordUrl``: the link shared for a replay. rpcfw encrypted the id (``BabelCrypt``) for its web
    page, which no longer exists; the plain id is given here."""
    from urllib.parse import urlencode

    return RECORD_URL_PREFIX + urlencode({"serverid": "game", "bid": int(brid)})
