"""Turns a CHOpt path picture from fnfpaths into a playable chart: notes, held notes,
tempo changes and where overdrive should go.

The way the picture is read is adapted from Festival OD Coach by Aknownthreat (GPL-3.0),
https://github.com/Aknownthreat/-fortnite-festival-overdrive-timer
"""

import os
import re
import math
import bisect
import urllib.parse
import cv2
import numpy as np
from colorama import Fore

from common import fetch, SAFE_IMAGE_NAME
from library import duration_of, CACHE_DIR

PICTURE_URL = "https://fnfpaths.github.io/paths/"
PICTURE_CACHE = os.path.join(CACHE_DIR, "paths")

# a route step reads like 2(+1)/3rd RY: the activation count, any extra, then which notes to activate on
STEP_PATTERN = re.compile(r"^\s*(\d+)(?:\(\+(\d+)\))?(?:/(.+))?\s*$")

# Picture geometry, matching CHOpt's src/image.cpp. On fnfpaths the first row box starts at y=218
# and each row box sits 154px below the one before it
PX_PER_BEAT = 60
ROW_LEFT = 31
BOX_HEIGHT = 61
FIRST_BOX_TOP = 218
BOX_SPACING = 154
LANE_SPACING = 15
FULL_ROW_BEATS = 16
MARKER_GREY = 160
MARKER_BAND = (-46, -28)  # rows above each box where the tempo marker is printed
SNAP_DIVISIONS = (1, 2, 3, 4, 6, 8, 12, 16, 24)  # beat fractions a note can land on, simplest first

# The digits CHOpt prints tempo numbers with (its 13px font). X is ink, - is background
DIGIT_GLYPHS = {
    '0': ('-XXX-', 'XX-XX', 'X---X', 'X---X', 'X---X', 'X---X', 'XX-XX', '-XXX-'),
    '1': ('-XX--', 'X-X--', '--X--', '--X--', '--X--', '--X--', '--X--', 'XXXXX'),
    '2': ('-XXX-', 'X---X', '----X', '----X', '---X-', '--X--', '-X---', 'XXXXX'),
    '3': ('-XXX-', 'X---X', '----X', '-XXX-', '----X', '----X', 'X---X', '-XXX-'),
    '4': ('----X-', '---XX-', '--X-X-', '-X--X-', 'X---X-', 'XXXXXX', '----X-', '----X-'),
    '5': ('XXXXX', 'X----', 'X----', 'XXXX-', '----X', '----X', '----X', 'XXXX-'),
    '6': ('--XXX', '-X---', 'X----', 'XXXX-', 'X---X', 'X---X', 'X---X', '-XXX-'),
    '7': ('XXXXX', '----X', '---X-', '---X-', '--X--', '--X--', '--X--', '-X---'),
    '8': ('-XXX-', 'X---X', 'X---X', '-XXX-', 'X---X', 'X---X', 'X---X', '-XXX-'),
    '9': ('-XXX-', 'X---X', 'X---X', 'X---X', '-XXXX', '----X', '---X-', 'XXX--'),
}

# Outline of an ordinary note
RING_GLYPH = (
    '---XXXXX---',
    '--X-----X--',
    '-X-------X-',
    'X---------X',
    'X---------X',
    'X---------X',
    'X---------X',
    'X---------X',
    '-X-------X-',
    '--X-----X--',
    '---XXXXX---',
)

# Outline of a note that belongs to an overdrive phrase
STAR_GLYPH = (
    '-----X-----',
    '-----X-----',
    '----X-X----',
    '----X-X----',
    'XXXXX-XXXXX',
    '-X-------X-',
    '--X-----X--',
    '---X---X---',
    '---X-X-X---',
    '--X-X-X-X--',
    '--XX---XX--',
    '--X-----X--',
)


def glyph_array(art):
    return np.array([[cell == "X" for cell in text_row] for text_row in art], dtype=np.float32)


DIGIT_SHAPES = {numeral: glyph_array(art) for numeral, art in DIGIT_GLYPHS.items()}
RING = glyph_array(RING_GLYPH)
STAR_SHAPE = glyph_array(STAR_GLYPH)


def locate_rows(img):
    """Each row box as (top y, first beat, last beat)."""
    blackish = img.max(axis=2) < 100  # black, including black seen through the see-through overlays
    strips = []
    beat_no = 0.0
    # the picture is FIRST_BOX_TOP + BOX_SPACING * (number of rows) pixels tall
    for n in range((img.shape[0] - FIRST_BOX_TOP) // BOX_SPACING):
        box_top = FIRST_BOX_TOP + BOX_SPACING * n
        cell = blackish[box_top : box_top + BOX_HEIGHT + 1, ROW_LEFT:]
        full_cols = np.flatnonzero(cell.mean(axis=0) >= 0.6)  # bar lines and the box's closing edge
        row_beats = full_cols[-1] / PX_PER_BEAT if full_cols.size else 0.0
        if row_beats <= 0:
            row_beats = float(FULL_ROW_BEATS)
        row_beats = round(row_beats * 24) / 24  # the edge is drawn on a whole pixel, row lengths sit on a 1/24 beat grid
        strips.append((box_top, beat_no, beat_no + row_beats))
        beat_no += row_beats
    if not strips:
        raise ValueError("The path picture has no chart rows in it")
    return strips


def read_bpm_markers(img, strips):
    """(beat, bpm) for every tempo marker printed above the rows."""
    got = []
    for box_top, row_first, row_last in strips:
        band_top, band_bottom = box_top + MARKER_BAND[0], box_top + MARKER_BAND[1]
        if band_top < 0:
            continue
        grey_mask = np.all(img[band_top:band_bottom] == MARKER_GREY, axis=2).astype(np.float32)
        # each marker starts with a quarter note: a 12px stem 4px right of its head, the head sits at the bottom
        uprights = np.flatnonzero(grey_mask[2:14].min(axis=0) > 0)
        note_heads = [int(x) - 4 for x in uprights if x >= 4 and grey_mask[12:14, x - 4 : x - 2].all()]
        if not note_heads:
            continue

        seen_digits = []
        bordered = np.pad(grey_mask, 1)
        for numeral, glyph in DIGIT_SHAPES.items():
            # compared with a blank frame round it, so one digit can't be found inside a bigger one
            sqdiff = cv2.matchTemplate(bordered, np.pad(glyph, 1), cv2.TM_SQDIFF)
            for x in np.nonzero(sqdiff < 0.5)[1]:
                seen_digits.append((int(x), numeral))
        seen_digits.sort()

        for n, note_head in enumerate(note_heads):
            stop = note_heads[n + 1] if n + 1 < len(note_heads) else note_head + 40
            digits_text = "".join(numeral for x, numeral in seen_digits if note_head + 10 <= x < min(stop, note_head + 40))
            if 2 <= len(digits_text) <= 3 and 20 <= int(digits_text) <= 600:
                got.append((row_first + (note_head - ROW_LEFT) / PX_PER_BEAT, float(digits_text)))
    got.sort()
    return got


def overdrive_spans(img, strips):
    """Beat ranges the path shades blue, which is where it activates overdrive."""
    ch_b = img[..., 0].astype(np.int16)
    ch_g = img[..., 1].astype(np.int16)
    ch_r = img[..., 2].astype(np.int16)
    # the shading is blue at a third opacity: (170,170,255) on white, (113,170,198) on top of green
    is_blue = (ch_b >= 180) & (ch_b - ch_r >= 50) & (ch_b - ch_g >= 20) & (ch_r >= 60)

    runs = []
    for box_top, row_first, row_last in strips:
        row_right = ROW_LEFT + int(round((row_last - row_first) * PX_PER_BEAT))
        blue_share = is_blue[box_top + 1 : box_top + BOX_HEIGHT - 1, ROW_LEFT : row_right + 1].mean(axis=0)
        on_cols = np.flatnonzero(blue_share >= 0.5)
        if on_cols.size == 0:
            continue
        # cut into separate runs, but step over the thin bar lines that show through the shading
        splits = np.flatnonzero(np.diff(on_cols) > 4)
        run_heads = np.concatenate(([on_cols[0]], on_cols[splits + 1]))
        run_tails = np.concatenate((on_cols[splits], [on_cols[-1]]))
        for lx, rx in zip(run_heads, run_tails):
            if rx - lx < 4:
                continue
            runs.append((snap_to_grid(row_first, ROW_LEFT + lx), min(row_last, row_first + (rx + 1) / PX_PER_BEAT)))

    merged_runs = []
    for run_start, run_end in sorted(runs):
        if merged_runs and run_start <= merged_runs[-1][1] + 0.1:  # the same span carrying on into the next row
            merged_runs[-1][1] = max(merged_runs[-1][1], run_end)
        else:
            merged_runs.append([run_start, run_end])
    return [(run_start, run_end) for run_start, run_end in merged_runs if run_end - run_start >= 0.25]


def snap_to_grid(row_origin, x):
    """CHOpt rounds positions down to a whole pixel, so the true beat is somewhere in that pixel.
    Pick the simplest beat fraction that falls inside it."""
    lo = (x - ROW_LEFT - 0.01) / PX_PER_BEAT
    hi = (x - ROW_LEFT + 1.01) / PX_PER_BEAT
    for div in SNAP_DIVISIONS:
        grid_pick = math.ceil(lo * div) / div
        if grid_pick <= hi:
            return row_origin + grid_pick
    return row_origin + (x - ROW_LEFT + 0.5) / PX_PER_BEAT


def locate_gems(img, strips):
    """Every note as (beat, lane, row number, x pixel)."""
    blackish = (img.max(axis=2) < 100).astype(np.float32)
    found_gems = []
    for row_idx, (box_top, row_first, row_last) in enumerate(strips):
        row_right = ROW_LEFT + int(round((row_last - row_first) * PX_PER_BEAT))
        for lane_no in range(5):
            lane_centre = box_top + LANE_SPACING * lane_no
            lane_slice = blackish[lane_centre - 7 : lane_centre + 8, ROW_LEFT - 7 : row_right + 8]
            # share of each outline that is inked when the outline is centred on the lane line
            ring_score = cv2.matchTemplate(lane_slice[2:13], RING, cv2.TM_CCORR)[0] / RING.sum()
            star_score = cv2.matchTemplate(lane_slice[1:13], STAR_SHAPE, cv2.TM_CCORR)[0] / STAR_SHAPE.sum()
            likeness = np.zeros(lane_slice.shape[1], dtype=np.float32)
            likeness[5 : 5 + ring_score.size] = ring_score
            likeness[5 : 5 + star_score.size] = np.maximum(likeness[5 : 5 + star_score.size], star_score)
            prev_x = -100
            for x in np.flatnonzero(likeness >= 0.85):
                if likeness[x] < likeness[max(0, x - 3) : x + 4].max() or x - prev_x < 4:
                    continue
                prev_x = x
                x = int(x) + ROW_LEFT - 7
                found_gems.append((snap_to_grid(row_first, x), lane_no, row_idx, x))
    return found_gems


def tail_end(img, strips, row_idx, x, lane_no):
    """The beat a held note lets go on, or None for an ordinary tap."""
    def tail_at(row_no, col):
        lane_y = strips[row_no][0] + LANE_SPACING * lane_no
        inner_px = (img[lane_y - 2, col].astype(np.int16), img[lane_y + 2, col].astype(np.int16))
        outer_px = (img[lane_y - 6, col].astype(np.int16), img[lane_y + 6, col].astype(np.int16))
        # a tail is a coloured bar 7px tall drawn over the lane line: coloured in the middle, different just outside
        if any(int(px.max()) - int(px.min()) < 70 for px in inner_px):
            return False
        return sum(int(np.abs(a - b).sum()) for a, b in zip(inner_px, outer_px)) >= 120

    row_no = row_idx
    col = x + 6  # first column past the note outline
    last_hit = None
    while row_no < len(strips):
        box_top, row_first, row_last = strips[row_no]
        row_right = ROW_LEFT + int(round((row_last - row_first) * PX_PER_BEAT))
        misses_in_row = 0
        while col <= row_right:
            if tail_at(row_no, col):
                last_hit = (row_no, col)
                misses_in_row = 0
            else:
                misses_in_row += 1
                if misses_in_row > 2:
                    break
            col += 1
        # a long tail wraps onto the start of the next row
        if last_hit is not None and last_hit[0] == row_no and last_hit[1] >= row_right - 1 and row_no + 1 < len(strips) and tail_at(row_no + 1, ROW_LEFT + 1):
            row_no += 1
            col = ROW_LEFT
            continue
        break

    if last_hit is None or (last_hit[0] == row_idx and last_hit[1] < x + 9):
        return None
    box_top, row_first, row_last = strips[last_hit[0]]
    return row_first + (last_hit[1] + 1 - ROW_LEFT) / PX_PER_BEAT


def beat_clock(bpm_map):
    """A function turning a beat number into seconds from the start, following every tempo change."""
    change_beats, opens_at, change_bpms = [], [], []
    running_secs = 0.0
    for n, (beat_no, tempo_value) in enumerate(bpm_map):
        if n:
            running_secs += (beat_no - change_beats[-1]) * 60.0 / change_bpms[-1]
        change_beats.append(beat_no)
        opens_at.append(running_secs)
        change_bpms.append(tempo_value)

    def to_secs(beat_no):
        n = max(0, bisect.bisect_right(change_beats, beat_no) - 1)
        return opens_at[n] + (beat_no - change_beats[n]) * 60.0 / change_bpms[n]
    return to_secs


def decode_path_image(png_data):
    """The full chart from one path picture's bytes."""
    img = cv2.imdecode(np.frombuffer(png_data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("The path picture couldn't be opened")
    strips = locate_rows(img)
    bpm_map = read_bpm_markers(img, strips)
    if not bpm_map:
        raise ValueError("No tempo markers could be read from the path picture")
    if bpm_map[0][0] > 1e-6:
        bpm_map.insert(0, (0.0, bpm_map[0][1]))
    to_secs = beat_clock(bpm_map)

    gem_list = []
    onset_set = set()
    for beat_no, lane_no, row_idx, x in locate_gems(img, strips):
        tail_beat = tail_end(img, strips, row_idx, x, lane_no)
        onset_s = float(to_secs(beat_no))
        sustain_s = float(to_secs(tail_beat)) - onset_s if tail_beat is not None else 0.0
        gem_list.append((onset_s, lane_no, max(0.0, sustain_s)))
        onset_set.add(beat_no)
    if not gem_list:
        raise ValueError("The path picture has no notes in it")
    gem_list.sort()
    onset_set = sorted(onset_set)

    # the blue starts one note before the first overdrive note, so the activation has to land between those two
    windows = []
    for run_start, run_end in overdrive_spans(img, strips):
        n = bisect.bisect_right(onset_set, run_start + 1.5 / PX_PER_BEAT)
        if n >= len(onset_set):
            continue
        od_open = float(to_secs(run_start))
        od_close = float(to_secs(onset_set[n]))
        windows.append(((od_open + od_close) / 2, od_open, od_close))

    return {
        "notes": gem_list,
        "od_windows": windows,
        "last_end": max(onset_s + sustain_s for onset_s, lane_no, sustain_s in gem_list),
        "bpm_map": bpm_map,
    }


def open_chart(chosen_song, part, length_table=None):
    """Download (or reuse the saved copy of) a song's path picture and read the chart out of it."""
    img_name = chosen_song["parts"][part]["image"]
    if not SAFE_IMAGE_NAME.match(img_name):
        raise ValueError(f"Refusing an odd path picture name: {img_name}")
    cache_file = os.path.join(PICTURE_CACHE, img_name)
    try:
        png_data = fetch(PICTURE_URL + urllib.parse.quote(img_name))
        os.makedirs(PICTURE_CACHE, exist_ok=True)
        with open(cache_file, "wb") as fh:
            fh.write(png_data)
    except Exception as err:
        if not os.path.isfile(cache_file):
            raise
        print(Fore.YELLOW + f"Couldn't download the path picture ({str(err)}), reading the saved copy" + Fore.RESET)
        with open(cache_file, "rb") as fh:
            png_data = fh.read()
    result = decode_path_image(png_data)
    result["title"] = chosen_song["title"]
    result["part"] = part
    result["route"] = chosen_song["parts"][part]["route"]
    result["duration"] = duration_of(chosen_song, length_table or {})

    # the route text names the notes to activate on. it's only used when its step count matches the blue spans found
    stages = [stage.strip() for stage in result["route"].split(",") if stage.strip()]
    result["od_names"] = []
    for n in range(len(result["od_windows"])):
        if len(stages) != len(result["od_windows"]):
            result["od_names"].append(f"spot {n + 1}")
            continue
        step_match = STEP_PATTERN.match(stages[n])
        result["od_names"].append((step_match.group(3) or "NN").strip() if step_match else stages[n])
    return result
