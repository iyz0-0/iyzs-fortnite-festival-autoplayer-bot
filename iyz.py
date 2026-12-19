"""iyz - a Fortnite Festival autoplayer.
Free software under the AGPL-3.0 licence, see LICENSE.

Start it with run.bat. This file sets everything up, then runs the loop that watches caps lock and the hotkeys.
"""

import os
import sys
import time
import queue
import ctypes
import threading
import keyboard
import win32api
import win32con
import win32gui
from colorama import Back, Fore, Style, just_fix_windows_console

import prefs
import library
import pathreader
from common import mmss, say_shift
from aligner import Aligner
from performer import Performer, plan_moves
from highway import Highway

WINDOW_TITLE = "iyz - Festival Autoplayer"
TIMER_MS = 1  # Windows timer resolution while iyz runs
VK_CAPITAL = 0x14  # virtual key code of caps lock

BANNER = [
    '    ______  _______      ___   __  ____________  ____  __    _____  ____________',
    '   /  _/\\ \\/ /__  /     /   | / / / /_  __/ __ \\/ __ \\/ /   /   \\ \\/ / ____/ __ \\',
    '   / /   \\  /  / /     / /| |/ / / / / / / / / / /_/ / /   / /| |\\  / __/ / /_/ /',
    ' _/ /    / /  / /__   / ___ / /_/ / / / / /_/ / ____/ /___/ ___ |/ / /___/ _, _/',
    '/___/   /_/  /____/  /_/  |_\\____/ /_/  \\____/_/   /_____/_/  |_/_/_____/_/ |_|',
]
BANNER_SHADES = [Fore.LIGHTMAGENTA_EX, Fore.MAGENTA, Fore.LIGHTBLUE_EX, Fore.BLUE, Fore.CYAN]


class Live:
    """What the threads share while iyz runs."""
    alive = False
    armed = False
    choosing = False  # a song is being chosen, so nothing should play
    now_playing = (None, None, [], [])  # chart, aligner, moves, move times. replaced in one go, so no thread ever sees half a song
    note_offset = 0.0  # seconds added to every chart note, minus plays sooner
    od_offset = 0.0  # extra seconds for overdrive on top of note_offset


def red_alert(message_text):
    print(Back.RED + Fore.WHITE + message_text + Back.RESET + Fore.RESET)


# ---- getting going ----

# work from this folder, so settings.json and the sprites are always found
HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
just_fix_windows_console()
windll = ctypes.windll

# ask for the true screen size rather than the one Windows display scaling pretends it is
try:
    windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    windll.user32.SetProcessDPIAware()

# 1 ms timer resolution so chart presses land on time, and threads swap more often than the usual 5 ms
windll.winmm.timeBeginPeriod(TIMER_MS)
sys.setswitchinterval(0.001)

os.system(f"title {WINDOW_TITLE}")
os.system("cls" if os.name == "nt" else "clear")

try:
    conf = prefs.load()
except Exception as err:
    red_alert(f"ERROR: settings.json could not be read. {str(err)}")
    sys.exit()

kcfg = conf["keys"]
tcfg = conf["timing"]
ccfg = conf["charts"]
scfg = conf["screen"]

scr_w, scr_h = windll.user32.GetSystemMetrics(0), windll.user32.GetSystemMetrics(1)

# keep this console above Fortnite
pinned = None
if prefs.flag(conf["console"]["keep_on_top"]):
    title_matches = []

    def match_title(win_handle, unused):
        if win32gui.GetWindowText(win_handle).find(WINDOW_TITLE) != -1:
            title_matches.append(win_handle)
    win32gui.EnumWindows(match_title, None)
    # the real console window wins; Windows Terminal can only be found by its title
    own_console = windll.kernel32.GetConsoleWindow()
    if own_console in title_matches:
        pinned = own_console
    elif title_matches:
        pinned = title_matches[0]
    if pinned:
        try:
            win32gui.SetWindowPos(pinned, win32con.HWND_TOPMOST, 0, 0, 0, 0, win32con.SWP_NOMOVE | win32con.SWP_NOSIZE)
        except Exception as err:
            red_alert(f"ERROR: couldn't keep the console on top ({str(err)}).")
            pinned = None
    else:
        red_alert("ERROR: couldn't find this console window to keep it on top.")

print()
for banner_row, tint in zip(BANNER, BANNER_SHADES):
    print(tint + banner_row)
print()
print(Style.RESET_ALL + Fore.LIGHTMAGENTA_EX + "Plays Fortnite Festival charts for you")
print("Made by isaac  |  build 1.0")
print("Free software under AGPL-3.0")
print("Charts from fnfpaths, path reading adapted from Festival OD Coach by Aknownthreat" + Fore.RESET)

# 4 lanes on Easy to Hard, 5 on Expert
if prefs.flag(scfg["ask_lane_count"]):
    lanes_in_use = None
    while lanes_in_use not in (4, 5):
        try:
            lanes_in_use = int(input("How many lanes? 4 for Easy to Hard, 5 for Expert: "))
        except ValueError:
            lanes_in_use = None
        if lanes_in_use not in (4, 5):
            red_alert("Please type 4 or 5")
else:
    lanes_in_use = int(scfg["lane_count"])
    if lanes_in_use not in (4, 5):
        red_alert("screen.lane_count in settings.json has to be 4 or 5")
        sys.exit()

lane_names = list(kcfg["lanes"]) + prefs.DEFAULTS["keys"]["lanes"][len(kcfg["lanes"]):]
lane_buttons = [str(button) for button in lane_names[:lanes_in_use]]
od_button = str(kcfg["overdrive"])

# every hotkey has to be a key the keyboard library knows, catch typos now rather than mid song
for key_name in ("pick_song", "first_note", "earlier", "later", "catch_up", "fall_back", "quit"):
    try:
        keyboard.key_to_scan_codes(str(kcfg[key_name]))
    except ValueError:
        red_alert(f"keys.{key_name} in settings.json isn't a key iyz recognises: {kcfg[key_name]!r}")
        sys.exit()

# printing from the busy threads goes through a queue, so a slow console can never delay a key press
print_queue = queue.Queue()


def post(text_line):
    print_queue.put(text_line)


def print_worker():
    while True:
        print(print_queue.get())


threading.Thread(target=print_worker, daemon=True).start()


def caps_lock_on():
    # bit 0 is the toggle state; the high bit only means the key is held down right now
    return (win32api.GetKeyState(VK_CAPITAL) & 1) == 1


# ---- charts ----
# once a chart is engaged it does the playing; the screen keeps it in time and covers for it when it isn't engaged

chart_mode = prefs.flag(ccfg["enabled"])
if chart_mode and lanes_in_use != 5:
    print(Fore.YELLOW + "Charts only exist for Expert (5 lanes), so this run reads the screen only" + Fore.RESET)
    chart_mode = False
song_list = library.catalog() if chart_mode else []
length_table = library.durations() if chart_mode else {}
if chart_mode and not song_list:
    print(Fore.YELLOW + "No song catalogue available, so this run reads the screen only" + Fore.RESET)
    chart_mode = False

shared = Live()
shared.note_offset = tcfg["note_offset_ms"] / 1000
shared.od_offset = tcfg["overdrive_offset_ms"] / 1000
last_part = str(ccfg["default_part"])


def choose_track():
    """Pick a song and part in the console and load its chart, ready to play."""
    global last_part
    picked = library.choose_song(song_list)
    if picked is None:
        if shared.now_playing[0] is not None:
            print(Fore.YELLOW + f"Sticking with {shared.now_playing[0]['title']}" + Fore.RESET)
        else:
            print(Fore.YELLOW + "No song chosen, reading the screen only for now. Press " + str.upper(kcfg["pick_song"]) + " to choose one later" + Fore.RESET)
        return
    part_id = library.choose_part(picked, last_part)
    if part_id is None:
        return
    last_part = part_id
    print(Fore.CYAN + "Loading the chart..." + Fore.RESET)
    try:
        loaded_chart = pathreader.open_chart(picked, part_id, length_table)
    except Exception as err:
        red_alert(f"ERROR: the chart couldn't be loaded. {str(err)}")
        return
    sync_obj = Aligner(loaded_chart, tcfg["match_window_ms"] / 1000)
    sync_obj.mark_live(time.perf_counter())
    schedule = plan_moves(loaded_chart, tcfg["key_hold_seconds"], prefs.flag(ccfg["auto_overdrive"]))
    shared.now_playing = (loaded_chart, sync_obj, schedule, [m[0] for m in schedule])

    sustained = sum(1 for entry in loaded_chart["notes"] if entry[2] > 0)
    print(Fore.GREEN + Style.BRIGHT + f"{loaded_chart['title']}  |  {library.PART_LABELS[part_id]}  |  Expert" + Style.RESET_ALL)
    print(f"{len(loaded_chart['notes'])} notes ({sustained} held) over {mmss(loaded_chart['duration'] or loaded_chart['last_end'])}")
    print(f"Overdrive route {loaded_chart['route']}: {len(loaded_chart['od_windows'])} activation spots found")
    # shown the way the in-game timer counts, so counting down whenever the song length is known
    for idx, (od_at, od_open, od_close) in enumerate(loaded_chart["od_windows"]):
        when_shown = loaded_chart["duration"] - od_at if loaded_chart["duration"] else od_at
        print(f"  #{idx + 1} at {mmss(when_shown)} on {loaded_chart['od_names'][idx]}")
    if not prefs.flag(ccfg["auto_overdrive"]):
        print(Fore.YELLOW + "charts.auto_overdrive is off, so overdrive is left to you" + Fore.RESET)
    print(Fore.YELLOW + "All set. Switch to Fortnite and turn caps lock on before the song begins" + Fore.RESET)


def save_note_offset():
    try:
        prefs.store_note_offset(round(shared.note_offset * 1000, 1))
        return True
    except Exception as err:
        post(Back.RED + Fore.WHITE + f"ERROR: the new timing couldn't be written to settings.json. {str(err)}" + Back.RESET + Fore.RESET)
        return False


if chart_mode:
    print(Fore.CYAN + Style.BRIGHT + "\nHow to play a song" + Style.RESET_ALL)
    print("  1. Choose the song and part below")
    print("  2. Turn caps lock on in Fortnite before the song begins")
    print(f"  3. iyz reads the screen until it lines up with the chart, or press {kcfg['first_note']} on your very first note to start it right away")
    print(Fore.CYAN + Style.BRIGHT + "Keys (they work with Fortnite focused)" + Style.RESET_ALL)
    print(f"  {kcfg['pick_song']}   Choose another song, then click this window to type")
    print(f"  {kcfg['first_note']}   Tap exactly as your first note hits the line, the chart plays every note from there")
    print(f"  {kcfg['earlier']}   Shift notes {tcfg['fine_step_ms']} ms earlier (saved). Use it mid song if you see Goods instead of Perfects")
    print(f"  {kcfg['later']}   Shift notes {tcfg['fine_step_ms']} ms later (saved), if you overshoot")
    print(f"  {kcfg['catch_up']}   Jump {tcfg['song_step_ms']} ms earlier for this song only, when it falls behind mid song")
    print(f"  {kcfg['fall_back']}   Jump {tcfg['song_step_ms']} ms later for this song only")
    print(f"  {str.upper(kcfg['quit'])}   Quit")
    print(f"Note timing: {say_shift(shared.note_offset)}. Adjust it with {kcfg['earlier']} and {kcfg['later']} during a song, it saves by itself")
    if shared.od_offset:
        print(f"Overdrive fires a further {say_shift(shared.od_offset)} (timing.overdrive_offset_ms)")
    choose_track()

print(Fore.GREEN + "Autoplay only runs while caps lock is ON. Caps lock right now: " + ("ON" if caps_lock_on() else "OFF"))
print(Fore.YELLOW + f"Screen: {scr_w}x{scr_h}" + Fore.RESET)
print(f"Running. Press {str.upper(kcfg['quit'])} to quit")

# ---- threads ----

screen_reader = Highway(conf, shared, lane_buttons, lanes_in_use, scr_w, scr_h, post)

shared.alive = True
shared.armed = caps_lock_on()

screen_reader.launch()
if chart_mode:
    Performer(shared, lane_buttons, od_button, post).launch()

overlay_win = None
if chart_mode and prefs.flag(ccfg["overlay"]):
    try:
        from hud import Hud
        overlay_win = Hud()
        overlay_win.set_click_through(shared.armed)
    except Exception as err:
        print(Fore.YELLOW + f"The overlay couldn't start: {str(err)}" + Fore.RESET)
        overlay_win = None


def hud_lines(moment):
    """(headline, footer, footer colour, headline colour) for the overlay."""
    loaded_chart, sync_obj, schedule, schedule_times = shared.now_playing
    if sync_obj is None:
        return ("-:--", f"{kcfg['pick_song']} = choose a song" if shared.armed else "caps lock is off", "muted", "muted")
    # Festival style timer, counting down from the song length like the one in game
    song_len = loaded_chart["duration"]
    if not sync_obj.engaged:
        footer_text = f"{kcfg['first_note']} on your first note" if shared.armed else "caps lock is off"
        return (mmss(song_len) if song_len else "-:--", footer_text, "muted", "bright" if song_len else "muted")
    song_pos = sync_obj.to_song(moment)
    clock_text = mmss(song_len - song_pos) if song_len else "-:--"
    if not shared.armed:
        return (clock_text, "caps lock is off", "muted", "bright")
    od_list = list(enumerate(loaded_chart["od_windows"])) if prefs.flag(ccfg["auto_overdrive"]) else []
    od_labels = loaded_chart["od_names"]
    od_lead = shared.note_offset + shared.od_offset
    for idx, (od_at, od_open, od_close) in od_list:
        if 0 <= song_pos - od_at - od_lead < 0.85:
            return (clock_text, f"OVERDRIVE  {od_labels[idx]}", "flash", "bright")
    upcoming_od = [(idx, od_at) for idx, (od_at, od_open, od_close) in od_list if od_at + od_lead > song_pos]
    if upcoming_od:
        idx, od_at = upcoming_od[0]
        # the overdrive line counts the same way as the timer, so the two always agree
        when_shown = song_len - od_at - od_lead if song_len else od_at + od_lead - song_pos
        return (clock_text, f"next OD {mmss(when_shown)}  {od_labels[idx]}", "gold", "bright")
    return (clock_text, "route complete" if od_list else "locked on", "ok", "bright")


toast = ("", 0.0)  # a short message that takes over the overlay's bottom line for a moment

key_state = {}


def tapped(button):
    """True once per press of key, not on every loop while it stays held."""
    is_down = keyboard.is_pressed(button)
    was_held = key_state.get(button, False)
    key_state[button] = is_down
    return is_down and not was_held


hud_updated = 0.0
tip_given = False
try:
    while not keyboard.is_pressed(kcfg["quit"]):
        moment = time.perf_counter()
        caps_now = caps_lock_on()
        if caps_now != shared.armed:
            shared.armed = caps_now
            if shared.now_playing[1] is not None and shared.armed:
                shared.now_playing[1].mark_live(moment)
            if overlay_win is not None:
                overlay_win.set_click_through(shared.armed)

        loaded_chart, sync_obj, schedule, schedule_times = shared.now_playing
        if sync_obj is not None:
            if sync_obj.try_engage(moment):
                post(Fore.GREEN + Style.BRIGHT + f"Locked onto {loaded_chart['title']} at {mmss(sync_obj.to_song(moment))}, the chart is playing now" + Style.RESET_ALL)
                if not tip_given:
                    tip_given = True
                    post(Fore.CYAN + f"Seeing Goods rather than Perfects? Tap {kcfg['earlier']} a few times mid song until they turn Perfect" + Fore.RESET)
            why = sync_obj.review(moment, shared.armed)
            if why:
                post(Fore.YELLOW + f"{why}, back to reading the screen until it lines up again" + Fore.RESET)
            for note_line in sync_obj.drain_notices():
                post(Fore.CYAN + note_line + Fore.RESET)

        if chart_mode and tapped(kcfg["pick_song"]):
            shared.choosing = True
            print(Fore.MAGENTA + Style.BRIGHT + "\nClick this window and type a song name (autoplay waits until you've chosen)" + Style.RESET_ALL)
            choose_track()
            shared.choosing = False
            if shared.now_playing[1] is not None:
                shared.now_playing[1].mark_live(time.perf_counter())
        if sync_obj is not None and tapped(kcfg["first_note"]):
            # this press is the first note, the chart plays everything after it. pressing again starts over from the first note
            sync_obj.anchor_first_note(time.perf_counter())
            post(Fore.GREEN + "First note marked, the chart takes it from here" + Fore.RESET)
            toast = ("first note set", moment + 1.5)
        for button, sign in ((kcfg["earlier"], -1), (kcfg["later"], 1)):
            if chart_mode and tapped(button):
                shared.note_offset += sign * tcfg["fine_step_ms"] / 1000
                stored = save_note_offset()
                said = say_shift(shared.note_offset)
                post(Fore.CYAN + f"Notes now land {said}" + (f" (saved as timing.note_offset_ms = {round(shared.note_offset * 1000, 1):g})" if stored else "") + Fore.RESET)
                toast = (f"notes {said}", moment + 1.5)
        for button, sign in ((kcfg["catch_up"], -1), (kcfg["fall_back"], 1)):
            if chart_mode and tapped(button):
                if sync_obj is None or not sync_obj.engaged:
                    post(Fore.YELLOW + f"Nothing to shift yet, press {kcfg['first_note']} on your first note first" + Fore.RESET)
                    continue
                net_shift = sync_obj.hand_nudge(sign * tcfg["song_step_ms"] / 1000)
                said = say_shift(net_shift)
                post(Fore.CYAN + f"This song now runs {said} (only for this song)" + Fore.RESET)
                toast = (f"this song {said}", moment + 1.5)

        if overlay_win is not None and moment - hud_updated > 0.05:
            hud_updated = moment
            headline_text, footer_text, small_colour, big_colour = hud_lines(moment)
            if moment < toast[1]:
                footer_text, small_colour = toast[0], "ok"
            overlay_win.display(headline_text, footer_text, small_colour, big_colour)
        time.sleep(0.005)
except KeyboardInterrupt:
    pass

# ---- shutting down ----
shared.alive = False
for button in [*lane_buttons, od_button]:
    keyboard.release(button)
screen_reader.halt()
if overlay_win is not None:
    overlay_win.shut()
if pinned:
    win32gui.SetWindowPos(pinned, win32con.HWND_NOTOPMOST, 0, 0, 0, 0, win32con.SWP_NOMOVE | win32con.SWP_NOSIZE)
windll.winmm.timeEndPeriod(TIMER_MS)

print(Fore.WHITE + Back.RED + "Quit key pressed, iyz is shutting down" + Fore.RESET + Back.RESET)
