"""Job planning: finished-size colour layers, nesting on the roll, add-ons, cut segments."""
import math
from shapely import affinity
from shapely.geometry import Polygon
from shapely.ops import unary_union
from . import geometry as G, addons as A, toolpath as T


class LayerDef:
    def __init__(self, name, color):
        self.name, self.color = name, color


class LayerPlan:
    def __init__(self, name, color):
        self.name, self.color = name, color
        self.art = []            # per copy: placed geometry
        self.marks = []          # shapely boxes
        self.weed = []           # open lines
        self.ticks = []          # open lines
        self.boxes = []          # open lines (weed box / cut-apart grid)
        self.order = []          # copy indices in cutting order
        self.thin = None         # geometry narrower than 1 mm (for highlighting)
        self.segments = []       # [(label, hpgl string, cut length in)]
        self.length_used = 0.0   # inches of roll from origin to the end of this job
        self.cut_length = 0.0


class Plan:
    def __init__(self):
        self.layers = []
        self.warnings = []
        self.errors = []
        self.cols = self.rows = 0
        self.cell = (0, 0)
        self.art_size = (0, 0)   # finished art width (across) x height (along), as cut
        self.usable = (0, 0, 0, 0)


def source_bounds(regions):
    inc = [r.geom for r in regions if r.layer is not None]
    return unary_union(inc).bounds if inc else None


def art_size(regions, unit_scale, width_in):
    """Finished (width, height) in inches for a target width, unrotated."""
    b = source_bounds(regions)
    if not b:
        return 0, 0
    w, h = (b[2] - b[0]) * unit_scale, (b[3] - b[1]) * unit_scale
    return width_in, width_in * h / w if w else 0


def plan(regions, layer_defs, unit_scale, width_in, s, copies=1, rotate90=False, start_x=None):
    """s = settings dict. Returns Plan."""
    P = Plan()
    b = source_bounds(regions)
    if not b:
        P.errors.append("No artwork selected: every region is excluded.")
        return P
    src_w = (b[2] - b[0]) * unit_scale
    scale = width_in / src_w
    mirror = s["material"] == "htv"

    # ---- finished colour layers ----
    geoms = []
    for li, ld in enumerate(layer_defs):
        regs = [(G.transform(r.geom, b, unit_scale, scale, rotate90, mirror), r.style, r.frame_side)
                for r in regions if r.layer == li]
        g = G.compose_layer(regs, s["frame_wall"], s["join_gap_mm"] / 25.4) if regs else Polygon()
        geoms.append(g)
    used = [i for i, g in enumerate(geoms) if not g.is_empty]
    if not used:
        P.errors.append("The selected regions produced no vinyl to cut.")
        return P
    allg = unary_union([geoms[i] for i in used])
    ax0, ay0, ax1, ay1 = allg.bounds
    P.art_size = (ay1 - ay0, ax1 - ax0)

    # ---- nesting ----
    m = s["edge_margin"]
    usable_y = s["roll_width"] - 2 * m
    wb = s["weed_box"]
    pad = s["weed_margin"] if wb else 0.0
    cell_x, cell_y = (ax1 - ax0) + 2 * pad, (ay1 - ay0) + 2 * pad
    gap = 0.0 if wb else s["copy_gap"]
    if cell_y > usable_y + 1e-9:
        P.errors.append(f"The artwork is {cell_y:.2f} in across (with margins) but only {usable_y:.2f} in "
                        f"of the roll is usable. Make it smaller or rotate it 90 degrees.")
        return P
    cols = max(1, min(copies, int((usable_y + gap) // (cell_y + gap))))
    rows = math.ceil(copies / cols)
    P.cols, P.rows, P.cell = cols, rows, (cell_x, cell_y)
    x0 = m if start_x is None else max(start_x, m)
    y0 = m
    cells = []
    for k in range(copies):
        r, c = divmod(k, cols)          # fill each row from the origin side
        cx, cy = x0 + r * (cell_x + gap), y0 + c * (cell_y + gap)
        cells.append((cx, cy, cx + cell_x, cy + cell_y))
    end_x = x0 + rows * cell_x + (rows - 1) * gap
    P.usable = (x0, y0, end_x, y0 + usable_y)
    if s["material_length"] and end_x + m > s["material_length"] + 1e-9:
        P.errors.append(f"The job needs {end_x + m:.2f} in of material along the roll, "
                        f"but only {s['material_length']:.2f} in is available.")

    marks_on = s["reg_marks"] and len(used) > 1
    if marks_on and wb and pad < 0.25:
        P.warnings.append("Registration marks need a weed-box margin of at least 0.25 in; marks left off.")
        marks_on = False

    off, oc = s["blade_offset_mm"] * T.MM, s["overcut_mm"] * T.MM
    for li in used:
        ld = layer_defs[li]
        L = LayerPlan(ld.name, ld.color)
        g0 = affinity.translate(geoms[li], -ax0, -ay0)   # art box at 0,0
        for (cx, cy, cx1, cy1) in cells:
            L.art.append(affinity.translate(g0, cx + pad, cy + pad))
        bounds = [(cx + pad, cy + pad, cx + pad + (ax1 - ax0), cy + pad + (ay1 - ay0)) for cx, cy, _, _ in cells]
        per_marks = [A.reg_marks(bd) if marks_on else [] for bd in bounds]
        per_weed, per_ticks = [[] for _ in cells], [[] for _ in cells]
        for mk in per_marks:
            L.marks += mk
        if wb:
            # every copy is identical: work out the first one and shift it to the others
            c0, b0 = cells[0], bounds[0]
            w0 = A.weed_lines(c0, L.art[0], keep_out=per_marks[0],
                              spacing=s["weed_spacing"]) if s["weed_lines"] else []
            t0 = A.center_ticks(c0, b0) if s["center_ticks"] else []
            for k, cell in enumerate(cells):
                dx, dy = cell[0] - c0[0], cell[1] - c0[1]
                per_weed[k] = [[(x + dx, y + dy) for x, y in l] for l in w0]
                per_ticks[k] = [[(x + dx, y + dy) for x, y in l] for l in t0]
                L.weed += per_weed[k]
                L.ticks += per_ticks[k]
            L.boxes = A.grid_segments(cells)
        L.thin = G.thin_parts(L.art[0])
        if not L.thin.is_empty and L.thin.area > 1e-5:
            P.warnings.append(f"{ld.name}: some parts are narrower than 1 mm (shown in magenta in the "
                              f"preview). They may tear when weeding; consider a larger size.")
        tiny = G.tiny_pieces(L.art[0])
        if tiny:
            P.warnings.append(f"{ld.name}: {len(tiny)} piece(s) smaller than 2 mm, likely to lift when weeding.")

        # ---- toolpaths ----
        def rings(g):
            out = []
            for p in G.polys_of(g):
                out += [list(r.coords) for r in p.interiors] + [list(p.exterior.coords)]
            return sorted(out, key=lambda r: abs(Polygon(r).area))

        # Each copy is finished before the next: artwork (small inner cuts first), its
        # registration marks, weeding lines, center ticks, then its own weed-box edges.
        # Copies go row by row away from the origin, snaking across the roll, so the
        # vinyl only ever feeds forward and never travels back to the start.
        L.order = cut_order(cells, cols)
        edges = A.cell_edges(cells, L.order) if wb else {}
        def copy_paths(k):
            return ([T.prepare(r, True, off, oc) for r in rings(L.art[k])] +
                    [T.prepare(list(mk.exterior.coords), True, off, oc) for mk in per_marks[k]] +
                    [T.prepare(l, False, off, oc) for l in per_weed[k] + per_ticks[k]] +
                    [T.prepare(l, False, off, oc) for l in edges.get(k, [])])
        per_copy = [copy_paths(k) for k in L.order]
        park = (end_x + 0.5, 0)
        if s["pause_after_first"] and copies > 1:
            first = per_copy[0]
            first_park = (cells[L.order[0]][2] + 0.25, 0)
            rest = [p for c in per_copy[1:] for p in c]
            L.segments = [("First copy", T.hpgl(first, True, first_park), T.path_length(first)),
                          ("Rest of job", T.hpgl(rest, False, park), T.path_length(rest))]
        else:
            allp = [p for c in per_copy for p in c]
            L.segments = [("Whole job", T.hpgl(allp, True, park), T.path_length(allp))]
        L.cut_length = sum(seg[2] for seg in L.segments)
        L.length_used = end_x + m
        P.layers.append(L)
    return P


def cut_order(cells, cols):
    """Copy indices in cutting order: rows away from the origin, alternating direction across."""
    order = []
    for start in range(0, len(cells), cols):
        row = list(range(start, min(start + cols, len(cells))))
        order += row if (start // cols) % 2 == 0 else row[::-1]
    return order


def test_cut(x, y, offset_mm, overcut_mm, size=0.6):
    """A square with a triangle inside, at (x, y). The triangle points away from the origin edge,
    so it also shows the direction of the across-roll axis."""
    s = size
    sq = [(x, y), (x + s, y), (x + s, y + s), (x, y + s), (x, y)]
    t = [(x + s * 0.75, y + s * 0.2), (x + s * 0.75, y + s * 0.8), (x + s * 0.25, y + s * 0.5), (x + s * 0.75, y + s * 0.2)]
    off, oc = offset_mm * T.MM, overcut_mm * T.MM
    paths = [T.prepare(t, True, off, oc), T.prepare(sq, True, off, oc)]
    return T.hpgl(paths, True, park=(x + s + 0.5, 0))
