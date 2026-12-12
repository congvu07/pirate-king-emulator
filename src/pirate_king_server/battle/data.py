"""The battle server's tables: ``battle/data/skill.csv``, ``buffer.csv`` and ``target.csv``.

Ported from the decompiled ``CCsvReader::parse`` and the ``onColumn`` methods of ``CSkillParser``,
``CBufferParser`` and ``CTargetParser``. Column numbers below are the parsers' 1-based ones; rows 1 and 2 are
headers. Every cell reaches the parser, blank ones too, so a blank cell sets a field to the converter's default.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: The files ``conf/config.xml`` names (``skill_file``, ``buffer_file``, ``target_file``).
SKILL_FILE, BUFFER_FILE, TARGET_FILE = "skill.csv", "buffer.csv", "target.csv"

_UINT = re.compile(r"[+-]?[0-9]+")
_FLOAT = re.compile(r"[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?")


class BattleDataError(ValueError):
    pass


# -- converters (``convert<T>`` is ``boost::lexical_cast`` with a default when the cast fails) ---------------------
def to_uint(text: str, default: int = 0) -> int:
    if not _UINT.fullmatch(text):
        return default
    return int(text) & 0xFFFFFFFF  # lexical_cast<unsigned> accepts "-1" and wraps it


def to_int(text: str, default: int = 0) -> int:
    if not _UINT.fullmatch(text):
        return default
    value = int(text)
    return value if -(2**31) <= value < 2**31 else default


def to_float(text: str, default: float = 0.0) -> float:
    return float(text) if _FLOAT.fullmatch(text) else default


def to_bool(text: str) -> bool:
    """``convertBool``: ``convert<unsigned>(s, 0) != 0``."""
    return to_uint(text) != 0


def to_uint_list(text: str, default: int = 0) -> list[int]:
    """``convertVector``: comma-separated, each piece trimmed; an empty cell gives an empty list."""
    pieces = text.split(",")
    if pieces[-1] == "":
        pieces.pop()  # the C++ only converts a trailing piece when it is not empty
    return [to_uint(p.strip(), default) for p in pieces]


def to_float_list(text: str, default: float = 0.0) -> list[float]:
    pieces = text.split(",")
    if pieces[-1] == "":
        pieces.pop()
    return [to_float(p.strip(), default) for p in pieces]


def _pairs(text: str) -> list[tuple[str, str]]:
    """``convertMap``'s scan: ``key|value,key|value``, trimmed; a trailing pair only when not empty."""
    result = []
    for piece in text.split(","):
        key, _, value = piece.partition("|")
        result.append((key.strip(), value.strip()))
    if result and result[-1] == ("", ""):
        result.pop()
    return result


def to_weights(text: str) -> list[tuple[int, int]]:
    """``convertWeight``: ``convertMap<unsigned, unsigned>`` turned into a list sorted by key."""
    table: dict[int, int] = {}
    for key, value in _pairs(text):
        table[to_uint(key)] = to_uint(value)
    return sorted(table.items())


def to_float_map(text: str) -> dict[int, float]:
    return {to_uint(key): to_float(value) for key, value in _pairs(text)}


def to_matrix(text: str) -> list[float] | None:
    """``convertArray<float, 25>``: up to 25 numbers, the rest 0. More than 25 is a configuration error; an empty
    cell still gives a (zero) matrix."""
    values = to_float_list(text)
    if len(values) > 25:
        raise BattleDataError(f"matrix has {len(values)} values, expected 25")
    return values + [0.0] * (25 - len(values))


def read_rows(raw: bytes) -> list[list[str]]:
    """``CCsvReader::parse``: a quote-aware state machine that ends a cell at ``,`` or ``\\n``. A last line without
    a newline is dropped, as in the original."""
    rows: list[list[str]] = []
    row: list[str] = []
    cell = bytearray()
    in_quotes = quote_end = False
    at_cell_start = True
    for byte in raw:
        c = chr(byte)
        if at_cell_start:
            at_cell_start = False
            if c == '"':
                in_quotes = True
                continue
        if in_quotes:
            if quote_end:
                if c == '"':
                    cell.append(byte)
                    quote_end = False
                    continue
                in_quotes = quote_end = False
            elif c == '"':
                quote_end = True
                continue
            else:
                cell.append(byte)
                continue
        if c in ",\n":
            row.append(cell.decode("utf-8", errors="replace"))
            cell = bytearray()
            at_cell_start = True
            if c == "\n":
                rows.append(row)
                row = []
        else:
            cell.append(byte)
    return rows


def _data_rows(path: Path) -> list[list[str]]:
    rows = read_rows(path.read_bytes())
    return rows[2:]  # rows 1 and 2 are headers


def _cell(row: list[str], column: int) -> str | None:
    """The cell of a 1-based column, or None when the row is shorter (the parser never sees it)."""
    return row[column - 1] if column <= len(row) else None


# -- skills ------------------------------------------------------------------------------------------------------------
@dataclass(slots=True)
class RawSkill:
    """``CRawSkill``, with ``CSkillParser::newSkill``'s defaults."""

    id: int = 0
    full_screen: bool = False
    show_all_effect: bool = False
    type: int = 0
    rage_cost: int = 0
    target_id: int = 0
    add_rage: bool = False
    attacker_rage_offset: int = 0
    attacker_absolute_rage: int = 0
    attacker_rage_ratio: int = 0
    defender_rage_offset: int = 0
    defender_absolute_rage: int = 0
    defender_rage_ratio: int = 0
    skip_dodge: bool = True
    skip_fatal: bool = True
    skip_parry: bool = True
    skip_damage: bool = True
    damage_type: int = 0
    element_type: list[int] = field(default_factory=list)
    physical_attack_amend: int = 0
    physical_attack_addition: int = 0
    physical_attack_ratio: int = 0
    kill_attack_amend: int = 0
    kill_attack_addition: int = 0
    kill_attack_ratio: int = 0
    magic_attack_amend: int = 0
    magic_attack_addition: int = 0
    magic_attack_ratio: int = 0
    wind_attack_amend: int = 0
    wind_attack_ratio: int = 0
    thunder_attack_amend: int = 0
    thunder_attack_ratio: int = 0
    water_attack_amend: int = 0
    water_attack_ratio: int = 0
    fire_attack_amend: int = 0
    fire_attack_ratio: int = 0
    absolute_attack: int = 0
    fatal_amend: int = 0
    hit_amend: int = 0
    execute_count: int = 0
    act_weight: int = 0
    cd_round: int = 0
    add_buffers: list[int] = field(default_factory=list)
    del_buffers: list[int] = field(default_factory=list)
    composite_ids: list[int] = field(default_factory=list)
    propability: int = 0
    use_rage_addition: bool = False
    start_round: int = 1
    active_interval: int = 1


#: ``CSkillParser::onColumn``: column -> (field, converter).
#: column -> (attribute, converter)
_Column = tuple[str, Callable[[str], Any]]
_SKILL_COLUMNS: dict[int, _Column] = {
    1: ("id", to_uint), 9: ("full_screen", to_bool), 14: ("show_all_effect", to_bool), 20: ("type", to_uint),
    22: ("rage_cost", to_uint), 23: ("target_id", to_uint), 24: ("add_rage", to_bool),
    25: ("attacker_rage_offset", to_int), 26: ("attacker_absolute_rage", to_int), 27: ("attacker_rage_ratio", to_int),
    28: ("defender_rage_offset", to_int), 29: ("defender_absolute_rage", to_int), 30: ("defender_rage_ratio", to_int),
    31: ("skip_dodge", to_bool), 32: ("skip_fatal", to_bool), 33: ("skip_parry", to_bool),
    34: ("skip_damage", to_bool), 35: ("damage_type", to_uint), 36: ("element_type", to_uint_list),
    37: ("physical_attack_amend", to_int), 38: ("physical_attack_addition", to_int),
    39: ("physical_attack_ratio", to_int), 40: ("kill_attack_amend", to_int), 41: ("kill_attack_addition", to_int),
    42: ("kill_attack_ratio", to_int), 43: ("magic_attack_amend", to_int), 44: ("magic_attack_addition", to_int),
    45: ("magic_attack_ratio", to_int), 46: ("wind_attack_amend", to_int), 47: ("wind_attack_ratio", to_int),
    48: ("thunder_attack_amend", to_int), 49: ("thunder_attack_ratio", to_int), 50: ("water_attack_amend", to_int),
    51: ("water_attack_ratio", to_int), 52: ("fire_attack_amend", to_int), 53: ("fire_attack_ratio", to_int),
    54: ("absolute_attack", to_int), 55: ("fatal_amend", to_int), 56: ("hit_amend", to_int),
    58: ("execute_count", to_uint), 59: ("act_weight", to_uint), 60: ("cd_round", to_uint),
    61: ("add_buffers", to_uint_list), 62: ("del_buffers", to_uint_list), 63: ("composite_ids", to_uint_list),
    64: ("propability", lambda s: to_uint(s, 10000)), 65: ("use_rage_addition", to_bool),
}
_ROUNDS_COLUMN = 70


def parse_skill(row: list[str]) -> RawSkill:
    skill = RawSkill()
    for column, (name, convert) in _SKILL_COLUMNS.items():
        text = _cell(row, column)
        if text is not None:
            setattr(skill, name, convert(text))
    rounds = _cell(row, _ROUNDS_COLUMN)
    if rounds is not None:
        values = to_uint_list(rounds, 1)
        if len(values) > 1:
            skill.start_round, skill.active_interval = values[0], values[1]
    return skill


# -- buffers -----------------------------------------------------------------------------------------------------------
@dataclass(slots=True)
class RawBuffer:
    """``CRawBuffer``. ``data`` and ``special_cond`` are the Lua scripts (``buffer_<id>`` and ``cond_<id>``)."""

    id: int = 0
    show_icon: bool = False
    probability: int = 0
    en_buffer_condition: int = 0
    effect_id: int = 0
    data: str = ""
    cover_type: int = 0
    de_buffer_condition: int = 0
    effect_count: int = 0
    last_weight: list[tuple[int, int]] = field(default_factory=list)
    special_cond: str = ""


_BUFFER_COLUMNS: dict[int, _Column] = {
    1: ("id", to_uint), 7: ("show_icon", to_bool), 15: ("probability", to_uint),
    16: ("en_buffer_condition", to_uint), 17: ("effect_id", to_uint), 18: ("data", str), 19: ("cover_type", to_uint),
    20: ("de_buffer_condition", to_uint), 21: ("effect_count", to_uint), 22: ("last_weight", to_weights),
    26: ("special_cond", str),
}


def parse_buffer(row: list[str]) -> RawBuffer:
    buffer = RawBuffer()
    for column, (name, convert) in _BUFFER_COLUMNS.items():
        text = _cell(row, column)
        if text is not None:
            setattr(buffer, name, convert(text))
    return buffer


# -- targets -----------------------------------------------------------------------------------------------------------
@dataclass(slots=True)
class RawTarget:
    id: int = 0
    type: int = 0
    ally_type: int = 0
    attack_sequence: int = 0
    enemy_type: int = 0
    enemy_matrix: list[float] | None = None
    rage_coef_matrix: list[float] | None = None
    random_type: int = 0
    random_include_self: bool = False
    random_num: int = 0
    damage_coef_map: dict[int, float] = field(default_factory=dict)


_TARGET_COLUMNS: dict[int, _Column] = {
    1: ("id", to_uint), 3: ("type", to_uint), 4: ("ally_type", to_uint), 5: ("attack_sequence", to_uint),
    6: ("enemy_type", to_uint), 7: ("enemy_matrix", to_matrix), 8: ("rage_coef_matrix", to_matrix),
    9: ("random_type", to_uint), 10: ("random_include_self", to_bool), 11: ("random_num", to_uint),
    12: ("damage_coef_map", to_float_map),
}


def parse_target(row: list[str]) -> RawTarget:
    target = RawTarget()
    for column, (name, convert) in _TARGET_COLUMNS.items():
        text = _cell(row, column)
        if text is not None:
            setattr(target, name, convert(text))
    return target


@dataclass(slots=True)
class BattleData:
    skills: dict[int, RawSkill]
    buffers: dict[int, RawBuffer]
    targets: dict[int, RawTarget]
    #: Buffer id -> status kind, for the rebuilt fruits' immunities (``rebuilt.STUN`` ...); empty without them.
    status_kinds: dict[int, int] = field(default_factory=dict)

    @classmethod
    def load(cls, data_dir: Path) -> BattleData:
        skills = _index(parse_skill(r) for r in _data_rows(data_dir / SKILL_FILE))
        buffers = _index(parse_buffer(r) for r in _data_rows(data_dir / BUFFER_FILE))
        targets = _index(parse_target(r) for r in _data_rows(data_dir / TARGET_FILE))
        for target in targets.values():  # CTargetParser::onValidate
            if target.enemy_matrix is None or target.rage_coef_matrix is None:
                raise BattleDataError(f"invalid target {target.id}")
        return cls(skills, buffers, targets)

    def skill(self, skill_id: int) -> RawSkill:
        try:
            return self.skills[skill_id]
        except KeyError:
            raise BattleDataError(f"skill {skill_id} not found") from None

    def buffer(self, buffer_id: int) -> RawBuffer:
        try:
            return self.buffers[buffer_id]
        except KeyError:
            raise BattleDataError(f"buffer {buffer_id} not found") from None

    def target(self, target_id: int) -> RawTarget:
        try:
            return self.targets[target_id]
        except KeyError:
            raise BattleDataError(f"target {target_id} not found") from None


def _index[T: (RawSkill, RawBuffer, RawTarget)](items: Iterable[T]) -> dict[int, T]:
    table: dict[int, T] = {}
    for item in items:
        if item.id in table:
            raise BattleDataError(f"duplicate id {item.id}")
        table[item.id] = item
    return table
