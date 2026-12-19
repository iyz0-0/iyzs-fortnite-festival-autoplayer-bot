"""The song catalogue: which songs fnfpaths has charts for, how long each one runs,
and the console pickers for choosing a song and a part."""

import os
import re
import sys
import json
import time
import unicodedata
import msvcrt
from colorama import Style, Fore

from common import fetch, SAFE_IMAGE_NAME

CATALOG_URL = "https://fnfpaths.github.io/fnfp.js"
EPIC_TRACKS_URL = "https://fortnitecontent-website-prod07.ol.epicgames.com/content/api/pages/fortnite-game/spark-tracks"
CACHE_DIR = "cache"
CATALOG_CACHE = os.path.join(CACHE_DIR, "catalog.json")
DURATION_CACHE = os.path.join(CACHE_DIR, "durations.json")
REFRESH_AFTER = 12 * 60 * 60  # a saved list older than this gets downloaded again

# fnfp.js marks each part with a one letter prefix. careful: "m" is plain bass and "b" is pro bass
PART_PREFIXES = {"d": "drums", "l": "lead", "m": "bass", "v": "vocals", "g": "pro_lead", "b": "pro_bass"}
PART_LABELS = {"drums": "Drums", "lead": "Lead", "bass": "Bass", "vocals": "Vocals", "pro_lead": "Pro Lead", "pro_bass": "Pro Bass"}

# one song in fnfp.js looks like  { value: "Song name", data: { ... } }
ENTRY_PATTERN = re.compile(r'\{\s*value\s*:\s*"([^"]+)"\s*,\s*data\s*:\s*\{(.*?)\}', re.DOTALL)


def read_field(inner, lookup):
    got = re.search(rf'\b{lookup}\s*:\s*"([^"]*)"', inner)
    return got.group(1).replace("'", "").strip() if got else ""


def fetch_catalog():
    """Every song on fnfpaths that has at least one usable path picture, sorted by title."""
    js_text = fetch(CATALOG_URL, 90).decode("utf-8", errors="replace")
    catalog = []
    seen_titles = set()
    for chunk in ENTRY_PATTERN.finditer(js_text):
        song_name = chunk.group(1).strip()
        inner = chunk.group(2)
        if song_name.lower() in seen_titles:
            continue
        by_part = {}
        for letter, part_id in PART_PREFIXES.items():
            route = read_field(inner, f"{letter}path")
            picture = read_field(inner, f"{letter}_image")
            if route and SAFE_IMAGE_NAME.match(picture):
                by_part[part_id] = {"route": route, "image": picture}
        if not by_part:
            continue
        seen_titles.add(song_name.lower())
        catalog.append({"title": song_name, "alias": read_field(inner, "shortname"), "parts": by_part})
    catalog.sort(key=lambda item: item["title"].lower())
    return catalog


def fetch_durations():
    """Song lengths from Epic's public track list, so the overlay timer can count down like the game's."""
    listing = json.loads(fetch(EPIC_TRACKS_URL, 90).decode("utf-8", errors="replace"))
    durations = {}
    for lookup, val in listing.items():
        info = val.get("track") if isinstance(val, dict) else None
        if not isinstance(info, dict) or not isinstance(info.get("dn"), (int, float)) or info["dn"] <= 0:
            continue
        song_name = str(info.get("tt") or "").strip().lower()
        singer = str(info.get("an") or "").strip().lower()
        durations[str(info.get("sn") or lookup).strip().lower()] = info["dn"]
        if song_name and singer:
            durations[f"{song_name} by {singer}"] = info["dn"]
        if song_name:
            durations.setdefault(song_name, info["dn"])
    return durations


def cached_or_fresh(cache_path, getter, what):
    """A recent saved copy if there is one, otherwise download it. An old copy beats nothing if the download fails."""
    old_copy = None
    try:
        with open(cache_path, "r", encoding="utf-8") as fh:
            old_copy = json.load(fh)
        if time.time() - os.path.getmtime(cache_path) < REFRESH_AFTER:
            return old_copy
    except Exception:
        pass

    try:
        print(Fore.CYAN + f"Fetching {what}..." + Fore.RESET)
        new_copy = getter()
        if new_copy:
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(cache_path, "w", encoding="utf-8") as fh:
                json.dump(new_copy, fh, indent=2, ensure_ascii=False)
            return new_copy
        print(Fore.RED + f"Empty reply when fetching {what}" + Fore.RESET)
    except Exception as err:
        print(Fore.RED + f"Fetching {what} failed: {str(err)}" + Fore.RESET)
    if old_copy:
        print(Fore.YELLOW + "Carrying on with the copy saved last time" + Fore.RESET)
    return old_copy


def catalog():
    return cached_or_fresh(CATALOG_CACHE, fetch_catalog, "the fnfpaths song catalogue") or []


def durations():
    return cached_or_fresh(DURATION_CACHE, fetch_durations, "song durations from Epic") or {}


def duration_of(item, table):
    """Song length in seconds, or None if Epic's list doesn't have it."""
    song_name = item["title"].strip().lower()
    for lookup in (song_name, str(item.get("alias") or "").strip().lower(), song_name.split(" by ", 1)[0].strip()):
        if lookup and lookup in table:
            return float(table[lookup])
    return None


# Choosing a song in the console

def simplify(raw):
    """Lowercase with accents removed, so typing "get busy" still finds "Gët Busy"."""
    parts_of = unicodedata.normalize("NFKD", raw.strip().lower())
    return "".join(keypress for keypress in parts_of if not unicodedata.combining(keypress))


def search_catalog(catalog, needle):
    """Exact title first, then titles that begin with it, then titles that contain it anywhere."""
    needle = simplify(needle)
    if not needle:
        return []
    whole_hits = [item for item in catalog if simplify(item["title"]) == needle]
    if whole_hits:
        return whole_hits
    leading = [item for item in catalog if simplify(item["title"]).startswith(needle)]
    if leading:
        return leading
    return [item for item in catalog if needle in simplify(item["title"])]


def shared_start(titles):
    """The longest piece every title begins with, ignoring case."""
    if not titles:
        return ""
    common_start = titles[0]
    for song_name in titles[1:]:
        while not song_name.lower().startswith(common_start.lower()):
            common_start = common_start[:-1]
            if not common_start:
                return ""
    return common_start


def choose_song(catalog):
    """Live search box in the console. Returns the chosen song, or None if skipped."""
    # anything typed before the picker opened would end up in the search, so drop it
    while msvcrt.kbhit():
        msvcrt.getwch()

    print(Fore.MAGENTA + Style.BRIGHT + "\nChoose a song" + Style.RESET_ALL)
    print("Type to search  |  Tab completes  |  Up/Down move  |  Enter picks  |  Esc skips and just reads the screen")
    print()

    needle = ""
    pick = 0
    drawn_rows = 0

    def wipe():
        nonlocal drawn_rows
        if drawn_rows > 0:
            sys.stdout.write(f"\033[{drawn_rows}A\033[J")
            drawn_rows = 0

    def draw():
        nonlocal pick, drawn_rows
        wipe()
        shortlist = search_catalog(catalog, needle)[:10]
        if pick >= len(shortlist):
            pick = max(0, len(shortlist) - 1)
        suggestion = Fore.CYAN + f"  => {shortlist[pick]['title']}" + Style.RESET_ALL if shortlist else ""
        print(Fore.WHITE + "Search: " + Style.RESET_ALL + needle + suggestion)
        drawn_rows = 1
        if not needle:
            print(Fore.YELLOW + "  (type part of a song name)" + Style.RESET_ALL)
            drawn_rows += 1
        elif not shortlist:
            print(Fore.RED + "  nothing found" + Style.RESET_ALL)
            drawn_rows += 1
        else:
            for slot, item in enumerate(shortlist):
                if slot == pick:
                    print(Fore.GREEN + Style.BRIGHT + f"  >> {slot + 1}. {item['title']}" + Style.RESET_ALL)
                else:
                    print(f"     {slot + 1}. {item['title']}")
                drawn_rows += 1
        sys.stdout.flush()
        return shortlist

    shortlist = draw()
    while True:
        keypress = msvcrt.getwch()
        if keypress in ("\r", "\n"):
            wipe()
            if not needle.strip():
                return None
            if shortlist:
                print(Fore.GREEN + f"Chosen: {shortlist[pick]['title']}" + Style.RESET_ALL)
                return shortlist[pick]
            print(Fore.RED + "Nothing matches that yet" + Style.RESET_ALL)
            shortlist = draw()
        elif keypress == "\x1b":
            wipe()
            return None
        elif keypress == "\t":
            if not shortlist:
                continue
            if len(shortlist) == 1:
                needle = shortlist[0]["title"]
            else:
                common_start = shared_start([item["title"] for item in shortlist])
                needle = common_start if len(common_start) > len(needle) else shortlist[pick]["title"]
            pick = 0
            shortlist = draw()
        elif keypress in ("\x08", "\x7f"):
            needle = needle[:-1]
            pick = 0
            shortlist = draw()
        elif keypress in ("\x00", "\xe0"):
            pad_key = msvcrt.getwch()
            if shortlist and pad_key == "H":
                pick = (pick - 1) % len(shortlist)
                shortlist = draw()
            elif shortlist and pad_key == "P":
                pick = (pick + 1) % len(shortlist)
                shortlist = draw()
        elif keypress.isprintable():
            needle += keypress
            pick = 0
            shortlist = draw()


def choose_part(item, fallback):
    """Number keys pick a part, Enter keeps the preferred one, Esc backs out with None."""
    available_parts = [part_id for part_id in PART_LABELS if part_id in item["parts"]]
    if not available_parts:
        print(Fore.RED + "This song has no charts" + Fore.RESET)
        return None
    if fallback not in available_parts:
        fallback = available_parts[0]
    print("Part: " + "  ".join(
        (Fore.GREEN + Style.BRIGHT if part_id == fallback else "") + f"{slot + 1}) {PART_LABELS[part_id]}" + Style.RESET_ALL
        for slot, part_id in enumerate(available_parts)
    ) + f"   (Enter for {PART_LABELS[fallback]}, Esc to cancel)")
    while True:
        keypress = msvcrt.getwch()
        if keypress in ("\r", "\n"):
            return fallback
        if keypress == "\x1b":
            return None
        if keypress.isdigit() and 1 <= int(keypress) <= len(available_parts):
            return available_parts[int(keypress) - 1]
