"""settings.json: the defaults, reading it, and writing the tuned timing back into it."""

import copy
import json
import re

SETTINGS_FILE = "settings.json"

# Used for anything settings.json leaves out, so a trimmed down file still works
DEFAULTS = {
    "keys": {
        "lanes": ["d", "f", "j", "k", "l"],
        "overdrive": "space",
        "pick_song": "[",
        "first_note": "]",
        "earlier": "-",
        "later": "+",
        "catch_up": ";",
        "fall_back": "'",
        "quit": "p",
    },
    "timing": {
        "note_offset_ms": 0,
        "fine_step_ms": 5,
        "song_step_ms": 100,
        "overdrive_offset_ms": 0,
        "match_window_ms": 50,
        "key_hold_seconds": 0.05,
    },
    "charts": {
        "enabled": True,
        "default_part": "drums",
        "auto_overdrive": True,
        "overlay": True,
    },
    "screen": {
        "lane_count": 5,
        "ask_lane_count": False,
        "capture_rate": 200,
        "press_line_px": 125,
        "lane_rest_seconds": 0.02,
        "sprite_variant": "",
        "note_threshold": 0.62,
        "white_notes": True,
        "white_threshold": 0.62,
        "battle_notes": False,
        "battle_threshold": 0.62,
        "diamond_notes": False,
        "diamond_threshold": 0.95,
        "show_detections": False,
    },
    "console": {
        "keep_on_top": True,
    },
}


def load(file_path=SETTINGS_FILE):
    """settings.json laid over the defaults, one section at a time."""
    with open(file_path, "r") as fh:
        on_disk = json.load(fh)
    combined = copy.deepcopy(DEFAULTS)
    for group, entries in on_disk.items():
        if isinstance(entries, dict) and isinstance(combined.get(group), dict):
            combined[group].update(entries)
        else:
            combined[group] = entries
    return combined


def flag(val):
    """On/off settings can be real true/false or the words "true"/"false"."""
    if isinstance(val, str):
        return val.strip().lower() == "true"
    return bool(val)


def store_note_offset(ms_value, file_path=SETTINGS_FILE):
    """Put the tuned note timing into settings.json, leaving the rest of the file exactly as the user wrote it."""
    val = f"{ms_value:g}"
    with open(file_path, "r", newline="") as fh:
        content = fh.read()
    content, replaced = re.subn(r'("note_offset_ms"\s*:\s*)-?[\d.]+', lambda m: m.group(1) + val, content)
    if not replaced:
        # the setting isn't written down yet, so add it to the timing section properly
        parsed = json.loads(content)
        parsed.setdefault("timing", {})["note_offset_ms"] = float(val) if "." in val else int(val)
        content = json.dumps(parsed, indent=4) + "\n"
    with open(file_path, "w", newline="") as fh:
        fh.write(content)
