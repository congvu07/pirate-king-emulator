"""The Lua the buffer table uses, evaluated without a Lua runtime.

``execLuaString`` (battle server) sets the global ``data`` to 0, exposes ``attacker``, ``defender``,
``curAttacker`` (the defender's current attacker, when there is one) and ``skill``, runs the buffer's script and
returns ``data`` truncated to an int. The scripts in ``buffer.csv`` only use assignments, ``if/elseif/else/end``,
arithmetic, comparisons, ``and``/``or``/``not`` and field reads, so that is what this module implements, with Lua 5.1
semantics (numbers are doubles; ``and``/``or`` return an operand; only ``nil`` and ``false`` are false).
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from functools import lru_cache
from typing import Any, Protocol


class LuaError(ValueError):
    pass


class Fields(Protocol):
    """An object a script can read fields of (a fighter or a skill)."""

    def lua_field(self, key: str) -> float: ...


Env = dict[str, Any]
Expr = Callable[[Env], Any]
Stmt = Callable[[Env], None]

_TOKEN = re.compile(
    r"\s*(?:(?P<num>\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)|(?P<name>[A-Za-z_]\w*)"
    r"|(?P<op>==|~=|<=|>=|[-+*/%^<>=().])|(?P<comment>--[^\n]*))"
)
_KEYWORDS = {"if", "then", "elseif", "else", "end", "and", "or", "not", "nil", "true", "false"}


def _tokenize(source: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    pos = 0
    while pos < len(source):
        m = _TOKEN.match(source, pos)
        if m is None or m.end() == pos:
            if source[pos:].strip() == "":
                break
            raise LuaError(f"unexpected {source[pos:pos + 10]!r}")
        pos = m.end()
        if m.group("num") is not None:
            tokens.append(("num", m.group("num")))
        elif m.group("name") is not None:
            word = m.group("name")
            tokens.append(("kw" if word in _KEYWORDS else "name", word))
        elif m.group("op") is not None:
            tokens.append(("op", m.group("op")))
    tokens.append(("eof", ""))
    return tokens


def _truthy(value: Any) -> bool:
    return value is not None and value is not False


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LuaError(f"attempt to perform arithmetic on a {type(value).__name__} value")
    return float(value)


def _div(a: float, b: float) -> float:
    if b == 0:
        return math.nan if a == 0 or math.isnan(a) else math.copysign(math.inf, a) * math.copysign(1, b)
    return a / b


def _mod(a: float, b: float) -> float:
    return math.nan if b == 0 else a - math.floor(a / b) * b


_ARITH: dict[str, Callable[[float, float], float]] = {
    "+": lambda a, b: a + b, "-": lambda a, b: a - b, "*": lambda a, b: a * b, "/": _div, "%": _mod,
    "^": lambda a, b: math.pow(a, b),
}


def _equal(a: Any, b: Any) -> bool:
    """Lua ``==``: values of different types are never equal."""
    if isinstance(a, (int, float)) and not isinstance(a, bool) and isinstance(b, (int, float)) \
            and not isinstance(b, bool):
        return a == b
    return a is b


def _compare(op: str, a: Any, b: Any) -> bool:
    if op == "==":
        return _equal(a, b)
    if op == "~=":
        return not _equal(a, b)
    x, y = _number(a), _number(b)
    return {"<": x < y, ">": x > y, "<=": x <= y, ">=": x >= y}[op]


def _or_expr(a: Expr, b: Expr) -> Expr:
    def run(env: Env) -> Any:
        v = a(env)
        return v if _truthy(v) else b(env)

    return run


def _and_expr(a: Expr, b: Expr) -> Expr:
    def run(env: Env) -> Any:
        v = a(env)
        return b(env) if _truthy(v) else v

    return run


def _compare_expr(op: str, a: Expr, b: Expr) -> Expr:
    return lambda env: _compare(op, a(env), b(env))


def _arith_expr(fn: Callable[[float, float], float], a: Expr, b: Expr) -> Expr:
    return lambda env: fn(_number(a(env)), _number(b(env)))


def _global_expr(name: str) -> Expr:
    return lambda env: env.get(name)


def _field_expr(obj: Expr, key: str) -> Expr:
    return lambda env: _index(obj(env), key)


class _Parser:
    def __init__(self, source: str) -> None:
        self.tokens = _tokenize(source)
        self.pos = 0

    def peek(self) -> tuple[str, str]:
        return self.tokens[self.pos]

    def take(self) -> tuple[str, str]:
        token = self.tokens[self.pos]
        self.pos += 1
        return token

    def expect(self, text: str) -> None:
        kind, value = self.take()
        if value != text or kind not in ("kw", "op"):
            raise LuaError(f"expected {text!r}, found {value!r}")

    def accept(self, text: str) -> bool:
        kind, value = self.peek()
        if value == text and kind in ("kw", "op"):
            self.pos += 1
            return True
        return False

    # chunk / blocks
    def chunk(self) -> Stmt:
        body = self.block()
        if self.peek()[0] != "eof":
            raise LuaError(f"unexpected {self.peek()[1]!r}")
        return body

    def block(self) -> Stmt:
        statements: list[Stmt] = []
        while self.peek()[1] not in ("end", "else", "elseif") or self.peek()[0] != "kw":
            if self.peek()[0] == "eof":
                break
            statements.append(self.statement())

        def run(env: Env) -> None:
            for statement in statements:
                statement(env)

        return run

    def statement(self) -> Stmt:
        if self.accept("if"):
            branches = [(self.expression(), self._then_block())]
            otherwise: Stmt | None = None
            while True:
                if self.accept("elseif"):
                    branches.append((self.expression(), self._then_block()))
                elif self.accept("else"):
                    otherwise = self.block()
                    self.expect("end")
                    break
                else:
                    self.expect("end")
                    break

            def run_if(env: Env) -> None:
                for condition, body in branches:
                    if _truthy(condition(env)):
                        body(env)
                        return
                if otherwise is not None:
                    otherwise(env)

            return run_if
        kind, name = self.take()
        if kind != "name":
            raise LuaError(f"unexpected {name!r}")
        self.expect("=")
        value = self.expression()

        def assign(env: Env) -> None:
            env[name] = value(env)

        return assign

    def _then_block(self) -> Stmt:
        self.expect("then")
        return self.block()

    # expressions, lowest precedence first
    def expression(self) -> Expr:
        return self._or()

    def _or(self) -> Expr:
        left = self._and()
        while self.accept("or"):
            left = _or_expr(left, self._and())
        return left

    def _and(self) -> Expr:
        left = self._comparison()
        while self.accept("and"):
            left = _and_expr(left, self._comparison())
        return left

    def _comparison(self) -> Expr:
        left = self._additive()
        while self.peek()[1] in ("<", ">", "<=", ">=", "==", "~=") and self.peek()[0] == "op":
            op = self.take()[1]
            left = _compare_expr(op, left, self._additive())
        return left

    def _binary(self, ops: tuple[str, ...], operand: Callable[[], Expr]) -> Expr:
        left = operand()
        while self.peek()[1] in ops and self.peek()[0] == "op":
            fn = _ARITH[self.take()[1]]
            left = _arith_expr(fn, left, operand())
        return left

    def _additive(self) -> Expr:
        return self._binary(("+", "-"), self._multiplicative)

    def _multiplicative(self) -> Expr:
        return self._binary(("*", "/", "%"), self._unary)

    def _unary(self) -> Expr:
        if self.accept("-"):
            operand = self._unary()
            return lambda env: -_number(operand(env))
        if self.accept("not"):
            operand = self._unary()
            return lambda env: not _truthy(operand(env))
        return self._power()

    def _power(self) -> Expr:
        base = self._primary()
        if self.accept("^"):
            exponent = self._unary()
            return lambda env: math.pow(_number(base(env)), _number(exponent(env)))
        return base

    def _primary(self) -> Expr:
        kind, value = self.take()
        if kind == "num":
            number = float(value)
            return lambda env: number
        if kind == "kw" and value in ("nil", "true", "false"):
            constant = {"nil": None, "true": True, "false": False}[value]
            return lambda env: constant
        if kind == "op" and value == "(":
            inner = self.expression()
            self.expect(")")
            return inner
        if kind == "name":
            expr = _global_expr(value)
            while self.accept("."):
                field_kind, key = self.take()
                if field_kind not in ("name", "kw"):
                    raise LuaError(f"bad field name {key!r}")
                expr = _field_expr(expr, key)
            return expr
        raise LuaError(f"unexpected {value!r}")


def _index(obj: Any, key: str) -> Any:
    if obj is None:
        raise LuaError(f"attempt to index a nil value (field {key!r})")
    return obj.lua_field(key)


@lru_cache(maxsize=4096)
def compile_script(source: str) -> Stmt:
    return _Parser(source).chunk()


class _Nobody:
    """``target`` when the receiver strikes no one: every field reads 0."""

    def lua_field(self, key: str) -> float:
        return 0.0


def run(source: str, attacker: Fields, defender: Fields, cur_attacker: Fields | None, skill: Fields | None,
        target: Fields | None = None) -> int:
    """``execLuaString``: the script's ``data`` as an int (C's truncating cast). ``target`` (who the receiver is
    striking) is not in the original; only the rebuilt fruit buffers read it."""
    env: Env = {"data": 0.0, "attacker": attacker, "defender": defender, "target": target or _Nobody()}
    if cur_attacker is not None:
        env["curAttacker"] = cur_attacker
    if skill is not None:
        env["skill"] = skill
    compile_script(source)(env)
    data = env.get("data")
    if isinstance(data, bool) or not isinstance(data, (int, float)):
        raise LuaError("data is not a number")
    if not math.isfinite(data) or not -(2**31) <= data < 2**31:
        return -(2**31)  # what x86's cvttsd2si gives for an out-of-range double
    return int(data)
