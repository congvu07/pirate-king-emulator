"""Carve LVM logical volumes out of a raw (flat) disk image.

Usage: python carve_lvm.py <disk-flat.vmdk> [--list] [--lv NAME --out FILE]

Only handles linear segments on a single PV, which is the CentOS installer default.
"""

from __future__ import annotations

import argparse
import re
import struct
import sys

SECTOR = 512


def mbr_partitions(f):
    f.seek(0)
    mbr = f.read(512)
    parts = []
    for i in range(4):
        e = mbr[446 + i * 16 : 446 + (i + 1) * 16]
        ptype = e[4]
        lba, count = struct.unpack("<II", e[8:16])
        if ptype:
            parts.append((i + 1, ptype, lba * SECTOR, count * SECTOR))
    return parts


def read_metadata(f, pv_off):
    f.seek(pv_off)
    head = f.read(4 * 1024 * 1024)
    if b"LABELONE" not in head[:4096]:
        raise SystemExit("no LVM label in partition")
    # Metadata area is a ring buffer; take the text block with the highest seqno.
    best = None
    for m in re.finditer(rb"[A-Za-z0-9_.+-]+ \{\nid = \"", head):
        start = m.start()
        end = head.find(b"\x00", start)
        text = head[start:end].decode("ascii", "replace")
        seq = re.search(r"seqno = (\d+)", text)
        if seq and (best is None or int(seq.group(1)) > best[0]):
            best = (int(seq.group(1)), text)
    if not best:
        raise SystemExit("LVM metadata text not found")
    return best[1]


def parse_lvs(text):
    extent_size = int(re.search(r"extent_size = (\d+)", text).group(1)) * SECTOR
    pe_start = int(re.search(r"pe_start = (\d+)", text).group(1)) * SECTOR
    lvs = {}
    lv_block = text[text.index("logical_volumes") :]
    head = r"\n\s*(\w[\w.+-]*) \{\s*\nid = "
    for m in re.finditer(head, lv_block):
        name = m.group(1)
        body_start = m.end()
        nxt = re.search(head, lv_block[body_start:])
        body = lv_block[body_start : body_start + nxt.start()] if nxt else lv_block[body_start:]
        segs = []
        for s in re.finditer(
            r"start_extent = (\d+)\s+extent_count = (\d+).*?stripes = \[\s*\"pv\d+\", (\d+)",
            body,
            re.S,
        ):
            segs.append(tuple(int(x) for x in s.groups()))
        lvs[name] = segs
    return extent_size, pe_start, lvs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("disk")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--lv")
    ap.add_argument("--out")
    a = ap.parse_args()
    with open(a.disk, "rb") as f:
        lvm = [p for p in mbr_partitions(f) if p[1] == 0x8E]
        if not lvm:
            raise SystemExit("no LVM partition")
        pv_off = lvm[0][2]
        text = read_metadata(f, pv_off)
        ext, pe_start, lvs = parse_lvs(text)
        if a.list or not a.lv:
            print(f"pv offset={pv_off} extent={ext} pe_start={pe_start}")
            for n, segs in lvs.items():
                size = sum(s[1] for s in segs) * ext
                print(f"  {n}: {size / 2**30:.2f} GiB segments={segs}")
            return
        segs = lvs[a.lv]
        buf = 64 * 1024 * 1024
        with open(a.out, "wb") as o:
            for start_ext, count, pv_ext in sorted(segs):
                o.seek(start_ext * ext)
                f.seek(pv_off + pe_start + pv_ext * ext)
                left = count * ext
                while left:
                    chunk = f.read(min(buf, left))
                    if not chunk:
                        raise SystemExit("short read")
                    o.write(chunk)
                    left -= len(chunk)
                    sys.stdout.write(f"\r{a.lv}: {left / 2**30:6.2f} GiB left ")
        print("\ndone")


if __name__ == "__main__":
    main()
