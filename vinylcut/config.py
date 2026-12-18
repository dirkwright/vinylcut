"""Settings remembered between runs, in Documents\\VinylCut\\settings.json.

Documents rather than AppData: the Microsoft Store build of Python silently redirects AppData
writes into its own package folder, so a copy run from source and the .exe would otherwise
see different settings and projects.
"""
import json, os, shutil, glob

DEFAULTS = {
    "material": "sticker",        # "sticker" or "htv"
    "roll_width": 12.0,           # inches
    "edge_margin": 0.25,          # inches kept clear at every material edge
    "material_length": 0.0,       # inches available along the roll; 0 = roll (no limit)
    "blade_offset_mm": 0.45,
    "overcut_mm": 0.4,
    "join_gap_mm": 0.6,           # bridge gaps narrower than this inside a colour layer
    "frame_wall": 0.06,           # inches, for regions set to "Frame"
    "weed_box": True,
    "weed_margin": 0.3,
    "weed_lines": True,
    "weed_spacing": 1.0,
    "reg_marks": True,
    "center_ticks": True,
    "copy_gap": 0.25,             # spacing between copies when there is no weed box
    "pause_after_first": True,
    "last_dir": "",
}


def _documents():
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:   # CSIDL_PERSONAL
            return buf.value
    except (AttributeError, OSError):
        pass
    return os.path.join(os.path.expanduser("~"), "Documents")


def data_dir():
    """Folder for settings, projects and the cut log. VINYLCUT_HOME overrides (tests)."""
    d = os.environ.get("VINYLCUT_HOME") or os.path.join(_documents(), "VinylCut")
    if not os.environ.get("VINYLCUT_HOME") and not os.path.exists(d):
        _migrate(d)
    return d


def _migrate(d):
    """Bring settings and projects over from the old AppData locations, newest first."""
    olds = [os.path.join(os.environ.get("APPDATA", ""), "VinylCut")]
    olds += glob.glob(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Packages", "PythonSoftwareFoundation*",
                                   "LocalCache", "Roaming", "VinylCut"))
    olds = [o for o in olds if os.path.isfile(os.path.join(o, "settings.json"))]
    if not olds:
        return
    src = max(olds, key=lambda o: os.path.getmtime(os.path.join(o, "settings.json")))
    try:
        shutil.copytree(src, d)
    except OSError:
        pass


def _path():
    return os.path.join(data_dir(), "settings.json")


def load():
    s = dict(DEFAULTS)
    try:
        with open(_path(), encoding="utf-8") as f:
            s.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return s


def save(s):
    try:
        os.makedirs(os.path.dirname(_path()), exist_ok=True)
        with open(_path(), "w", encoding="utf-8") as f:
            json.dump({k: s[k] for k in DEFAULTS if k in s}, f, indent=2)
    except OSError:
        pass
