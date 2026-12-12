"""Stack depth check for one-method P-code patches (``client_patches/**/*.pcode``).

Flash Player verifies a method's bytecode when it loads it: an operand stack deeper than the method's declared
``maxstack`` fails verification, and the player dropped the game right after login (2026-12-09: a patch that built a
19-element array in a method declaring ``maxstack 6``). Ruffle does not check, so the fault only shows in Flash
Player. ``max_depth`` walks the code once, taking each branch target's depth from its first jump; good enough for
the straight-line code patches add.
"""

from __future__ import annotations

import re
from pathlib import Path

#: opcode -> stack change (calls, arrays and objects are counted from their argument count).
FIX: dict[str, int] = {
    "getlocal0": 1, "getlocal1": 1, "getlocal2": 1, "getlocal3": 1, "getlocal": 1, "pushbyte": 1, "pushshort":
    1, "pushstring": 1, "pushdouble": 1, "pushint": 1, "pushtrue": 1, "pushfalse": 1, "pushnull": 1, "pushnan":
    1, "pushundefined": 1, "getlex": 1, "dup": 1, "findpropstrict": 1, "findproperty": 1, "newfunction": 1,
    "getglobalscope": 1, "getscopeobject": 1, "setlocal0": -1, "setlocal1": -1, "setlocal2": -1, "setlocal3":
    -1, "setlocal": -1, "pop": -1, "pushscope": -1, "popscope": 0, "add": -1, "subtract": -1, "multiply": -1,
    "divide": -1, "modulo": -1, "equals": -1, "strictequals": -1, "lessthan": -1, "greaterthan": -1,
    "lessequals": -1, "greaterequals": -1, "istypelate": -1, "astypelate": -1, "in": -1, "instanceof": -1,
    "iftrue": -1, "iffalse": -1, "ifeq": -2, "ifne": -2, "iflt": -2, "ifle": -2, "ifgt": -2, "ifge": -2,
    "ifnlt": -2, "ifnle": -2, "ifngt": -2, "ifnge": -2, "ifstricteq": -2, "ifstrictne": -2, "jump": 0, "label":
    0, "returnvoid": 0, "returnvalue": -1, "throw": -1, "setproperty": -2, "initproperty": -2, "getproperty": 0,
    "not": 0, "negate": 0, "convert_i": 0, "convert_d": 0, "convert_u": 0, "convert_s": 0, "convert_b": 0,
    "coerce": 0, "coerce_a": 0, "coerce_s": 0, "increment": 0, "decrement": 0, "increment_i": 0, "inclocal_i":
    0, "declocal_i": 0, "inclocal": 0, "kill": 0, "nop": 0, "typeof": 0, "swap": 0, "setslot": -2, "getslot": 0,
    "deleteproperty": 0, "newactivation": 1, "astype": 0, "istype": 0, "debugline": 0, "debugfile": 0, "rshift":
    -1, "lshift": -1, "urshift": -1, "bitand": -1, "bitor": -1, "bitxor": -1, "hasnext2": 1, "nextname": -1,
    "nextvalue": -1, "lookupswitch": -1, "newcatch": 1, "checkfilter": 0, "esc_xattr": 0, "esc_xelem": 0,
    "dxns": 0, "pushwith": -1, "hasnext": -1,
}
_LATE = re.compile(r"Multiname(L|LA)\(")
_CALLS = ("callproperty", "callpropvoid", "constructprop", "callsuper", "callsupervoid", "callproplex")


def check(path: Path) -> tuple[int, int]:
    """(declared maxstack, computed maximum depth) of the method in ``path``."""
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
    declared = next(int(line.split()[1]) for line in lines if line.startswith("maxstack"))
    code = lines[lines.index("code") + 1:lines.index("end ; code")]
    depth = deepest = 0
    labels: dict[str, int] = {}
    for line in code:
        if not line or line.startswith(";"):
            continue
        if line.endswith(":"):
            depth = labels.get(line[:-1], depth)
            continue
        op = line.split()[0]
        arg = line[len(op):].strip()
        late = 1 if _LATE.search(arg) else 0
        if op in _CALLS:
            depth -= int(arg.rsplit(",", 1)[1]) + late + (1 if op.endswith("void") else 0)
        elif op == "newarray":
            depth += 1 - int(arg)
        elif op == "newobject":
            depth += 1 - 2 * int(arg)
        elif op == "call":
            depth -= int(arg) + 1
        elif op in ("applytype", "construct"):
            depth -= int(arg)
        elif op == "constructsuper":
            depth -= int(arg) + 1
        elif op in FIX:
            depth += FIX[op] - (late if op in ("getproperty", "setproperty", "initproperty") else 0)
        else:
            raise ValueError(f"{path}: unknown opcode {op!r} for the stack check")
        deepest = max(deepest, depth)
        if op.startswith("if") or op == "jump":
            labels.setdefault(arg, depth)
    return declared, deepest
