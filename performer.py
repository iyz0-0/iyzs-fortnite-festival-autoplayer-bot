"""Plays a chart: turns its notes into timed key downs and key ups and sends them at the right moment."""

import time
import bisect
import threading
import keyboard
from colorama import Style, Fore

# kinds of scheduled move
PRESS, LIFT, OD_DOWN, OD_UP = "press", "lift", "od_down", "od_up"


def plan_moves(song_chart, hold_for, od_enabled):
    """Every key down and key up for the chart as (song time, order, kind, lane), in playing order."""
    schedule = []
    for ln in range(5):
        lane_notes_only = [entry for entry in song_chart["notes"] if entry[1] == ln]
        for idx, (onset, its_lane, sustain_s) in enumerate(lane_notes_only):
            release_at = onset + max(hold_for, sustain_s)
            if idx + 1 < len(lane_notes_only):
                # come up just before the lane's next note, so the game sees a fresh press
                release_at = min(release_at, lane_notes_only[idx + 1][0] - 0.01)
            schedule.append((onset, 1, PRESS, ln))
            schedule.append((max(release_at, onset + 0.005), 0, LIFT, ln))
    if od_enabled:
        for at_s, od_open, od_close in song_chart["od_windows"]:
            schedule.append((at_s, 1, OD_DOWN, None))
            schedule.append((at_s + hold_for, 0, OD_UP, None))
    # at the same moment a key up goes before a key down
    schedule.sort(key=lambda m: (m[0], m[1]))
    return schedule


class Performer:
    """Background thread that sends the planned moves whenever a chart is engaged and autoplay is on."""

    def __init__(self, shared, lane_buttons, od_button, post):
        self.shared = shared
        self.lane_buttons = lane_buttons
        self.od_button = od_button
        self.post = post

    def launch(self):
        threading.Thread(target=self.play_loop, daemon=True).start()

    def play_loop(self):
        shared = self.shared
        keys_down = set()
        od_pressed = False
        tracking = None
        idx = 0
        while shared.alive:
            song_chart, aligner, schedule, schedule_times = shared.now_playing
            if aligner is None or not aligner.engaged or not shared.armed or shared.choosing or tracking is None or tracking != (aligner, aligner.generation):
                # the chart stopped or jumped, so let go of every key first
                for ln in keys_down:
                    keyboard.release(self.lane_buttons[ln])
                keys_down.clear()
                if od_pressed:
                    keyboard.release(self.od_button)
                    od_pressed = False
                if aligner is None or not aligner.engaged or not shared.armed or shared.choosing:
                    tracking = None
                    time.sleep(0.005)
                    continue
                tracking = (aligner, aligner.generation)
                resume_from = aligner.to_song(time.perf_counter()) - shared.note_offset + 0.005
                # straight after a first-note sync the first note's moment has only just gone by, so still play it
                if aligner.replay_floor is not None and resume_from - aligner.replay_floor < 0.25:
                    resume_from = min(resume_from, aligner.replay_floor)
                idx = bisect.bisect_left(schedule_times, resume_from)

            if idx >= len(schedule):
                time.sleep(0.01)
                continue
            at_s, rank, move_type, ln = schedule[idx]
            fire_at = aligner.to_wall(at_s) + shared.note_offset + (shared.od_offset if move_type in (OD_DOWN, OD_UP) else 0)
            left_s = fire_at - time.perf_counter()
            if left_s > 0.002:
                time.sleep(min(left_s - 0.0015, 0.01))
                continue
            while time.perf_counter() < fire_at:
                pass
            late_by = time.perf_counter() - fire_at

            if move_type == PRESS:
                # much too late counts as a miss anyway, and pressing would bleed into the next note
                if late_by < 0.05:
                    keyboard.press(self.lane_buttons[ln])
                    keys_down.add(ln)
                    self.post(Fore.GREEN + f"{time.time()}: chart hit {str.capitalize(self.lane_buttons[ln])}" + Fore.RESET)
            elif move_type == LIFT:
                if ln in keys_down:
                    keyboard.release(self.lane_buttons[ln])
                    keys_down.discard(ln)
            elif move_type == OD_DOWN:
                if late_by < 0.1:
                    keyboard.press(self.od_button)
                    od_pressed = True
                    self.post(Fore.MAGENTA + Style.BRIGHT + f"{time.time()}: overdrive fired" + Style.RESET_ALL)
            elif move_type == OD_UP:
                if od_pressed:
                    keyboard.release(self.od_button)
                    od_pressed = False
            idx += 1
