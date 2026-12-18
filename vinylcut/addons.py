"""Production add-ons. Cutter coordinates in inches: X along the roll, Y across.

weed box / cut-apart grid, weeding lines, registration marks, centre ticks.
"""
from shapely.geometry import LineString, box
from shapely.ops import unary_union


def grid_segments(cells):
    """Edges of all cells, shared edges once, collinear neighbours merged. Returns 2-point lines."""
    def r(v):
        return round(v, 5)
    horiz, vert = {}, {}           # X-constant lines keyed by X, Y-constant keyed by Y
    for (x0, y0, x1, y1) in cells:
        for x in (x0, x1):
            horiz.setdefault(r(x), set()).add((r(y0), r(y1)))
        for y in (y0, y1):
            vert.setdefault(r(y), set()).add((r(x0), r(x1)))

    def merge(spans):
        out = []
        for a, b in sorted(spans):
            if out and a <= out[-1][1] + 1e-6:
                out[-1][1] = max(out[-1][1], b)
            else:
                out.append([a, b])
        return out
    lines = []
    for x, spans in sorted(horiz.items()):
        lines += [[(x, a), (x, b)] for a, b in merge(spans)]
    for y, spans in sorted(vert.items()):
        lines += [[(a, y), (b, y)] for a, b in merge(spans)]
    return lines


def cell_edges(cells, order):
    """Weed-box edges cell by cell in cutting order. A cell's edge already cut by an earlier
    cell (the shared side of a neighbour) is skipped, so every line is cut once and each copy
    is finished before the cutter moves on. Returns {cell index: [2-point lines]}."""
    def r(v):
        return round(v, 5)
    done, out = set(), {}
    for i in order:
        x0, y0, x1, y1 = cells[i]
        lines = []
        for a, b in (((x0, y0), (x0, y1)), ((x0, y1), (x1, y1)), ((x1, y1), (x1, y0)), ((x1, y0), (x0, y0))):
            key = tuple(sorted(((r(a[0]), r(a[1])), (r(b[0]), r(b[1])))))
            if key not in done:
                done.add(key)
                lines.append([a, b])
        out[i] = lines
    return out


def reg_marks(art_bounds, size=0.12, gap=0.08):
    """Squares outside two opposite corners of the artwork box. Same place on every layer."""
    minx, miny, maxx, maxy = art_bounds
    return [box(minx - gap - size, miny - gap - size, minx - gap, miny - gap),
            box(maxx + gap, maxy + gap, maxx + gap + size, maxy + gap + size)]


def center_ticks(cell, art_bounds, length=0.12):
    bx0, by0, bx1, by1 = cell
    minx, miny, maxx, maxy = art_bounds
    cx, cy = (minx + maxx) / 2, (miny + maxy) / 2
    return [[(bx0, cy), (bx0 + length, cy)], [(bx1, cy), (bx1 - length, cy)],
            [(cx, by0), (cx, by0 + length)], [(cx, by1), (cx, by1 - length)]]


def weed_lines(cell, design, keep_out=(), spacing=1.0, clear=0.04, min_len=0.12, window=0.3):
    """Straight lines through the waste inside `cell`, `clear` away from the design and keep-outs.
    Each line slides up to `window` from its even position to cross as little artwork as possible."""
    bx0, by0, bx1, by1 = cell
    blocked = unary_union([design, *keep_out]).buffer(clear, join_style=2)
    waste = box(bx0, by0, bx1, by1).difference(blocked)
    out = []
    for axis in ("x", "y"):
        lo, hi = (bx0, bx1) if axis == "x" else (by0, by1)
        n = max(1, int(round((hi - lo) / spacing)) - 1)
        mk = (lambda p: LineString([(p, by0), (p, by1)])) if axis == "x" \
            else (lambda p: LineString([(bx0, p), (bx1, p)]))
        for i in range(1, n + 1):
            target = lo + (hi - lo) * i / (n + 1)
            best, best_cost = target, None
            steps = int(window / 0.01)
            for k in range(-steps, steps + 1):
                p = target + k * 0.01
                if not (lo + clear < p < hi - clear):
                    continue
                cost = mk(p).intersection(design).length + abs(k) * 0.0005
                if best_cost is None or cost < best_cost:
                    best, best_cost = p, cost
            clipped = mk(best).intersection(waste)
            for g in getattr(clipped, "geoms", [clipped]):
                if g.geom_type == "LineString" and g.length >= min_len:
                    out.append(list(g.coords))
    return out
