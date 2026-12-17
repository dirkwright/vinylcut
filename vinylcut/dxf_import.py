"""Read a DXF into closed loops and open chains (flattened to points), tagged with their DXF layer."""
import math
from collections import Counter
import ezdxf
from ezdxf import path as ezpath

UNIT_NAMES = {1: "in", 4: "mm", 5: "cm"}
TO_INCH = {"in": 1.0, "mm": 1 / 25.4, "cm": 1 / 2.54}
CURVE_TYPES = {"LINE", "ARC", "CIRCLE", "ELLIPSE", "SPLINE", "LWPOLYLINE", "POLYLINE"}


class DxfData:
    def __init__(self):
        self.loops = []          # list of (layer, [(x, y), ...]) closed, last point == first
        self.chains = []         # list of (layer, [(x, y), ...]) open
        self.layers = Counter()  # layer -> entity count
        self.skipped = Counter() # entity type -> count (text, hatches, dimensions ...)
        self.units = "in"
        self.units_from_file = False
        self.bounds = None


def _entities(layout, depth=0):
    for e in layout:
        if e.dxftype() == "INSERT" and depth < 8:
            try:
                yield from _entities(e.virtual_entities(), depth + 1)
            except Exception:
                yield e
        else:
            yield e


def load(path, flat_tol=None):
    doc = ezdxf.readfile(path)
    msp = doc.modelspace()
    d = DxfData()
    raw = []
    for e in _entities(msp):
        t = e.dxftype()
        if t not in CURVE_TYPES:
            if t not in ("POINT",):
                d.skipped[t] += 1
            continue
        layer = e.dxf.get("layer", "0")
        try:
            p = ezpath.make_path(e)
        except Exception:
            d.skipped[t] += 1
            continue
        for sp in p.sub_paths():
            raw.append((layer, sp))
        d.layers[layer] += 1

    # extent first, so flattening tolerance can scale with the drawing
    xs, ys = [], []
    for _, sp in raw:
        for v in sp.control_vertices():
            xs.append(v.x); ys.append(v.y)
    if not xs:
        return d
    size = max(max(xs) - min(xs), max(ys) - min(ys)) or 1.0
    tol = flat_tol or size / 5000

    ins = doc.header.get("$INSUNITS", 0)
    if ins in UNIT_NAMES:
        d.units, d.units_from_file = UNIT_NAMES[ins], True
    else:
        d.units = "mm" if size > 40 else "in"   # guess: a 40+ inch logo is unlikely

    join = size * 2e-4
    pieces = []
    for layer, sp in raw:
        pts = [(v.x, v.y) for v in sp.flattening(tol)]
        pts = [p for i, p in enumerate(pts) if i == 0 or math.dist(p, pts[i - 1]) > 1e-12]
        if len(pts) < 2:
            continue
        if len(pts) > 2 and math.dist(pts[0], pts[-1]) <= join:
            pts[-1] = pts[0]
            d.loops.append((layer, pts))
        else:
            pieces.append((layer, pts))
    loops, chains = _chain(pieces, join)
    d.loops += loops
    d.chains = chains
    allp = [p for _, l in d.loops + d.chains for p in l]
    d.bounds = (min(p[0] for p in allp), min(p[1] for p in allp),
                max(p[0] for p in allp), max(p[1] for p in allp))
    return d


def _chain(pieces, tol):
    """Join open pieces end to end. Uses a grid hash of endpoints, so large files stay fast."""
    cell = tol * 4 or 1e-6
    grid = {}

    def key(p):
        return (int(math.floor(p[0] / cell)), int(math.floor(p[1] / cell)))

    alive = {}
    for i, (layer, pts) in enumerate(pieces):
        alive[i] = (layer, pts)
        for end in (0, -1):
            grid.setdefault(key(pts[end]), set()).add(i)

    def near(p, exclude):
        kx, ky = key(p)
        best = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for j in grid.get((kx + dx, ky + dy), ()):
                    if j == exclude or j not in alive:
                        continue
                    q = alive[j][1]
                    for end in (0, -1):
                        dd = math.dist(p, q[end])
                        if dd <= tol and (best is None or dd < best[0]):
                            best = (dd, j, end)
        return best

    def drop(i):
        layer, pts = alive.pop(i)
        for end in (0, -1):
            grid.get(key(pts[end]), set()).discard(i)
        return layer, pts

    loops, chains = [], []
    while alive:
        i = next(iter(alive))
        layer, cur = drop(i)
        for _ in range(2):              # extend forward, then backward
            while math.dist(cur[0], cur[-1]) > tol:
                b = near(cur[-1], i)
                if not b:
                    break
                _, j, end = b
                _, q = drop(j)
                cur = cur + (q[1:] if end == 0 else q[::-1][1:])
            cur = cur[::-1]
        if len(cur) > 2 and math.dist(cur[0], cur[-1]) <= tol:
            cur[-1] = cur[0]
            loops.append((layer, cur))
        else:
            chains.append((layer, cur))
    return loops, chains
