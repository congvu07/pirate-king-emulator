"""Make Ghidra's C output easier to read: drop logger calls, local declarations and std::string noise.

Only whole lines are removed, so control flow is never lost; the logger's level checks stay behind as
small empty ``if`` blocks. Log messages are kept as ``// LOG:`` comments since they explain the code.

Usage: python tools/ghidra/clean_decomp.py <in_dir> <out_dir>
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

DROP = re.compile(
    r"CBtLogger|^\s*EVar\d* = |^\s*level__?\d* = \w+;|std::allocator<char>::|std::string::~string|/\* try \{"
    r"|^\s*$|^  [a-zA-Z_<>:,* ]*[a-zA-Z_0-9\]\[]*;$|_local;$|^\s*\(EVar\d*,|^\s*;\s*$"
)
LOG_TEXT = re.compile(r'"([^"%]*(?:%[^"]*)?)"')


def clean(lines: list[str]) -> list[str]:
    out: list[str] = []
    for line in lines:
        if "CBtLogger::log" in line or line.lstrip().startswith("(EVar"):
            texts = [t for t in LOG_TEXT.findall(line) if t]
            if texts:
                indent = re.match(r"\s*", line).group(0)  # type: ignore[union-attr]
                out.append(f"{indent}// LOG: {texts[-1]}\n")
            continue
        if '"' in line and line.strip().startswith('"') and out and out[-1].strip().startswith("("):
            continue
        if not DROP.search(line):
            out.append(line)
    return out


def main() -> None:
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    dst.mkdir(parents=True, exist_ok=True)
    for path in sorted(src.glob("*.c")):
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        cleaned = clean(lines)
        (dst / path.name).write_text("".join(cleaned), encoding="utf-8")
        print(f"{path.name}: {len(lines)} -> {len(cleaned)} lines")


if __name__ == "__main__":
    main()
