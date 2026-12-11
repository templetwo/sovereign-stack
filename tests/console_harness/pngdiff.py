"""Compare two sets of harness screenshots, pixel by pixel, with the stdlib only.

    python -m tests.console_harness.pngdiff <dir A> <prefix A> <dir B> <prefix B>

For every `<prefix A>_<rest>.png` in dir A, the file `<prefix B>_<rest>.png` in
dir B is compared. Identical bytes count as equal at once; otherwise both
are decoded (8-bit RGB or RGBA, not interlaced: what Chromium writes) and
the differing pixels are counted, with their bounding box. Exit 0 when every
pair is equal, 1 when any differs or is missing.

Test-only, for the classic-layout check of the Console V3 build: classic at
HEAD against classic at the base commit, same harness moment, same masks.
"""

from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

_SIG = b"\x89PNG\r\n\x1a\n"


def decode(path: Path) -> tuple[int, int, int, list[bytes]]:
    """(width, height, bytes per pixel, rows) of an 8-bit RGB/RGBA PNG."""
    data = path.read_bytes()
    if not data.startswith(_SIG):
        raise ValueError(f"{path.name}: not a PNG")
    pos, idat, width = 8, b"", None
    while pos < len(data):
        length, kind = struct.unpack(">I4s", data[pos : pos + 8])
        body = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            width, height, depth, color, _c, _f, interlace = struct.unpack(">IIBBBBB", body)
            if depth != 8 or color not in (2, 6) or interlace:
                raise ValueError(f"{path.name}: only 8-bit RGB/RGBA, not interlaced")
            bpp = 3 if color == 2 else 4
        elif kind == b"IDAT":
            idat += body
        elif kind == b"IEND":
            break
    if width is None:
        raise ValueError(f"{path.name}: no IHDR")
    raw = zlib.decompress(idat)
    stride = width * bpp
    rows: list[bytes] = []
    prev = bytearray(stride)
    i = 0
    for _ in range(height):
        f = raw[i]
        line = bytearray(raw[i + 1 : i + 1 + stride])
        i += 1 + stride
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            if f == 1:
                line[x] = (line[x] + a) & 255
            elif f == 2:
                line[x] = (line[x] + b) & 255
            elif f == 3:
                line[x] = (line[x] + ((a + b) >> 1)) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                line[x] = (line[x] + pr) & 255
        rows.append(bytes(line))
        prev = line
    return width, height, bpp, rows


def compare(a: Path, b: Path) -> dict:
    if a.read_bytes() == b.read_bytes():
        return {"equal": True, "how": "identical bytes", "differing_pixels": 0}
    wa, ha, pa, ra = decode(a)
    wb, hb, pb, rb = decode(b)
    if (wa, ha) != (wb, hb):
        return {"equal": False, "how": f"size {wa}x{ha} vs {wb}x{hb}"}
    count, box = 0, None
    for y in range(ha):
        if ra[y] == rb[y] and pa == pb:
            continue
        for x in range(wa):
            pxa = ra[y][x * pa : x * pa + 3]
            pxb = rb[y][x * pb : x * pb + 3]
            if pxa != pxb:
                count += 1
                box = (
                    (x, y, x, y)
                    if box is None
                    else (min(box[0], x), min(box[1], y), max(box[2], x), max(box[3], y))
                )
    return {
        "equal": count == 0,
        "how": "decoded",
        "differing_pixels": count,
        "box": box,
    }


def main(argv=None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 4:
        print(__doc__.split("\n\n")[1])
        return 2
    dir_a, pre_a, dir_b, pre_b = Path(args[0]), args[1], Path(args[2]), args[3]
    pairs = sorted(dir_a.glob(f"{pre_a}_*.png"))
    if not pairs:
        print(f"no {pre_a}_*.png in {dir_a}")
        return 1
    bad = 0
    for pa in pairs:
        pb = dir_b / (pre_b + pa.name[len(pre_a) :])
        if not pb.is_file():
            print(f"MISSING {pb.name}")
            bad += 1
            continue
        r = compare(pa, pb)
        bad += 0 if r["equal"] else 1
        print(f"{'EQUAL' if r['equal'] else 'DIFFER'} {pa.name[len(pre_a) + 1 :]}: {r}")
    print(f"{len(pairs)} pairs, {bad} differing or missing")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
