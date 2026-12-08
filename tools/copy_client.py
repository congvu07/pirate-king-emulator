"""Copy the Flash client's static files (animations, images, sounds, data) into the project's ``client/`` folder.

The source is ``www/T9NuoYa`` of the extracted server (``work/``, which stays untouched). Only the file types the web
server serves are copied (``net/http.py``'s allow-list): no scripts, pages or PHP (the image is infected; see
docs/extraction.md). Backups (``*.png.1``, ``*.bk``, dated copies), Flash sources and ``Thumbs.db`` are left out.
Files already copied with the same size are skipped, so it can be run again.

    uv run python tools/copy_client.py [--source work/rootfs/home/pirate/www/T9NuoYa] [--dest client]
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pirate_king_server.net.http import ALLOWED_FILES, ALLOWED_SUFFIXES  # noqa: E402


def wanted(path: Path) -> bool:
    return path.suffix.lower() in ALLOWED_SUFFIXES or path.name in ALLOWED_FILES


def copy_client(source: Path, dest: Path) -> tuple[int, int, int]:
    copied = skipped = total_bytes = 0
    for file in sorted(source.rglob("*")):
        if not file.is_file() or not wanted(file):
            continue
        target = dest / file.relative_to(source)
        size = file.stat().st_size
        if target.is_file() and target.stat().st_size == size:
            skipped += 1
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(file, target)
        copied += 1
        total_bytes += size
    return copied, skipped, total_bytes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, default=Path("work/rootfs/home/pirate/www/T9NuoYa"))
    parser.add_argument("--dest", type=Path, default=Path("client"))
    args = parser.parse_args()
    if not args.source.is_dir():
        raise SystemExit(f"client not found at {args.source}")
    copied, skipped, total = copy_client(args.source, args.dest)
    print(f"copied {copied} files ({total / 2**20:.0f} MiB), {skipped} already there, into {args.dest}")


if __name__ == "__main__":
    main()
