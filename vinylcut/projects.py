"""Saved projects for quick re-cuts, in %APPDATA%\\VinylCut\\projects\\<name>\\.

Each project keeps its own copy of the DXF (artwork.dxf) plus project.json with the design
choices: units, DXF layers used, colors, which area goes to which color (by region order,
which is deterministic for the same DXF), size, copies, orientation and weeding extras.
Material settings (vinyl type, roll size, blade) are deliberately not stored: a re-cut
uses whatever is loaded now.
"""
import json, os, re, shutil, time

DESIGN_KEYS = ("frame_wall", "join_gap_mm", "weed_box", "weed_margin", "weed_lines", "weed_spacing",
               "reg_marks", "center_ticks", "copy_gap")


def root():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "VinylCut", "projects")


def slug(name):
    s = re.sub(r"[^A-Za-z0-9 _.-]+", "", name).strip(" .")
    return s[:80] or "project"


def save(name, dxf_path, info):
    """info: dict with the design state (see App.project_state). Returns the project folder."""
    d = os.path.join(root(), slug(name))
    os.makedirs(d, exist_ok=True)
    dst = os.path.join(d, "artwork.dxf")
    if os.path.abspath(dxf_path) != os.path.abspath(dst):
        shutil.copyfile(dxf_path, dst)
    meta = dict(info, name=name, saved=time.time(), used=time.time())
    old = load(d)
    if old and "source" in old and "source" not in info:
        meta["source"] = old["source"]
    _write(d, meta)
    return d


def load(folder):
    try:
        with open(os.path.join(folder, "project.json"), encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, ValueError):
        return None
    if not os.path.exists(os.path.join(folder, "artwork.dxf")):
        return None
    m["folder"] = folder
    m["dxf"] = os.path.join(folder, "artwork.dxf")
    return m


def list_all():
    """Projects, most recently used first."""
    out = []
    try:
        names = os.listdir(root())
    except OSError:
        return out
    for n in names:
        m = load(os.path.join(root(), n))
        if m:
            out.append(m)
    return sorted(out, key=lambda m: m.get("used", 0), reverse=True)


def touch(m):
    m = dict(m, used=time.time())
    _write(m["folder"], m)


def remove(m):
    shutil.rmtree(m["folder"], ignore_errors=True)


def label(m):
    when = time.strftime("%b %d", time.localtime(m.get("used", 0)))
    n = len(m.get("layers", []))
    return (f"{m['name']}  -  {m.get('width', 0):g} in, {n} color{'s' if n != 1 else ''}, "
            f"{m.get('copies', 1)} cop{'ies' if m.get('copies', 1) != 1 else 'y'}  ({when})")


def _write(folder, m):
    m = {k: v for k, v in m.items() if k not in ("folder", "dxf")}
    tmp = os.path.join(folder, "project.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(m, f, indent=2)
    os.replace(tmp, os.path.join(folder, "project.json"))
