"""Pipeline tests on generated DXF drawings (no real artwork in the repo)."""
import math
import ezdxf
import pytest
from vinylcut import dxf_import, geometry as G, job as J, toolpath as T, config


def make_dxf(tmp_path, build, units=1):
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = units
    build(doc.modelspace())
    p = tmp_path / "t.dxf"
    doc.saveas(p)
    return str(p)


def letter_o(msp):
    msp.add_lwpolyline([(0, 0), (2, 0), (2, 2), (0, 2)], close=True)        # outer
    msp.add_lwpolyline([(0.5, 0.5), (1.5, 0.5), (1.5, 1.5), (0.5, 1.5)], close=True)  # counter


def honeycomb(msp):
    # two cells sharing an edge, drawn as separate lines (T-junction style), plus a letter inside
    pts = [(0, 0), (2, 0), (4, 0), (4, 2), (2, 2), (0, 2)]
    for a, b in [(0, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 0)]:
        msp.add_line(pts[a], pts[b])
    msp.add_line((2, 0), (2, 2))
    msp.add_lwpolyline([(0.5, 0.5), (1.5, 0.5), (1.5, 1.5), (0.5, 1.5)], close=True)


def test_counter_is_hole(tmp_path):
    d = dxf_import.load(make_dxf(tmp_path, letter_o))
    assert d.units == "in" and d.units_from_file
    regions, _ = G.build_regions(d)
    assert len(regions) == 1
    g = regions[0].geom
    assert math.isclose(g.area, 4 - 1, rel_tol=1e-6)


def test_line_work_faces_and_letter_stays_whole(tmp_path):
    d = dxf_import.load(make_dxf(tmp_path, honeycomb))
    regions, report = G.build_regions(d)
    areas = [r for r in regions if r.source == "area"]
    shapes = [r for r in regions if r.source == "shape"]
    assert len(areas) == 2 and len(shapes) == 1
    assert math.isclose(shapes[0].geom.area, 1.0, rel_tol=1e-6)


def test_frame_has_uniform_wall():
    from shapely.geometry import box
    a, b = box(0, 0, 2, 2), box(2, 0, 4, 2)
    g = G.compose_layer([(a, "frame"), (b, "frame")], wall=0.1, join_gap=0)
    # outer walls 0.1, shared wall 0.1 total: area = 8 - two inner holes of (2-0.15)x(2-0.2)
    inner = (2 - 0.1 - 0.05) * (2 - 0.2)
    assert math.isclose(g.area, 8 - 2 * inner, rel_tol=1e-3)


def test_plan_layout_and_hpgl(tmp_path):
    d = dxf_import.load(make_dxf(tmp_path, letter_o))
    regions, _ = G.build_regions(d)
    s = dict(config.DEFAULTS)
    P = J.plan(regions, [J.LayerDef("Black", "#000")], 1.0, 2.0, s, copies=5)
    assert not P.errors
    # cell = 2 + 2*0.3 = 2.6 in; usable 11.5 in -> 4 across, 2 rows
    assert (P.cols, P.rows) == (4, 2)
    L = P.layers[0]
    assert len(L.art) == 5 and L.segments[0][0] == "First copy"
    h = L.segments[0][1]
    assert h.startswith("IN;PU0,0;") and "PD" in h
    # nothing inside the edge margin
    xs = [float(v) / T.UPI for v in h.replace("IN;", "").replace("PU", " ").replace("PD", " ")
          .replace(";", " ").replace(",", " ").split()]
    assert min(xs) >= 0


def test_mirror_for_htv(tmp_path):
    def asym(msp):
        msp.add_lwpolyline([(0, 0), (3, 0), (0, 1)], close=True)   # right-angle triangle
    d = dxf_import.load(make_dxf(tmp_path, asym))
    regions, _ = G.build_regions(d)
    s = dict(config.DEFAULTS, weed_box=False)
    plain = J.plan(regions, [J.LayerDef("A", "#000")], 1.0, 3.0, s).layers[0].art[0]
    s["material"] = "htv"
    mir = J.plan(regions, [J.LayerDef("A", "#000")], 1.0, 3.0, s).layers[0].art[0]
    assert plain.bounds == pytest.approx(mir.bounds)
    assert not plain.equals(mir)


def test_too_wide_reports_error(tmp_path):
    d = dxf_import.load(make_dxf(tmp_path, letter_o))
    regions, _ = G.build_regions(d)
    P = J.plan(regions, [J.LayerDef("A", "#000")], 1.0, 14.0, dict(config.DEFAULTS))
    assert P.errors and "usable" in P.errors[0]


def test_drag_knife_corner_arc():
    p = T.drag_knife([(0, 0), (1, 0), (1, 1)], 0.1)
    assert p[0] == pytest.approx((0.1, 0))
    assert p[1] == pytest.approx((1.1, 0))
    assert p[-2] == pytest.approx((1.0, 0.1))     # arc ends offset along the new direction
    assert p[-1] == pytest.approx((1.0, 1.1))


def test_test_cut_hpgl():
    h = J.test_cut(0.25, 0.25, 0.45, 0.4)
    assert h.startswith("IN;") and h.count("PD") >= 2


def test_frame_sides_and_shared_walls():
    from shapely.geometry import box, Point
    from vinylcut.geometry import compose_layer
    sq = box(0, 0, 1, 1)
    w = 0.1
    expect = {"in": ((0, 0, 1, 1), 1 - 0.8 ** 2),
              "center": ((-0.05, -0.05, 1.05, 1.05), 1.1 ** 2 - 0.9 ** 2),
              "out": ((-0.1, -0.1, 1.1, 1.1), 1.2 ** 2 - 1)}
    for side, (bounds, area) in expect.items():
        g = compose_layer([(sq, "frame", side)], w, 0)
        assert all(abs(a - b) < 1e-3 for a, b in zip(g.bounds, bounds)), (side, g.bounds)
        assert abs(g.area - area) < 2e-3, (side, g.area)
    # two cells sharing the edge x=1: the common wall is one wall wide, centered on the line
    cells = [(box(0, 0, 1, 1), "frame", None), (box(1, 0, 2, 1), "frame", None)]
    for side in ("in", "center", "out"):
        g = compose_layer([(c, s, side) for c, s, _ in cells], w, 0)
        assert g.contains(Point(1.04, 0.5)) and g.contains(Point(0.96, 0.5)), side
        assert not g.contains(Point(1.07, 0.5)) and not g.contains(Point(0.93, 0.5)), side
    # old two-item tuples still mean "inside the line"
    assert abs(compose_layer([(sq, "frame")], w, 0).area - expect["in"][1]) < 2e-3
