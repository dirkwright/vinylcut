"""Turn DXF loops/chains into selectable regions, and regions into finished colour layers.

Region: one selectable piece of artwork in source units.
  - from closed loops: even-odd filled, split into parts; parts closer than a small gap are grouped
    (letters exported as several touching or nearly touching pieces become one region)
  - from open line work: each enclosed face (handles T-junctions, e.g. honeycomb cells)
Each region gets a layer index (or None = excluded) and a style: "solid" or "frame"
(a frame sits inside, centered on, or outside the area's edge).
"""
import math
from shapely.geometry import Polygon, MultiPolygon, LineString, Point, box
from shapely.ops import unary_union, polygonize, snap
from shapely.validation import make_valid
from shapely import affinity

MITRE = dict(join_style=2, mitre_limit=5.0)


def polys_of(g):
    if g is None or g.is_empty:
        return []
    if isinstance(g, Polygon):
        return [g]
    if isinstance(g, MultiPolygon):
        return list(g.geoms)
    return [p for p in getattr(g, "geoms", []) if isinstance(p, Polygon)] + \
           [q for p in getattr(g, "geoms", []) if isinstance(p, MultiPolygon) for q in p.geoms]


def clean(g):
    return unary_union(polys_of(make_valid(g))) if g is not None and not g.is_empty else Polygon()


class Region:
    def __init__(self, geom, source):
        self.geom = geom            # shapely, source units
        self.source = source        # "closed" or "lines"
        self.layer = 0              # index into layers, or None = excluded
        self.style = "solid"        # "solid" or "frame"
        self.frame_side = "in"      # frame band "in"side, "center"ed on, or "out"side the line


def build_regions(data, enabled_layers=None):
    """data: DxfData. Returns (regions, report lines)."""
    report = []
    use = (lambda l: enabled_layers is None or l in enabled_layers)
    loops = [pts for l, pts in data.loops if use(l)]
    chains = [pts for l, pts in data.chains if use(l)]
    if not loops and not chains:
        return [], ["No usable line work found on the selected DXF layers."]
    allp = [p for pts in loops + chains for p in pts]
    size = max(max(p[0] for p in allp) - min(p[0] for p in allp),
               max(p[1] for p in allp) - min(p[1] for p in allp))

    snap_tol = size * 0.002
    stray = [c for c in chains if LineString(c).length < size * 0.02]
    open_lines = [LineString(c) for c in chains if LineString(c).length >= size * 0.02]
    open_u = unary_union(open_lines) if open_lines else None

    # Closed outlines that touch open line work belong to it (e.g. one cell of a honeycomb that
    # happened to export as a closed loop). The rest are standalone shapes (letters, logos).
    # "Touch" means sharing edge length; line work that merely crosses a letter doesn't count.
    work_loops, shape_loops = [], []
    # shared edges are the same sketch lines, so a tight band keeps tangent curves (a drip brushing
    # a letter) from counting as shared
    near_open = open_u.buffer(size * 2e-4) if open_u is not None else None
    ends = [Point(c[i]) for c in chains if LineString(c).length >= size * 0.02 for i in (0, -1)]
    for pts in loops:
        if len(pts) < 4:
            continue
        ls = LineString(pts)
        shared = ls.intersection(near_open).length if near_open is not None else 0.0
        t_joint = any(ls.distance(e) <= snap_tol for e in ends)    # an open line ends on this outline
        (work_loops if shared > size * 0.02 or t_joint else shape_loops).append(pts)

    regions = []
    # ---- standalone shapes: fill by nesting depth (counters empty, overlapping pieces merged) ----
    if shape_loops:
        polys = [clean(Polygon(pts)) for pts in shape_loops]
        polys = sorted([p for p in polys if p.area > size * size * 1e-8], key=lambda p: -p.area)
        depth = [0] * len(polys)
        for i, p in enumerate(polys):
            b = p.bounds
            for j in range(i):            # only larger outlines can contain p
                qb = polys[j].bounds
                if qb[0] <= b[0] and qb[1] <= b[1] and qb[2] >= b[2] and qb[3] >= b[3] \
                        and polys[j].buffer(size * 1e-6).contains(p):
                    depth[i] += 1
        fill = Polygon()
        for d in range(max(depth) + 1 if depth else 0):
            lay = unary_union([p for p, dd in zip(polys, depth) if dd == d])
            fill = fill.union(lay) if d % 2 == 0 else fill.difference(lay)
        parts = polys_of(clean(fill))
        groups = _group(parts, size * 0.008)   # letters exported as several nearly touching pieces
        regions += [Region(unary_union(g), "shape") for g in groups]
        joined = len(parts) - len(groups)
        report.append(f"{len(shape_loops)} closed outlines -> {len(groups)} shapes"
                      + (f" ({joined} nearly touching pieces grouped, e.g. split letters)" if joined else ""))

    # ---- line work: every enclosed face (handles T-junctions) ----
    if open_lines:
        u = unary_union(open_lines + [LineString(p) for p in work_loops])
        u = unary_union(snap(u, u, snap_tol))  # close hairline gaps at junctions
        faces = [clean(f) for f in polygonize(u)]
        faces = [f for f in faces if f.area > size * size * 1e-5]
        regions += [Region(f, "area") for f in faces]
        report.append(f"{len(open_lines)} open line chains"
                      + (f" + {len(work_loops)} connected outline(s)" if work_loops else "")
                      + f" -> {len(faces)} enclosed areas")
        covered = unary_union([Polygon(p.exterior) for f in faces for p in polys_of(f)]).buffer(snap_tol * 2) \
            if faces else Polygon()
        dangling = [l for l in open_lines if not covered.contains(l)]
        if dangling:
            report.append(f"WARNING: {len(dangling)} open line(s) don't enclose any area and won't be cut.")
    if stray:
        report.append(f"{len(stray)} stray line fragments ignored")
    if data.skipped:
        sk = ", ".join(f"{n} {t}" for t, n in data.skipped.most_common())
        report.append(f"Ignored (not cut geometry): {sk}. Convert text to curves in CAD if it should be cut.")
    regions.sort(key=lambda r: -r.geom.area)
    return regions, report


def _group(parts, gap):
    """Union-find: parts closer than gap end up in the same group."""
    n = len(parts)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    boxes = [p.bounds for p in parts]
    order = sorted(range(n), key=lambda i: boxes[i][0])
    for k, i in enumerate(order):
        for j in order[k + 1:]:
            if boxes[j][0] > boxes[i][2] + gap:
                break
            if boxes[j][1] > boxes[i][3] + gap or boxes[i][1] > boxes[j][3] + gap:
                continue
            if parts[i].distance(parts[j]) < gap:
                parent[find(i)] = find(j)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(parts[i])
    return list(groups.values())


# ---------- placing in finished units ----------
def transform(geom, src_bounds, unit_scale, scale, rotate90=False, mirror=False):
    """Source -> finished inches in cutter axes, art top-left at (0,0).
    Cutter X = along roll (art downwards), Y = across roll (art rightwards).
    mirror flips left-right (for heat-transfer vinyl, which is cut face down)."""
    minx, miny, maxx, maxy = src_bounds
    s = unit_scale * scale
    # art coords: u right, v down (inches)
    g = affinity.affine_transform(geom, [s, 0, 0, -s, -minx * s, maxy * s])
    w, h = (maxx - minx) * s, (maxy - miny) * s
    if mirror:
        g = affinity.affine_transform(g, [-1, 0, 0, 1, w, 0])
    if rotate90:   # turn art 90 deg clockwise: new u = h - v, new v = u
        g = affinity.affine_transform(g, [0, -1, 1, 0, h, 0])
        w, h = h, w
    # cutter: X = v, Y = u
    g = affinity.affine_transform(g, [0, 1, 1, 0, 0, 0])
    return g


FRAME_SIDES = ("in", "center", "out")


def frame_band(frames, wall, side="in"):
    """Outline bands of width `wall` along each frame's edge. side: 'in' (inside the line),
    'center' (centered on it) or 'out' (outside it). Where frames share an edge the common
    wall is always `wall` wide, half on each side of the shared line."""
    if not frames:
        return Polygon()
    U = unary_union(frames)
    h = wall / 2
    if side == "out":
        outer = U.buffer(wall, **MITRE)
        inner = [f.difference(unary_union([g.buffer(h, **MITRE) for j, g in enumerate(frames) if j != i]))
                 for i, f in enumerate(frames)]
    elif side == "center":
        outer = U.buffer(h, **MITRE)
        inner = [f.buffer(-h, **MITRE) for f in frames]
    else:
        outer = U
        inner = [f.buffer(-h, **MITRE).intersection(U.buffer(-wall, **MITRE)) for f in frames]
    return outer.difference(unary_union(inner))


def compose_layer(regs, wall, join_gap):
    """regs: list of (geom_finished, style[, frame_side]). Returns the vinyl that stays for one colour."""
    regs = [(r[0], r[1], r[2] if len(r) > 2 else "in") for r in regs]
    solids = unary_union([g for g, s, _ in regs if s == "solid"]) if regs else Polygon()
    parts = [solids]
    for side in FRAME_SIDES:
        # a frame follows the area's outer edge only (a letter inside a cell gets no wall of its own)
        frames = [unary_union([Polygon(p.exterior) for p in polys_of(g)])
                  for g, s, sd in regs if s == "frame" and sd == side]
        parts.append(frame_band(frames, wall, side))
    g = clean(unary_union(parts))
    if join_gap > 0 and not g.is_empty:
        g = clean(g.buffer(join_gap / 2, **MITRE).buffer(-join_gap / 2, **MITRE))
    # the cutter needs nothing finer than ~0.025 mm; dense traced curves only slow the job down
    return clean(g.simplify(0.001, preserve_topology=True)) if not g.is_empty else g


def thin_parts(g, min_width=0.04):
    """Parts of g narrower than min_width (inches): returned as geometry for highlighting."""
    if g.is_empty:
        return Polygon()
    r = min_width / 2
    opened = g.buffer(-r).buffer(r)
    lost = g.difference(opened.buffer(r * 0.05))
    return clean(lost.buffer(-r * 0.05).buffer(r * 0.05)) if not lost.is_empty else lost


def tiny_pieces(g, min_size=0.08):
    return [p for p in polys_of(g) if max(p.bounds[2] - p.bounds[0], p.bounds[3] - p.bounds[1]) < min_size]
