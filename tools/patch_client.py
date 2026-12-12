"""Build the patched client files: recompile the ActionScript classes in ``client_patches/`` into the client's swfs.

``client_patches/<swf path without .swf>/<package>/<Class>.as`` replaces that class in ``<swf path>.swf`` (recompiled
from source), ``<Class>.<method>.pcode`` replaces only the bytecode of that one method (AS3 P-code, everything else
stays byte for byte; safer for big classes, see docs/client.md), and ``<characterId>.png`` replaces that bitmap
(redrawn art, e.g. by ``tools/art/``). The input
is always the untouched original (``www/T9NuoYa`` of the extracted server, read only), the output goes to the
project's ``client/`` folder, so running it again gives the same result. Uses the JPEXS decompiler's command line
(``ffdec-cli``; its own ActionScript compiler), found with ``--ffdec`` or ``FFDEC``.

    uv run python tools/patch_client.py [--ffdec path/to/ffdec-cli.exe]
    uv run python tools/patch_client.py --restore     # put the original swfs back

Patches (docs/client.md):
* ``Main/util/ChineseString.as``: big numbers as ``1.5 k``, ``12.3 m``, ``2 b`` instead of the Chinese ``Vạn`` /
  ``Triệu`` units.
* ``assets/battleRecord/Battle/util/ChineseString.as``: the same in the battle replay viewer, which has its own copy.
* ``assets/modules/UserPanelModule/user/view/userInfoBox/UserInfoBox.updateExecution.pcode``: stamina
  (``cur_execution``) through the same formatter instead of the plain number.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pcode_stack import check as stack_check  # noqa: E402
from swf_abc import method_body_index  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PATCHES = ROOT / "client_patches"
ORIGINAL = ROOT / "work" / "rootfs" / "home" / "pirate" / "www" / "T9NuoYa"
CLIENT = ROOT / "client"
DEFAULT_FFDEC = Path.home() / "Old Games" / "client-mod" / "tools" / "ffdec" / "ffdec-cli.exe"


def patches_by_swf() -> dict[str, list[tuple[str, Path]]]:
    """swf path (relative, with ``.swf``) -> [(class name ``pkg.Class`` or a bitmap's character id, source file)]."""
    result: dict[str, list[tuple[str, Path]]] = {}
    for source in sorted([*PATCHES.rglob("*.as"), *PATCHES.rglob("*.pcode"), *PATCHES.rglob("*.png")]):
        rel = source.relative_to(PATCHES).parts
        # the swf path is the shortest prefix that names an original swf
        for i in range(1, len(rel)):
            swf = Path(*rel[:i]).with_suffix(".swf")
            if (ORIGINAL / swf).is_file():
                class_name = ".".join([*rel[i:-1], rel[-1].split(".")[0]])
                result.setdefault(swf.as_posix(), []).append((class_name, source))
                break
        else:
            raise SystemExit(f"{source}: no original swf for it under {ORIGINAL}")
    return result


def build(ffdec: Path, swf: str, classes: list[tuple[str, Path]]) -> None:
    source, target = ORIGINAL / swf, CLIENT / swf
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / Path(swf).name
        args = [str(ffdec), "-replace", str(source), str(out)]
        for class_name, file in classes:
            args += [class_name, str(file)]
            if file.suffix == ".pcode":  # Class.method.pcode: the method's body index
                declared, deepest = stack_check(file)
                if deepest > declared:  # Flash Player refuses it and drops the game (tools/pcode_stack.py)
                    raise SystemExit(f"{file}: the stack reaches {deepest}, maxstack is {declared}")
                args.append(str(method_body_index(source, class_name.rsplit(".", 1)[-1], file.name.split(".")[1])))
        run = subprocess.run(args, capture_output=True, text=True)
        if run.returncode != 0 or not out.is_file():
            raise SystemExit(f"ffdec failed for {swf}:\n{run.stdout}\n{run.stderr}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(out.read_bytes())
    print(f"{swf}: {', '.join(c for c, _ in classes)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ffdec", type=Path, default=Path(os.environ.get("FFDEC", DEFAULT_FFDEC)))
    parser.add_argument("--restore", action="store_true", help="copy the original swfs back into client/")
    args = parser.parse_args()
    if args.restore:
        for swf in patches_by_swf():
            (CLIENT / swf).write_bytes((ORIGINAL / swf).read_bytes())
            print(f"{swf}: original")
        return
    if not args.ffdec.is_file():
        sys.exit(f"ffdec not found at {args.ffdec} (use --ffdec or FFDEC)")
    for swf, classes in patches_by_swf().items():
        build(args.ffdec, swf, classes)


if __name__ == "__main__":
    main()
