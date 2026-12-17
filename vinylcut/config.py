"""Settings remembered between runs, stored in %APPDATA%\\VinylCut\\settings.json."""
import json, os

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


def _path():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "VinylCut", "settings.json")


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
