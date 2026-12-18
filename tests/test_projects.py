import os
import ezdxf
from vinylcut import projects


def _dxf(path):
    doc = ezdxf.new()
    doc.modelspace().add_lwpolyline([(0, 0), (2, 0), (2, 1), (0, 1)], close=True)
    doc.saveas(path)


def test_save_list_load_remove(tmp_path, monkeypatch):
    monkeypatch.setenv("VINYLCUT_HOME", str(tmp_path / "home"))
    src = tmp_path / "Team Logo.dxf"
    _dxf(src)
    info = {"units": "in", "dxf_layers": ["0"], "layers": [["Red", "#c8102e"]], "regions": [[0, "solid"]],
            "width": 3.5, "rotate": False, "copies": 4, "design": {"weed_box": True}, "source": str(src)}
    projects.save("Team Logo", str(src), info)
    os.remove(src)                                   # the project keeps its own copy
    found = projects.list_all()
    assert len(found) == 1
    m = found[0]
    assert m["name"] == "Team Logo" and m["copies"] == 4 and os.path.exists(m["dxf"])
    assert "3.5 in, 1 color, 4 copies" in projects.label(m)

    projects.save("Team Logo", m["dxf"], dict(info, copies=2, source=""))   # re-cut overwrites in place
    assert [x["copies"] for x in projects.list_all()] == [2]
    projects.remove(projects.list_all()[0])
    assert projects.list_all() == []


def test_slug_is_filesystem_safe():
    assert projects.slug('a/b:c*?"<>|') == "abc"
    assert projects.slug("   ") == "project"
