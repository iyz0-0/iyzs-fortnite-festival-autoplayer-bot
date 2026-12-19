"""Watches the bottom of the note highway. Every note it spots goes to the aligner, and until a chart
is engaged it also plays the notes itself, straight off the screen."""

import os
import sys
import time
import threading
import keyboard
import cv2
import numpy as np
import bettercam
from colorama import Fore, Back

from prefs import flag

SPRITE_DIR = "sprites"

# Capture box measured at 1080p, scaled for other screen heights
BOX_WIDTH_4_LANES = 555
BOX_WIDTH_5_LANES = 696
BOX_HEIGHT = 180
BOX_LIFT = 190  # distance from the bottom of the screen to the bottom of the box, bigger looks higher up


def _trim(num, dp=0):
    ratio = 10 ** dp
    return int(num * ratio) / ratio


class Highway:
    def __init__(self, cfg, shared, lane_buttons, lane_total, scr_w, scr_h, post):
        self.shared = shared
        self.lane_buttons = lane_buttons
        self.lane_total = lane_total
        self.scr_w = scr_w
        self.scr_h = scr_h
        self.post = post
        scr = cfg["screen"]
        self.variant = scr["sprite_variant"]
        self.hold_time = cfg["timing"]["key_hold_seconds"]
        self.rest = scr["lane_rest_seconds"]
        self.verbose = flag(scr["show_detections"])

        # sprite folders for this screen height first, then the nearest heights
        self.sprite_heights = sorted(
            (int(dir_name[:-1]) for dir_name in os.listdir(SPRITE_DIR)
             if dir_name.endswith("p") and dir_name[:-1].isdigit() and os.path.isdir(os.path.join(SPRITE_DIR, dir_name))),
            key=lambda h_px: (h_px != scr_h, abs(h_px - scr_h))
        )

        # where on screen to look
        w_px = BOX_WIDTH_4_LANES if lane_total == 4 else BOX_WIDTH_5_LANES
        h_px = BOX_HEIGHT
        raise_px = BOX_LIFT
        scale_down = 1080 / scr_h
        self.press_line = int(scr["press_line_px"] // scale_down)
        if scale_down != 1:
            w_px = int(w_px // scale_down)
            h_px = int(h_px // scale_down)
            raise_px = int(raise_px // scale_down)
        # the Festival highway sits a touch right of centre, hence the small extra push to the right
        left_x = int(((scr_w - w_px) // 2) + (8 // scale_down) if lane_total == 5 else ((scr_w - w_px) // 2) + 1)
        top_y = (scr_h - h_px) - raise_px
        self.capture_area = (left_x, top_y, left_x + w_px, top_y + h_px)
        self.capture_area_height = h_px
        self.lane_width = w_px // lane_total

        base_sprite = self.load_sprite("note")
        if base_sprite is None:
            print(Back.RED + Fore.WHITE + "ERROR: no note sprite in the sprites folder. One is needed before iyz can start." + Back.RESET + Fore.RESET)
            sys.exit()
        self.sprites = [(base_sprite, scr["note_threshold"])]
        for stem_name, toggle, min_match in (
            ("note_white", "white_notes", "white_threshold"),
            ("note_battle", "battle_notes", "battle_threshold"),
            ("note_diamond", "diamond_notes", "diamond_threshold"),
        ):
            if flag(scr[toggle]):
                spr = self.load_sprite(stem_name)
                if spr is None:
                    print(Fore.YELLOW + f"No {stem_name} sprite found, so screen.{toggle} is switched off" + Fore.RESET)
                else:
                    self.sprites.append((spr, scr[min_match]))

        self.camera = bettercam.create(output_color="GRAY", max_buffer_len=64)
        self.camera.start(region=self.capture_area, target_fps=scr["capture_rate"])

        self.lane_taken = [False] * lane_total
        self.lane_guard = threading.Lock()
        self.last_seen_at = [0.0] * 5
        self.seen_guard = threading.Lock()

        # newest frame, shared out to one detection thread per sprite
        self.frame_ready = threading.Condition()
        self.frame = None
        self.frame_at = 0.0
        self.frame_count = 0

    def load_sprite(self, stem_name):
        """A sprite as greyscale, resized when it was made for a different screen height."""
        for made_for in self.sprite_heights:
            for file_name in (f"{stem_name}{self.variant}.png", f"{stem_name}.png"):
                file_path = os.path.join(SPRITE_DIR, f"{made_for}p", file_name)
                if not os.path.isfile(file_path):
                    continue
                spr = cv2.imread(file_path, cv2.IMREAD_GRAYSCALE)
                if spr is None:
                    continue
                if file_name != f"{stem_name}{self.variant}.png":
                    print(Fore.YELLOW + f"{stem_name}{self.variant}.png is missing, falling back to {stem_name}.png" + Fore.RESET)
                if made_for != self.scr_h:
                    ratio = self.scr_h / made_for
                    spr = cv2.resize(spr, None, fx=ratio, fy=ratio, interpolation=cv2.INTER_AREA if ratio < 1 else cv2.INTER_LINEAR)
                    print(Fore.YELLOW + f"No {self.scr_h}p {stem_name} sprite, resizing the {made_for}p one (the match thresholds may need tuning)" + Fore.RESET)
                return spr.astype(np.uint8)
        return None

    def launch(self):
        threading.Thread(target=self.capture, daemon=True).start()
        for spr, min_match in self.sprites:
            threading.Thread(target=self.detect, args=(spr, min_match), daemon=True).start()

    def halt(self):
        self.camera.stop()

    # Pressing straight off the screen

    def tap(self, ln):
        button = self.lane_buttons[ln]
        self.post(Fore.GREEN + f"{time.time()}: screen hit {str.capitalize(button)}" + Fore.RESET)
        keyboard.press(button)
        time.sleep(self.hold_time)
        keyboard.release(button)
        # short rest before this lane can fire again
        time.sleep(self.rest)
        self.lane_taken[ln] = False

    def claim_and_tap(self, ln):
        # the lane is taken at once, or every frame the note is still visible would start another press
        with self.lane_guard:
            if self.lane_taken[ln]:
                if self.verbose:
                    self.post(Fore.RED + f"Lane {str.capitalize(self.lane_buttons[ln])} is still resting, not pressing it again" + Fore.RESET)
                return
            self.lane_taken[ln] = True
        threading.Thread(target=self.tap, args=(ln,), daemon=True).start()

    def report(self, ln, grabbed_at):
        with self.seen_guard:
            prev_seen = self.last_seen_at[ln]
            self.last_seen_at[ln] = max(prev_seen, grabbed_at)
        sync_obj = self.shared.now_playing[1]
        # only the first frame a note appears in counts, that is the moment it reached the press line
        if sync_obj is not None and grabbed_at - prev_seen > 0.035:
            sync_obj.note_spotted(grabbed_at, ln)

    def handle(self, rects, match_map, search_top, grabbed_at):
        sync_obj = self.shared.now_playing[1]
        chart_playing = sync_obj is not None and sync_obj.engaged
        for (x, y, w, h) in rects:
            mid = (x + (w // 2), y + (h // 2))
            ln = min(mid[0] // self.lane_width, self.lane_total - 1)
            if mid[1] >= self.press_line:
                self.report(ln, grabbed_at)
                # with a chart engaged the chart does the pressing, the screen only keeps it in time
                if not chart_playing:
                    self.claim_and_tap(ln)

            if self.verbose:
                self.post(f"Note in lane {str.capitalize(self.lane_buttons[ln])}, match {_trim(match_map[min(y - search_top, match_map.shape[0] - 1)][x], 2)}")

    def scan(self, img, grabbed_at, spr, min_match, search_top):
        # notes only ever get pressed near the bottom, so only that part is searched. much quicker
        match_map = cv2.matchTemplate(img[search_top:], spr, cv2.TM_CCOEFF_NORMED)
        hits_at = np.where(match_map >= min_match)

        rects = []
        for xy in zip(*hits_at[::-1]):
            rect = (int(xy[0]), int(xy[1]) + search_top, int(spr.shape[1]), int(spr.shape[0]))
            # groupRectangles drops any box that stands alone, so each one goes in twice
            rects.append(rect)
            rects.append(rect)
        rects, unused_weights = cv2.groupRectangles(rects, 1, 0.2)

        self.handle(rects, match_map, search_top, grabbed_at)

    # Threads

    def capture(self):
        while self.shared.alive:
            img = self.camera.get_latest_frame()
            grabbed_at = time.perf_counter()
            if img is None:
                continue
            with self.frame_ready:
                self.frame = img
                self.frame_at = grabbed_at
                self.frame_count += 1
                self.frame_ready.notify_all()

    def detect(self, spr, min_match):
        # each detection thread always takes the newest frame, so a slow one never builds up a backlog
        search_top = max(0, min(self.press_line - spr.shape[0] // 2 - 4, self.capture_area_height - spr.shape[0]))
        done_count = 0
        while self.shared.alive:
            with self.frame_ready:
                if self.frame_count == done_count:
                    self.frame_ready.wait(0.1)
                if self.frame_count == done_count:
                    continue
                img, grabbed_at, done_count = self.frame, self.frame_at, self.frame_count
            if self.shared.armed and not self.shared.choosing:
                self.scan(img, grabbed_at, spr, min_match, search_top)
