"""Small always-on-top display with the song timer and the next overdrive. Clicks go straight
through it while caps lock is on, and it never takes focus away from Fortnite.

Adapted from the Festival OD Coach overlay by Aknownthreat (GPL-3.0).
"""

import os
import gc
import json
import queue
import threading
import time
import tkinter as tk
import tkinter.font as tk_fonts
import win32api
import win32con
import win32gui

CUTOUT = "#ff00ff"  # pixels in exactly this colour are see-through
PALETTE = {
    "bright": "#ffffff",
    "muted": "#c8c8d0",
    "gold": "#f5c542",
    "flash": "#ffe566",
    "ok": "#7dff9a",
}
SPOT_FILE = os.path.join("cache", "hud.json")
HUD_FONT = "Segoe UI Semibold"

# extended window style bits
STYLE_SLOT = -20
LAYERED = 0x00080000
CLICK_THROUGH = 0x00000020
NO_TASKBAR = 0x00000080
NO_FOCUS = 0x08000000


def restore_spot(w_px, h_px):
    """Where the display was last left, kept on screen. Top right corner the first time."""
    scr_w = win32api.GetSystemMetrics(0)
    scr_h = win32api.GetSystemMetrics(1)
    try:
        with open(SPOT_FILE, "r") as fh:
            saved_spot = json.load(fh)
        px = max(0, min(scr_w - w_px, int(saved_spot["x"])))
        py = max(0, min(scr_h - h_px, int(saved_spot["y"])))
        return px, py
    except Exception:
        return scr_w - w_px - 28, 28


def remember_spot(px, py):
    try:
        os.makedirs("cache", exist_ok=True)
        with open(SPOT_FILE, "w") as fh:
            json.dump({"x": px, "y": py}, fh)
    except Exception:
        pass


def set_window_flags(win_handle, passthrough):
    style_bits = win32gui.GetWindowLong(win_handle, STYLE_SLOT)
    style_bits |= LAYERED | NO_TASKBAR | NO_FOCUS | win32con.WS_EX_TOPMOST
    if passthrough:
        style_bits |= CLICK_THROUGH
    else:
        style_bits &= ~CLICK_THROUGH
    win32gui.SetWindowLong(win_handle, STYLE_SLOT, style_bits)
    win32gui.SetWindowPos(win_handle, win32con.HWND_TOPMOST, 0, 0, 0, 0, win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE)


class Hud:
    """Runs on its own thread, because Tk wants a thread to itself. Click through while caps lock is on,
    draggable while it's off."""

    def __init__(self):
        self.inbox = queue.Queue(maxsize=8)
        self.closing = False
        self.win_handle = None
        self.up = threading.Event()
        self.worker = threading.Thread(target=self.tk_loop, daemon=True, name="iyz-hud")
        self.worker.start()
        self.up.wait(timeout=3.0)

    def post(self, packet):
        if self.closing:
            return
        # only the latest message matters, so stale ones are dropped when Tk falls behind
        while self.inbox.full():
            try:
                self.inbox.get_nowait()
            except queue.Empty:
                break
        try:
            self.inbox.put_nowait(packet)
        except queue.Full:
            pass

    def display(self, big_label, small_label, small_colour="muted", big_colour="bright"):
        self.post(("text", big_label, small_label, small_colour, big_colour))

    def set_click_through(self, enable):
        self.post(("click_through", bool(enable)))

    def shut(self):
        self.closing = True
        self.worker.join(timeout=1.0)

    def tk_loop(self):
        window = tk.Tk()
        window.withdraw()
        window.title("iyz HUD")
        window.overrideredirect(True)
        window.configure(bg=CUTOUT)
        window.attributes("-topmost", True)
        window.attributes("-transparentcolor", CUTOUT)

        w_px, h_px = 280, 96
        px, py = restore_spot(w_px, h_px)
        window.geometry(f"{w_px}x{h_px}+{px}+{py}")

        try:
            title_font = tk_fonts.Font(family=HUD_FONT, size=32)
            caption_font = tk_fonts.Font(family=HUD_FONT, size=12)
        except tk.TclError:
            title_font = tk_fonts.Font(size=32, weight="bold")
            caption_font = tk_fonts.Font(size=12, weight="bold")

        holder = tk.Frame(window, bg=CUTOUT)
        holder.pack(fill="both", expand=True)
        big_label = tk.Label(holder, text="-:--", font=title_font, fg=PALETTE["muted"], bg=CUTOUT)
        big_label.pack(anchor="center", pady=(6, 0))
        small_label = tk.Label(holder, text="iyz", font=caption_font, fg=PALETTE["muted"], bg=CUTOUT)
        small_label.pack(anchor="center")

        drag_from = {"x": 0, "y": 0}
        mode = {"click_through": True}

        def grab_start(evt):
            if not mode["click_through"]:
                drag_from["x"] = evt.x_root - window.winfo_x()
                drag_from["y"] = evt.y_root - window.winfo_y()

        def grab_move(evt):
            if not mode["click_through"]:
                window.geometry(f"+{evt.x_root - drag_from['x']}+{evt.y_root - drag_from['y']}")

        def grab_end(evt):
            if not mode["click_through"]:
                remember_spot(window.winfo_x(), window.winfo_y())

        for part_w in (window, holder, big_label, small_label):
            part_w.bind("<Button-1>", grab_start)
            part_w.bind("<B1-Motion>", grab_move)
            part_w.bind("<ButtonRelease-1>", grab_end)

        window.deiconify()
        window.update_idletasks()
        win_handle = int(window.winfo_id())
        parent_handle = win32gui.GetParent(win_handle)
        if parent_handle:
            win_handle = parent_handle
        self.win_handle = win_handle
        set_window_flags(win_handle, True)
        self.up.set()

        raised_at = 0.0

        def tick():
            nonlocal raised_at
            if self.closing:
                window.destroy()
                return
            try:
                while True:
                    packet = self.inbox.get_nowait()
                    if packet[0] == "click_through":
                        mode["click_through"] = packet[1]
                        set_window_flags(win_handle, packet[1])
                    else:
                        big_label.configure(text=packet[1], fg=PALETTE.get(packet[4], packet[4]))
                        small_label.configure(text=packet[2] if mode["click_through"] else "drag me, caps lock pins me", fg=PALETTE.get(packet[3], packet[3]))
            except queue.Empty:
                pass

            # Fortnite tends to cover it up, so it gets pushed back on top every few seconds
            t_now = time.perf_counter()
            if t_now - raised_at >= 5.0:
                raised_at = t_now
                try:
                    win32gui.SetWindowPos(win_handle, win32con.HWND_TOPMOST, 0, 0, 0, 0, win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE)
                except Exception:
                    pass
            window.after(50, tick)

        window.after(50, tick)
        window.mainloop()
        # Tk objects must be torn down on the thread that built them, or Python can crash on exit
        window = holder = big_label = small_label = title_font = caption_font = None
        gc.collect()
