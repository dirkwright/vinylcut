"""Drag-knife toolpaths and HPGL output."""
import math

UPI = 1016          # HPGL plotter units per inch (40 per mm)
MM = 1 / 25.4


def dedupe(pts):
    out = [tuple(pts[0])]
    for p in pts[1:]:
        if math.dist(p, out[-1]) > 1e-9:
            out.append(tuple(p))
    return out


def close(pts):
    pts = dedupe(pts)
    if math.dist(pts[0], pts[-1]) > 1e-9:
        pts.append(pts[0])
    return pts


def add_overcut(pts, length):
    if length <= 0:
        return pts
    out, left = list(pts), length
    for a, b in zip(pts, pts[1:]):
        seg = math.dist(a, b)
        if seg >= left:
            t = left / seg
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
            return out
        out.append(b)
        left -= seg
    return out


def drag_knife(pts, offset, swivel_min_deg=5.0, arc_step_deg=10.0):
    """Blade-offset compensation: drive the holder `offset` ahead along each segment and swivel
    on an arc of radius `offset` around each corner, so the trailing tip follows the drawn path."""
    pts = dedupe(pts)
    if offset <= 0 or len(pts) < 2:
        return pts
    dirs = []
    for a, b in zip(pts, pts[1:]):
        L = math.dist(a, b)
        dirs.append(((b[0] - a[0]) / L, (b[1] - a[1]) / L))
    out = [(pts[0][0] + offset * dirs[0][0], pts[0][1] + offset * dirs[0][1])]
    for i in range(1, len(pts) - 1):
        B, u1, u2 = pts[i], dirs[i - 1], dirs[i]
        out.append((B[0] + offset * u1[0], B[1] + offset * u1[1]))
        turn = math.atan2(u1[0] * u2[1] - u1[1] * u2[0], u1[0] * u2[0] + u1[1] * u2[1])
        deg = abs(math.degrees(turn))
        if deg >= swivel_min_deg:
            a0 = math.atan2(u1[1], u1[0])
            steps = max(1, int(math.ceil(deg / arc_step_deg)))
            for s in range(1, steps + 1):
                a = a0 + turn * s / steps
                out.append((B[0] + offset * math.cos(a), B[1] + offset * math.sin(a)))
        else:
            out.append((B[0] + offset * u2[0], B[1] + offset * u2[1]))
    out.append((pts[-1][0] + offset * dirs[-1][0], pts[-1][1] + offset * dirs[-1][1]))
    return out


def prepare(path, closed, offset_in, overcut_in):
    p = close(path) if closed else dedupe(path)
    if closed:
        p = add_overcut(p, overcut_in)
    return drag_knife(p, offset_in)


def path_length(paths):
    return sum(math.dist(a, b) for p in paths for a, b in zip(p, p[1:]))


def hpgl(paths, start=True, park=None, chunk=40):
    """paths already compensated. start=True adds the IN (initialise) header."""
    out = ["IN;PU0,0;"] if start else []
    for p in paths:
        if len(p) < 2:
            continue
        out.append(f"PU{round(p[0][0] * UPI)},{round(p[0][1] * UPI)};")
        rest = p[1:]
        for i in range(0, len(rest), chunk):
            out.append("PD" + ",".join(f"{round(x * UPI)},{round(y * UPI)}" for x, y in rest[i:i + chunk]) + ";")
    if park is not None:
        out.append(f"PU{round(park[0] * UPI)},{round(park[1] * UPI)};")
    return "".join(out)
